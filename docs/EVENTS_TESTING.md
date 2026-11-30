# Events V1 verification status

Status: **Partially verified; final acceptance remains blocked.** This record separates
source evidence, recorded lightweight validation, unexecuted tests, and review
gaps. No test suite or scanner was executed for this documentation update.

## Evidence register

### Source and implementation review

- API Events implementation baseline: commit `4e10142`.
- CRM Events implementation commits: `e156bbb` and `b39cb3f`.
- API source reviewed: `audit/models.py`, `events/models.py`,
  `events/serializers.py`, `events/views.py`, `events/services.py`,
  `events/urls.py`, `events/admin.py`, migrations `0001`–`0004`,
  `audit.0031`, `staff_access/migrations/0013_events_capabilities.py`, and
  `events/tests.py`.
- CRM source reviewed: `src/app/core/events/`, `src/app/features/events/`,
  `src/app/app.routes.ts`, `src/app/core/auth/staff-access.service.ts`,
  `src/app/core/auth/staff-access.types.ts`, and the CRM shell navigation.
- At review time both repositories had uncommitted Events changes. The API
  worktree changes implementation, tests, audit/migration state, and response
  authorization. The CRM worktree changes the Events client, capability
  projection types, and Events page components; no series route is present in
  the final snapshot.

### Current lightweight validation

The previous Stage 1 handoff records the following commands as executed on 30
November 2026:

- `.venv\Scripts\python.exe manage.py check` — passed.
- `.venv\Scripts\python.exe manage.py makemigrations --check --dry-run --verbosity 1` — passed with no model drift.
- CRM `npm run build` — passed with existing CSS budget warnings.

The current completion pass rechecked the API and CRM changes. Full suites,
browser UAT, operational migrations, and deployment remain outside this stage.

## Test implementation status

Implemented but not executed:

- API legacy participation/provider-reference compatibility and rich-text
  sanitization coverage;
- API annual-series generation idempotency, durable deletion evidence, and
  structured external-media coverage in the current uncommitted test changes;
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

Django and Angular test suites remain unexecuted under the workspace’s deferred
test policy. No OWASP scanner was run and no runtime/browser or staging UAT was
performed.

## Review findings and blockers

| Severity | Finding | Status and follow-up |
| --- | --- | --- |
| Medium | API working tree includes uncommitted authorization, serializer, audit, slug, Admin, media-constraint, test, and migration changes | Source fixes are present, but API owner must review, test, commit, and rerun migration checks before release documentation can be stable |
| Medium | Capability seed is `staff_access.0013_events_capabilities`; prior documentation named `0008` | Corrected in `EVENTS.md`; no remaining documentation discrepancy |
| Medium | CRM client expects Events capability codes, but the API disclosure allowlist had omitted them | Corrected in current API source; focused runtime projection coverage remains outstanding |
| Medium | No Events-specific authorization-denial audit evidence is present | Confirm against the project audit contract and add proportionate coverage or record an approved exception |

The remaining Medium findings are not documentation polish; they require
implementation review and targeted verification before Stage 1 acceptance.

## Access-control checklist status

The Events checklist is recorded in [EVENTS.md](EVENTS.md). Current statuses
are: least-privilege **Implemented**; deny-by-default **Implemented in current
uncommitted source but runtime unverified**; backend authority **Implemented**;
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
is present in the available workspace evidence for this Stage 1 snapshot. This
documentation pass is a source-level consistency review, not a substitute for
those reviews or for final hardening.
