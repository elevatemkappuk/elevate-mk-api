# Events V1 verification status

Status: **Partially verified; final acceptance remains blocked.** This record separates
source evidence, recorded lightweight validation, unexecuted tests, and review
gaps. No test suite or scanner was executed for this documentation update.

## Evidence register

### Source and implementation review

- API Events implementation baseline: commit `cd7da29`.
- CRM Events implementation baseline: commit `3882104` (including the earlier
  Events commits `e156bbb` and `b39cb3f`).
- API source reviewed: `audit/models.py`, `events/models.py`,
  `events/serializers.py`, `events/views.py`, `events/services.py`,
  `events/urls.py`, `events/admin.py`, migrations `0001`–`0004`,
  `audit.0031`, `staff_access/migrations/0013_events_capabilities.py`, and
  `events/tests.py`.
- CRM source reviewed: `src/app/core/events/`, `src/app/features/events/`,
  `src/app/app.routes.ts`, `src/app/core/auth/staff-access.service.ts`,
  `src/app/core/auth/staff-access.types.ts`, and the CRM shell navigation.
- The committed references are API `cd7da29` and CRM `3882104`. Both worktrees
  currently contain uncommitted Events changes. The API working tree modifies
  models, serializers, services, and routing source. The CRM working tree
  modifies Event pages, adds the `/event-series` route, and contains untracked
  series page components. These working-tree changes are source observations
  only and are not accepted baselines.

### Recorded lightweight validation

The previous implementation handoff records the following commands as executed on 30
November 2026. This documentation review did not rerun them:

- `.venv\Scripts\python.exe manage.py check` — passed.
- `.venv\Scripts\python.exe manage.py makemigrations --check --dry-run --verbosity 1` — passed with no model drift.
- CRM `npm run build` — passed with existing CSS budget warnings.

Full suites, browser UAT, operational migrations, and deployment remain
outside this documentation pass.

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

Django and Angular test suites remain unexecuted under the workspace’s deferred
test policy. No OWASP scanner was run and no runtime/browser or staging UAT was
performed.

## Review findings and blockers

| Severity | Finding | Status and follow-up |
| --- | --- | --- |
| High | Current API working tree changes Events routing | The committed route reference remains `cd7da29`, but current HTTP behavior cannot be accepted or runtime-verified until the API owner reconciles and validates the routing changes |
| High | Current CRM working tree changes Event pages and adds untracked series components/routes | The committed CRM reference remains `3882104`; current series/detail behavior is unverified and the working tree is not an accepted build baseline |
| Medium | Capability seed is `staff_access.0013_events_capabilities`; prior documentation named `0008` | Corrected in `EVENTS.md`; no remaining documentation discrepancy |
| Resolved | Lifecycle constraint preceded existing-row lifecycle mapping in the migration definition | Stakeholder confirmed `0005` and `0006` were unapplied; `0005` was corrected directly and the mapping now precedes the constraint. |
| Medium | CRM client expects Events capability codes, but the API disclosure allowlist had omitted them | Corrected in current API source; focused runtime projection coverage remains outstanding |
| Medium | No complete Events-specific authorization-denial audit evidence is present | Confirm against the project audit contract and add proportionate coverage or record an approved exception |

The remaining Medium findings are not documentation polish; they require
implementation review and targeted verification before acceptance.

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
