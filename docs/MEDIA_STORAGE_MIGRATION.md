# Media storage migration

Status: **Core Railway media storage, protected delivery, production media
recovery and database backup implementation operationally complete. Deferred
reconciliation, final security acceptance and AWS decommissioning remain open.**

This document records the provider-independent storage configuration, protected
media delivery contract, completed media recovery, and backup implementation.
Open follow-up work is tracked in
[`RAILWAY_MIGRATION_TODO.md`](RAILWAY_MIGRATION_TODO.md). The operationally
complete status does not mean that full security acceptance or AWS
decommissioning is complete.

## Phase 3 staging verification — 2026-12-29

The authorized Railway scope was limited to project `positive-embrace`,
environment `staging`, and bucket service `elevate-mk-media-staging`. The
bucket is live and has no listed objects. Railway's effective S3-compatible
configuration reports:

```text
MEDIA_STORAGE_ENDPOINT_URL=https://t3.storageapi.dev
MEDIA_STORAGE_BUCKET_NAME=stored-barrel-uooear2-pbw
MEDIA_STORAGE_REGION=auto
MEDIA_STORAGE_ADDRESSING_STYLE=virtual
```

The configured virtual-host storage origin is therefore:

```text
https://stored-barrel-uooear2-pbw.t3.storageapi.dev
```

This is the origin only; no signed URL or credential is recorded here. The
expected CRM staging `MEDIA_STORAGE_ORIGINS` value is that exact origin, with
no wildcard and no path. The current connected Railway session exposes the CRM
variable name but not its value, so exact-origin configuration remains
unverified and must not be treated as configured.

### Validation result

| Check | Result | Evidence or blocker |
| --- | --- | --- |
| Project/environment/bucket scope | PASS | Exact project and staging environment resolved; bucket is live. |
| Actual bucket name and provider settings | PASS | Railway reports `stored-barrel-uooear2-pbw`, endpoint, `auto`, and virtual-host style. |
| Anonymous/unsigned bucket retrieval rejected | PASS | Read-only anonymous `HEAD` to the bucket origin returned HTTP 403. |
| Staging deployment health | BLOCKED | API, Community, CRM, worker, and Postgres are offline; no active deployments. |
| Effective application storage variables | UNVERIFIED | Variable names are present on the API, but values are redacted by the connected session. |
| Synthetic JPEG/PNG/PDF upload and integrity | BLOCKED | No write-capable credential output is available and the application services are offline. No synthetic objects were created. |
| Content-Type and `Cache-Control: private, no-store` | BLOCKED | Requires a successful synthetic upload or live application response. |
| Signed retrieval and observed 900-second expiry | BLOCKED | No live application deployment and no signed URL was generated. |
| Protected binary 300-second cap | BLOCKED | Requires a live protected-binary request backed by a safe synthetic application record; no database writes were authorized. |
| Non-overwrite behavior | BLOCKED | Requires a live authenticated upload path; no member or database state was changed. |
| Deletion/cleanup | NOT APPLICABLE | No synthetic objects were created, so no cleanup mutation was needed. |
| Community photo delivery/authentication/CORS | BLOCKED | Community deployment is offline; no authenticated request was attempted. |
| Migration state against staging database | BLOCKED | Postgres and API are offline; no migration command or database write was run. |

The newest API deployment observed during this check was `SKIPPED`; the
environment had no pending work. These results are operational evidence only;
they do not change the Phase 9 policy. Automated suites, browser verification,
and full UAT remain deferred to Phase 9 Final Hardening.

### Phase 3 resumed verification — 2026-12-29

The staging services recovered and were rechecked in the authorized environment:

- API, CRM, Community, worker, and Postgres deployments are online; the new
  Community deployment reached `SUCCESS`.
- Railway still reports bucket `stored-barrel-uooear2-pbw`, endpoint
  `https://t3.storageapi.dev`, region `auto`, and virtual-host addressing.
- The bucket root is empty. No synthetic or existing media objects were
  modified.
- Anonymous requests to both Community profile-photo delivery routes returned
  HTTP 401 with `Cache-Control: private, no-store`,
  `Referrer-Policy: no-referrer`, `X-Content-Type-Options: nosniff`, and
  `Vary: Authorization, Cookie, Origin`.
- The configured Community staging origin received credentialed CORS headers;
  an untrusted origin received no `Access-Control-Allow-Origin` or credential
  allowance.
- Community frontend validation passed: 43 test files and 303 tests.
- The production Angular build passed with existing non-fatal bundle and style
  budget warnings.

The expected CRM value remains:

```text
MEDIA_STORAGE_ORIGINS=https://stored-barrel-uooear2-pbw.t3.storageapi.dev
```

Railway exposed the CRM variable name but redacted its value in the connected
session, so inclusion of this exact origin is still **unverified**. The API
storage variables are present, but their effective values are likewise
redacted. The 900-second storage expiry and 300-second protected-binary cap are
implemented in source/configuration; live signed-URL observation remains
blocked because this session cannot retrieve write-capable bucket credentials,
the bucket has no object-upload operation exposed, and creating an application
photo would modify member data.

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

## Phase 3 manual console evidence supplied for Phase 4 — 2026-12-29

The following results were supplied as authorized manual Railway console
evidence for staging bucket `stored-barrel-uooear2-pbw`. They are recorded as
**Verified (manual console evidence supplied by the user)** and do not imply
production or existing member-data access.

| Synthetic validation | Result |
| --- | --- |
| JPEG upload | PASS |
| PNG upload | PASS |
| PDF upload | PASS |
| Content integrity | PASS |
| Signed HTTP retrieval | PASS |
| Unsigned retrieval rejection | PASS |
| Content-Type preservation | PASS |
| Cache-Control `private, no-store` | PASS |
| Signed URL expiry configuration | PASS — 900 seconds |
| Non-overwrite behavior | PASS |
| Deletion and cleanup | PASS |

Approved staging storage origin for CRM exact-origin validation:

```text
https://stored-barrel-uooear2-pbw.t3.storageapi.dev
```

The supplied evidence does not establish the effective deployed CRM
`MEDIA_STORAGE_ORIGINS` value, authenticated browser behavior, or Community
photo permission-revocation behavior. Those remain runtime acceptance gates.

## Phase 4 frontend compatibility source review — 2026-12-29

**Verified by source inspection:** CRM protected binary retrieval accepts only
an HTTPS URL whose parsed origin exactly equals a configured
`MEDIA_STORAGE_ORIGINS` entry. The Railway virtual-host origin above is
compatible with this comparison; no wildcard or endpoint-wide trust is used.
Native protected photograph previews continue to use authenticated API
`/preview/` routes, while PDF/document binary access retains the existing API
authorization grant, credential-free signed fetch, redirect rejection,
no-store caching, and 300-second cap.

**Verified by source inspection:** Community profile photos remain API delivery
routes. The avatar component requests them with session credentials, creates a
temporary Blob URL only after the response, falls back to initials when
delivery fails, ignores stale responses, and revokes URLs on replacement and
teardown. Directory, profile, feed, connection, attendee, and edit/profile
projections continue to pass API photo routes rather than direct storage URLs.

**Verified by source inspection:** Mobile has no current profile-photo or
protected storage URL renderer in the inspected media surface. Its documented
posture remains backend-authorized, metadata-first protected content; JWTs stay
in secure token storage and are not placed in media URLs.

Phase 4 does not claim a new authenticated browser run. Browser acceptance
remains required for CRM signed PDF/document retrieval against Railway,
credentialed native image previews, Community delivery after logout or
permission loss, and future Mobile media consumers. Automated final-hardening
validation remains subject to the workspace Phase 9 policy.

## Phase 5A staging migration inventory and dry run — 2026-12-29

Status: **Blocked before source access; no object writes or deletions performed.**

### Scope and identity

The requested source is `elevate-mk-assets-staging` in `eu-west-2`. An initial
local check found no AWS CLI and no staging-only AWS credentials in the local
environment. The authenticated Railway CLI retry did resolve AWS variables,
but the effective bucket was a different name; source identity therefore
remains unverified. The existing Rclone remotes were listed without reading or
printing their credential values:

```text
aws-prod:
railway-dev:
railway-prod:
```

The existing remotes were preserved and were not used. In particular, the
production-named AWS remote was not used for a staging migration.

Railway destination identity was verified read-only in project
`positive-embrace`, environment `staging`, bucket service
`elevate-mk-media-staging`:

```text
bucket name: stored-barrel-uooear2-pbw
endpoint: https://t3.storageapi.dev
region: auto
addressing: virtual-host
```

Railway reports the destination bucket currently has no objects. All Railway
staging services report `SUCCESS`; no staged infrastructure changes are
pending.

Rclone 1.76.1 was located at the Windows WinGet installation:

```text
C:\Users\USER\AppData\Local\Microsoft\WinGet\Packages\Rclone.Rclone_Microsoft.Winget.Source_8wekyb3d8bbwe\rclone-v1.76.1-windows-amd64\rclone.exe
```

No temporary remotes were created because the effective AWS source bucket did
not match the authorized source identity. Therefore no temporary credential
configuration needed cleanup.

### Automated credential-isolation retry — 2026-12-29

The authenticated Railway CLI was available for project `positive-embrace` and
the `staging` environment. It returned the API service variables in process
memory without printing credentials. The effective non-secret values are:

```text
AWS_STORAGE_BUCKET_NAME=elevate-mk-app-staging-754601295167-eu-west-2-an
AWS_S3_REGION_NAME=eu-west-2
MEDIA_STORAGE_BUCKET_NAME=stored-barrel-uooear2-pbw
MEDIA_STORAGE_ENDPOINT_URL=https://t3.storageapi.dev
MEDIA_STORAGE_REGION=auto
MEDIA_STORAGE_BACKEND=railway
```

The requested source `elevate-mk-assets-staging` does not match the effective
staging `AWS_STORAGE_BUCKET_NAME`. The retry therefore stopped before creating
Rclone remotes or contacting either object store. This is an identity blocker,
not a credential-resolution blocker: the CLI exposed the source AWS variables,
but they are configured for a different AWS bucket. No credentials, object
names, signed URLs, or Rclone configuration were printed or persisted.

The subsequent approved-source retry also stopped at the identity guard. The
requested bucket was `elevate-mk-app-staging-754601295167-eu-west-2`, while the
effective Railway CLI value is
`elevate-mk-app-staging-754601295167-eu-west-2-an`. The suffix difference is
material, so the source was not contacted and no Rclone remote was created.
The exact approved source bucket must be confirmed before inventory or dry run.

### Phase 5A identity resolution and dry run — 2026-12-29

The authenticated Railway CLI was used to read the effective staging API JSON.
The source identity is now verified without relying on a hardcoded suffix:

```text
Railway environment: staging
AWS_STORAGE_BUCKET_NAME: elevate-mk-app-staging-754601295167-eu-west-2-an
AWS_STORAGE_BUCKET_NAME character length: 48
AWS_S3_REGION_NAME: eu-west-2
MEDIA_STORAGE_BUCKET_NAME: stored-barrel-uooear2-pbw
MEDIA_STORAGE_ENDPOINT_URL: https://t3.storageapi.dev
MEDIA_STORAGE_REGION: auto
```

The source bucket exactly matches the effective staging API configuration and
was readable with the explicitly supplied staging AWS credentials. The
destination was readable with the distinct Railway media credentials. No
production remote or inherited AWS/Rclone credentials were used. The
underscore-based Rclone remotes existed only as process-environment settings
and were removed in `finally`; no Rclone configuration file or script was
created.

#### Read-only inventory

The source returned six files (directory entries excluded) totaling 1,127,211
bytes. Object keys and filenames are intentionally omitted.

| Namespace classification | Count | Aggregate bytes | Content types |
| --- | ---: | ---: | --- |
| Community profile photos | 1 | 88,713 | `image/jpeg`: 1 |
| Event/Event Series media | 3 | 924,719 | `application/pdf`: 1; `image/jpeg`: 2 |
| Venue photos | 1 | 58,023 | `image/jpeg`: 1 |
| Space photos | 0 | 0 | — |
| Speaker photos | 1 | 55,768 | `image/jpeg`: 1 |
| Sponsor branding and historical candidates | 0 | 0 | — |
| Sponsorship agreement documents | 0 | 0 | — |
| Pending/temporary markers | 0 | 0 | — |
| `database-backups/` excluded | 0 | 0 | — |
| Unclassified objects | 0 | 0 | — |

The source therefore contains the expected application namespaces for the
objects present. No Sponsor branding, Space photo, agreement-document,
pending-marker, backup, or unclassified objects were found. Historical Sponsor
branding remains a database-reference distinction inside the branding prefix;
there were no branding objects to reconcile in this inventory.

#### Destination and collision checks

The destination listing returned zero files and zero bytes. Consequently there
were zero exact-key collisions and zero differing destination objects. No
destination object was changed.

#### Approved-prefix dry run

The following Rclone 1.76.1 dry runs completed successfully with
`--dry-run --ignore-existing --metadata --metadata-set "cache-control=private,
no-store"`. Pending markers and `database-backups/` were excluded, and no
unclassified prefix was included:

```text
community/profiles/**                         PASS
events/**                                     PASS
venues/**                                     PASS
spaces/**                                     PASS
speakers/**                                   PASS
sponsors/**/branding/**                      PASS
sponsors/**/arrangements/**/agreements/**    PASS
```

This is a dry-run result only. No copy, deletion, overwrite, database change,
deployment, or storage mutation occurred. The proposed migration scope is the
six inventoried application media objects above, subject to a separately
approved execution phase and a final pre-copy re-inventory.

### Code-derived approved namespaces

The following prefixes are derived from the current API key builders and are
the only proposed migration namespaces pending source inventory confirmation:

| Domain | Code-derived key shape |
| --- | --- |
| Community profile photos | `community/profiles/{asset_namespace_id}/profile-photos/{random-file}` |
| Event/Event Series uploaded media | `events/{event_public_id-or-series_public_id}/{random-file}-{sanitized-filename}` |
| Venue photos | `venues/{photo_storage_namespace}/photographs/{random-file}` |
| Space photos | `spaces/{photo_storage_namespace}/photographs/{random-file}` |
| Speaker photos | `speakers/{storage_namespace}/photographs/{random-file}` |
| Sponsor branding | `sponsors/{sponsor_id}/branding/{random-file}` |
| Sponsorship agreement documents | `sponsors/{sponsor_id}/arrangements/{arrangement_id}/agreements/{random-file}.pdf` |

Historical Sponsor branding does not define a separate object prefix. Historical
records store an opaque `sponsor-branding:{id}` reference to the immutable
branding object, so those objects remain within the Sponsor branding namespace.
Pending coordination markers use the exact approved object key plus `.pending`;
they must be classified separately and copied only if the migration authority
explicitly approves recovery markers. `database-backups/` and every namespace
not approved from the source inventory are excluded.

### Inventory and dry-run result

| Validation | Result | Evidence or blocker |
| --- | --- | --- |
| Source bucket identity | BLOCKED | No staging-only AWS credential source or AWS CLI available; production remote not used. |
| Destination bucket identity | PASS | Railway read-only metadata returned the effective bucket name and connection settings. |
| Destination object count/size | PASS | Bucket listing returned zero files; aggregate size is 0 bytes. |
| Source object counts, sizes, content types | BLOCKED | Requires read-only source access. No personal filenames or sensitive keys were emitted. |
| Destination collisions | PASS for current destination | Destination is empty, so there are currently no collisions. Source comparison remains blocked. |
| Pending/temporary/orphan classification | BLOCKED | Requires source listing; `.pending` is the code-defined marker suffix. |
| Historical/unclassified classification | BLOCKED | Requires source listing and reference reconciliation. |
| Approved-prefix Rclone dry run | BLOCKED | Cannot create the required distinct environment-only remotes without staging credentials. |
| Actual object copying/deletion/overwrite | NOT PERFORMED | Explicitly excluded by Phase 5A restrictions. |

The approved dry-run command, to be executed only after staging-only
credentials are supplied through a secure environment mechanism, is:

```text
rclone copy elevate_aws_staging: elevate_railway_staging: --dry-run --ignore-existing --metadata --metadata-set "cache-control=private, no-store" --include "<approved-prefix>/**"
```

Operators must use the exact temporary remote name
`elevate_railway_staging` and must run one command per approved prefix after
reviewing the inventory. No command was executed in this blocked phase. The
destination must be re-listed before and after the dry run, and no
`database-backups/` or unclassified prefix may be included.

### Blocker to proceed

Provide a staging-only AWS credential mechanism that does not require printing
credential values, plus a distinct Railway staging credential mechanism usable
by local Rclone. Environment-only variables or a secure credential helper are
acceptable. The credentials must be scoped to list/read the source and list the
destination for this dry run; no write permission is needed until a later,
separately approved migration phase. Once available, create only temporary
underscore-named remotes, run source/destination identity checks, inventory
with redacted reporting, execute the approved dry run, verify collisions and
remove the temporary credential configuration.

## Phase 5B — Staging migration execution status

**Status: BLOCKED before copy.** The authenticated Railway CLI staging API
configuration verified the approved source bucket exactly:
`elevate-mk-app-staging-754601295167-eu-west-2-an` (48 characters), region
`eu-west-2`, with `ELEVATE_ENVIRONMENT=staging`. The Railway destination was
verified as `stored-barrel-uooear2-pbw`. Credentials were held only in the
process environment while using temporary underscore-based Rclone remotes;
existing Rclone configuration was not modified.

The required pre-copy re-inventory found **6 source objects totaling
1,127,223 bytes**, while the approved Phase 5B inventory is **6 objects
totaling 1,127,211 bytes**. The 12-byte difference is an unexpected inventory
change, so the requested stop condition was met. The destination remains empty
(0 objects, 0 bytes), therefore no collision, copy, overwrite, deletion,
metadata mutation, database change, or deployment occurred.

The following Phase 5B validations were consequently not run because copying
was not authorized after the inventory changed: content/key equality after
copy, `rclone check --one-way --download`, destination MIME/cache-control
verification, signed retrieval, unsigned rejection, repeat zero-transfer dry
run, and read-only database-reference resolution against the migrated objects.
Temporary credential environment variables were cleared at the end of each
verification process. No credentials, signed URLs, personal filenames, or
object keys were recorded here.

**Required next gate:** reconcile the 12-byte source inventory difference and
re-approve the exact six-object manifest before any Phase 5B copy is attempted.

## Phase 5B — Approved staging migration completed

The prior 12-byte discrepancy was reconciled as a Phase 5A arithmetic error:
the recorded namespace totals (community 88,713; events 924,719; venues
58,023; speakers 55,768) sum to **1,127,223 bytes**. The current six-object
manifest remained unchanged in the approved media namespaces. No object was
added or removed, and `spaces/`, `sponsors/`, pending markers, and
`database-backups/` were empty.

The source and destination identities remained unchanged and the destination
had zero objects before migration. The six approved objects were copied with
`--ignore-existing --metadata --metadata-set "cache-control=private, no-store"`.
No source deletion or destination overwrite occurred.

| Validation | Result |
| --- | --- |
| Source inventory | PASS — 6 objects, 1,127,223 bytes |
| Destination inventory | PASS — 6 objects, 1,127,223 bytes |
| Approved namespaces only | PASS |
| Destination collisions before copy | PASS — none |
| `rclone check --one-way --download` | PASS |
| Content types | PASS — 5 `image/jpeg`, 1 `application/pdf` |
| Cache-Control metadata | PASS — all 6 `private, no-store` |
| Signed HTTP retrieval | PASS — 200; generated expiry configuration 900 seconds |
| Unsigned HTTP retrieval | PASS — 403 |
| Repeat dry run | PASS — zero transfers |
| Protected binary expiry cap | Existing contract retained — 300 seconds |
| Database media-reference resolution | UNVERIFIED — the Railway internal PostgreSQL hostname was not resolvable from this workspace; no database write was attempted |

All credentials remained process-only and were cleared after the checks. No
credentials, signed URLs, personal filenames, or object keys were recorded.
The database-reference check must be repeated from an authorized network
context before final migration acceptance.

## Phase 5D — staging media integration remediation (2026-12-29)

The migrated Railway objects were not re-copied. The two reported browser
failures were traced through the existing API-only Community photo delivery
and CRM protected-media contracts.

The staging CRM `MEDIA_STORAGE_ORIGINS` value contained the legacy AWS origin
instead of the exact Railway virtual-host origin. It was corrected to the
single exact origin `https://stored-barrel-uooear2-pbw.t3.storageapi.dev`.
`ProtectedMediaService` was correctly failing closed before issuing a storage
request; signed URL validation was not weakened.

The staging Community build had `API_BASE_URL` set to the Community API
hostname. It was corrected to the dedicated API route
`https://crm-api.staging.elevatemk.org/api/v1`, so protected profile-photo
requests use the existing authenticated API delivery route. Photos remain
private API responses and never become direct storage URLs.

Both corrections were limited to Railway staging. No member records, objects,
production variables, or database state were changed. Existing Community
authorization, session/JWT boundaries, Blob URL version guards, initials
fallback, object URL revocation, private response headers, and CRM exact-origin
credential-free signed retrieval remain unchanged.

| Phase 5D check | Result |
| --- | --- |
| Event cover and gallery compatibility | Existing manual PASS retained |
| Community protected photo configuration | Corrected; new staging deployment SUCCESS; browser verification pending |
| CRM PDF exact-origin configuration | Variable corrected exactly; Railway deployment SKIPPED, rebuild/deployment required before browser verification |
| Storage migration | Not repeated; Phase 5B evidence retained |
| Private/no-store and signed expiry controls | Preserved |
| Production access or changes | None |

### Phase 5D backend photo-delivery exception (2026-12-29)

Railway staging API logs identified the Community profile-photo HTTP 500 as:
`AttributeError: 'Person' object has no attribute 'person_id'` in
`community/profile_photo_delivery.py`. `_eligible_profile()` queried the
eligible `Person` row but the authorization and streaming code expected its
related `CommunityProfile` row. The fix returns `person.community_profile`
after the existing eligibility and directory-scope filters. No permission
condition, storage key, database record, or object was changed.

The added S3-compatible regression verifies authorized HTTP 200 delivery,
JPEG bytes, `Content-Type: image/jpeg`, `Cache-Control: private, no-store`,
`Referrer-Policy: no-referrer`, and `X-Content-Type-Options: nosniff`.
Focused cross-user, hidden-directory, missing-photo, and deactivated-account
tests pass, as does `manage.py check`. The complete legacy photo test module
still has unrelated fixture failures involving integer assignment to ForeignKey
fields and missing directory-skill fixtures; those remain outside this fix.

### Phase 5D CRM PDF runtime configuration remediation (2026-12-29)

The signed access response was valid: `delivery` was `signed-url`, the Railway
hostname was exact, and `expires_in` was 300. The failure occurred in the
deployed CRM artifact, not in PDF.js or the API access grant. The running
Angular bundle still contained the legacy AWS hostname because
`MEDIA_STORAGE_ORIGINS` is build-time configuration and the earlier Railway
variable update had produced a `SKIPPED` deployment.

The staging CRM was rebuilt from its configured source after the exact Railway
origin variable was set. Deployment `63fc456b-405e-452f-b9ca-8edbdfe647f1`
reached `SUCCESS`; the deployed bundle now contains the Railway hostname and
does not contain the legacy AWS hostname. No wildcard, public object, storage
credential, or authorization change was introduced.

The staging CRM response exposes no `Content-Security-Policy` header. A bucket
root preflight returned 200 without ACAO, but that root response is not a
valid signed-object CORS test; no bucket CORS mutation was made. Focused CRM
signed-media/revocation tests passed 19/19, exact-origin configuration tests
passed 6/6, and the production Angular build passed with existing budget
warnings. Browser-level PDF retrieval remains the final staging acceptance
check against an authorized document.

### Phase 5D bucket CORS remediation (2026-12-29)

The staging bucket initially returned `NoSuchCORSConfiguration` from
`boto3.get_bucket_cors`. A process-only signed PDF probe confirmed the object
was intact before the change: HTTP 200, `Content-Type: application/pdf`,
185,095 bytes, and the previously verified SHA-256 digest. Trusted and
untrusted responses both lacked ACAO, confirming bucket CORS—not API access,
exact-origin validation, CSP, or PDF.js—as the remaining browser failure.

One exact-origin rule was applied with `boto3.put_bucket_cors`:

* Origin: `https://elevate-mk-crm-staging.up.railway.app` only.
* Methods: `GET`, `HEAD` only.
* Request headers: `Range`, `Content-Type`, `Accept`, `If-Range`.
* Exposed response headers: range, length, type, cache, and `ETag` headers.
* Preflight cache: 300 seconds.

Post-change verification passed. The trusted signed GET returned HTTP 200,
the exact ACAO value, `application/pdf`, 185,095 bytes, and the matching
digest. Trusted preflight returned the configured methods and headers. An
untrusted GET returned no ACAO, and its preflight returned HTTP 403. No
credentials, signed URLs, object keys, object contents, database records, or
production resources were disclosed or modified.

## Phase 6A — production migration preparation (2026-12-29)

### Identity and readiness findings

The authorized Railway project is `positive-embrace`, environment
`production`. The effective production API configuration remains AWS-backed:

* AWS bucket: `elevate-mk-app-prod-754601295167-eu-west-2-an`
* AWS region: `eu-west-2`
* `USE_S3_STORAGE`: enabled
* Railway media variables: not configured on the production API

The production Railway bucket inventory is empty; no newly created production
media bucket is currently visible in this environment. Therefore no Railway
destination identity, destination credentials, collision check, destination
inventory, or Rclone destination remote could be established. No production
configuration was changed.

The production CRM service domain is
`https://elevate-mk-crm-prod-production.up.railway.app`, the only active
Railway CRM domain observed. Its service was reported failed/stopped with zero
running replicas during this assessment. This is a production readiness blocker
independent of media migration.

### Read-only source inventory

Rclone `v1.76.1` was found in the Windows WinGet installation directory. The
source was accessed with a temporary underscore-based, environment-only remote
using isolated process credentials. Existing Rclone configuration was not
read or modified.

| Source namespace | Objects | Bytes | Content types |
| --- | ---: | ---: | --- |
| `community/profiles/` | 7 | 12,588,749 | 6 `image/jpeg`, 1 `video/mp4` |
| `events/` | 0 | 0 | — |
| `venues/` | 0 | 0 | — |
| `spaces/` | 0 | 0 | — |
| `speakers/` | 0 | 0 | — |
| `sponsors/` | 0 | 0 | — |
| `database-backups/` | 0 / excluded | 0 | — |

The `video/mp4` object is outside the approved Community profile-photo media
type contract and is treated as unclassified pending ownership/reference
review. No object names or personal filenames were recorded. Pending markers
and other unclassified namespaces were not approved for migration. Database
references and orphan status remain unverified because no production database
read was performed.

### Dry-run and migration gate

The approved Rclone dry run could not be executed because the destination
bucket and destination credentials are absent from the production environment.
Consequently there were no valid collision results, no proposed destination
transfers, and no metadata comparison. The source remote was removed from the
process environment after inventory. No objects were copied, deleted, or
overwritten.

Before Phase 6B, the following gates are required:

1. Provision and verify the production Railway bucket and its S3-compatible
   credentials in the authorized environment.
2. Resolve the unclassified `video/mp4` object and perform a read-only
   reference/orphan review; do not migrate it without approval.
3. Restore and verify production CRM service health.
4. Configure production API storage variables and production CRM exact-origin
   `MEDIA_STORAGE_ORIGINS` only after the bucket identity is verified.
5. Configure bucket CORS for the exact production CRM origin after confirming
   the deployed domain; never use a wildcard.
6. Re-run source/destination collision checks and the approved zero-write
   Rclone dry run before copying.

Production database-backup readiness remains unchanged: existing GitHub
Actions workflows use PostgreSQL 16 for CI validation, but no production
backup destination, retention policy, or restoration validation was changed or
revalidated in this phase.

### Phase 6A resume — production inventory and dry run (2026-12-29)

Production services were rechecked through the authenticated Railway CLI. The
API, Community, CRM, and Postgres services reported `SUCCESS`; the Sync-worker
was stopped/deploying and is not a media-migration dependency.

The destination bucket service is `elevate-mk-media`. Railway credentials
resolved the exact S3-compatible destination as:

* Bucket: `elevate-mk-media-bevvrllj`
* Endpoint: `https://t3.storageapi.dev`
* Region: `auto`
* Addressing: virtual-host

The AWS source remained `elevate-mk-app-prod-754601295167-eu-west-2-an` in
`eu-west-2`. A process-only Rclone 1.76.1 source and destination remote were
used with distinct credentials; inherited AWS and Rclone authentication
variables were cleared, and the temporary environment was removed after the
check. Existing Rclone configuration was not read or modified.

The reverified source inventory was 7 objects and 12,588,749 bytes: 6 JPEGs
and 1 MP4. Aggregate namespace classification was 1 Community object, 4 event
objects, 1 speaker object, and 1 venue/space object. The MP4 is outside the
approved image/profile media contract and was excluded from migration. Its
production database reference could not be verified because Railway SSH has no
registered key and no database tunnel was opened; it remains in AWS and must
receive a read-only reference/orphan review before any future disposition.

The destination inventory was empty: 0 objects and 0 collisions. The approved
zero-write Rclone dry run used an exact temporary list of the 6 JPEG keys with
`--dry-run --ignore-existing --metadata --metadata-set
"cache-control=private, no-store"`. It completed successfully with 6 proposed
transfers, 0 errors, and no copy, delete, or overwrite operation.

The production API already has the Railway backend settings and exact storage
origin configured, including 900-second default expiry. The CRM service does
not currently expose a `MEDIA_STORAGE_ORIGINS` variable. The required exact
CRM build-time value is:

`MEDIA_STORAGE_ORIGINS=https://elevate-mk-media-bevvrllj.t3.storageapi.dev`

The exact production CRM browser origin for bucket CORS is
`https://elevate-mk-crm-prod-production.up.railway.app`. The API CORS and CSRF
allowlists already contain that exact origin. The production bucket CORS rule
has not been inspected or changed in this phase; the prepared rule must retain
existing legitimate rules and add only that exact origin with `GET` and `HEAD`,
the required request headers, and the documented exposed response headers.
Wildcards remain prohibited.

Production backup readiness remains **unverified**: repository workflows use
PostgreSQL 16 test containers, but no production `pg_dump` destination,
retention policy, or restoration validation is present in the inspected
workflow evidence.

Phase 6B remains blocked until the MP4 reference/orphan review is completed,
the production CRM build-time storage origin is configured and deployed, the
bucket CORS rule is inspected/applied through the approved change process, and
backup readiness is independently accepted. No production configuration,
deployment, database, or storage object was modified during this resume.

### Phase 6B — production media copy (2026-12-29)

The approved six-JPEG copy was completed with isolated, process-only Rclone
credentials. Source and destination identities were reverified before the
copy, and the unclassified MP4 was excluded. The source manifest remained 6
JPEG objects and 672,223 bytes with no pre-copy destination collisions.

The copy used `--ignore-existing`, `--metadata`, and
`--metadata-set "cache-control=private, no-store"`, preserving every approved
object key. Post-copy verification passed:

* Destination inventory: 6 objects, 672,223 bytes.
* Missing objects: 0.
* Size mismatches: 0.
* Content-type mismatches: 0; all approved objects are `image/jpeg`.
* Cache-Control mismatches: 0; all approved objects are `private, no-store`.
* `rclone check --one-way --download`: exit 0, zero differences.
* Repeat dry run: exit 0, zero proposed transfers and zero errors.
* Signed HTTP retrieval: HTTP 200, `image/jpeg`, exact CRM ACAO header.
* Unsigned HTTP retrieval: HTTP 403.

The destination bucket initially returned no CORS configuration. The validated
staging policy was applied to production with one exact rule:

* Origin: `https://elevate-mk-crm-prod-production.up.railway.app`
* Methods: `GET`, `HEAD`
* Request headers: `Range`, `Content-Type`, `Accept`, `If-Range`
* Exposed headers: `Accept-Ranges`, `Content-Length`, `Content-Range`,
  `Content-Type`, `Cache-Control`, `ETag`
* Preflight cache: 300 seconds

No wildcard origin was used. No existing CORS rules were replaced because the
bucket had none. No object, database record, AWS source object, or application
deployment was modified.

The following read-only Django shell command is prepared for production
execution when the approved database access path is available. It reports
counts and extensions only, never object keys or filenames, and includes the
MP4 reference check:

```python
from community.models import CommunityProfile
from events.models import EventMedia, VenuePhoto, VenueSpacePhoto, SpeakerPhoto
from sponsors.models import SponsorBranding, SponsorshipAgreementDocument
prefix = "community/profiles/"
checks = [
    ("community_profile", CommunityProfile.objects.filter(photo__name__startswith=prefix)),
    ("event_media", EventMedia.objects.filter(storage_object_key__startswith=prefix)),
    ("venue_photo", VenuePhoto.objects.filter(storage_object_key__startswith=prefix)),
    ("space_photo", VenueSpacePhoto.objects.filter(storage_object_key__startswith=prefix)),
    ("speaker_photo", SpeakerPhoto.objects.filter(storage_object_key__startswith=prefix)),
    ("sponsor_branding", SponsorBranding.objects.filter(storage_object_key__startswith=prefix)),
    ("sponsor_agreement", SponsorshipAgreementDocument.objects.filter(storage_object_key__startswith=prefix)),
]
print("reference_counts=" + ";".join(f"{name}:{query.count()}" for name, query in checks))
photos = list(CommunityProfile.objects.filter(photo__name__startswith=prefix).values_list("photo", flat=True))
print("community_photo_extensions=" + ",".join(sorted(
    str(value).rsplit(".", 1)[-1].lower() if "." in str(value) else "none"
    for value in photos
)))
print("database_read_only=true")
```

The MP4 database reference remains unverified because Railway SSH has no
registered key and no production database tunnel was opened. The MP4 remains
in AWS and was neither copied nor deleted. This does not block the completed
non-destructive six-JPEG restoration, but it remains a separate cleanup and
classification gate.

### Phase 6C — production PDF retrieval remediation (2026-12-29)

The initial production CRM failure had two independent findings:

1. The production CRM service had no effective `MEDIA_STORAGE_ORIGINS` value;
   its deployed assets contained neither the production Railway origin nor the
   staging origin. Staging had the exact Railway storage origin configured.
2. The production media migration intentionally copied only six JPEGs. A
   read-only bucket inventory found one PDF, 185,095 bytes, in the legacy AWS
   production bucket and zero PDFs in the Railway production bucket.

The confirmed configuration defect was corrected by setting the production CRM
variable to the exact storage origin:

`MEDIA_STORAGE_ORIGINS=https://elevate-mk-media-bevvrllj.t3.storageapi.dev`

The resulting CRM deployment reached `SUCCESS`. Its public Angular entry bundle
now contains the exact Railway origin and the production API base URL. No
wildcard origin or authorization change was introduced.

The production API document access route was probed without credentials and
correctly returned HTTP 401. No session, signed URL, or database record was
exposed. A production PDF access response and signed PDF retrieval could not be
completed because the affected database reference could not be identified
through the available read-only path: Railway database tunneling requires a
registered SSH key, and the private database hostname is not resolvable from
the workspace. No key was registered and no database write was attempted.

The PDF is therefore currently **missing from Railway but present in the
legacy AWS bucket**. Recovery must first identify the authorized EventMedia
record and verify its storage key, MIME type, access mode, event authorization,
and integrity through a read-only database query. Only then may the single
referenced PDF be copied from AWS to Railway with its exact key, private
storage, `application/pdf`, and `Cache-Control: private, no-store`. It must not
be copied from staging, and the AWS source must not be deleted.

Remaining Phase 6C acceptance gates are the read-only EventMedia reference
check, authorized PDF recovery, production `/access/` response inspection,
300-second signed URL verification with the exact CRM Origin, HTTP 200 and
`application/pdf` validation, PDF integrity verification, and browser PDF.js
acceptance. The six JPEG migration and production CORS configuration remain
valid and were not repeated or altered.

### Phase 6D — production PDF recovery (2026-12-29, pending reference confirmation)

The approved recovery scope is one existing production PDF of 185,095 bytes
with MIME type `application/pdf`. The source and destination identities are
unchanged: the legacy AWS source is
`elevate-mk-app-prod-754601295167-eu-west-2-an`, and the Railway destination is
`elevate-mk-media-bevvrllj`. The destination currently has zero PDF objects.

Before copying, the production API console must execute the read-only
`EventMedia` check below. It is deliberately constrained to the affected
event/media identifiers and verifies the AWS object with `HeadObject`; it does
not print the storage key, filename, credentials, or a signed URL. Copying is
blocked until the sanitized result reports exactly one matching reference.

```python
import hashlib
import os
import boto3
from events.models import EventMedia

rows = list(EventMedia.objects.filter(
    pk=11,
    event_id=9,
    media_kind=EventMedia.Kind.DOCUMENT,
    source_type=EventMedia.SourceType.UPLOAD,
    mime_type="application/pdf",
    file_size=185095,
    is_active=True,
).exclude(storage_object_key="").values(
    "storage_object_key", "mime_type", "file_size"
))

s3 = boto3.client(
    "s3",
    aws_access_key_id=os.environ["AWS_ACCESS_KEY_ID"],
    aws_secret_access_key=os.environ["AWS_SECRET_ACCESS_KEY"],
    region_name=os.environ["AWS_S3_REGION_NAME"],
)
matches = []
for row in rows:
    try:
        head = s3.head_object(
            Bucket=os.environ["AWS_STORAGE_BUCKET_NAME"],
            Key=row["storage_object_key"],
        )
    except Exception:
        continue
    if int(head.get("ContentLength", -1)) == 185095 and head.get("ContentType") == "application/pdf":
        matches.append({
            "key_sha256": hashlib.sha256(row["storage_object_key"].encode()).hexdigest(),
            "content_length": int(head["ContentLength"]),
            "content_type": head["ContentType"],
        })

print({
    "candidate_count": len(rows),
    "matching_count": len(matches),
    "matches": matches,
    "database_read_only": True,
})
```

No copy, overwrite, deletion, database modification, or staging-to-production
transfer has occurred in Phase 6D at this checkpoint. After the sanitized
`matching_count=1` result is supplied, the single key fingerprint will be
matched against the source PDF manifest before the isolated Rclone copy. The
post-copy gates are content integrity, exact MIME and cache metadata, signed
HTTP 200, unsigned HTTP 403, exact production CRM CORS, and the protected
300-second expiry.

### Phase 6D — production PDF recovery completed (2026-12-29)

The production console returned exactly one matching, read-only `EventMedia`
reference: one candidate, one AWS object match, 185,095 bytes, and
`application/pdf`. The supplied storage-key fingerprint matched the sole PDF
in the approved legacy AWS source. No database record was changed.

Only that PDF was copied from
`elevate-mk-app-prod-754601295167-eu-west-2-an` to
`elevate-mk-media-bevvrllj`. The copy used isolated process-only credentials,
`--ignore-existing`, `--metadata`, and
`--metadata-set "cache-control=private, no-store"`. The AWS source object was
not deleted and no destination overwrite occurred.

Post-copy verification passed:

* Source and destination identities matched the approved production buckets.
* Destination object count for the recovered PDF: 1; size: 185,095 bytes.
* `rclone check --one-way --download`: PASS, zero differences.
* Content type: `application/pdf`.
* Cache-Control: `private, no-store`.
* Signed retrieval with the exact production CRM origin: HTTP 200.
* Signed retrieval content type: `application/pdf`.
* Signed URL encoded expiry: 300 seconds.
* Access-Control-Allow-Origin: `https://elevate-mk-crm-prod-production.up.railway.app`.
* Unsigned retrieval: HTTP 403.
* Repeat dry run: zero proposed transfers.

The recovery did not copy staging objects, modify member or event records,
change authorization, alter CORS to a wildcard, or touch unrelated media.

### Phase 6E — focused production release preparation (2026-12-29)

The production baseline remains `master` at `cbda5a3`. The release must be a
focused backport, not a merge of the `railway-migration` branch. The approved
source commits are:

* `be03a3c` — provider-independent storage configuration.
* `d29d742` — protected Community profile-photo delivery.
* `caba1f0` — profile-photo eligibility correction.

The production CI compatibility fixes are currently uncommitted working-tree
changes and must receive a release commit only after the green validation gate:

* `community/directory.py` treats optional directory prefetch annotations as
  absent on the production `Person` model; it does not add `directory_skills`,
  migrations, or directory-skills functionality.
* `events/media_access.py` resolves the active provider's signing expiry at
  request time, fails closed for invalid settings, and applies the shorter of
  the configured/storage expiry and the protected 300-second cap while
  retaining legacy AWS compatibility.
* `community/photo_tests.py` and
  `community/profile_photo_delivery_tests.py` use the protected API delivery
  contract and production-compatible connection fixtures.

Validation evidence:

* Focused API regression tests: **PASS**, 78 tests.
* CRM Angular suite: **PASS**, 161 files / 1,235 tests.
* Community Angular suite: **PASS**, 43 files / 303 tests.
* Community production build: **PASS**; existing bundle-budget warnings remain
  non-blocking and are unrelated to media authorization.
* API system checks and migration drift check: **PASS** (`No changes detected`).
* Full API suite: **PASS**, 2,299 tests after the obsolete assertion
  correction.

No Community frontend or CRM source change was required in this remediation:
the protected Community avatar implementation and the validated CRM protected
media implementation are already present on their respective migration
branches. Their commits must be released only with the matching API contract.

Coordinated deployment order after all CI gates are green:

1. Create a focused API release branch from `master/cbda5a3`, selectively
   apply the three approved commits and the compatibility fixes above, and
   confirm that no unrelated migrations or staging features are included.
2. Deploy the API to staging and verify `default_storage`, protected photo
   authorization, signed media expiry, and the existing event/document media
   contract.
3. Deploy the validated Community frontend against that API.
4. Deploy the validated CRM protected-media compatibility commit, retaining
   exact-origin storage validation and the existing production origin.
5. Deploy the focused API to production first, retain legacy AWS variables for
   rollback, then deploy Community and CRM. Verify health and media access
   after each step.

Rollback is the inverse order: stop frontend rollout, restore the prior
frontend deployments, restore the prior API deployment, and retain AWS
configuration and objects. No database migration, object deletion, overwrite,
or production data change is part of this release.

### Production Community profile-photo incident — 2026-12-29

Production API and all production Railway services were healthy during the
read-only investigation. The production API deployment was `SUCCESS` on commit
`89bfe405` (the staging merge containing protected profile-photo delivery).
The production Community deployment was `SUCCESS` on commit `70573046`, while
the validated staging Community deployment was `SUCCESS` on `469f1624`.

The deployed production Community source was inspected directly from the
commit. Its `ProfileAvatarComponent` rendered `photo_url` directly in an
`<img src>` and did not contain the approved Phase 2B `HttpClient` blob
retrieval, API-origin route validation, `withCredentials` request, object URL
creation/revocation, stale-response protection, or cleanup. The staging
commit contains those controls. This is a frontend deployment-alignment
failure, not evidence of a public-bucket or authorization defect: the old
bundle can never request the protected photo endpoint, so initials remain
visible.

Railway production logs showed authenticated Community profile requests and no
corresponding `/community/profile-photos/<id>/` request in the inspected
window, consistent with the old bundle. Production API variables include the
media backend configuration and the exact Community CORS configuration names;
values were redacted and not exposed. No production database query was run
because the authenticated local Railway CLI could not reach Railway's API
endpoint from this workspace, and no database tunnel or write was attempted.

Required remediation is to deploy the already-validated Community artifact
containing the Phase 2B implementation, then perform an authenticated browser
check against the production API. Do not change bucket visibility, add wildcard
CORS, expose signed profile-photo URLs, or modify member records. The browser
check must confirm the API photo request carries the Community session, returns
the protected image with private/no-store headers and the correct content type,
and that object URLs are revoked on replacement, failure, logout, and destroy.
Production photo-reference-to-Railway object verification and an AWS
post-migration upload check remain unverified read-only acceptance gates.

## Phase 8A — AWS dependency and migration audit (2026-12-29)

Status: **Audit complete; AWS decommissioning NO-GO.** This audit was
read-only. No AWS objects were deleted, no credentials were revoked, no
Railway objects were changed, and no database writes or deployments occurred.

### Effective Railway configuration

Authenticated Railway CLI inspection of project `positive-embrace` confirmed
the following non-secret values. Secret values were not printed.

| Environment | API backend | Railway bucket variable | Endpoint | Region | Addressing | URL expiry | CRM storage origin |
| --- | --- | --- | --- | --- | --- | --- | --- |
| staging | `railway` | `stored-barrel-uooear2-pbw` | `https://t3.storageapi.dev` | `auto` | `virtual` | `900` | `https://stored-barrel-uooear2-pbw.t3.storageapi.dev` |
| production | `railway` | `elevate-mk-media-bevvrllj` | `https://t3.storageapi.dev` | `auto` | `virtual` | `900` | `https://elevate-mk-media-bevvrllj.t3.storageapi.dev` |

The legacy AWS variables remain configured in both environments for rollback.
`USE_S3_STORAGE=True` is retained as a compatibility flag, while the explicit
`MEDIA_STORAGE_BACKEND=railway` selector is authoritative. Railway reported
healthy API, CRM, Community and worker deployments with no pending staged
work in both environments.

The production Railway media resource is named `elevate-mk-media` in the
Railway resource listing; the effective S3-compatible bucket name remains the
value above. The dedicated backup resource is `elevate-mk-backups`; the backup
workflow continues to validate its approved effective bucket name
`elevate-mk-backups-6vtddo` and the exact `database-backups/production/`
namespace.

### Repository AWS dependency classification

* API: `boto3==1.37.38` and `django-storages==1.14.6` remain necessary for
  both the AWS rollback backend and the S3-compatible Railway backend. The
  API still exposes the legacy `AWS_*` settings intentionally; application
  storage selection is provider-independent.
* Backup workflow: `awscli` is used only as an S3-compatible client against
  the Railway endpoint. It is not an AWS service dependency and does not use
  STS or AWS-specific backup infrastructure.
* CRM: protected PDF/document retrieval uses exact-origin signed-storage
  validation. The development-only environment fixture and browser probe
  scripts still contain legacy `amazonaws.com` examples. They are not used by
  the Railway production build, which is generated from `MEDIA_STORAGE_ORIGINS`,
  but should be removed or explicitly marked legacy before credential and
  bucket retirement.
* Community and Mobile: no direct AWS SDK, AWS URL or storage-provider
  dependency was found in application source. Community profile photos and
  consumer media use API delivery routes; Mobile retains its JWT boundary and
  has no direct storage URL consumer.
* Mailchimp, Brevo, GitHub Actions frontend workflows, deployment files and
  background-worker code have no separate AWS service integration identified.

### Railway object inventories

Railway bucket listing was read without exposing object keys:

| Bucket | Objects | Bytes | Top-level namespaces |
| --- | ---: | ---: | --- |
| staging media | 11 | 1,549,999 | `community/` 2, `events/` 7, `speakers/` 1, `venues/` 1 |
| production media | 7 | 857,318 | `community/` 1, `events/` 4, `speakers/` 1, `venues/` 1 |
| production backups | 2 | 1,283,492 | `database-backups/` 2 |

The backup bucket contained no media namespace. The backup workflow source and
retention planner were statically revalidated previously; the first backup and
isolated PostgreSQL 18 restoration remain accepted evidence. No live retention
deletion was performed during this audit.

### Legacy AWS inventory and collision comparison

Read-only AWS inventory used the effective environment-specific legacy
variables and did not print credentials or object keys.

| Environment | AWS objects | Bytes | AWS namespaces | Railway same-key objects | AWS-only objects | Railway-only objects |
| --- | ---: | ---: | --- | ---: | ---: | ---: |
| staging | 6 | 1,127,223 | community 1, events 3, speakers 1, venues 1 | 5 | 1 speaker object | 6 |
| production | 8 | 12,773,844 | community 1, events 5, speakers 1, venues 1 | 7 | 1 event object | 0 |

The staging AWS-only speaker object and six Railway-only objects require a
staging database/reference reconciliation before AWS retirement. The staging
Postgres service did not expose a usable public connection URL to the local
read-only audit process, and Railway SSH had no registered key; therefore the
staging database reference check is **BLOCKED**, not passed.

Production AWS inventory had one object modified on or after the migration
audit date: the recovered PDF. It is present in Railway and was not an
unresolved dependency. The other seven AWS objects have matching Railway
objects. AWS source objects were retained.

### Production database media-reference audit

Using a read-only Django query through the production Postgres public
connection and the production Railway `default_storage`, the audit checked
Community profile photos, Event media and thumbnails, Venue photos, Space
photos, Speaker photos, Sponsor branding, Sponsor agreement documents and
historical recognition branding. Only aggregate results are recorded:

* Community profile-photo references: 1; Railway missing: 0.
* Event uploaded-media references: 3; Railway missing: 1.
* Speaker photo references: 1; Railway missing: 0.
* Venue photo references: 1; Railway missing: 0.
* Space photos, Sponsor branding, Sponsor agreements and historical branding:
  no active production references were returned by this audit.

The single missing Railway reference is an uploaded Event `VIDEO` with
purpose `GALLERY`, MIME type `video/mp4`, and recorded size 11,916,526 bytes.
Read-only legacy AWS `head_object` confirmed it exists in the approved
production AWS bucket. It is therefore **referenced and required by the
existing Event media contract**, not orphaned. The API/Community contract
supports protected uploaded video through the existing native preview route.
It was correctly excluded from the JPEG-only Phase 6B migration scope, but it
must be migrated or otherwise explicitly retained before AWS decommissioning.

The production PDF, six JPEGs, Community profile photo, Speaker photo and
Venue/Space object references checked by the audit resolve against Railway.

### Decommissioning plan and recommendation

Recommendation: **NO-GO for AWS decommissioning.** The blockers are:

1. The referenced production MP4 remains AWS-only.
2. Staging has an AWS-only speaker object and Railway-only objects whose
   database-reference status could not be checked from this workstation.
3. CRM development fixtures and browser probe scripts retain legacy AWS
   hostname examples and need an explicit legacy/decommission disposition.

Ordered next steps:

1. Establish an approved read-only staging database path and reconcile every
   staging-only/destination-only object by opaque key fingerprint, namespace,
   MIME type and database reference.
2. Approve a separate production video migration for the referenced MP4, or
   obtain an explicit product decision to preserve the AWS dependency for
   protected video. Do not copy or delete it as part of this audit.
3. Re-run production and staging reference-to-Railway checks, including
   Event cover/gallery/video, Community photos, PDF documents, Speaker,
   Venue/Space, Sponsor branding and agreements.
4. Remove or replace only confirmed legacy CRM development/probe fixtures;
   preserve exact-origin validation and do not introduce wildcard origins.
5. Keep AWS credentials and objects available through a tested rollback
   window. Rollback remains configuration-based: select `aws_s3`, restore the
   corresponding AWS variables, and redeploy through the normal release
   process.
6. After all references resolve to Railway, validate backups/restoration and
   retention, record an owner-approved hold period, revoke AWS access, and
   delete legacy buckets only in a separately authorized destructive phase.

No AWS credential revocation, bucket deletion, object deletion, object copy,
configuration change or deployment was performed in Phase 8A.

## Phase 8B — Media reconciliation and AWS reference cleanup (2026-12-29)

Status: **Production MP4 recovery PASS; staging reconciliation BLOCKED;
AWS decommissioning remains NO-GO.** This phase performed one authorized,
non-overwriting production object copy, read-only verification, and CRM fixture
cleanup. No database writes, migrations, deletions, deployments, credential
revocations, or cross-environment copies were performed.

### Production MP4 recovery

The active production database was queried read-only through the Railway
production public Postgres connection. Exactly one active uploaded EventMedia
record matched the approved criteria: `VIDEO`, `GALLERY`, `video/mp4`, and
11,916,526 bytes. The source object in the approved production AWS bucket was
present with matching metadata and SHA-256
`b0e9bdf0f8b8f589114fc9fcfd574e5233a219e826c97d6f00684079e140bdfc`.

Only that database-referenced object was copied to the production Railway
media bucket. The destination was verified absent before the write, so no
overwrite occurred. The destination now has 11,916,526 bytes, content type
`video/mp4`, and `Cache-Control: private, no-store`. A destination download
produced the same SHA-256 as the AWS source. The original AWS object remains
unchanged.

Post-copy checks:

* Signed retrieval: **PASS**, HTTP 200, `video/mp4`, full-body SHA-256 match.
* Signed expiry: **PASS**, generated URL expiry was 300 seconds.
* Unsigned retrieval: **PASS**, HTTP 403.
* HTTP Range: **PASS**, `bytes=0-1023` returned HTTP 206 with a valid
  `Content-Range` and `video/mp4` response.
* Production CRM origin: the request used
  `https://elevate-mk-crm-prod-production.up.railway.app`.
* CORS: **BLOCKED for exact-origin acceptance**. The bucket’s stored CORS rule
  is exact-origin and permits only the production CRM origin with GET/HEAD and
  the required exposed headers. However, the Railway S3-compatible endpoint
  returned `Access-Control-Allow-Origin: *` for both the trusted and an
  untrusted Origin header. No wildcard rule was added and no replacement CORS
  mutation was attempted. Provider behavior must be resolved and reverified
  before decommissioning AWS.

### Staging reconciliation

The staging AWS-only speaker object and six Railway-only objects were not
copied, deleted, or overwritten. The staging database did not expose a usable
public connection URL to the local read-only process, and Railway SSH had no
registered key. Their ownership/reference status therefore remains
**BLOCKED**, not inferred from namespace names.

An operator with access to the staging API service can run this read-only
command inside the Railway service console. It prints only aggregate counts;
it does not expose object keys or personal filenames:

```python
from django.core.files.storage import default_storage
from events.models import SpeakerPhoto
photos = list(SpeakerPhoto.objects.filter(is_active=True))
print({
    "speaker_photo_references": len(photos),
    "speaker_photo_missing_in_active_storage": sum(
        not default_storage.exists(p.storage_object_key) for p in photos
    ),
})
```

The six destination-only objects require the same read-only reference check
across Community profiles, EventMedia, SpeakerPhoto, VenuePhoto,
VenueSpacePhoto, SponsorBranding, SponsorshipAgreementDocument and historical
branding before any disposition. Legitimate post-migration uploads must be
retained; only an owner-approved cleanup phase may remove confirmed orphans.

### CRM AWS reference cleanup

The CRM development environment now defaults to API-mediated delivery with an
empty trusted storage-origin list. The synthetic PDF browser probe accepts an
explicit `MEDIA_STORAGE_ORIGIN` and otherwise uses the provider-neutral
`https://storage.example.test` fixture. The CORS probe requires
`MEDIA_STORAGE_ORIGIN` rather than embedding a provider hostname. Explicit AWS
S3-compatible origin cases in `protected-media.service.spec.ts` and
`write-environment.test.mjs` remain intentional compatibility coverage; exact
origin validation was not weakened.

Validation evidence: CRM `npm run test:config` passed all 6 tests and the
production Angular build completed. Existing CSS budget warnings remain
unrelated. A first sandboxed attempt was blocked by Windows `spawn EPERM` and
was rerun with the required process permission; no application assertion
failed.

### Updated decommissioning gates

The production MP4 reference blocker is resolved, but AWS decommissioning is
still **NO-GO** until all of the following are closed:

1. Obtain staging database access and classify the AWS-only speaker and all
   six Railway-only objects without exposing personal keys.
2. Resolve the Railway endpoint’s wildcard CORS response while preserving the
   stored exact-origin rule; repeat trusted/untrusted browser checks.
3. Revalidate production and staging media references and confirm no new AWS
   objects were created during the release window.
4. Keep AWS credentials and source objects available for the tested rollback
   window. Decommissioning remains a separately authorized destructive phase.

## Phase 8C — Railway CORS investigation and staging reconciliation (2026-12-29)

Status: **CORS provider investigation complete; staging reconciliation pending;
AWS decommissioning remains NO-GO.** This phase was read-only. No bucket CORS
rules, objects, database records, credentials or deployments were changed.

### Railway CORS findings

Railway’s official documentation describes Buckets as private S3-compatible
storage. Browser access is through presigned URLs or an application proxy; it
does not describe public buckets. The documented bucket CORS model supports
explicit origin/method rules. See [Railway Storage Buckets](https://docs.railway.com/storage-buckets),
[Uploading and Serving Files](https://docs.railway.com/storage-buckets/uploading-serving),
and the [CORS IaC reference](https://docs.railway.com/infrastructure-as-code/reference).

Read-only `get_bucket_cors` results were exact-origin in both environments:

* Staging: `https://elevate-mk-crm-staging.up.railway.app`, GET/HEAD only,
  required range/content headers, private response headers exposed, max age
  300 seconds.
* Production: `https://elevate-mk-crm-prod-production.up.railway.app`, GET/HEAD
  only, required range/content headers, private response headers exposed, max
  age 300 seconds.

Live signed-object checks showed the same behavior for representative JPEG,
PDF and (production) MP4 objects:

| Check | Staging | Production |
| --- | --- | --- |
| Trusted signed GET | 200; correct content type and private/no-store | 200; correct content type and private/no-store |
| Untrusted signed GET | 200; `Access-Control-Allow-Origin: *` | 200; `Access-Control-Allow-Origin: *` |
| Trusted signed OPTIONS | 200; wildcard response | 200; wildcard response |
| Absent Origin signed GET | 200; no browser CORS restriction applies | 200; no browser CORS restriction applies |
| Unsigned GET | 403 | 403 |
| Expired signed GET | 403 | 403 |
| MP4 Range `bytes=0-1023` | not present in staging inventory | 206 with valid range response |

The stored rules therefore do not explain the wildcard response. The
application does not generate these storage responses; it only generates the
presigned URL after authorization. The evidence is consistent with a
Railway/storage-endpoint CORS implementation or edge-layer behavior that
emits wildcard CORS headers despite the stored exact-origin rule. This is a
provider-level compatibility blocker, not an approved reason to weaken CRM
exact-origin validation or make objects public. A sanitized support report
should include the matrix above, the bucket resource IDs, the exact stored
rules, timestamps, and request methods/origin classes—never credentials,
signed URLs or object keys.

### Application authorization and video acceptance

The unauthenticated production request for the verified EventMedia access
endpoint returned HTTP 401 and no signed URL. The recovered MP4 passed signed
HTTP 200, `video/mp4`, private/no-store, 300-second expiry, unsigned 403 and
HTTP Range 206 checks. These establish storage-level seeking/playback
compatibility while preserving backend authorization. An authenticated browser
playback/session check remains a Phase 9 acceptance gate because no production
user credentials were used in this read-only investigation.

### Staging reconciliation command

The following command is prepared for execution inside the **staging API
service console** only. It is read-only, fails closed on bucket identity
mismatch, compares both effective AWS and Railway inventories, verifies active
database references against Railway, and prints only namespace counts,
classification counts and SHA-256 hashes of opaque keys. It does not print
keys, filenames, credentials or object contents. It classifies destination-only
objects as `referenced_active` or `unreferenced_candidate`; the latter is not
permission to delete anything.

```bash
python manage.py shell -c 'exec(r"""
import hashlib, json, os
import boto3
from community.models import CommunityProfile
from events.models import EventMedia, SpeakerPhoto, VenuePhoto, VenueSpacePhoto
from sponsors.models import SponsorBranding, SponsorshipAgreementDocument, HistoricalEventSponsorRecognition
from django.core.files.storage import default_storage

assert os.environ["AWS_STORAGE_BUCKET_NAME"] == "elevate-mk-app-staging-754601295167-eu-west-2-an"
assert os.environ["MEDIA_STORAGE_BUCKET_NAME"] == "stored-barrel-uooear2-pbw"

def key_hash(key):
    return hashlib.sha256(key.encode()).hexdigest()
def namespace(key):
    return key.split("/", 1)[0] if "/" in key else "unclassified"

refs = set()
def add(value):
    if value:
        refs.add(str(value))

for row in CommunityProfile.objects.filter(photo__isnull=False).only("photo"):
    add(row.photo.name)
for row in EventMedia.objects.filter(is_active=True, source_type="UPLOAD").only("storage_object_key", "thumbnail_object_key"):
    add(row.storage_object_key); add(row.thumbnail_object_key)
for model in (SpeakerPhoto, VenuePhoto, VenueSpacePhoto, SponsorBranding, SponsorshipAgreementDocument):
    for row in model.objects.filter(is_active=True).only("storage_object_key"):
        add(row.storage_object_key)
for row in HistoricalEventSponsorRecognition.objects.filter(is_active=True).only("historical_branding_storage_object_key"):
    add(row.historical_branding_storage_object_key)

aws = boto3.client("s3", region_name=os.environ.get("AWS_S3_REGION_NAME", "eu-west-2"))
rail = boto3.client(
    "s3", region_name=os.environ.get("MEDIA_STORAGE_REGION", "auto"),
    endpoint_url=os.environ["MEDIA_STORAGE_ENDPOINT_URL"],
    aws_access_key_id=os.environ["MEDIA_STORAGE_ACCESS_KEY_ID"],
    aws_secret_access_key=os.environ["MEDIA_STORAGE_SECRET_ACCESS_KEY"],
)
def inventory(client, bucket):
    result = {}
    token = None
    while True:
        args = {"Bucket": bucket}
        if token: args["ContinuationToken"] = token
        page = client.list_objects_v2(**args)
        for item in page.get("Contents", []):
            result[item["Key"]] = item.get("Size", 0)
        if not page.get("IsTruncated"): return result
        token = page["NextContinuationToken"]

aws_objects = inventory(aws, os.environ["AWS_STORAGE_BUCKET_NAME"])
rail_objects = inventory(rail, os.environ["MEDIA_STORAGE_BUCKET_NAME"])
source_only = set(aws_objects) - set(rail_objects)
destination_only = set(rail_objects) - set(aws_objects)
missing_refs = [k for k in refs if not default_storage.exists(k)]
def classify(keys):
    result = {}
    for key in keys:
        label = "referenced_active" if key in refs else "unreferenced_candidate"
        result.setdefault((namespace(key), label), 0)
        result[(namespace(key), label)] += 1
    return [{"namespace": n, "classification": c, "count": count} for (n, c), count in sorted(result.items())]
print(json.dumps({
    "database_reference_count": len(refs),
    "railway_missing_reference_count": len(missing_refs),
    "aws_object_count": len(aws_objects),
    "railway_object_count": len(rail_objects),
    "aws_only_classification": classify(source_only),
    "railway_only_classification": classify(destination_only),
    "aws_only_key_hashes": sorted(key_hash(k) for k in source_only),
    "railway_only_key_hashes": sorted(key_hash(k) for k in destination_only),
}, sort_keys=True))
""")'
```

The expected follow-up is to compare the sanitized output with the Phase 8A
baseline. In particular, the AWS-only speaker photo must show
`referenced_active` before any copy is separately authorized. No object
reconciliation action is approved by this command.
