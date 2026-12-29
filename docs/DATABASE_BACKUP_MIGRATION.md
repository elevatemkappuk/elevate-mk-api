# Elevate MK PostgreSQL backup workflow

Status: **Backup and restoration accepted; retention implemented in source.**
The first production backup and an isolated PostgreSQL 18 restoration passed:
115 restored tables, 177 Django migrations, a 20 MB restored database, and
the verified core business record counts. Retention source changes have not
performed live deletion or changed production configuration.

## Architecture

The workflow runs in GitHub Actions on an Ubuntu runner using the official
`postgres:18` container. PostgreSQL 18 matches the verified production server
major version (`serverVersionNum=180007`). It creates a consistent custom-format
`pg_dump`, validates it with `pg_restore --list`, computes SHA-256, uploads it
to the dedicated private Railway S3-compatible bucket, then downloads the same
object into a temporary file and verifies size and SHA-256 again.

The backup namespace is separate from application media:

```text
database-backups/production/YYYY/MM/elevate-mk-postgres-YYYY-MM-DDTHHMMSSZ.dump
```

The workflow does not use the media bucket, AWS STS, the
`configure-aws-credentials` action, or GitHub Actions artifacts. Credentials
are supplied only as process environment variables to the workflow job and
are never written to a configuration file.

## GitHub configuration

Configure these GitHub Actions **variables** for the repository/environment:

| Variable | Required value | Purpose |
| --- | --- | --- |
| `BACKUP_STORAGE_ENDPOINT_URL` | `https://t3.storageapi.dev` | Railway S3-compatible endpoint |
| `BACKUP_STORAGE_BUCKET_NAME` | `elevate-mk-backups-6vtddo` | Dedicated backup bucket |
| `BACKUP_STORAGE_REGION` | `auto` | Railway bucket region |

Configure these GitHub Actions **secrets**:

| Secret | Purpose |
| --- | --- |
| `BACKUP_STORAGE_ACCESS_KEY_ID` | Dedicated backup-bucket access key |
| `BACKUP_STORAGE_SECRET_ACCESS_KEY` | Dedicated backup-bucket secret |
| `BACKUP_DATABASE_URL` | Production PostgreSQL connection URL |

The workflow fails closed when any value is absent, when the endpoint/bucket/
region do not match the approved backup destination, or when the database URL
is not a PostgreSQL URL. Keep the bucket private and scope its credentials to
the backup bucket rather than the application media bucket.

## Schedule and manual execution

Scheduled execution is every Monday at 02:00 UTC:

```yaml
cron: '0 2 * * 1'
```

`workflow_dispatch` permits an operator to start a backup manually. It has a
`retention_dry_run` input that defaults to `true`; set it to `false` only after
the planned deletion set has been reviewed. GitHub Actions concurrency
prevents overlapping executions; a running backup is not cancelled by a later
schedule or manual invocation. The job has a 30-minute timeout.

## Backup verification

Each run verifies:

1. PostgreSQL client versions are PostgreSQL 18.
2. `pg_dump` exits successfully and produces a non-empty custom-format file.
3. `pg_restore --list` can read the dump directory of contents.
4. The local SHA-256 and byte size are recorded in process memory.
5. The uploaded object is readable by `head-object` with matching size and
   SHA-256 metadata.
6. A temporary download has matching size and SHA-256.
7. Temporary dump and verification files are removed by an exit trap on both
   success and failure.

The dump is not published as a GitHub artifact. The object key and size are
printed as non-sensitive operational evidence; credentials, connection URLs,
object contents and signed URLs are not printed.

## Local PostgreSQL restoration

Restoration is intentionally a separate, operator-controlled acceptance gate.
Use PostgreSQL 18 client/server tooling and a disposable, isolated local
database. Download one approved object through the private bucket credentials,
verify its SHA-256 before restore, then inspect the dump before applying it.

Example operator procedure (placeholders only; do not paste secrets into shell
history):

```bash
sha256sum elevate-mk-postgres-YYYY-MM-DDTHHMMSSZ.dump
createdb --host 127.0.0.1 --port 5432 --username postgres elevate_restore_check
pg_restore --list elevate-mk-postgres-YYYY-MM-DDTHHMMSSZ.dump
pg_restore \
  --dbname postgresql://postgres@127.0.0.1:5432/elevate_restore_check \
  --no-owner --no-privileges \
  elevate-mk-postgres-YYYY-MM-DDTHHMMSSZ.dump
psql postgresql://postgres@127.0.0.1:5432/elevate_restore_check \
  --command '\\dt'
dropdb --host 127.0.0.1 --port 5432 --username postgres elevate_restore_check
```

The restoration check must validate schema presence, Django migration state,
representative application queries, constraints, and application startup
against the restored copy. It must not restore over production. A successful
dump upload alone is not restoration validation.

## Retention

The workflow implements a 30-day retention plan after a new backup has
uploaded and passed all post-upload size and checksum verification. It keeps
at least the four most recent verified backups, always preserves the latest
successful backup, and deletes only recognized objects matching
`database-backups/production/YYYY/MM/elevate-mk-postgres-YYYY-MM-DDTHHMMSSZ.dump`
that are older than 30 days and outside that four-backup floor.

The workflow validates the exact bucket identity
`elevate-mk-backups-6vtddo`, the exact `database-backups/production/` prefix,
object path dates, non-empty sizes, and SHA-256 metadata before planning
cleanup. Unrecognized objects are ignored and never deleted. Truncated,
malformed, duplicate, or otherwise unverifiable inventory fails closed. A
manual dispatch defaults to a dry run; scheduled runs use the cleanup mode.
No retention step runs after a failed backup because it is gated on job
success, and the deletion request is never issued when the plan is empty or
invalid.

No live retention deletion was performed while implementing or validating
this phase.

## Failure handling

The workflow fails closed on missing configuration, wrong destination identity,
invalid database URL, `pg_dump` failure, empty or unreadable dump,
`pg_restore --list` failure, upload failure, size mismatch, checksum metadata
mismatch, download failure, or downloaded checksum mismatch. Temporary files
are cleaned up regardless of the failure path. A failed run does not delete or
overwrite an existing backup object and does not alter the database.

Operators should preserve the failed-run logs without exposing secrets, inspect
the failure category, and rerun only after the cause is understood. A retry
creates a new UTC-keyed object; it does not overwrite a previous backup.

## Security requirements

- Use a dedicated private Railway backup bucket and least-privilege credentials.
- Keep `BACKUP_DATABASE_URL` and storage secrets in GitHub Actions secrets.
- Never echo secrets, connection URLs, signed URLs, dump contents or personal
  data into logs.
- Do not grant public ACLs or use wildcard access.
- Do not use the application media bucket for database dumps.
- Do not use AWS STS or `configure-aws-credentials`.
- Do not upload dumps as GitHub artifacts.
- Preserve the exact `database-backups/production/YYYY/MM/` namespace.
- Treat restoration and retention approval as release gates.

## Focused regression checks and remaining gates

`scripts/test_database_backup_workflow.py` statically checks the workflow
contract, retention gate, exact namespace, deletion command, required
controls, and absence of artifact/public-ACL/STS behavior.
`scripts/test_database_backup_retention.py` exercises retention boundaries,
the four-backup minimum, latest-backup protection, unrecognized objects, and
fail-closed validation. These focused checks are explicitly authorized for
this phase; no live backup or deletion was executed.

Before enabling scheduled operation, the remaining gates are:

- configure and independently verify the six GitHub Actions values/secrets;
- review the first scheduled retention dry run and its planned deletion set;
- approve the 30-day retention policy and an operator-controlled first cleanup;
- perform the first live retention cleanup under the exact-bucket restriction;
- execute the final security and operational review.
