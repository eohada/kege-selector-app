"""Executed inside the isolated Sandbox Web container by sandbox_public_media."""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import time


def main():
    import redis

    nonce = os.environ.get("ORISTERA_MEDIA_NONCE", "")
    if os.environ.get("ORISTERA_SANDBOX_BASELINE") != "1" or not re.fullmatch(r"[0-9a-f]{32}", nonce):
        raise RuntimeError("Unexpected Sandbox")
    namespace = {"__name__": "oristera_sandbox_smoke"}
    exec(compile(smoke_source, "sandbox_product_smoke.py", "exec"), namespace)
    original = namespace["board_probe"]
    broker = redis.Redis.from_url(os.environ["REDIS_URL"])
    key = "oristera:qa-media:" + nonce

    def combined(teacher, student, lesson):
        def issue(session, expected_teacher):
            for cookie in session.cookies:
                cookie.secure = False
            response = session.post(f"http://127.0.0.1:9000/lesson/{lesson}/livekit/token", timeout=20,
                                    headers={"Host": "sandbox.boostudy.ru", "X-Forwarded-Proto": "https",
                                             "Referer": "https://sandbox.boostudy.ru/login",
                                             "X-CSRFToken": session.qa_csrf})
            data = response.json()
            if (response.status_code != 200 or not data.get("success")
                    or data.get("is_teacher") is not expected_teacher
                    or data.get("url") != "wss://sandbox.boostudy.ru/__oristera-livekit"):
                raise RuntimeError("Token request failed")
            header, payload, signature = data["token"].split(".")
            decode = lambda value: base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
            expected = hmac.new(os.environ["LIVEKIT_API_SECRET"].encode(), (header + "." + payload).encode(),
                                hashlib.sha256).digest()
            claims = json.loads(decode(payload))
            if (not hmac.compare_digest(decode(signature), expected)
                    or claims["video"]["room"] != f"lesson-{lesson}" or claims["exp"] <= time.time()):
                raise RuntimeError("Unexpected token claims")
            return data["token"]

        tokens = [issue(teacher, True), issue(student, False)]
        print("ORISTERA_MEDIA_TOKENS " + json.dumps(tokens), file=sys.__stdout__, flush=True)
        deadline = time.monotonic() + 150
        try:
            while time.monotonic() < deadline:
                signal = broker.get(key)
                if signal == b"go":
                    original(teacher, student, lesson)
                    return
                if signal == b"abort":
                    break
                time.sleep(0.2)
            raise RuntimeError("Media coordination stopped")
        finally:
            broker.delete(key)

    namespace["board_probe"] = combined
    result = namespace["inside_run"](with_board_probe=True)
    if result.get("status") != "PASS" or result.get("cleanup") != "revoked":
        raise RuntimeError("Sandbox smoke failed")
    print("ORISTERA_MEDIA_PASS", file=sys.__stdout__, flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("ORISTERA_MEDIA_FAIL " + type(error).__name__, file=sys.__stdout__, flush=True)
        raise SystemExit(1) from None
