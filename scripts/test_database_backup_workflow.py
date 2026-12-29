"""Focused static regression checks for the production backup workflow.

These checks intentionally do not execute pg_dump, contact PostgreSQL, or write
to Railway. They are run during Phase 9 hardening after workflow credentials
and restoration access have been approved.
"""

from pathlib import Path


WORKFLOW = Path(__file__).parents[1] / ".github" / "workflows" / "database-backup.yaml"


def main():
    source = WORKFLOW.read_text(encoding="utf-8")
    required_fragments = (
        "cron: '0 2 * * 1'",
        "workflow_dispatch:",
        "group: production-database-backup",
        "image: postgres:18",
        "BACKUP_STORAGE_ENDPOINT_URL",
        "BACKUP_STORAGE_BUCKET_NAME",
        "BACKUP_STORAGE_REGION",
        "BACKUP_STORAGE_ACCESS_KEY_ID",
        "BACKUP_STORAGE_SECRET_ACCESS_KEY",
        "BACKUP_DATABASE_URL",
        "pg_dump",
        "--format=custom",
        "pg_restore --list",
        "sha256sum",
        "database-backups/production/${year}/${month}/",
        "--metadata \"sha256=${checksum}\"",
        "remote_size",
        "downloaded_checksum",
        "trap 'rm -f",
        "retention_dry_run",
        "Validate and apply backup retention",
        "if: success()",
        "list-objects-v2",
        "--prefix 'database-backups/production/'",
        "database_backup_retention.py",
        "delete-objects",
        "IsTruncated",
        "latest successful backup",
        "Retention refused",
    )
    missing = [fragment for fragment in required_fragments if fragment not in source]
    if missing:
        raise SystemExit("Missing workflow contract: " + ", ".join(missing))

    forbidden_fragments = (
        "configure-aws-credentials",
        "actions/upload-artifact",
        "aws sts",
        "--acl public-read",
    )
    present = [fragment for fragment in forbidden_fragments if fragment in source]
    if present:
        raise SystemExit("Forbidden backup behavior found: " + ", ".join(present))

    print("database backup workflow contract checks passed")


if __name__ == "__main__":
    main()
