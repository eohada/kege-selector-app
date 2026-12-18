import unittest
import struct

import sandbox_baseline as baseline
import sandbox_baseline_worker as worker
import sandbox_postgres_proxy as proxy


class SandboxBaselineTests(unittest.TestCase):
    def test_digest_ignores_only_pg_dump_restriction_keys(self):
        first = b"\\restrict abc\nSELECT 1;\n\\unrestrict abc\n"
        second = b"\\restrict def\nSELECT 1;\n\\unrestrict def\n"
        self.assertEqual(baseline.digest(first), baseline.digest(second))
        self.assertNotEqual(baseline.digest(first), baseline.digest(b"SELECT 2;\n"))

    def test_sequence_filter_preserves_copy_data(self):
        data = (b"COPY example (value) FROM stdin;\nSELECT pg_catalog.setval('data');\n\\.\n"
                b"SELECT pg_catalog.setval('old_sequence', 1);\n")
        self.assertEqual(baseline.without_sequence_sets(data), data.rsplit(b"SELECT pg_catalog.setval", 1)[0])
        with self.assertRaises(baseline.Failure):
            baseline.without_sequence_sets(b"COPY example (value) FROM stdin;\nunfinished\n")

    def test_nginx_changes_only_sandbox(self):
        original = """server {
    server_name admin.boostudy.ru;
    location / { proxy_pass http://127.0.0.1:7000; }
}
server {
    listen 443 ssl;
    server_name sandbox.boostudy.ru;
    location / {
        proxy_pass http://127.0.0.1:9000;
        proxy_http_version 1.1;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
"""
        updated = baseline.nginx_candidate(original, 19000)
        self.assertIn("proxy_pass http://127.0.0.1:7000;", updated)
        self.assertIn("proxy_pass http://127.0.0.1:19000;", updated)
        self.assertIn("proxy_pass http://127.0.0.1:17880/;", updated)
        self.assertIn('proxy_set_header Connection "upgrade";', updated)
        with self.assertRaises(baseline.Failure):
            baseline.nginx_candidate(original.replace(":9000;", ":9001;"), 19000)

    def test_worker_rejects_production_endpoints_and_credentials(self):
        env = {
            "ENVIRONMENT": "sandbox", "TELEGRAM_DELIVERY_DISABLED": "1",
            "DATABASE_URL": "postgresql://boostudy_sandbox_runtime:secret@sandbox-db:5432/boostudy_sandbox",
            "REDIS_URL": "redis://:secret@redis-sandbox-ra092:6379/0",
            "SOCKETIO_MESSAGE_QUEUE": "redis://:secret@redis-sandbox-ra092:6379/0",
            "CELERY_BROKER_URL": "redis://:secret@redis-sandbox-ra092:6379/1",
            "CELERY_RESULT_BACKEND": "redis://:secret@redis-sandbox-ra092:6379/2",
            "A05_BOARD_PERSIST_BROKER_URL": "redis://:secret@redis-sandbox-ra092:6379/1",
        }
        worker.validate(env)
        worker.validate(dict(env, TELEGRAM_BOT_TOKEN=worker.PLACEHOLDER_TOKEN))
        for key, value in (("DATABASE_URL", "postgresql://user:secret@db/boostudy_prod"),
                           ("REDIS_URL", "redis://redis:6379/0"),
                           ("TELEGRAM_BOT_TOKEN", "unexpected")):
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                worker.validate(dict(env, **{key: value}))

    def test_proxy_only_allows_sandbox_database_and_role(self):
        def packet(user, database):
            body = struct.pack("!I", proxy.PROTOCOL_V3) + b"user\0" + user + b"\0database\0" + database + b"\0\0"
            return struct.pack("!I", len(body) + 4) + body
        self.assertTrue(proxy.allowed_startup(packet(b"boostudy_sandbox_runtime", b"boostudy_sandbox")))
        self.assertFalse(proxy.allowed_startup(packet(b"boostudy_sandbox_runtime", b"boostudy_prod")))
        self.assertFalse(proxy.allowed_startup(packet(b"boostudy_runtime", b"boostudy_sandbox")))

    def test_smoke_failure_reports_only_safe_diagnostics(self):
        report = {"error_type": "ValueError", "checks": {"board": {"pass": False},
                  "secret=value": {"pass": False}}, "frames": [{"line": 42, "file": "secret"}]}
        self.assertEqual(baseline.smoke_failure(report), "sandbox-smoke-ValueError-board-line-42")
        self.assertNotIn("secret", baseline.smoke_failure({"error_type": "secret=value"}))


if __name__ == "__main__":
    unittest.main()
