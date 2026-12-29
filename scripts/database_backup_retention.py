"""Fail-closed retention planning for verified production backups.

This module plans deletions only. The GitHub workflow performs authenticated
object inventory and, after reviewing this plan, performs any approved S3
deletion. No deletion occurs when this module is imported or run with the
default plan command.
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path


BACKUP_PREFIX = "database-backups/production/"
BACKUP_PATTERN = re.compile(
    r"^database-backups/production/(?P<year>\d{4})/(?P<month>\d{2})/"
    r"elevate-mk-postgres-(?P<timestamp>\d{4}-\d{2}-\d{2}T\d{6}Z)\.dump$"
)
SHA256_PATTERN = re.compile(r"^[0-9a-fA-F]{64}$")


class RetentionValidationError(ValueError):
    """Raised when retention inventory cannot be safely validated."""


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise RetentionValidationError("Retention time must include a timezone.")
    return value.astimezone(timezone.utc)


def _parse_record(record: dict) -> dict | None:
    key = record.get("key")
    match = BACKUP_PATTERN.fullmatch(str(key)) if isinstance(key, str) else None
    if not match:
        return None

    try:
        timestamp = datetime.strptime(match["timestamp"], "%Y-%m-%dT%H%M%SZ").replace(
            tzinfo=timezone.utc
        )
    except ValueError as exc:
        raise RetentionValidationError("Recognized backup timestamp is invalid.") from exc

    if match["year"] != timestamp.strftime("%Y") or match["month"] != timestamp.strftime("%m"):
        raise RetentionValidationError("Backup path date does not match its filename timestamp.")

    try:
        size = int(record.get("size"))
    except (TypeError, ValueError) as exc:
        raise RetentionValidationError("Recognized backup has an invalid size.") from exc
    checksum = record.get("sha256")
    if size <= 0 or not isinstance(checksum, str) or not SHA256_PATTERN.fullmatch(checksum):
        raise RetentionValidationError("Recognized backup is not a verified non-empty object.")

    return {"key": key, "size": size, "sha256": checksum.lower(), "timestamp": timestamp}


def plan_retention(
    records: list[dict],
    *,
    now: datetime,
    retention_days: int = 30,
    minimum_keep: int = 4,
) -> dict:
    """Return a fail-closed deletion plan for a verified object inventory."""
    if retention_days < 1 or minimum_keep < 1:
        raise RetentionValidationError("Retention and minimum-keep values must be positive.")
    now = _utc(now)
    parsed = []
    ignored_count = 0
    seen_keys = set()
    seen_timestamps = set()
    for record in records:
        parsed_record = _parse_record(record)
        if parsed_record is None:
            ignored_count += 1
            continue
        if parsed_record["key"] in seen_keys or parsed_record["timestamp"] in seen_timestamps:
            raise RetentionValidationError("Duplicate recognized backup key or timestamp.")
        seen_keys.add(parsed_record["key"])
        seen_timestamps.add(parsed_record["timestamp"])
        parsed.append(parsed_record)

    if not parsed:
        raise RetentionValidationError("No verified backups were found in the inventory.")

    parsed.sort(key=lambda item: item["timestamp"], reverse=True)
    keep_keys = {item["key"] for item in parsed[:minimum_keep]}
    cutoff = now - timedelta(days=retention_days)
    delete_keys = [
        item["key"]
        for item in parsed
        if item["timestamp"] < cutoff and item["key"] not in keep_keys
    ]
    latest_key = parsed[0]["key"]
    if latest_key in delete_keys:
        raise RetentionValidationError("Retention plan would delete the latest backup.")

    return {
        "cutoff": cutoff.isoformat(),
        "latest_key": latest_key,
        "recognized_count": len(parsed),
        "ignored_count": ignored_count,
        "keep_keys": [item["key"] for item in parsed if item["key"] in keep_keys],
        "delete_keys": delete_keys,
    }


def _load_inventory(path: Path) -> list[dict]:
    records = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            records.append(json.loads(line))
    return records


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--now", required=True)
    args = parser.parse_args()

    try:
        now = datetime.fromisoformat(args.now.replace("Z", "+00:00"))
        plan = plan_retention(_load_inventory(args.inventory), now=now)
    except (OSError, json.JSONDecodeError, RetentionValidationError, ValueError) as exc:
        raise SystemExit(f"Retention validation failed closed: {exc}") from exc

    args.output.write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")
    print(
        "Retention plan validated: "
        f"recognized={plan['recognized_count']} "
        f"ignored={plan['ignored_count']} "
        f"delete={len(plan['delete_keys'])}"
    )


if __name__ == "__main__":
    main()
