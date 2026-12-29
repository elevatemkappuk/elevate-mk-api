# Railway migration TODO

Status: **Core implementation operationally complete; deferred acceptance and
decommissioning work remains open.**

This register is the authoritative follow-up list for the Railway media and
database-backup migration. Deferred items are not silently treated as passed.
No item below authorizes production changes, object deletion, credential
revocation, database writes, deployment, or AWS decommissioning.

## 1. Media reconciliation

| Task | Priority | Status | Reason for deferral | Acceptance criteria | Dependencies |
| --- | --- | --- | --- | --- | --- |
| Validate production MP4 playback, seeking and download | High | Deferred | No authenticated production browser/UAT session was used | Authenticated playback, seek/Range, download and content-integrity checks pass | Production test account; Phase 9 browser acceptance |
| Investigate staging AWS-only speaker photo | High | Blocked | Staging database console verification remains outstanding | Active database reference, object metadata and authorization are confirmed; disposition is approved | Staging API console access |
| Classify six Railway-only staging objects | High | Blocked | Object ownership/reference status cannot be inferred from keys | Each object is classified as active referenced upload, approved historical object, or owner-approved orphan; no unauthorized deletion | Staging database access; product/data-owner review |
| Complete staging database media-reference verification | High | Blocked | Local access could not resolve the private Railway database path | All active media references resolve to the intended Railway bucket; missing references are zero or explicitly approved | Staging Railway console access |
| Confirm new uploads go exclusively to Railway | High | Deferred | Requires observation across all upload paths and environments | Controlled new-upload checks show Railway-only writes; AWS object count has no post-cutover additions | Staging and production upload acceptance |
| Complete final AWS/Railway inventory reconciliation | High | Deferred | Depends on the staging reference and upload checks | Source/destination manifests reconcile by exact key, size, type and approved namespace | All preceding media tasks |

## 2. Security hardening

| Task | Priority | Status | Reason for deferral | Acceptance criteria | Dependencies |
| --- | --- | --- | --- | --- | --- |
| Investigate Railway wildcard CORS responses | Critical | Blocked | Stored rules are exact-origin, but live responses emit `*` | Provider behavior is explained and live trusted/untrusted tests return the approved exact-origin behavior | Railway support/provider evidence |
| Raise a Railway support request if necessary | High | Deferred | Requires sanitized reproducible evidence and owner approval | Support case records bucket/environment scope, timestamps, rules and response matrix without secrets or URLs | CORS investigation |
| Validate signed URL expiry and authorization | Critical | Partially verified | Storage-level checks pass; full browser/application acceptance remains | 900-second default and 300-second protected cap are enforced; unauthorized users cannot obtain grants; expired grants fail | Phase 9 API/browser tests |
| Verify permission revocation for protected media | Critical | Deferred | Requires authenticated sessions and permission-state transitions | Revoked membership, visibility, deactivation and logout prevent further protected delivery and clear frontend state | Phase 9 authenticated test accounts |
| Complete Community browser security acceptance | Critical | Deferred | No production authenticated browser UAT was performed | Session credentials remain API-only, protected images use API delivery, object URLs are cleaned up, and no stale response repopulates restricted state | Phase 9 browser/UAT environment |

## 3. AWS decommissioning

| Task | Priority | Status | Reason for deferral | Acceptance criteria | Dependencies |
| --- | --- | --- | --- | --- | --- |
| Retain legacy AWS objects and credentials for rollback | Critical | Active safeguard | Rollback window is not yet approved as complete | AWS objects and credentials remain available and access-controlled | Rollback owner and retention decision |
| Define rollback retention period | High | Deferred | Requires operational owner approval | A documented duration, owner and exit criteria are approved | Release and incident owners |
| Complete final AWS dependency audit | High | In progress | Staging reconciliation and upload observation remain open | No required application, workflow or integration dependency remains unclassified | Media reconciliation; repository audit |
| Remove legacy configuration when safe | High | Deferred | AWS remains the rollback path | Production/staging use Railway only and rollback evidence is accepted before removal | Final audit and rollback window |
| Revoke unused AWS credentials | Critical | Deferred | Revocation before rollback closure would remove recovery capability | Credentials are unused, replacement access is verified, and revocation is explicitly approved | Retention and rollback approval |
| Decommission legacy buckets after explicit approval | Critical | Not started | Destructive operation is not approved | Final sign-off confirms zero required references, tested backups and completed rollback window | All migration and security gates |
| Preserve S3-compatible libraries required by Railway | Medium | Implemented | `boto3` and `django-storages` support Railway and AWS rollback | Dependencies remain available for Railway S3-compatible storage and approved rollback | Ongoing dependency review |

## 4. Database backup maintenance

| Task | Priority | Status | Reason for deferral | Acceptance criteria | Dependencies |
| --- | --- | --- | --- | --- | --- |
| Monitor scheduled Monday backups | High | Deferred/ongoing | Initial backup and restoration evidence passed; operational history is still short | Scheduled backups succeed consistently and failures alert owners | GitHub Actions history and owner monitoring |
| Verify actual retention cleanup once applicable | High | Deferred | Retention deletion was intentionally not run during implementation | Dry-run and later live cleanup preserve four verified backups and never delete after failure | Approved retention policy and verified backup history |
| Perform periodic database restoration rehearsals | High | Deferred/ongoing | One isolated PostgreSQL 18 restoration passed | Recurring restores validate schema, migrations and core business counts | Isolated restoration environment |

## 5. Final validation

| Task | Priority | Status | Reason for deferral | Acceptance criteria | Dependencies |
| --- | --- | --- | --- | --- | --- |
| Complete remaining Phase 9 automated regression tests | Critical | Deferred | Workspace policy defers accumulated final validation to Phase 9 | Required backend, frontend, storage, authorization and concurrency suites pass | Phase 9 authorization |
| Complete browser and security acceptance | Critical | Deferred | Production authenticated browser/UAT evidence is outstanding | Browser media, CORS, revocation, fallback, download, playback and security checks pass | Test accounts; provider CORS outcome |
| Address existing Angular build-budget warnings | Low | Deferred | Builds pass; warnings are pre-existing and non-blocking | Warning inventory is reduced or explicitly accepted with owner rationale | Frontend maintenance capacity |

## Exit conditions

The migration may be described as fully closed only when all Critical and High
items are accepted, staging references reconcile, browser/security acceptance
passes, backup restoration and retention are evidenced, and AWS decommissioning
has explicit approval. Until then, the correct overall status is:

**Operationally complete, security acceptance incomplete, AWS decommissioning
NO-GO.**
