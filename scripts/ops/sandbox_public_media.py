#!/usr/bin/env python3
"""Check public Sandbox relay media using synthetic accounts and a local browser."""
import argparse
import http.server
import json
import os
from pathlib import Path
import queue
import re
import secrets
import shlex
import subprocess
import threading
import time

from qa_livekit_relay import EmptyPage, ProbeError, verify_flow


SSH = ["ssh", "-o", "ControlMaster=no", "-o", "ControlPath=none", "-o", "BatchMode=yes", "boostudy-admin"]
HERE = Path(__file__).resolve().parent


def check_flow(pages):
    try:
        return verify_flow(pages)
    except ProbeError as error:
        if str(error) not in {"relay media", "stalled media"}:
            raise
        states = [page.evaluate("oristeraMedia.stats()") for page in pages]
        summary = [{key: state.get(key) for key in ("state", "pairs", "connections", "inbound")} for state in states]
        raise ProbeError(str(error) + " " + json.dumps(summary, separators=(",", ":"))) from None


def active_container():
    command = shlex.join(["sudo", "-n", "python3", "/opt/boostudy-infra/scripts/ops/sandbox_release.py", "status"])
    result = subprocess.run([*SSH, command], capture_output=True, text=True, timeout=30, check=True)
    status = json.loads(result.stdout)
    if status.get("status") != "PASS":
        raise RuntimeError("Sandbox status is unavailable")
    return {19000: "oristera-sandbox-web", 19001: "oristera-sandbox-standby"}[status["active_port"]]


def signal(nonce, value, container):
    code = ("import os,redis; "
            "redis.Redis.from_url(os.environ['REDIS_URL']).setex('oristera:qa-media:" + nonce + "',180,'" + value + "')")
    command = shlex.join(["sudo", "-n", "docker", "exec", container, "python", "-B", "-c", code])
    subprocess.run([*SSH, command], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30, check=True)


def wait_marker(messages, marker, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            line = messages.get(timeout=min(1, max(0.01, deadline - time.monotonic())))
        except queue.Empty:
            continue
        if line is None or line.startswith("ORISTERA_MEDIA_FAIL"):
            raise RuntimeError("Sandbox probe failed")
        if line.startswith(marker):
            return line[len(marker):].strip()
    raise RuntimeError("Sandbox probe timed out")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--client", type=Path, required=True)
    args = parser.parse_args()
    from playwright.sync_api import sync_playwright

    container = active_container()
    nonce = secrets.token_hex(16)
    smoke = (HERE / "sandbox_product_smoke.py").read_text()
    runner = (HERE / "sandbox_public_media_inside.py").read_text()
    payload = ("import os\nos.environ['ORISTERA_MEDIA_NONCE']=" + repr(nonce) + "\nsmoke_source="
               + repr(smoke) + "\n" + runner).encode()
    command = shlex.join(["sudo", "-n", "docker", "exec", "-i", container, "python", "-B", "-"])
    process = subprocess.Popen([*SSH, command], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, text=False)
    process.stdin.write(payload)
    process.stdin.close()
    messages = queue.Queue()

    def collect():
        for line in process.stdout:
            messages.put(line.decode("utf-8", "replace"))
        messages.put(None)

    threading.Thread(target=collect, daemon=True).start()
    server = None
    pages = []
    try:
        tokens = json.loads(wait_marker(messages, "ORISTERA_MEDIA_TOKENS ", 120))
        if not isinstance(tokens, list) or len(tokens) != 2 or not all(isinstance(t, str) for t in tokens):
            raise RuntimeError("Invalid synthetic tokens")
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), EmptyPage)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        init = """(() => {
            window.oristeraPeerConnections = []; window.oristeraWebSockets = [];
            const PC = window.RTCPeerConnection, WS = window.WebSocket;
            const relay = config => ({...config, iceTransportPolicy: "relay"});
            window.RTCPeerConnection = class extends PC {
                constructor(config, ...args) { super(relay(config), ...args); window.oristeraPeerConnections.push(this); }
                setConfiguration(config) { return super.setConfiguration(relay(config)); }
            };
            window.WebSocket = class extends WS {
                constructor(...args) { super(...args); window.oristeraWebSockets.push(this); }
            };
        })();"""
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH", "/usr/bin/chromium"),
                args=["--autoplay-policy=no-user-gesture-required", "--no-sandbox"])
            try:
                for index in range(2):
                    context = browser.new_context()
                    context.add_init_script(init)
                    page = context.new_page()
                    page.goto(f"http://127.0.0.1:{server.server_port}/")
                    page.add_script_tag(path=str(args.client))
                    page.add_script_tag(path=str(HERE / "qa_livekit_relay.js"))
                    page.evaluate("config => oristeraMedia.join(config)", {
                        "url": "wss://sandbox.boostudy.ru/__oristera-livekit", "token": tokens[index],
                        "screen": index == 0,
                    })
                    pages.append(page)
                check_flow(pages)
                if not pages[0].evaluate("oristeraMedia.dropSignal()"):
                    raise RuntimeError("Signal disconnect unavailable")
                deadline = time.monotonic() + 40
                while time.monotonic() < deadline and not pages[0].evaluate("oristeraMedia.stats()")["reconnects"]:
                    time.sleep(1)
                if not pages[0].evaluate("oristeraMedia.stats()")["reconnects"]:
                    raise RuntimeError("Reconnect failed")
                check_flow(pages)
                signal(nonce, "go", container)
                wait_marker(messages, "ORISTERA_MEDIA_PASS", 120)
                if process.wait(timeout=10):
                    raise RuntimeError("Sandbox cleanup failed")
            finally:
                for page in pages:
                    try:
                        page.evaluate("oristeraMedia.leave()")
                    except Exception:
                        pass
                browser.close()
        print("Public Sandbox relay audio, video, screen sharing, reconnect and board persistence: PASS")
    finally:
        if process.poll() is None:
            try:
                signal(nonce, "abort", container)
                process.wait(timeout=140)
            except Exception:
                process.terminate()
        if server:
            server.shutdown()


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        detail = str(error) if isinstance(error, ProbeError) and str(error).startswith(("relay media", "stalled media")) else type(error).__name__
        print("Public Sandbox media verification failed: " + detail)
        raise SystemExit(1) from None
