#!/usr/bin/env python3
"""Run synthetic relay-only media against disposable, private LiveKit and TURN instances."""
import argparse
import base64
import hashlib
import hmac
import http.server
import json
import os
from pathlib import Path
import queue
import re
import secrets
import shlex
import socket
import subprocess
import threading
import time


ROOT = Path(__file__).resolve().parents[2]
LIVEKIT = "sha256:89ca9ce0791e18d6e03bf6e2c49ceb27e1c754eae8bd50c989386c1a5963791a"
COTURN = "sha256:71c3c990283385567f11794ee692e3a47b66fd9b0bb39e42afbe776e331dd888"
SSH = ["ssh", "-o", "ControlMaster=no", "-o", "ControlPath=none", "-o", "BatchMode=yes", "boostudy-admin"]


class ProbeError(Exception):
    pass


def remote(args, data=None, check=True):
    result = subprocess.run([*SSH, shlex.join(["sudo", "-n", *args])], input=data,
                            capture_output=True, timeout=60)
    if check and result.returncode:
        known = ("permission denied", "no such", "address already in use", "failed to create",
                 "network is unreachable", "invalid", "not found", "read-only")
        detail = next((item for item in known if item in result.stderr.decode("utf-8", "replace").lower()), "failed")
        operation = args[0] + (" " + args[1] if args[0] == "docker" else "")
        if args[:2] == ["docker", "inspect"]:
            template = args[args.index("--format") + 1] if "--format" in args else ""
            operation += " ports" if ".Ports" in template else " networks" if ".Network" in template else " metadata"
        raise ProbeError("remote " + operation + " " + detail)
    return result.stdout.decode("utf-8", "strict").strip() if check else result


def token(key, secret, identity, room):
    def encode(data):
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode()

    now = int(time.time())
    header = encode(b'{"alg":"HS256","typ":"JWT"}')
    payload = encode(json.dumps({"iss": key, "sub": identity, "nbf": now - 30, "exp": now + 900,
                                 "video": {"roomJoin": True, "room": room, "canPublish": True,
                                           "canSubscribe": True}}).encode())
    message = header + "." + payload
    return message + "." + encode(hmac.new(secret.encode(), message.encode(), hashlib.sha256).digest())


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def own_container(name, run_id):
    result = remote(["docker", "inspect", "--format", '{{index .Config.Labels "org.oristera.media-qa"}}', name],
                    check=False)
    return result.returncode == 0 and result.stdout.decode().strip() == run_id


def own_network(name, run_id):
    result = remote(["docker", "network", "inspect", "--format",
                     '{{index .Labels "org.oristera.media-qa"}}', name], check=False)
    return result.returncode == 0 and result.stdout.decode().strip() == run_id


def container_ip(name):
    for _ in range(10):
        state = remote(["docker", "inspect", "--format", "{{.State.Status}}|{{.State.ExitCode}}", name])
        if not state.startswith("running|"):
            result = remote(["docker", "logs", "--tail", "100", name], check=False)
            logs = (result.stdout + result.stderr).decode("utf-8", "replace").lower()
            known = ("permission denied", "operation not permitted", "read-only file system", "not found",
                     "unknown option", "bad configuration", "cannot", "could not", "fatal", "error",
                     "failed", "invalid", "failed to parse", "missing", "config", "bind", "listen")
            errors = ",".join(item for item in known if item in logs)
            kind = "TURN" if name.endswith("-turn") else "LiveKit"
            raise ProbeError("isolated " + kind + " " + state + " " + errors)
        address = remote(["docker", "inspect", "--format", "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", name])
        if re.fullmatch(r"172\.[0-9]+\.[0-9]+\.[0-9]+", address):
            return address
        time.sleep(1)
    raise ProbeError("isolated address")


def write_remote(path, data):
    remote(["sh", "-c", 'umask 077; set -C; cat > "$1"', "sh", str(path)], data=data.encode())


class EmptyPage(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<!doctype html><title>Isolated media QA</title>")

    def log_message(self, *_):
        pass


def wait_port(port, process):
    for _ in range(50):
        if process.poll() is not None:
            break
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return
        except OSError:
            time.sleep(0.2)
    raise ProbeError("SSH tunnel")


def wait_media(pages, timeout=45):
    deadline = time.monotonic() + timeout
    last = []
    while time.monotonic() < deadline:
        last = [page.evaluate("oristeraMedia.stats()") for page in pages]
        required = ({"camera", "microphone"}, {"camera", "microphone", "screen_share"})
        if all(
            state["state"] == "connected" and state["pairs"] and set(state["pairs"]) == {"relay"}
            and sources <= {item["source"] for item in state["inbound"]
                           if item["bytes"] > 0 and item["packets"] > 0
                           and (item["kind"] != "video" or item["frames"] > 0)}
            for state, sources in zip(last, required)
        ):
            return last
        time.sleep(1)
    raise ProbeError("relay media")


def verify_flow(pages):
    first = wait_media(pages)
    time.sleep(3)
    second = wait_media(pages)
    for before, after in zip(first, second):
        counts = {item["source"]: item["bytes"] for item in before["inbound"]}
        if any(item["bytes"] <= counts.get(item["source"], 0) for item in after["inbound"]):
            raise ProbeError("stalled media")
    return second


def start_application(run_id, key, secret):
    wrapper = Path(__file__).with_name("qa_livekit_app_remote.py").read_text()
    probe = Path(__file__).with_name("qa_livekit_app_probe.py").read_text()
    command = shlex.join(["sudo", "-n", "python3", "-c", wrapper])
    process = subprocess.Popen([*SSH, command], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL)
    process.stdin.write(json.dumps({"run_id": run_id, "key": key, "secret": secret, "probe": probe}).encode())
    process.stdin.close()
    messages = queue.Queue()

    def collect():
        for line in process.stdout:
            messages.put(line)
        messages.put(None)

    threading.Thread(target=collect, daemon=True).start()
    return process, messages


def wait_marker(messages, marker, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            line = messages.get(timeout=min(1, max(0.01, deadline - time.monotonic())))
        except queue.Empty:
            continue
        if line is None or line.startswith(b"ORISTERA_APP_FAILED"):
            raise ProbeError("integrated application")
        if line.startswith(marker):
            return line[len(marker):].decode().strip()
    raise ProbeError("integrated application timeout")


def run_probe(with_application=False):
    from playwright.sync_api import sync_playwright

    run_id = secrets.token_hex(8)
    prefix = "oristera-media-" + run_id
    directory = Path("/run") / prefix
    network, sfu, turn = prefix, prefix + "-sfu", prefix + "-turn"
    key, secret = "oristera" + secrets.token_hex(8), secrets.token_hex(32)
    username, password = "qa" + secrets.token_hex(8), secrets.token_hex(24)
    room = prefix
    tunnel = server = app_process = None
    made_directory = False
    phase = "host verification"
    try:
        if remote(["hostname", "-f"]) != "prod-01.boostudy.ru" or "194.190.70.135" not in remote(["hostname", "-I"]).split():
            raise ProbeError(phase)
        remote(["flock", "-n", "/run/lock/boostudy-release.lock", "true"])
        for image in (LIVEKIT, COTURN):
            if remote(["docker", "image", "inspect", "--format", "{{.Id}}", image]) != image:
                raise ProbeError("image identity")
        phase = "isolated services"
        remote(["mkdir", "-m", "0700", str(directory)])
        made_directory = True
        config = {"port": 7880, "bind_addresses": ["0.0.0.0"],
                  "rtc": {"udp_port": 7882, "tcp_port": 7881, "use_external_ip": False},
                  "turn": {"enabled": False}, "keys": {key: secret}, "logging": {"level": "warn"}}
        write_remote(directory / "livekit.yaml", json.dumps(config))
        remote(["docker", "network", "create", "--internal", "--label", "org.oristera.media-qa=" + run_id, network])
        common = ["--network", network, "--label", "org.oristera.media-qa=" + run_id,
                  "--memory", "768m", "--memory-swap", "768m", "--cpus", "1",
                  "--pids-limit", "128", "--read-only", "--tmpfs", "/tmp:rw,exec,nosuid,size=32m",
                  "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true", "--user", "0:0"]
        remote(["docker", "run", "-d", "--name", sfu, *common,
                "--mount", f"type=bind,src={directory}/livekit.yaml,dst=/etc/oristera-livekit.yaml,readonly",
                LIVEKIT, "--config", "/etc/oristera-livekit.yaml"])
        sfu_ip = container_ip(sfu)
        turn_config = "\n".join(("listening-port=3478", "realm=oristera-qa", "lt-cred-mech",
                                 f"user={username}:{password}", "fingerprint", "no-udp", "no-tls", "no-dtls",
                                 "no-cli", "no-multicast-peers", "no-loopback-peers",
                                 "pidfile=/tmp/turnserver.pid", "relay-threads=1",
                                 "denied-peer-ip=0.0.0.0-255.255.255.255", "allowed-peer-ip=" + sfu_ip,
                                 "min-port=49160", "max-port=49190", "log-file=stdout", ""))
        write_remote(directory / "turn.conf", turn_config)
        remote(["docker", "run", "-d", "--name", turn, *common,
                "--mount", f"type=bind,src={directory}/turn.conf,dst=/etc/oristera-turn.conf,readonly",
                "--entrypoint", "/bin/sh", COTURN, "-c",
                "cp /usr/bin/turnserver /tmp/turnserver && exec /tmp/turnserver -c /etc/oristera-turn.conf"])
        for name in (sfu, turn):
            networks = json.loads(remote(["docker", "inspect", "--format", "{{json .NetworkSettings.Networks}}", name]))
            if set(networks) != {network}:
                raise ProbeError("network isolation")
        turn_ip = container_ip(turn)
        phase = "SSH tunnel"
        local_signal = free_port()
        local_turn = free_port()
        while local_turn == local_signal:
            local_turn = free_port()
        tunnel = subprocess.Popen([*SSH, "-N", "-o", "ExitOnForwardFailure=yes",
                                   "-L", f"127.0.0.1:{local_signal}:{sfu_ip}:7880",
                                   "-L", f"127.0.0.1:{local_turn}:{turn_ip}:3478"],
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        wait_port(local_signal, tunnel)
        wait_port(local_turn, tunnel)
        tokens = [token(key, secret, "qa-" + str(index), room) for index in range(2)]
        if with_application:
            phase = "integrated application"
            app_process, messages = start_application(run_id, key, secret)
            tokens = json.loads(wait_marker(messages, b"ORISTERA_APP_TOKENS ", 240))
            if not isinstance(tokens, list) or len(tokens) != 2 or not all(isinstance(t, str) for t in tokens):
                raise ProbeError(phase)
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), EmptyPage)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        phase = "browser connection"
        init = """(() => {
            window.oristeraPeerConnections = [];
            window.oristeraWebSockets = [];
            const PC = window.RTCPeerConnection, WS = window.WebSocket;
            window.RTCPeerConnection = class extends PC {
                constructor(...args) { super(...args); window.oristeraPeerConnections.push(this); }
            };
            window.WebSocket = class extends WS {
                constructor(...args) { super(...args); window.oristeraWebSockets.push(this); }
            };
        })();"""
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH", "/usr/bin/chromium"),
                args=["--autoplay-policy=no-user-gesture-required", "--no-sandbox"])
            pages = []
            try:
                for index in range(2):
                    context = browser.new_context()
                    context.add_init_script(init)
                    page = context.new_page()
                    page.goto(f"http://127.0.0.1:{server.server_port}/")
                    page.add_script_tag(path=str(ROOT / "static/vendor/livekit-client.umd.min.js"))
                    page.add_script_tag(path=str(Path(__file__).with_suffix(".js")))
                    page.evaluate("config => oristeraMedia.join(config)", {
                        "url": f"ws://127.0.0.1:{local_signal}", "token": tokens[index],
                        "turn": f"turn:127.0.0.1:{local_turn}?transport=tcp", "username": username,
                        "password": password, "screen": index == 0,
                    })
                    pages.append(page)
                phase = "relay media"
                verify_flow(pages)
                if with_application:
                    phase = "concurrent application"
                    name = "oristera-stage-" + run_id + "-web"
                    owner = remote(["docker", "inspect", "--format",
                                    '{{index .Config.Labels "org.oristera.qualification"}}', name])
                    if owner != run_id:
                        raise ProbeError(phase)
                    signal_code = ("import os,redis; assert os.environ.get('ORISTERA_QUALIFICATION')=='1'; "
                                   "redis.Redis.from_url(os.environ['REDIS_URL']).set('oristera:qa-media:go','1',ex=120)")
                    remote(["docker", "exec", name, "python", "-B", "-c", signal_code])
                    wait_marker(messages, b"ORISTERA_APP_PERSISTED", 100)
                    verify_flow(pages)
                phase = "reconnect"
                dropped = pages[0].evaluate("oristeraMedia.dropSignal()")
                if not dropped:
                    raise ProbeError(phase)
                deadline = time.monotonic() + 40
                while time.monotonic() < deadline and not pages[0].evaluate("oristeraMedia.stats()")["reconnects"]:
                    time.sleep(1)
                reconnected = bool(pages[0].evaluate("oristeraMedia.stats()")["reconnects"])
                if not reconnected:
                    raise ProbeError("automatic reconnect")
                verify_flow(pages)
                if with_application:
                    wait_marker(messages, b"ORISTERA_APP_COMPLETE", 180)
                    if app_process.wait(timeout=10):
                        raise ProbeError("integrated application cleanup")
            finally:
                for page in pages:
                    try:
                        page.evaluate("oristeraMedia.leave()")
                    except Exception:
                        pass
                browser.close()
        return {"status": "PASS", "participants": 2, "relay_only": True, "bidirectional_audio_video": True,
                "screen_share": True, "automatic_reconnect": True, "turn_transport": "tcp",
                "concurrent_application": with_application}
    except Exception as error:
        if isinstance(error, ProbeError):
            raise
        raise ProbeError(phase) from None
    finally:
        if app_process and app_process.poll() is None:
            app_process.terminate()
            try:
                app_process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                app_process.kill()
                app_process.wait()
        if tunnel:
            tunnel.terminate()
            try:
                tunnel.wait(timeout=5)
            except subprocess.TimeoutExpired:
                tunnel.kill()
                tunnel.wait()
        if server:
            server.shutdown()
            server.server_close()
        for name in (turn, sfu):
            if own_container(name, run_id):
                remote(["docker", "rm", "-f", "-v", name])
        if own_network(network, run_id):
            remote(["docker", "network", "rm", network])
        if made_directory:
            remote(["rm", "-rf", "--", str(directory)])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", action="store_true", required=True)
    parser.add_argument("--with-application", action="store_true")
    args = parser.parse_args()
    try:
        print(json.dumps(run_probe(args.with_application), sort_keys=True))
    except ProbeError as error:
        raise SystemExit("Isolated media check failed during " + str(error) + ".") from None


if __name__ == "__main__":
    main()
