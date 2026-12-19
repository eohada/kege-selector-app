#!/usr/bin/env python3
"""Verify the live Admin UI with one revocable synthetic account in its isolated database."""
import json
import os
import secrets
import signal
from html.parser import HTMLParser
from urllib.parse import urlsplit


class CSRFParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.token = None

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == "input" and fields.get("name") == "csrf_token":
            self.token = fields.get("value")


def main():
    import requests
    from flask import Flask
    from sqlalchemy import text
    from core.db_models import User, UserRole, db

    def interrupted(*_):
        raise TimeoutError("interrupted")

    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    app = Flask("oristera-admin-smoke")
    app.config.update(SQLALCHEMY_DATABASE_URI=os.environ["DATABASE_URL"], SQLALCHEMY_TRACK_MODIFICATIONS=False)
    db.init_app(app)
    marker = "oristera-admin-qa-" + secrets.token_hex(16)
    password = secrets.token_urlsafe(36)
    username = "osqa_" + secrets.token_hex(12)
    result = {"status": "FAIL", "cleanup": "not_needed"}
    user_id = None
    session = requests.Session()
    headers = {"Host": "admin.boostudy.ru", "X-Forwarded-Proto": "https",
               "Referer": "https://admin.boostudy.ru/login"}

    def request(method, path, **kwargs):
        for cookie in session.cookies:
            cookie.secure = False
        return session.request(method, "http://127.0.0.1:7000" + path, headers=headers,
                               timeout=25, allow_redirects=False, **kwargs)

    with app.app_context():
        try:
            identity = db.session.execute(text("SELECT current_database(), current_user")).one()
            if tuple(identity) != ("boostudy_admin", "boostudy_admin_runtime"):
                raise RuntimeError("Unexpected database")
            for other in ("boostudy_prod", "boostudy_sandbox"):
                if db.session.execute(text("SELECT has_database_privilege(current_user, :db, 'CONNECT')"),
                                      {"db": other}).scalar():
                    raise RuntimeError("Cross-database access")
            user = User(username=username, role="admin", email=None, telegram_id=None, telegram_chat_id=None,
                        is_active=True, is_qa_pool=True, about_me=marker)
            user.set_password(password)
            db.session.add(user)
            db.session.flush()
            new_id = user.id
            db.session.add(UserRole(user_id=new_id, role=marker))
            db.session.commit()
            user_id = new_id
            result["cleanup"] = "pending"
            page = request("GET", "/login")
            parser = CSRFParser()
            parser.feed(page.text)
            if page.status_code != 200 or not parser.token:
                raise RuntimeError("Login form unavailable")
            login = request("POST", "/login", data={"username": username, "password": password, "csrf_token": parser.token})
            if login.status_code not in (302, 303) or urlsplit(login.headers.get("Location", "/login")).path == "/login":
                raise RuntimeError("Login failed")
            panel = request("GET", "/admin")
            if panel.status_code not in (302, 303) or urlsplit(panel.headers.get("Location", "")).path != "/admin/users":
                raise RuntimeError("Admin navigation failed")
            listing = request("GET", "/admin/users?role=" + marker + "&is_active=true")
            if listing.status_code != 200 or username not in listing.text:
                raise RuntimeError("Synthetic admin user was not listed")
            result["status"] = "PASS"
        except Exception as error:
            result["error_type"] = type(error).__name__
        finally:
            session.close()
            if user_id is not None:
                try:
                    db.session.rollback()
                    user = db.session.get(User, user_id)
                    if not user or user.username != username or user.about_me != marker or not user.is_qa_pool:
                        raise RuntimeError("Synthetic ownership mismatch")
                    user.is_active = False
                    user.set_password(secrets.token_urlsafe(48))
                    UserRole.query.filter_by(user_id=user_id, role=marker).delete(synchronize_session=False)
                    db.session.commit()
                    result["cleanup"] = "revoked"
                except Exception:
                    db.session.rollback()
                    result["cleanup"] = "failed"
                    result["status"] = "FAIL"
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "PASS" and result["cleanup"] == "revoked" else 1


if __name__ == "__main__":
    raise SystemExit(main())
