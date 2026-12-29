"""Focused tests for production-backup retention boundaries."""

import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path


sys.path.insert(0, str(Path(__file__).parent))
from database_backup_retention import RetentionValidationError, plan_retention  # noqa: E402


NOW = datetime(2026, 2, 10, 2, 0, tzinfo=timezone.utc)


def record(day: int, *, key=None, size=100, sha256="a" * 64):
    timestamp = f"2026-01-{day:02d}T020000Z"
    return {
        "key": key or f"database-backups/production/2026/01/elevate-mk-postgres-{timestamp}.dump",
        "size": size,
        "sha256": sha256,
    }


class BackupRetentionTests(unittest.TestCase):
    def test_preserves_four_most_recent_and_deletes_only_expired_excess(self):
        result = plan_retention([record(day) for day in range(1, 7)], now=NOW)
        self.assertEqual(result["recognized_count"], 6)
        self.assertEqual(len(result["keep_keys"]), 4)
        self.assertEqual(
            result["delete_keys"],
            [
                "database-backups/production/2026/01/elevate-mk-postgres-2026-01-02T020000Z.dump",
                "database-backups/production/2026/01/elevate-mk-postgres-2026-01-01T020000Z.dump",
            ],
        )

    def test_never_deletes_latest_successful_backup(self):
        result = plan_retention([record(day) for day in range(1, 7)], now=NOW)
        self.assertEqual(result["latest_key"], result["keep_keys"][0])
        self.assertNotIn(result["latest_key"], result["delete_keys"])

    def test_keeps_all_when_inventory_has_four_or_fewer_backups(self):
        result = plan_retention([record(day) for day in range(1, 5)], now=NOW)
        self.assertEqual(result["delete_keys"], [])

    def test_backup_exactly_at_cutoff_is_retained(self):
        result = plan_retention([record(day) for day in range(10, 15)], now=NOW)
        self.assertNotIn(record(11)["key"], result["delete_keys"])
        self.assertIn(record(10)["key"], result["delete_keys"])

    def test_unrecognized_paths_are_excluded_not_deleted(self):
        result = plan_retention(
            [record(1), {"key": "database-backups/production/notes.txt", "size": 1, "sha256": "b" * 64}],
            now=NOW,
        )
        self.assertEqual(result["ignored_count"], 1)
        self.assertEqual(len(result["delete_keys"]), 0)

    def test_invalid_verified_object_fails_closed(self):
        with self.assertRaises(RetentionValidationError):
            plan_retention([record(1, sha256="not-a-checksum")], now=NOW)

    def test_empty_or_duplicate_inventory_fails_closed(self):
        with self.assertRaises(RetentionValidationError):
            plan_retention([], now=NOW)
        with self.assertRaises(RetentionValidationError):
            plan_retention([record(1), record(1)], now=NOW)


if __name__ == "__main__":
    unittest.main()
