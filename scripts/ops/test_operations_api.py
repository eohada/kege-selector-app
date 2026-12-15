from __future__ import annotations

import json
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import operations_api as api


class OperationsApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = TemporaryDirectory()
        root = Path(self.temporary.name)
        self.snapshot = root / "snapshot.json"
        self.dashboard = root / "dashboard.html"
        self.snapshot.write_text(json.dumps({
            "schema_version": 1,
            "updated_at": "2026-12-14T16:00:00Z",
            "overall_status": "DEGRADED",
            "fresh_primary_sample": True,
            "primary": {"overall_status": "DEGRADED", "stale": False, "observed_at": "2026-12-14T16:00:00Z",
                        "server": {"hostname": "prod-test", "role": "PRIMARY_PRODUCTION"},
                        "services": {"web_active": {"status": "HEALTHY"}, "redis": {"status": "UNKNOWN"}},
                        "backups": {"backup_check_status": "UNKNOWN"},
                        "deployment": {"active_slot": "green", "active_web_revision": "a09b78aa"},
                        "queues": {"status": "UNKNOWN", "reason": "not measured"},
                        "livekit": {"status": "UNKNOWN", "active_rooms": None}},
            "recovery": {"overall_status": "HEALTHY", "observed_at": "2026-12-14T16:00:00Z",
                         "server": {"hostname": "recovery-test", "role": "RECOVERY_OPERATIONS"},
                         "services": {"nginx": "HEALTHY"}, "resources": {"memory": {"available_bytes": 100}}},
            "active_incidents": [], "history": [],
        }), encoding="utf-8")
        self.dashboard.write_text("<main>safe dashboard</main>", encoding="utf-8")
        api.STATE_FILE = self.snapshot
        api.DASHBOARD = self.dashboard
        api.Handler.token = b"test-token-that-is-long-enough-for-tests"
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), api.Handler)
        self.server.RequestHandlerClass.log_message = lambda *args: None
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temporary.cleanup()

    def test_unknown_stays_unknown_and_staleness_is_explicit(self) -> None:
        payload = api.build_payload(api.load_snapshot())
        self.assertEqual(payload["services"]["redis"]["status"], "UNKNOWN")
        self.assertTrue(payload["stale"] is False)
        self.assertEqual(payload["environments"]["demo"]["status"], "MAINTENANCE")

    def test_api_requires_bearer_token(self) -> None:
        with self.assertRaises(HTTPError) as error:
            urlopen(f"{self.base}/api/v1/summary", timeout=2)
        self.assertEqual(error.exception.code, 401)
        error.exception.close()

    def test_api_returns_only_requested_read_only_resource(self) -> None:
        request = Request(f"{self.base}/api/v1/deployments", headers={"Authorization": "Bearer test-token-that-is-long-enough-for-tests"})
        with urlopen(request, timeout=2) as response:
            payload = json.loads(response.read())
            self.assertEqual(response.status, 200)
            self.assertEqual(payload["active_slot"], "green")
            self.assertNotIn("services", payload)

    def test_mutation_method_is_rejected(self) -> None:
        request = Request(f"{self.base}/api/v1/summary", data=b"{}", method="POST")
        with self.assertRaises(HTTPError) as error:
            urlopen(request, timeout=2)
        self.assertEqual(error.exception.code, 405)
        error.exception.close()

    def test_dashboard_contains_no_snapshot_data(self) -> None:
        with urlopen(self.base, timeout=2) as response:
            body = response.read().decode("utf-8")
            self.assertEqual(response.status, 200)
            self.assertIn("safe dashboard", body)
            self.assertNotIn("prod-test", body)


if __name__ == "__main__":
    unittest.main()
