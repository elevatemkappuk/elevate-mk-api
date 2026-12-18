# Events V1 verification status

Status: **Final hardening evidence reconciled; targeted Phase 2.7 local
migration/detail verification recorded; deployment/browser gates remain
unverified.** This record separates
source evidence, supplied H1-H6 validation evidence, unexecuted current-head tests,
and review gaps. No test suite or scanner was executed for this documentation update.

## Targeted Phase 2.7 migration verification — 2026-12-11

Read-only verification against the connected local API database confirmed:

- `events.0020_speaker_public_id` is applied.
- `sponsors.0009_sponsor_public_id` is applied.
- All 3 Speaker rows have valid, non-null, distinct public UUIDs.
- All 2 Sponsor rows have valid, non-null, distinct public UUIDs.
- A published Event detail request returned HTTP 200 after the migrations were applied; the prior missing-column database error was not reproduced.

The available published data did not contain an eligible consumer-visible
Speaker or eligible published Sponsor recognition, so populated Speaker and
Sponsor response projections were not runtime-verified. Related-resource
lookups remained fail-closed for ineligible identifiers. No automated tests,
additional migrations, browser checks, or deployed-environment checks were
performed.

## Evidence register

### Source and implementation review

- Historical API Events implementation baseline: commit `cd7da29`.
- Historical CRM Events implementation baseline: commit `3882104` (including the earlier
  Events commits `e156bbb` and `b39cb3f`).
- API source reviewed: `audit/models.py`, `events/models.py`,
  `events/serializers.py`, `events/views.py`, `events/services.py`,
  `events/urls.py`, `events/admin.py`, migrations `0001`–`0004`,
  `audit.0031`, `staff_access/migrations/0013_events_capabilities.py`, and
  `events/tests.py`.
- CRM source reviewed: `src/app/core/events/`, `src/app/features/events/`,
  `src/app/app.routes.ts`, `src/app/core/auth/staff-access.service.ts`,
  `src/app/core/auth/staff-access.types.ts`, and the CRM shell navigation.
- Current committed source references are API `ec84fc4` and CRM `8988092`. The API
  source includes `events.0011_event_taxonomy_foundation`,
  `staff_access.0016_event_taxonomy_capabilities`, the taxonomy routes/services,
  the latest taxonomy parser/validation tests, Speaker assignment/photo routes,
  and publication-schedule hardening. The CRM source includes the committed Event,
  Series, taxonomy, navigation, shell, Speaker workspace, and H6 action-visibility
  changes through `8988092`. These are source-inspected implementation references,
  not current-head runtime acceptance evidence.
- The current API worktree additionally contains Phase 2.3 consumer discovery,
  lifecycle classification and the `next_event=true` consumer query source
  changes. The modified consumer tests include `next_event=true` query
  expectations, while the current serializer rejects unknown query parameters
  and the implementation uses the ordinary list route with `?next_event=true`;
  no separate `/next/` route is exposed. This source/test
  contract discrepancy is unresolved; no tests were executed during this review.

### Recorded lightweight validation

The previous implementation handoff records the following commands as executed on
30 November 2026. The broader API evidence register also records a 2026-12-03
1,624-test run. These are historical results; this documentation review did not
rerun them and both predate the current API/CRM HEADs:

- `.venv\Scripts\python.exe manage.py check` — passed.
- `.venv\Scripts\python.exe manage.py makemigrations --check --dry-run --verbosity 1` — passed with no model drift.
- CRM `npm run build` — passed with existing CSS budget warnings.

The supplied API and CRM suites are recorded below. Browser UAT, operational
migrations, live runtime authorization, and deployment remain unverified.

### H1-H6 evidence reconciliation

The supplied H1-H4 evidence reports API **1,735/1,735** and CRM **795/795**
tests, with TypeScript, Angular build and diff validation passing; CSS budget
warnings remain. That evidence is retained as a historical validation baseline
for the source scope it actually exercised. It does not automatically verify the
later H5/H6 commits or operational deployment gates.

H5 publication-schedule hardening is **Implemented / source-inspected** in API
commit `6918014`, including Event-first locking for cancellation and focused
regression specifications. The added tests are present but were not executed for
the current head; PostgreSQL deadlock, worker recovery and external side-effect
behavior remain **Unverified**.

H6 permission-aware action visibility is **Implemented / source-inspected** in CRM
commit `8988092`. Event and Speaker action menus now omit empty containers and
close when effective capability or lifecycle state removes the last action. The
focused specs are present but were not executed for the current head; browser/UAT,
runtime capability refresh and deployed behavior remain **Unverified**.

Operational migration application, live runtime authorization, browser/UAT and
deployment verification remain **Unverified**. Earlier API failure/error and CRM
`spawn EPERM`/partial-suite results remain superseded historical evidence.

## Test implementation status

Implemented but not executed:

- Venue/Space lifecycle, dependency blocking, parent-scope,
  capability-aware projection, charging-basis, duplicate-candidate, and
  compatibility-reader regression specifications in `events/tests.py`;
- Source checks for additive model constraints, protected mutation
  responses, safe activity projections, and inactive Venue/Space assignment
  guards.
- Closure specifications for archived-record write rejection, ISO
  4217 registry validation across Venue and Space rates, lowercase
  normalization, and deterministic compatibility lifecycle mapping.
- Source-level specifications for schema-versioned snapshots,
  unchanged-identifier snapshot preservation, one-off GB defaulting,
  publication completeness, snapshot navigation, and refresh eligibility.
- Closure specifications are added for deterministic source revisions,
  Space-specific accessibility and custom instruction/display overrides,
  privacy-safe freshness indicators, durable series recovery state and
  preview/apply concurrency, customized-occurrence protection, and terminal
  scheduled-publication location failures.

- API legacy participation/provider-reference compatibility and rich-text
  sanitization coverage;
- API annual-series generation idempotency, durable deletion evidence,
  structured external-media coverage, superuser override auditing, and
  ordinary-staff override rejection in the committed Events tests;
- CRM component creation specs for the committed Events list, write, and detail
  components.

Still required before acceptance:

- API endpoint authorization for every capability, including denied viewers,
  vertical escalation, revocation, mobile-JWT rejection, and the event-detail
  read path;
- series validation and online-field projection coverage;
- weekly/monthly/annual recurrence boundaries, rolling horizons, DST behavior,
  excluded occurrences, limits, concurrent generation, and future-series edits;
- current-head publication schedule idempotency, cancellation, bounded retries,
  failure recovery, PostgreSQL lock/deadlock behavior, and command behavior;
- deletion eligibility, legal-hold behavior, race conditions, audit durability,
  storage cleanup, and Admin parity;
- upload type/size validation, cover/gallery constraints, media metadata edits,
  storage cleanup, and the absence of consumer delivery authorization;
- CRM route/component rendering, capability-dependent navigation, API error
  recovery, and cross-repository contract checks.

The historical H1-H4 supplied API and CRM suites passed **1,735/1,735** and
**795/795**; the current H7 supplied baseline is **1,812/1,812** and
**885/885** as recorded above;
TypeScript, Angular build and diff validation also passed, with CSS budget
warnings remaining. No OWASP scanner was run, and operational migration,
runtime authorization, browser/UAT, or staging/deployment verification was
performed for this documentation update.

## Review findings and blockers

| Severity | Finding | Status and follow-up |
| --- | --- | --- |
| Superseded | Historical API working-tree routing finding | Current API source is committed at `47eb1ea`; current routing still lacks post-commit runtime verification |
| Superseded | Historical CRM working-tree/series finding | Current CRM source is committed at `8988092`; historical H1-H4 validation passed 795/795; current H7 supplied validation passed 885/885 with TypeScript, Angular build and diff checks passing; browser/runtime evidence remains outstanding |
| Superseded | Historical capability-seed reference | `0013` remains the initial Events capability seed; `0016_event_taxonomy_capabilities` adds the independent category/tag capabilities. Migration ordering and compatibility are documented in `EVENTS.md`. |
| Resolved | Lifecycle constraint preceded existing-row lifecycle mapping in the migration definition | Stakeholder confirmed `0005` and `0006` were unapplied; `0005` was corrected directly and the mapping now precedes the constraint. |
| Medium | CRM client expects Events capability codes, but the API disclosure allowlist had omitted them | Corrected in current API source; focused runtime projection coverage remains outstanding |
| Medium / release-blocking | EVENTS-AUDIT-001 — Independently durable privacy/security denial-audit evidence is not available during primary PostgreSQL outage | **Deferred, not resolved or risk accepted.** Preserve fail-closed behavior and evaluate the Redis-based candidate enhancement documented in `FUTURE_ENHANCEMENTS.md` before a separate release-readiness decision |
| Medium | EVENTS-MEDIA-001 — Server-side media content validation | **Deferred — stakeholder-approved open risk; remediation pending.** H3A independently confirmed client-declared MIME reliance with high confidence. Revisit during H8 explicit risk review; deferral is not permanent risk acceptance. |
| Medium | EVENTS-MEDIA-002 — Media mutation concurrency and stale revision protection | **Deferred — stakeholder-approved open risk; remediation pending.** H3A independently confirmed missing uniform media-row locking and stale-revision protection with high confidence. Revisit during H8 explicit risk review; deferral is not permanent risk acceptance. |
| Medium | EVENTS-MEDIA-003 — Audience-based media authorization | **Deferred — stakeholder-approved open risk; not remediated.** `access_mode` remains descriptive metadata; the future audience matrix requires separate approval and H8 risk review. |
| Medium | EVENTS-REVISION-001 -- General Event optimistic revision protection | **Deferred -- stakeholder-approved scope amendment.** H2A remains an accepted architecture investigation, but Event revision fields, expected-revision contracts, 409 conflicts, CRM rollout and general Event Series revision protection are excluded from this hardening scope. Current row locking and lifecycle validation remain active controls, but they do not provide general stale-form detection. Revisit only under separate implementation authorization; deferral is not permanent risk acceptance. |
| Superseded | Earlier API validation was not clean | The earlier 1,721-test result had 1 failure and 4 errors; historical H1-H4 validation later passed 1,735/1,735; current H7 supplied validation is 1,812/1,812 |
| Superseded | Earlier CRM validation was incomplete | The earlier build was blocked by `spawn EPERM` and the prior run covered 98/107 files and 761/777 tests; historical H1-H4 validation later passed 795/795; current H7 supplied validation is 885/885 with build and diff checks passing |

The remaining findings require targeted verification before acceptance; the
historical working-tree findings above are retained for traceability and are
superseded by the current committed source references.

## Hardening scope amendment: Event revision protection

General Event optimistic revision protection is intentionally deferred to a
separately authorized future enhancement. H2A is retained as a completed
architecture investigation and its approved decisions remain the basis for
future implementation planning. No Event revision field, migration,
`expected_revision` contract, Event-specific 409 response, CRM rollout or
general Event Series revision protection is part of the current hardening
scope.

Source review found no additional Critical or High concurrency blocker caused
by this deferral. Event lifecycle and rescheduling services use transactional
locking and state revalidation, publication processing locks the Event and
publication schedule, and Speaker, Speaker assignment and Speaker photograph
mutations retain their existing revision protections. These controls do not
eliminate the documented Event stale-update limitation, so the finding remains
Medium and tracked rather than resolved. Final acceptance remains blocked by
the broader unverified hardening evidence and the existing deferred media and
audit findings, not because the separately deferred Event revision enhancement
was omitted from this stage.

## Increment 1A Agenda archived-Event enforcement

**Implemented and verified locally.** The focused command
`\.venv\Scripts\python.exe manage.py test events.test_agenda_services
events.test_agenda_api events.test_speaker_assignments --noinput -v 1`
passed 35 tests against an isolated test database. Coverage includes direct
API create rejection, historical Agenda reads, item create/update/delete and
publish/unpublish rejection, schedule-update and reschedule rejection,
restoration followed by permitted mutation, Speaker assignment protections,
rollback/no-partial-write behavior, timezone-only schedule protection, and
existing revision/permission paths.

Source review confirmed all registered Agenda routes in `events/urls.py`; no
separate bulk, reorder, restore-Agenda, or alternative Agenda mutation route
exists. The Event-first `select_for_update()` lock order is shared by archive
and Agenda-affecting mutation services; preview is advisory and application is
authoritative under that lock. PostgreSQL/parallel concurrency behavior remains
unverified locally.
Full-suite and PostgreSQL/parallel CI evidence remain separate acceptance
requirements and are recorded only after execution.

### Phase 9.1 Agenda trigger correction

Migration `events.0017_fix_agenda_ownership_triggers` replaces the shared
ownership trigger from migration 0016 with table-specific PostgreSQL trigger
functions. Each function references only the ownership column present on its
table, while the deferred `events_agenda_item_speaker_same_event` constraint
trigger remains unchanged. This preserves immutable Event, Agenda and
EventSpeaker ownership and cross-Event speaker-assignment enforcement.

The focused Agenda model, API and service coverage passed 29 tests on a fresh
isolated PostgreSQL database after the migration was applied. The complete
Django suite passed 1,972 tests under the same migration chain. Dedicated
archive-versus-Agenda concurrent race verification remains a separate Phase 9
acceptance requirement; the existing Windows multiprocessing limitation does
not change that requirement.

The migration reverse operation restores the exact 0016 trigger definitions so
the migration graph remains reversible. Rolling back below 0017 therefore
restores the historical trigger defect; production databases must remain at
0017 or later unless the corrected forward migration is reapplied.

## H2D lifecycle and publication integrity

### Source-verified behavior

The existing service paths were reviewed at `events/services.py:890-1061`,
`events/services.py:1259-1289`, and `events/services.py:1292-1340`, with API
capability gates at `events/views.py:491-563`. Publish, unpublish, cancel,
postpone, archive, restore and draft deletion remain service-owned and
transactional. Current-state checks, mandatory reasons, venue/space
revalidation, publication-state preservation, postponement schedule handling,
audit writes, legal-hold/deletion eligibility and relationship preservation
remain in place. Ordinary Event updates still cannot change a postponed
schedule outside rescheduling.

The publication worker reclaims stale processing rows, selects due pending
rows, locks the Event before the publication schedule, revalidates schedule
state after locking, delegates lifecycle mutation to the existing transition
service, and applies bounded retry/failure handling. Cancelled schedules are
not selected for execution. Event-first locking is also now used by
`cancel_publication_schedule`, correcting the confirmed inverse lock-order
defect against lifecycle, scheduling and worker paths.

### Regression coverage added

Implemented but not executed in `events/tests.py`:

- Atomic pending publish-schedule cancellation, Event publication-state reset
  and cancellation audit evidence.
- Worker exclusion of cancelled schedules.
- Single completion of a due online publication schedule and prevention of
  repeated execution.
- Failed physical publication validation without publishing the Event,
  including bounded-attempt state and the privacy-safe location error code.

These tests do not provide runtime or PostgreSQL concurrency verification. The
H5 implementation is now committed, but this documentation-only reconciliation
did not execute the focused or complete suites.

### Validation and limitations

- Django system check: passed.
- Migration consistency dry-run: passed with no changes detected.
- Python compilation of the affected service, model, view and test modules:
  passed.
- OpenAPI validation: completed with the repository's existing broad schema
  diagnostics (authentication-extension warnings, APIView serializer errors,
  enum/operation-ID collisions); no new schema contract was introduced by H2D.
- Git diff check: passed.

No automated tests, scanners, migrations, database-record changes, commits or
deployments were performed. Runtime authorization, PostgreSQL deadlock
verification, worker recovery under process failure and external side-effect
behavior remain unverified.

## H2E Speaker assignment and relationship integrity

### Source-verified behavior

Event and Event Series Speaker assignments use database uniqueness constraints
(`events/models.py:1040-1083`) that include removed rows, preserving one
historical assignment identity per parent/Speaker pair. Reinstatement updates
the existing row. Event and Event Series assignment models remain independent.

Assignment mutations in `events/assignment_services.py:108-306` acquire locks in
parent, Speaker, assignment order, revalidate parent and Speaker eligibility
after locking, and perform role/removal/reinstatement revision checks after
locking. Archived and privacy-restricted Speakers cannot be newly assigned or
reinstated. Existing assignments remain preserved when a Speaker is archived
or privacy restricted.

Inline creation remains atomic with assignment. It requires the parent
assignment capability plus `EVENTS_CREATE`, rechecks duplicate candidates and
signed confirmation inside the transaction, and rolls back Speaker creation
when assignment or required audit persistence fails. Parent-scoped API views
delegate to these same backend services; frontend visibility is not an
authorization boundary.

Successful assignment, role, removal, reinstatement and inline Speaker
creation audit writes are transactionally coupled to their mutations.
Ordinary assignment projections expose only the approved operational metadata;
privacy-restricted Speaker information remains outside ordinary assignment
metadata.

No inverse assignment lock order or confirmed assignment-integrity defect was
found in source review. Concurrent assignment attempts for the same parent and
Speaker serialize on the locked parent and remain protected by the database
constraint. General Event revision protection remains excluded under
`EVENTS-REVISION-001`.

### Regression coverage added

Implemented but not executed:

- Stale removal and reinstatement requests leave assignment state and revision
  unchanged.
- Role-change and removal audit failures roll back mutation and revision.
- Inline duplicate confirmation is revalidated after candidate evidence
  changes.
- PostgreSQL-only concurrent duplicate assignment attempts leave one row and
  one successful operation.

Existing coverage continues to verify assignment uniqueness after removal,
Event/Event Series independence, archived and privacy-restricted eligibility,
role revision protection, atomic inline creation and parent-scoped API
authorization.

## Speaker Management V1 Phase 2 implementation status

The API source now contains the approved independent Speaker foundation:
`events.Speaker`, `events.SpeakerSkill`, transactional domain services, the
`SPEAKER_PRIVACY_MANAGE` capability definition/migration, focused backend
regression tests in `events/test_speakers.py`, and the Phase 2 staff API in
`events/speaker_views.py` / `events/speaker_serializers.py`. Tests were added
but not executed, and `events.0012_speaker_foundation` /
`staff_access.0017` were not applied. The migration records the model's
HTTP/HTTPS URL validators. Phase 2 routes cover directory/detail, profile
creation/update, duplicate review/confirmation, lifecycle, privacy actions,
ordinary activity, and protected privacy activity. No Event/EventSeries
assignment, photograph, frontend, public, mobile, or community change is
included.

Source-level access-control status is: least privilege and backend authority
**Implemented**; deny-by-default, lifecycle revalidation, stale-revision
protection, privacy justification, atomic audit, and denial logging
**Implemented in the service path**; runtime authorization, revocation,
horizontal/vertical escalation, migration application, and executed regression
coverage **Unverified**. Protected justifications are retained only in
privacy-domain audit metadata under `PRIVACY_AUDIT`; a dedicated Speaker audit
projection is now exposed only through the dedicated protected Phase 2 route.
No role default is granted for `SPEAKER_PRIVACY_MANAGE`.

## Phase 2 test coverage closeout

The Speaker suite now contains 15 Phase 1 service tests and 16 Phase 2 API
tests (31 total). The added API coverage includes unauthenticated access,
active-only directory behavior, server-side search and pagination, duplicate
review confirmation, expired and stale confirmation evidence, protected-field
rejection, service delegation, ordinary activity redaction, authorized and
unauthorized protected privacy-audit access, and fail-closed capability denial
when denial-audit persistence fails.

Covered by the combined suite are mandatory revisions, lifecycle/privacy
authorization, lock-time capability revalidation, successful protected audit
rollback, privacy justification handling, duplicate confirmation, and service
mutation behavior. Material remaining gaps are runtime execution, full
directory filter/sort matrix, concurrent matching creation, generic audit API
leakage verification outside the Speaker activity route, and durable audit-store
outage behavior. Speaker admission policy coverage now verifies that anonymous
denials are not persisted while authenticated admission and capability denials
are audited without request metadata leakage.
Tests remain **Implemented / Unexecuted**.

## Event participation activity API coverage

The Event activity endpoint now has regression specifications for participation
and ticket-operation projection, administrative override metadata, stable
participant scoping, opt-in category pagination, legacy list compatibility,
and redaction of override justification without the override capability. The
specifications do not execute during intermediate phases; Django checks and
the full API suite remain deferred to final hardening.

## Speaker Management V1 Phase 3 assignment coverage

Phase 3 adds 12 targeted assignment tests in `events/test_speaker_assignments.py`
while preserving the existing 31 Speaker tests, for 43 Speaker-focused tests in
total. Coverage includes model uniqueness and default roles, independent Event
and Event Series assignments, deterministic role ordering, revision-protected
role changes, no-op changes, soft removal and reinstatement, archived/restricted
Speaker rejection, archive preservation, atomic inline creation rollback,
nested parent-scoped APIs, assignment history, capability denial, and safe
response projection. Tests are **Implemented / Unexecuted** in accordance with
the Phase 3 execution restriction.

Phase 3 source evidence is in `events/models.py`,
`events/assignment_services.py`, `events/assignment_views.py`, and
`events/speaker_views.py`. Migration `events.0013_eventseriesspeaker_eventspeaker`
defines the two explicit assignment tables, parent/Speaker uniqueness, lifecycle
indexes, role choices, attribution fields, and assignment revisions. Runtime
authorization, migration application, concurrency execution, API response
verification, and complete schema acceptance remain unverified.

## Speaker Management V1 Phase 4 photograph coverage

Phase 4 adds six targeted service tests in `events/test_speaker_photos.py`.
They cover optional one-to-one ownership, capability denial, malformed image
rejection, replacement revision protection and previous-photo preservation,
removal with Speaker revision preservation, and mandatory audit rollback. Tests
are **Implemented / Unexecuted**. The accepted Phase 3 baseline of 43 Speaker
tests is preserved; the current documented total is 49.

Source inspection confirms that native protected preview uses the shared API-stream
pattern and that `/access/` reuses the revocation-aware API-stream contract for
ordinary images rather than direct browser storage access. API-level browser credential behavior,
local/S3 runtime storage, deployed exact-origin CORS, and live cleanup behavior are
not verified in this phase.

## Deferred media hardening findings

The independent H3A OWASP audit retained both findings as open Medium risks.
The stakeholder has explicitly deferred implementation until H8. Neither finding
is remediated, and deferral does not constitute permanent risk acceptance or
remove the independent auditor's release-blocker assessment. Separate
implementation authorization is required.

### EVENTS-MEDIA-003 — Audience-based media authorization

**Status:** Deferred — stakeholder-approved open risk; not remediated.

**Current implementation, severity and confidence:** Severity remains to be
assigned during the explicit H8 risk review. `EventMedia.access_mode` is
descriptive metadata. Protected media access is currently controlled by the
existing backend authentication, capability and parent-resource checks; no
audience-specific authorization based on `access_mode` is enforced. Confidence
in the future policy is unverified because the supported audience matrix has
not yet been approved.

**Future requirements:** Approve and implement a backend-authoritative matrix
for staff, members and public audiences, including parent-resource visibility,
publication and lifecycle interaction, protected delivery, signed URL
behavior, cache and permission invalidation, and permission-aware API
projections. Add authorization regression coverage for each audience and
unauthorized cross-audience access. Do not infer a complete policy from the
current enum values.

**Mitigations and reassessment:** Existing protected delivery authorization,
private/no-store responses and exact-origin handling remain in force. This
finding must be reassessed earlier if UI wording implies that `access_mode`
already enforces audience restrictions or if public/member media delivery is
introduced. No migration is required for the deferred documentation entry;
future persistence or API projection changes may require separate migration
review.

### EVENTS-MEDIA-001 — Server-authoritative media content validation

**Status:** Deferred — stakeholder-approved open Medium risk; remediation
pending.

**Confidence:** High; confirmed by independent H3A OWASP source inspection.

**OWASP evidence and current behaviour:**

- `events/services.py:1364-1376` validates Event/Event Series uploads using the
  client/parser-declared `uploaded_file.content_type` for allowlist, media-kind
  and size decisions.
- `events/services.py:1449-1452` persists that value as `media.mime_type`.
- `events/views.py:663-670` uses the persisted type for protected preview
  responses.
- Runtime exploitability, deployed browser interpretation and storage behaviour
  were not verified.

**Existing mitigating controls:**

- Declared MIME allowlists, supported media-kind checks and file-size limits.
- Parent ownership, active-media and capability checks on protected delivery.
- Private/no-store and no-referrer protected responses.
- Existing Pillow-based JPEG, PNG and WebP validation/re-encoding for Speaker
  photographs and Venue/Space images, which remains preserved and is not
  deferred.

These controls do not independently prove that Event/Event Series bytes match
their declared type. Remaining risks include malformed-file acceptance, content
confusion, unsafe downstream handling, incorrect browser interpretation and
resource-consumption exposure.

**Stakeholder-approved future requirements:**

- Server-authoritative file content validation and verified content-type
  persistence.
- JPEG, PNG and WebP validation using the existing image infrastructure.
- MP4 and PDF content validation.
- Malformed-file, unsupported-format and MIME-mismatch rejection.
- Preservation of file-size, dimension, decompression and other
  resource-consumption safeguards.
- Compatibility with legitimate existing uploads and consistent enforcement
  across applicable media services.

**Verification and dependencies:** H8 requires targeted valid, malformed,
spoofed-content, MIME-mismatch, MP4/PDF, size-boundary, resource-limit,
detected-type-persistence and protected-delivery tests. No migration is expected
unless existing metadata proves insufficient; any storage metadata, backfill or
contract change must be assessed separately. Reassess earlier after a media
incident, new upload format, storage/preview change or any move to public/member
media delivery.

### EVENTS-MEDIA-002 — Media concurrency and stale revision protection

**Status:** Deferred — stakeholder-approved open Medium risk; remediation
pending.

**Confidence:** High; confirmed by independent H3A OWASP source inspection.

**OWASP evidence and current behaviour:**

- `events/services.py:1482-1511` updates a passed media row without an
  expected-revision contract or initial target-row lock.
- `events/services.py:1580-1590` removes media without target-row locking or
  stale-state protection.
- `events/views.py:581-590` obtains the target through an ordinary read before
  mutation.
- Owner/sibling locking exists for selected cover and reorder operations, but
  there is no uniform target-media revision contract.
- PostgreSQL concurrency and storage-race behaviour were not executed.

**Existing mitigating controls:**

- Transactional media creation and selected owner/cover/reorder locking.
- Active-cover database constraints and parent-scoped API lookups.
- Transactionally coupled audit writes and existing cleanup safeguards.
- Existing Speaker photograph and Venue/Space image revision, locking,
  validation and cleanup safeguards remain unchanged.

Remaining risks include stale metadata overwrites, unintended concurrent
removal/restoration, cover inconsistencies and database/storage divergence.

**Stakeholder-approved future requirements:**

- Consistent media-row locking for update, replacement, removal, restoration
  and cleanup paths.
- Standardized lock acquisition order.
- Independent media revision protection and stale-mutation rejection.
- Controlled conflict responses using existing API conventions.
- Cover image consistency under concurrent operations.
- Transaction-aware storage cleanup and audit rollback.
- PostgreSQL concurrency verification.

Independent media revisions may require a database migration, an
`expected_revision` API contract, CRM compatibility work and a controlled
rollout. These dependencies require separate design and authorization; no
migration or contract change is included in this deferral.

**Verification and earlier reassessment:** H8 requires PostgreSQL tests for
concurrent update, replacement, removal, restoration, cover replacement and
reorder; stale-revision conflicts; cleanup failures; audit rollback; and
database/storage consistency. Reassess earlier after any stale mutation,
unintended removal, cover inconsistency, cleanup incident or related integrity
defect.

Neither finding changes the requirement that new Speaker operations satisfy the
approved authorization, privacy, transaction, audit and concurrency controls.

## Access-control checklist status

The Events checklist is recorded in [EVENTS.md](EVENTS.md). Current statuses
are: least-privilege **Implemented**; deny-by-default **Implemented in current
source-inspected but runtime unverified**; backend authority **Implemented**;
revocation **Implemented by source path but runtime unverified**;
ownership/resource scope **Not applicable for the current single staff-wide
catalog, with a documented multi-tenant follow-up**; and deny-by-default,
horizontal/vertical escalation, failure logging, privileged auditing,
functional regression coverage, and independent OWASP review **Unverified**.
The current source fixes reduce the prior High findings, but acceptance still
requires regression execution, specialist review, and a stable committed
cross-repository baseline.

## Specialist review

The independent Phase 9.3 OWASP review and focused follow-up are recorded in
the available workspace evidence. No Critical or High issue was confirmed, but
the follow-up reconfirmed the unresolved Medium EventMedia stale-write risk
and residual structural media-validation limitation. No specialist approval or
security acceptance is claimed; runtime and release verification remain
separate requirements.

## Source-level verification register

Added but not executed: focused Pillow validation, client-MIME spoof rejection, dimension limits, opaque storage-key generation, and private-storage fail-closed specifications in `events/test_venue_photos.py`. Static AST parsing and `git diff --check` passed. Tests, migrations, operational databases, S3, scanners, dependency changes, and runtime endpoint probes were intentionally not performed.

## Phase 9.3 security hardening evidence — 2026-12-10

An independent OWASP Security Auditor review covered the Events API and
affected CRM security-sensitive workflows. No Critical or High finding was
confirmed. The following dispositions are authoritative for Phase 9.3:

- **EVENTS-MEDIA-001 — Partially remediated.** Upload signatures are checked,
  PDF content uses the existing validator, and the persisted MIME value is
  derived server-side. Targeted media regression and the complete Events suite
  passed in an isolated PostgreSQL database. Deeper image/video structural
  validation, resource-consumption review and real-storage verification remain
  outstanding.
- **EVENTS-MEDIA-002 — Deferred / unresolved.** Media-row locking and a
  client-visible expected-revision contract require separately authorised
  model/API changes and are not claimed as remediated.
- **EVENTS-REVISION-001 — Deferred / unresolved.** General Event optimistic
  revision protection remains outside this stage and requires separate
  model/API/migration authorization.
- **EVENTS-MIGRATION-001 — Remediated in source.** Migration 0017 no longer
  recreates the defective shared trigger on reverse; corrected trigger state is
  retained. Deployment and rollback validation remain release requirements.
- **OPENAPI-SESSION-001 — Remediated in source.** Protected documentation
  routes now use `CrmSessionAuthentication`; runtime session-expiry and
  revocation verification remain outstanding.

Phase 9.3 verification passed the isolated Events suite (299/299), Django
system checks, application/specification checks, and the Angular suite
(1,067/1,067). The migration consistency command reported no model changes but
also warned that the explicitly named disposable database did not exist for
migration-history inspection. PostgreSQL archive-versus-Agenda concurrency,
real S3/provider behavior, browser authorization/privacy UAT, deployment
parity, and final runtime acceptance remain unverified or deferred.

The complete Django run attempted 1,973 tests on disposable PostgreSQL. The
four documentation failures were stale assertions about stock session
authentication and were corrected; the focused documentation class subsequently
passed 6/6. Eleven remaining full-suite errors were environmental/provider or
Windows concurrency failures, including unavailable S3 and subprocesses
observing incomplete test schema state. The full suite is therefore not claimed
as passed on this workstation.

Phase 9.3 reconciliation reran the complete suite with the Phase 9.1 isolated
storage configuration (`USE_S3_STORAGE=false`): **1,978/1,978 passed**,
including five newly added Agenda concurrency tests. The previous 11-error run
was individually classified: S3-backed compensation tests ran with an
unavailable provider; Windows concurrency workers observed incomplete test
schema state; and four documentation failures asserted the superseded stock
session authenticator. The storage-isolated rerun and the focused documentation
class (6/6) pass without weakened assertions. Real S3 integration remains a
separate release verification requirement.

### Phase 9.3 migration and Agenda concurrency reconciliation

Dedicated PostgreSQL concurrency coverage is implemented in
`events/test_agenda_concurrency.py`. It uses separate Django thread
connections, deterministic Event-row lock handoff, and covers Agenda item
creation, editing, removal, publication, unpublication and Event schedule
changes racing with archival. The focused command passed **5/5**.

Migration 0017 was modified in Phase 9.3 before any evidence of distribution or
application outside disposable databases was found. Its reverse operation is
intentionally asymmetric: it leaves corrected table-specific ownership
triggers in place rather than restoring the defective shared trigger. Reverse/
reapply verification exposed and corrected a genuine idempotency defect; the
forward SQL now drops corrected functions before recreating them. Disposable
PostgreSQL verification completed fresh application, 0017 -> 0016 reverse,
trigger inspection, and 0016 -> 0017 reapplication. The three expected
table-specific triggers were present after reapplication.

The reverse path must not be described as restoring the pre-0017 schema. Any
deployment rollback below 0017 requires release-owner review.

### Phase 9.3 final EventMedia remediation — 2026-12-10

The previously open `EVENTS-MEDIA-002` stale-write finding is remediated for
Event and Event Series media mutations. `EventMedia.revision` is a server-managed
positive monotonic value, initialized to `1` by additive migration `0018`.
Media PATCH and DELETE require `expected_revision`; the service locks the owning
Event or Event Series first, re-fetches the target media row under lock, validates
the expected value, and returns a privacy-safe `409` conflict when stale.
Meaningful metadata, active-state, cover and ordering mutations advance revisions;
no-op updates and rejected transactions do not. The CRM sends the saved revision
and preserves an actionable conflict message.

EventMedia creation remains parent-serialized and does not require a media
revision because no existing row is overwritten. The current EventMedia API has
no in-place file replacement path, so no legacy replacement endpoint bypasses
the contract. Event Series media shares the implementation. Venue/Space and
Speaker photographs remain independently revision-protected by their existing
services and were not changed here.

JPEG, PNG and WebP uploads are now parsed with Pillow and checked for malformed
content plus 8,000-pixel dimension and 40-million-pixel limits. PDF validation
retains the bounded parser; MP4 validation remains framing/signature based. These
checks are not malware scanning or complete video semantic validation. Real S3
integration and production storage behavior remain release requirements.

Verification: dedicated EventMedia concurrency **2/2**; Events suite **307/307**;
complete isolated Django suite **1,981/1,981**; migration `0018` forward, reverse
to `0016`, and reapplication passed on disposable PostgreSQL; system checks passed;
CRM Angular **1,067/1,067**; application/specification TypeScript checks passed;
and production build passed with existing CSS budget warnings. The focused
independent OWASP follow-up confirmed two residual implementation issues in
its source review: optional direct-service revision arguments (EM-001) and
pre-commit storage deletion (EM-002). Both were remediated in this workstream:
the service boundary now requires expected_revision and Django Admin supplies
the persisted revision; removal cleanup is registered with transaction.on_commit.
The follow-up also records that MP4 validation remains framing/signature based
rather than full container, codec or malware analysis. The review provided
findings, not specialist approval or acceptance. Operational databases were
not modified.

## Phase 3B schema foundation

Phase 3B adds model and constraint coverage for `EventRegistrationConfig`,
additive `EventParticipation` lifecycle fields, `Ticket` current-row
uniqueness and credential-material completeness, notification resource fields,
and the CRM capability matrix. These tests are added but **not executed**.
Migration application, PostgreSQL constraint execution, notification-worker
version/deduplication behavior, runtime endpoint authorization, and the exact
stakeholder 124-criterion traceability are **Unverified** and deferred to the
approved later hardening gates. No historical participation conversion or
ticket generation is tested or performed.

## Phase 3C lifecycle coverage

`events/test_lifecycle_services.py` adds unexecuted coverage for native
activation fail-closed behavior, atomic credential issuance failure, duplicate
registration and derived capacity, cancellation and permanent ticket
invalidation, reconfirmation deadline/version handling, method locking, and
Contact email validation. Additional final-hardening coverage remains required
for PostgreSQL concurrency races, account-deactivation ordering, capability
scope/escalation, and dynamic ticket validity across authoritative identity
state. The Phase 3C service tests also cover the additive self-contained audit
metadata for participation cancellation overrides, registration-configuration
restriction overrides, accurate capacity reservation release, rejected
authorization, duplicate prevention within one operation, and rollback when
audit persistence fails. These tests are **Implemented / Unexecuted**; they do
not modify historical audit rows. Automated tests
remain deferred and must not be reported as passed.

## Phase 3D secure credential and notification coverage

`events/test_ticket_credentials.py` adds unexecuted coverage for AES-GCM
issuance, repeated authorized retrieval, opaque QR payloads, key rotation,
missing-key fail-closed behavior, permanent replacement invalidation and
single-current-ticket enforcement. Phase 3D.1 adds unexecuted PNG rendering,
payload consistency and notification attachment coverage. Final hardening must additionally verify
cryptographic tamper rejection, authorization scope, notification version races,
recipient changes, provider uncertainty, resend rate limiting, and PostgreSQL
concurrency. No Brevo calls, migrations, databases or production keys were
used.

## Step 28D validation scope

Regression coverage is maintained for Event cancellation of eligible pending
reconfirmations, reschedule-triggered reconfirmation, lifecycle enqueue
idempotency, distinct resend attempt identities, legacy-kind protection,
recipient revalidation, targeted-job isolation and the disabled-delivery kill
switch. These tests are implemented but not executed under the current
pre-Phase-9 testing policy.

Permitted lightweight checks are:

```text
python -m py_compile <changed Python modules>
python manage.py check
python manage.py makemigrations --check --dry-run
git diff --check
```

Do not use worker commands as validation; they may claim jobs or contact the
provider.

## Step 28E verification results

Targeted API verification was executed against isolated Django test databases
with provider calls mocked:

- Event notification queue, targeted worker, worker lifecycle, history and
  audit tests: **83/83 passed**.
- Event lifecycle, credential, staff participation, notification template,
  shared notification and email-change tests: **85/85 passed**.
- Full `notifications` application suite, including preview generation:
  **37/37 passed**.

The Step 28E run corrected test fixtures that no longer matched the current
single-resource constraint and direct HTML provider result, restored bounded
history ordering, and corrected the preview gallery family heading derived
from a template path. No provider, worker or operational database was used.

Migration readiness checks passed: `manage.py check`,
`makemigrations --check --dry-run`, Python compilation and `git diff --check`.
`manage.py migrate --plan` reports only the unapplied additive
`notifications.0010_processing_started_at` migration; it was not applied.

CRM TypeScript application/spec compilation passed. The Angular build and CRM
unit suite required the explicitly approved non-sandbox execution path:
**1,184/1,184 tests passed** and the production build completed with existing
CSS budget warnings. The earlier sandbox `spawn EPERM` was environmental, not
an application defect.

## Step 28E remediation verification — 2026-12-13

The resumed hardening pass corrected reschedule request propagation into the
existing audit provenance context, added centralized privacy-safe denial audit
coverage for direct participation-service callers without duplicating HTTP
view-boundary records, narrowed Event enqueue deduplication to an existing
matching unique-key row, and documented `processing_started_at` as the latest
claim timestamp while retaining `locked_at` as stale-lease authority.

The additive migration `notifications.0010_processing_started_at` is present
as an untracked working-tree file and is required in the eventual change set;
it has the correct dependency on `0009_allow_event_ticket_resource_pair`, is
nullable/additive, and has not been applied to an operational database.

Executed isolated validation:

- Focused remediation/API suites: **129/129 passed**.
- Expanded affected API suites: **171/171 passed**.
- Full `notifications` application suite: **39/39 passed**.
- `manage.py check`, migration drift check, Python compilation and
  `git diff --check`: passed.
- CRM TypeScript application and spec compilation: passed.
- CRM automated suite: **1,184/1,184 passed**.
- CRM production build: passed with pre-existing CSS budget warnings.

The normal local setting remained `EVENTS_NOTIFICATION_DELIVERY_ENABLED=False`.
No worker, provider, staging/production database, operational migration,
commit or deployment was used. `EVENTS-AUDIT-001` remains explicitly deferred,
release-blocking, and not risk-accepted; Redis remains only a future candidate
for independently durable audit evidence.
