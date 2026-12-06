# Events V1 verification status

Status: **Partially verified; final acceptance remains blocked.** This record separates
source evidence, recorded lightweight validation, unexecuted tests, and review
gaps. No test suite or scanner was executed for this documentation update.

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
- Current source references are API `47eb1ea` and CRM `fb8a383`. The API current
  source includes `events.0011_event_taxonomy_foundation`,
  `staff_access.0016_event_taxonomy_capabilities`, the taxonomy routes/services,
  and the latest taxonomy parser/validation tests. The CRM current source includes
  the committed Event, Series, taxonomy, navigation and shell changes through
  `fb8a383`. These are source-inspected implementation references, not runtime
  acceptance evidence.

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

### H1-H4 evidence reconciliation

The current source implements the reviewed H1-H4 Events/API/CRM changes, including
taxonomy endpoints and capability compatibility, but the repositories do not
define an H1-H4 acceptance-to-test matrix. Final supplied evidence reports API
**1,735/1,735** and CRM **795/795** tests, with TypeScript, Angular build and
diff validation passing; CSS budget warnings remain. This establishes supplied
validation for the reviewed source scope. Operational migration application,
live runtime authorization, browser/UAT, and deployment verification remain
**Unverified**. The earlier API failure/error and CRM `spawn EPERM`/partial-suite
results are retained as superseded historical evidence.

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
- publication schedule idempotency, cancellation, bounded retries, failure
  recovery, and command behavior;
- deletion eligibility, legal-hold behavior, race conditions, audit durability,
  storage cleanup, and Admin parity;
- upload type/size validation, cover/gallery constraints, media metadata edits,
  storage cleanup, and the absence of consumer delivery authorization;
- CRM route/component rendering, capability-dependent navigation, API error
  recovery, and cross-repository contract checks.

The final supplied API and CRM suites passed **1,735/1,735** and **795/795**;
TypeScript, Angular build and diff validation also passed, with CSS budget
warnings remaining. No OWASP scanner was run, and operational migration,
runtime authorization, browser/UAT, or staging/deployment verification was
performed for this documentation update.

## Review findings and blockers

| Severity | Finding | Status and follow-up |
| --- | --- | --- |
| Superseded | Historical API working-tree routing finding | Current API source is committed at `47eb1ea`; current routing still lacks post-commit runtime verification |
| Superseded | Historical CRM working-tree/series finding | Current CRM source is committed at `fb8a383`; final supplied validation later passed 795/795 with TypeScript, Angular build and diff checks passing; browser/runtime evidence remains outstanding |
| Superseded | Historical capability-seed reference | `0013` remains the initial Events capability seed; `0016_event_taxonomy_capabilities` adds the independent category/tag capabilities. Migration ordering and compatibility are documented in `EVENTS.md`. |
| Resolved | Lifecycle constraint preceded existing-row lifecycle mapping in the migration definition | Stakeholder confirmed `0005` and `0006` were unapplied; `0005` was corrected directly and the mapping now precedes the constraint. |
| Medium | CRM client expects Events capability codes, but the API disclosure allowlist had omitted them | Corrected in current API source; focused runtime projection coverage remains outstanding |
| Medium | No complete Events-specific authorization-denial audit evidence is present | Confirm against the project audit contract and add proportionate coverage or record an approved exception |
| Medium | EVENTS-MEDIA-001 — Server-side media content validation | **Deferred — remediation pending.** Read-only OWASP source inspection found that upload validation relies on client-declared MIME values. Revisit during final Events Foundation hardening; deferral is not permanent risk acceptance. |
| Medium | EVENTS-MEDIA-002 — Media mutation concurrency and stale revision protection | **Deferred — remediation pending.** Read-only OWASP source inspection found that ordinary media updates/removals lack consistent revision protection and transactional locking. Revisit during final Events Foundation hardening; deferral is not permanent risk acceptance. |
| Medium | EVENTS-REVISION-001 -- General Event optimistic revision protection | **Deferred -- stakeholder-approved scope amendment.** H2A remains an accepted architecture investigation, but Event revision fields, expected-revision contracts, 409 conflicts, CRM rollout and general Event Series revision protection are excluded from this hardening scope. Current row locking and lifecycle validation remain active controls, but they do not provide general stale-form detection. Revisit only under separate implementation authorization; deferral is not permanent risk acceptance. |
| Superseded | Earlier API validation was not clean | The earlier 1,721-test result had 1 failure and 4 errors; final supplied validation later passed 1,735/1,735 |
| Superseded | Earlier CRM validation was incomplete | The earlier build was blocked by `spawn EPERM` and the prior run covered 98/107 files and 761/777 tests; final supplied validation later passed 795/795 with build and diff checks passing |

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

These tests do not provide runtime or PostgreSQL concurrency verification;
execution remains reserved for H5.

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

The following two Medium-severity findings were registered from the read-only
Speaker Management V1 OWASP source inspection. Both are **Deferred — remediation
pending**, targeted for **final Events Foundation hardening**. Runtime
exploitability has not been verified, neither finding has been remediated, and
deferral does not constitute permanent risk acceptance. Each requires separate
implementation authorization before remediation begins.

### EVENTS-MEDIA-001 — Server-side media content validation

**Status:** Deferred — remediation pending.

**Source evidence:**

- `events/services.py:1282-1294` validates the upload using the client-declared
  `uploaded_file.content_type` and derives format/size decisions from it.
- `events/views.py:162-166` serves the stored object using the persisted
  `media.mime_type`.

**Required remediation:**

- Validate file contents server-side and make the resulting media type
  authoritative.
- Reject malformed files, unsupported formats, and content/type mismatches.
- Preserve existing size and supported-format restrictions and compatibility
  with legitimate uploads.
- Review all applicable media upload services for consistent enforcement.
- Add targeted security and regression tests during the authorized hardening
  stage.

### EVENTS-MEDIA-002 — Media mutation concurrency and stale revision protection

**Status:** Deferred — remediation pending.

**Source evidence:**

- `events/services.py:1400-1448` implements ordinary media updates inside a
  transaction but does not establish a consistent expected-revision contract or
  initial lock for the target media row before applying changes.

**Required remediation:**

- Review affected media update, replacement, removal, restoration, and storage
  cleanup services.
- Apply appropriate transactional protection and row locking.
- Add stale-revision detection and controlled conflict responses using existing
  API conventions.
- Protect replacement/removal from unintended concurrent mutations and keep
  storage cleanup consistent with database transaction outcomes.
- Add targeted concurrency and regression tests during the authorized
  hardening stage.

Neither finding changes the requirement that new Speaker operations satisfy the
approved authorization, privacy, transaction, audit, and concurrency controls
when Speaker implementation is separately authorized.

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

No independent Architect, Backend, Frontend, QA, or OWASP specialist sign-off
is present in the available workspace evidence for this implementation snapshot. This
documentation pass is a source-level consistency review, not a substitute for
those reviews or for final hardening.

## Source-level verification register

Added but not executed: focused Pillow validation, client-MIME spoof rejection, dimension limits, opaque storage-key generation, and private-storage fail-closed specifications in `events/test_venue_photos.py`. Static AST parsing and `git diff --check` passed. Tests, migrations, operational databases, S3, scanners, dependency changes, and runtime endpoint probes were intentionally not performed.
