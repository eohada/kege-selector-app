from __future__ import annotations

import base64
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from scripts.ops import production_telemetry_snapshot as telemetry
from scripts.ops import operations_api


class ProductionTelemetrySnapshotTests(unittest.TestCase):
    def test_sandbox_worker_requires_health_and_restart_policy(self) -> None:
        self.assertEqual(telemetry.sandbox_worker_status({
            "state": "running", "health": "healthy", "restart_policy": "unless-stopped",
        }), "HEALTHY")
        self.assertEqual(telemetry.sandbox_worker_status({
            "state": "running", "health": "unhealthy", "restart_policy": "unless-stopped",
        }), "CRITICAL")
        self.assertEqual(telemetry.sandbox_worker_status({
            "state": "exited", "health": None, "restart_policy": "no",
        }), "MAINTENANCE")
        self.assertEqual(telemetry.sandbox_worker_status({
            "state": "running", "health": None, "restart_policy": "unless-stopped",
        }, process_ok=True), "HEALTHY")
        self.assertEqual(telemetry.sandbox_worker_status({
            "state": "running", "health": None, "restart_policy": "unless-stopped",
        }), "UNKNOWN")

    def test_sandbox_readiness_tracks_active_slot(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "state.json"
            state.write_text('{"phase":"live","active_port":19001}')
            containers = {"oristera-sandbox-standby": {"state": "running", "revision": "revision"}}
            with patch.object(telemetry, "SANDBOX_STATE", state), patch.object(telemetry, "command", return_value="200"):
                result = telemetry.active_sandbox(containers)
            self.assertEqual(result["status"], "HEALTHY")
            self.assertEqual(result["container"], "oristera-sandbox-standby")

    def test_sandbox_queue_reads_only_broker_metadata(self) -> None:
        with patch.object(telemetry, "command", side_effect=["1", "2", "2"]) as command:
            result = telemetry.sandbox_queue_metrics()
        self.assertEqual(result["pending_count"], 3)
        for call in command.call_args_list:
            args = call.args[0]
            self.assertIn("-n", args)
            self.assertIn("1", args)
            self.assertTrue(any(op in args for op in ("LLEN", "HLEN", "ZCARD")))

    def test_livekit_token_has_only_room_list_grant(self) -> None:
        token = telemetry.livekit_api_token("test-key", "test-secret", now=1_000)
        header, payload, _signature = token.split(".")
        decoded_header = json.loads(base64.urlsafe_b64decode(header + "=="))
        decoded_payload = json.loads(base64.urlsafe_b64decode(payload + "=="))

        self.assertEqual(decoded_header, {"alg": "HS256", "typ": "JWT"})
        self.assertEqual(decoded_payload["iss"], "test-key")
        self.assertEqual(decoded_payload["video"], {"roomList": True})
        self.assertEqual(decoded_payload["exp"] - decoded_payload["nbf"], 65)

    def test_livekit_credentials_reads_a_single_yaml_key_without_exposing_it(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "livekit.yaml"
            config.write_text("bind_addresses: ['0.0.0.0']\nkeys:\n  test-key: test-secret\nlogging:\n  json: true\n")
            with patch.object(telemetry, "LIVEKIT_CONFIG", config):
                self.assertEqual(telemetry.livekit_credentials(), ("test-key", "test-secret"))

    def test_queue_metrics_reads_lengths_only(self) -> None:
        with patch.object(telemetry, "command", side_effect=["4", "2", "2"]) as command:
            result = telemetry.queue_metrics()

        self.assertEqual(result, {"status": "HEALTHY", "depths": {"ready": 4, "unacked": 2, "unacked_index": 2},
                                  "pending_count": 6})
        self.assertTrue(all("LLEN" in call.args[0] or "HLEN" in call.args[0] or "ZCARD" in call.args[0]
                            for call in command.call_args_list))

    def test_telegram_delivery_metrics_uses_aggregate_counts_only(self) -> None:
        inspected = json.dumps([{"Config": {"Env": ["POSTGRES_USER=app_user", "POSTGRES_PASSWORD=not-used"]}}])
        counts = "3|0|0|12|2|3|0|0|90000"
        with patch.object(telemetry, "command", side_effect=[inspected, counts]) as command:
            result = telemetry.telegram_delivery_metrics({"boostudy-db-1": {"state": "running"}})

        self.assertEqual(result["pending_due"], 3)
        self.assertEqual(result["sent"], 12)
        query = command.call_args_list[1].args[0][-1]
        self.assertIn("count(*) FILTER", query)
        self.assertNotIn("payload", query.lower())
        self.assertNotIn("user_id", query.lower())

    def test_disabled_dispatch_reports_maintenance_without_changing_queue(self) -> None:
        with patch.object(telemetry, "telegram_delivery_metrics", return_value={"pending_due": 3,
                                                                                "failed_last_24h": 0,
                                                                                "stale_processing": 0}), \
             patch.object(telemetry, "telegram_dispatch_disabled", return_value=True):
            result = telemetry.telegram_metrics({}, "HEALTHY")

        self.assertEqual(result["delivery_status"], "MAINTENANCE")
        self.assertFalse(result["delivery_dispatch_enabled"])
        self.assertEqual(result["delivery_outbox"]["pending_due"], 3)

    def test_api_does_not_report_quarantined_sandbox_as_healthy(self) -> None:
        payload = operations_api.build_payload({
            "overall_status": "DEGRADED",
            "updated_at": "2026-12-14T20:00:00Z",
            "fresh_primary_sample": True,
            "primary": {"overall_status": "DEGRADED", "stale": False,
                        "services": {"web_active": "HEALTHY", "admin": "HEALTHY", "sandbox": "HEALTHY",
                                     "sandbox_worker_quarantined": "MAINTENANCE"}},
            "recovery": {"overall_status": "HEALTHY", "services": {}},
        })

        self.assertEqual(payload["environments"]["sandbox"]["status"], "MAINTENANCE")
        self.assertIn("tasks are paused", payload["environments"]["sandbox"]["detail"])

    def test_api_reports_sandbox_healthy_when_worker_is_healthy(self) -> None:
        payload = operations_api.build_payload({
            "overall_status": "HEALTHY",
            "updated_at": "2026-12-15T00:00:00Z",
            "fresh_primary_sample": True,
            "primary": {"overall_status": "HEALTHY", "stale": False,
                        "services": {"web_active": "HEALTHY", "admin": "HEALTHY", "sandbox": "HEALTHY",
                                     "sandbox_worker": {"status": "HEALTHY"}}},
            "recovery": {"overall_status": "HEALTHY", "services": {}},
        })

        self.assertEqual(payload["environments"]["sandbox"]["status"], "HEALTHY")

    def test_backup_age_uses_utc_timestamp_from_backup_id(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            backup_root = Path(directory)
            marker = backup_root / "r-a09.1-20261214T021807Z-INTEGRITY-CHECKED.txt"
            marker.write_text("verified_utc=2026-12-14T02:19:00Z\n")
            now = datetime(2026, 12, 14, 3, 0, tzinfo=timezone.utc)
            doctor = {"backup_status": "HEALTHY", "completed_at": "2026-12-14T02:30:00Z"}
            receipt = {"backup_id": "r-a09.1-20261214T021807Z", "uploaded_files": 6,
                       "download_verified_files": 6, "backup_age_seconds": 120}
            with patch.object(telemetry, "BACKUP_ROOT", backup_root), \
                    patch.object(telemetry, "offsite_backup_receipt", return_value=receipt):
                result = telemetry.backup_metrics(doctor, now)
            with patch.object(telemetry, "BACKUP_ROOT", backup_root), \
                    patch.object(telemetry, "offsite_backup_receipt", return_value={**receipt, "backup_id": "old"}):
                pending = telemetry.backup_metrics(doctor, now)
            with patch.object(telemetry, "BACKUP_ROOT", backup_root), \
                    patch.object(telemetry, "offsite_backup_receipt", return_value=receipt):
                stale = telemetry.backup_metrics(doctor, datetime(2026, 12, 16, 3, 0, tzinfo=timezone.utc))

        self.assertEqual(result["latest_backup_id"], "r-a09.1-20261214T021807Z")
        self.assertEqual(result["age_seconds"], 2513)
        self.assertEqual(result["last_backup_at"], "2026-12-14T02:18:07Z")
        self.assertEqual(result["status"], "HEALTHY")
        self.assertEqual(pending["status"], "DEGRADED")
        self.assertFalse(pending["offsite_verified"])
        self.assertEqual(stale["status"], "DEGRADED")


if __name__ == "__main__":
    unittest.main()
