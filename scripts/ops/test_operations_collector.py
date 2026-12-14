from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import collect_operations_snapshot as collector


class OperationsCollectorTests(unittest.TestCase):
    def test_primary_data_becomes_unavailable_only_after_stale_limit(self) -> None:
        now = datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc)
        previous = {"primary": {"observed_at": (now - timedelta(minutes=15)).isoformat().replace("+00:00", "Z"),
                                "overall_status": "HEALTHY", "server": {"role": "PRIMARY_PRODUCTION"}}}
        with patch.object(collector, "run", return_value=None):
            value, fresh = collector.primary_snapshot(previous, now)
        self.assertFalse(fresh)
        self.assertEqual(value["overall_status"], "UNAVAILABLE")
        self.assertTrue(value["stale"])

    def test_incident_open_is_deduplicated_and_recovery_is_recorded(self) -> None:
        now = datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc)
        snapshot = {"primary": {"overall_status": "UNAVAILABLE", "services": {}},
                    "recovery": {"overall_status": "HEALTHY", "services": {}}}
        events, state = collector.transition_events(snapshot, {}, now)
        self.assertEqual(len(events), 1)
        events, repeated = collector.transition_events(snapshot, state, now + timedelta(minutes=5))
        self.assertEqual(len(events), 1)
        self.assertEqual(len(repeated["active_incidents"]), 1)
        recovered = {"primary": {"overall_status": "HEALTHY", "services": {}},
                     "recovery": {"overall_status": "HEALTHY", "services": {}}}
        events, final = collector.transition_events(recovered, repeated, now + timedelta(minutes=10))
        self.assertEqual(len(events), 2)
        self.assertEqual(events[-1]["type"], "recovered")
        self.assertEqual(final["active_incidents"], {})


if __name__ == "__main__":
    unittest.main()
