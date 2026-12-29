# Media storage migration

Status: **Phase 2A and Phase 2B implemented / Phase 3 manual storage validation verified / Phase 4 frontend compatibility source-reviewed**.

This document records the provider-independent storage configuration introduced
for the Railway migration and the approved Phase 2B Community photo delivery
contract. It does not authorize object migration, deployment, database changes,
or backup changes.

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
