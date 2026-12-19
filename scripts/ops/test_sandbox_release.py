import unittest
from unittest.mock import patch

import sandbox_release as release


class SandboxReleaseTests(unittest.TestCase):
    def setUp(self):
        self.sha = "a" * 40
        self.record = {"web_image_id": "web", "board_worker_image_id": "worker",
                       "schema_revision": "revision", "schema_sha256": "schema"}
        self.proof = {"status": "PASS", "source_revision": self.sha, "web_image_id": "web",
                      "worker_image_id": "worker", "schema_revision": "revision", "schema_sha256": "schema",
                      "published_at_utc": "2026-12-18T00:00:00Z"}
        self.state = {"images": {"SANDBOX_WEB_IMAGE": "web"}}

    def test_promotion_requires_published_matching_artifact(self):
        with patch.object(release, "qualify", return_value=self.record), \
             patch.object(release, "current", return_value=19000), \
             patch.object(release, "private_record", return_value=self.proof), \
             patch.object(release.b, "ready") as ready, patch.object(release, "public_ready") as public:
            release.verify(self.state, self.sha)
            ready.assert_called_once()
            public.assert_called_once()
            for key in ("published_at_utc", "source_revision", "web_image_id", "worker_image_id",
                        "schema_revision", "schema_sha256", "status"):
                with self.subTest(key=key):
                    original = self.proof.pop(key)
                    with self.assertRaises(release.b.Failure):
                        release.verify(self.state, self.sha)
                    self.proof[key] = original

    def test_unpublished_slot_cannot_be_promoted(self):
        self.state["images"]["SANDBOX_WEB_IMAGE"] = "other"
        with patch.object(release, "qualify", return_value=self.record), \
             patch.object(release, "current", return_value=19000), \
             patch.object(release, "private_record", return_value=self.proof):
            with self.assertRaises(release.b.Failure):
                release.verify(self.state, self.sha)


if __name__ == "__main__":
    unittest.main()
