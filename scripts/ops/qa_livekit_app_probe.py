#!/usr/bin/env python3
"""Run inside the disposable Web container with synthetic lesson accounts only."""
import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from urllib.parse import urlsplit


def verify_registration(smoke):
    import requests

    headers = {"Host": "sandbox.boostudy.ru", "X-Forwarded-Proto": "https",
               "Referer": "https://sandbox.boostudy.ru/register"}
    base = "http://127.0.0.1:9000"
    username, password = "osqa_" + secrets.token_hex(12), secrets.token_urlsafe(36)
    with requests.Session() as session:
        page = session.get(base + "/register", headers=headers, timeout=20)
        parser = smoke.CSRFParser()
        parser.feed(page.text)
        if page.status_code != 200 or not parser.token:
            raise RuntimeError("Registration form unavailable.")
        for cookie in session.cookies:
            cookie.secure = False
        response = session.post(base + "/register", headers=headers, timeout=25, allow_redirects=False,
                                data={"username": username, "full_name": "Synthetic QA", "role": "student",
                                      "password": password, "password_confirm": password,
                                      "agree_offer": "1", "agree_consent": "1", "csrf_token": parser.token})
        if response.status_code not in (302, 303) or urlsplit(response.headers.get("Location", "")).path in ("", "/register"):
            raise RuntimeError("Synthetic registration failed.")
        for cookie in session.cookies:
            cookie.secure = False
        profile = session.get(base + "/workspace/profile", headers=headers, timeout=20, allow_redirects=False)
        if profile.status_code != 200:
            raise RuntimeError("Registered account could not open its profile.")


def main():
    import redis
    import sys

    sys.path.insert(0, "/app/scripts/ops")
    import sandbox_product_smoke as smoke

    if os.environ.get("ORISTERA_QUALIFICATION") != "1":
        raise RuntimeError("Isolated qualification required.")
    original = smoke.board_probe

    def combined(teacher, student, lesson):
        verify_registration(smoke)
        def issue(session, is_teacher):
            for cookie in session.cookies:
                cookie.secure = False
            response = session.post(f"http://127.0.0.1:9000/lesson/{lesson}/livekit/token", timeout=20,
                                    headers={"Host": "sandbox.boostudy.ru", "X-Forwarded-Proto": "https",
                                             "Referer": "https://sandbox.boostudy.ru/login",
                                             "X-CSRFToken": session.qa_csrf})
            data = response.json()
            if response.status_code != 200 or not data.get("success") or data.get("is_teacher") is not is_teacher:
                raise RuntimeError("Token request failed.")
            token = data["token"]
            header, payload, signature = token.split(".")
            decode = lambda value: base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
            expected = hmac.new(os.environ["LIVEKIT_API_SECRET"].encode(), (header + "." + payload).encode(), hashlib.sha256).digest()
            claims = json.loads(decode(payload))
            if (not hmac.compare_digest(decode(signature), expected) or claims["video"]["room"] != f"lesson-{lesson}"
                    or claims["sub"] != data["identity"] or claims["exp"] <= time.time()):
                raise RuntimeError("Token claims failed.")
            return token, claims["iat"]

        _, issued = issue(teacher, True)
        time.sleep(1.1)
        teacher_token, refreshed = issue(teacher, True)
        student_token, _ = issue(student, False)
        if refreshed <= issued:
            raise RuntimeError("Token refresh failed.")
        print("ORISTERA_APP_TOKENS " + json.dumps([teacher_token, student_token]), flush=True)
        queue = redis.Redis.from_url(os.environ["REDIS_URL"])
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline and not queue.get("oristera:qa-media:go"):
            time.sleep(0.2)
        if not queue.get("oristera:qa-media:go"):
            raise RuntimeError("Media coordination timed out.")
        original(teacher, student, lesson)
        print("ORISTERA_APP_PERSISTED", flush=True)

    smoke.board_probe = combined
    result = smoke.inside_run(with_board_probe=True)
    if result.get("status") != "PASS" or result.get("cleanup") != "revoked":
        raise RuntimeError("Synthetic application smoke failed.")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("ORISTERA_APP_FAILED", flush=True)
        raise SystemExit(1) from None
