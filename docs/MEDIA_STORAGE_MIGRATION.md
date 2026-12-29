# Media storage migration

Status: **Phase 2A and Phase 2B implemented / runtime and staging acceptance unverified**.

This document records the provider-independent storage configuration introduced
for the Railway migration and the approved Phase 2B Community photo delivery
contract. It does not authorize object migration, deployment, database changes,
or backup changes.

## Architecture

The API continues to use Django's single `STORAGES["default"]` abstraction
through `config/storage.py`. The provider selector is:

```text
MEDIA_STORAGE_BACKEND=local|aws_s3|railway
```

`local` uses Django `FileSystemStorage`. `aws_s3` and `railway` use the same
`storages.backends.s3.S3Storage` backend with provider-specific configuration.
No parallel storage subsystem or custom media URL contract was introduced.

When `MEDIA_STORAGE_BACKEND` is absent, the existing compatibility behavior is
preserved: `USE_S3_STORAGE=True` selects `aws_s3`; otherwise local storage is
selected. Explicit `MEDIA_STORAGE_BACKEND` takes precedence over the legacy
flag. The `aws_s3` selector continues to read the existing `AWS_*` variables.

Application object keys and upload paths are unchanged. Static files continue
to use WhiteNoise. Database backups are a separate future concern and must not
use the application media namespace.

## Environment variables

### Provider selection

| Variable | Values | Purpose |
| --- | --- | --- |
| `MEDIA_STORAGE_BACKEND` | `local`, `aws_s3`, `railway` | Explicit provider selection |
| `MEDIA_STORAGE_NAMESPACE` | empty or approved media namespace | Configuration label; `database-backups/` is rejected |

### Railway

Required when `MEDIA_STORAGE_BACKEND=railway`:

```text
MEDIA_STORAGE_ENDPOINT_URL=https://t3.storageapi.dev
MEDIA_STORAGE_BUCKET_NAME=<Railway BUCKET value>
MEDIA_STORAGE_REGION=auto
MEDIA_STORAGE_ACCESS_KEY_ID=<Railway ACCESS_KEY_ID value>
MEDIA_STORAGE_SECRET_ACCESS_KEY=<Railway SECRET_ACCESS_KEY value>
MEDIA_STORAGE_ADDRESSING_STYLE=virtual
MEDIA_STORAGE_QUERYSTRING_EXPIRE=900
```

The endpoint, bucket, region, access key, and secret key are all required.
Incomplete configuration fails closed at application startup. Credentials must
remain backend-only Railway variables and must never be placed in Angular or
Mobile builds.

Railway Buckets are private. The storage adapter keeps query-string signing,
`default_acl=None`, `file_overwrite=False`, and `Cache-Control: private,
no-store` for new stored objects. Protected binary access remains capped by
the existing media-access service at 300 seconds, independently of the
storage-level 900-second default.

### AWS rollback compatibility

The existing variables remain supported for `aws_s3`:

```text
USE_S3_STORAGE=True
AWS_STORAGE_BUCKET_NAME=<bucket>
AWS_S3_REGION_NAME=<region>
AWS_ACCESS_KEY_ID=<access key>
AWS_SECRET_ACCESS_KEY=<secret key>
AWS_QUERYSTRING_EXPIRE=900
AWS_S3_ADDRESSING_STYLE=virtual
```

No AWS objects are copied or deleted by Phase 2A.

## Configuration examples

### Local development

```text
MEDIA_STORAGE_BACKEND=local
```

### Existing AWS deployment during rollback period

```text
MEDIA_STORAGE_BACKEND=aws_s3
USE_S3_STORAGE=True
AWS_QUERYSTRING_EXPIRE=900
AWS_S3_ADDRESSING_STYLE=virtual
```

### Railway staging or production

```text
MEDIA_STORAGE_BACKEND=railway
MEDIA_STORAGE_ENDPOINT_URL=https://t3.storageapi.dev
MEDIA_STORAGE_BUCKET_NAME=<environment-specific-BUCKET>
MEDIA_STORAGE_REGION=auto
MEDIA_STORAGE_ACCESS_KEY_ID=<environment-specific-access-key>
MEDIA_STORAGE_SECRET_ACCESS_KEY=<environment-specific-secret-key>
MEDIA_STORAGE_ADDRESSING_STYLE=virtual
MEDIA_STORAGE_QUERYSTRING_EXPIRE=900
```

Use separate Railway buckets and credentials for staging and production.
`MEDIA_STORAGE_ORIGINS` remains a CRM build-time exact-origin allowlist; it is
not expanded with wildcards and is not replaced by the Railway endpoint. For a
virtual-hosted Railway URL, the allowlist must contain the exact origin of the
bucket-hosted signed URL returned by the storage library (including the bucket
host), not a broad `storageapi.dev` origin. This value is environment-specific
and must be verified in staging before signed retrieval is enabled.

## Reserved namespaces

`database-backups/` is reserved for future backup workflows and is rejected as
the configured media namespace, including leading-slash and nested variants.
This is a configuration guard. Phase 2A deliberately does not add a storage
prefix, rewrite existing application object keys, or refactor every feature's
key builder, because any of those changes could alter the established media
contract. Existing feature-owned upload paths therefore remain authoritative.

The future backup workflow must use a separate bucket or an explicitly
non-overlapping, independently validated namespace. A runtime key-level guard
for that workflow remains a pre-backup acceptance gate; Phase 2A does not
create or write backup objects.

## Migration phases

1. **Phase 2A — configuration:** implemented in the API storage abstraction;
   focused configuration tests added; no provider contacted.
2. **Phase 2B — Community profile delivery:** implemented as an
   authorization-checked API streaming contract. Existing `photo_url` field
   names remain, but values are API routes rather than storage URLs. The
   Community client retrieves them with authenticated `HttpClient` requests and
   revokes temporary object URLs on replacement or teardown.
3. **Staging activation:** configure a Railway staging bucket, deploy through
   the normal release process, and verify media behavior and exact-origin CRM
   signed retrieval.
4. **Object migration:** separately plan and authorize a copy, checksum, and
   reconciliation process if existing AWS objects must move. No Phase 2A
   object migration is performed.
5. **Production cutover:** only after staging acceptance, backup evidence,
   rollback readiness, and production approval.

## Security requirements

- Storage remains private; public buckets and public-read ACLs are not allowed.
- Signed URL authentication remains enabled.
- Storage configuration must fail closed when required values are missing.
- Storage-level default expiry remains 900 seconds.
- Protected binary delivery remains capped at 300 seconds.
- New objects receive `Cache-Control: private, no-store`.
- `file_overwrite=False` remains enabled.
- Credentials remain server-side and are never returned to clients.
- CRM signed-storage retrieval must continue to require an exact HTTPS origin.
- No wildcard trusted origins or credentialed wildcard CORS may be introduced.
- Event, Sponsor, GDPR, Community visibility, and authentication boundaries
  remain owned by the existing API contracts.
- Issued signed URLs remain bearer credentials until expiry; this is not changed
  by provider selection.

## Rollback procedure

Rollback is configuration-based. Set `MEDIA_STORAGE_BACKEND=aws_s3`, retain
the existing `AWS_*` values, and redeploy through the approved release process.
Do not delete Railway objects or AWS objects during rollback. Do not rewrite
database object keys. Any objects written during a cutover window require a
separate reconciliation decision.

## Remaining acceptance gates

The following remain unverified and are not claimed as passed by Phase 2A:

- real Railway staging bucket connectivity;
- exact Railway hostname compatibility with CRM `MEDIA_STORAGE_ORIGINS`;
- credentialed CRM and Community browser behavior;
- signed URL expiry, redirects, CORS, and cache behavior in staging;
- upload, replace, delete, rollback, and compensation behavior against Railway;
- PostgreSQL migration-state reconciliation;
- production configuration and cutover approval;
- Community profile-photo API and authenticated blob-rendering browser checks;
- automated test execution and final hardening under the workspace Phase 9
  testing policy.
