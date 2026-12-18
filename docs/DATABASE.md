# Elevate MK Database

## H7 current-source reconciliation

The current Events schema includes Event and Event Series lifecycle,
publication/scheduling, venue and VenueSpace references with server-owned
historical snapshots, protected EventMedia, Speaker, SpeakerSkill,
EventSpeaker and EventSeriesSpeaker relationships, audit projections and the
catalogue foundations documented below. Historical snapshots are not rewritten
when reusable Venues change. Soft removal preserves historical identity and
auditability; protected media cleanup and shared-reference safeguards remain
service-owned. The database document records source/schema history separately
from operational migration status and does not claim that a live operational
database was migrated by H7.
Status: Living Documentation
Last Updated: 2026-12-05

## Scope
This document describes the Elevate-owned database/domain structures currently implemented in the Django API codebase.

## People export persistence

People exports use existing `Person`, role, capability, restriction, and audit
tables. No export file, temporary storage, queue, or bulk-operation table was
introduced. Audit action choices `PERSON_EXPORT_GENERATED` and
`PERSON_EXPORT_DENIED` are recorded in unapplied migration
`audit.0026_alter_auditevent_action`; the migration is application-level
contract bookkeeping and does not alter existing table data or constraints.
The preceding `audit.0024_alter_auditevent_action` migration added the prior
privacy-disclosure action. No `audit.0025` migration exists in repository
history; the numbering gap is preserved and `0026` depends directly on `0024`
rather than renumbering historical migrations. Migration application and
runtime export verification remain pending for final GDPR hardening.

## Current Domain Model

## Sponsor Management V1 data model and integrity

The `sponsors` app stores Sponsor identity, lifecycle, agreement, recognition,
branding and fulfilment records. The following is the current source-defined
model contract; it describes database structure and service-enforced rules
separately where appropriate.

- `Sponsor` is an independent individual or organisation identity. Archive and
  restoration are lifecycle operations; historical agreements, obligations,
  documents and recognition evidence are retained.
- `SponsorBranding` stores protected branding references. At most one active
  branding row is allowed per Sponsor; inactive rows remain available to
  authorised historical workflows. Ordinary current-branding access filters
  to active, correctly parent-scoped records and does not substitute current
  branding for missing historical evidence.
- `SponsorshipArrangement` belongs to one Sponsor and targets exactly one
  Event, Event Series or organisation-wide scope. Its persisted workflow state
  is Draft, Confirmed, Terminated or Cancelled; Scheduled, Active and Ended
  are derived from dates and lifecycle state. A revision protects mutable
  aggregate and child mutations.
- `SponsorshipContribution`, `ElevateCommitment` and
  `SponsorshipAgreementDocument` are arrangement-owned child records. Existing
  financial obligations and documents remain historically addressable after
  expiry or closure, subject to the service's authorization and fulfilment
  rules.
- `EventSponsorshipExclusion` records an Event-specific exclusion of an
  inherited Event Series relationship. `EventRecognitionSuppression` records
  source-specific public-recognition hiding without deleting the commercial
  relationship. Neither operation turns an organisation-wide agreement into
  an individual Event sponsorship.
- `HistoricalEventSponsorRecognition` stores one historical Event/Sponsor
  record, while `HistoricalEventSponsorshipSource` stores each independent
  direct or inherited contributing agreement. `EventSponsorRecognitionSnapshot`
  preserves the presentation facts needed for historical resolution, including
  effective and recorded timestamps, Sponsor identity/branding references and
  recognition ordering. Current Sponsor or agreement state is not used as a
  substitute for unavailable historical evidence.

Manual Event completion uses the stored scheduled end where available, or a
validated actual end when no scheduled end exists, as the historical cutoff.
`historical_cutoff_at` and `completed_at` are distinct persisted facts, and
completion does not rewrite the original scheduled `end_at`. Historical
capture and completion are transactional, revision-protected and idempotent;
canonical locking protects concurrent recognition mutations.

Renewal lineage is currently audit-backed rather than a new relational chain.
The source agreement is preserved and a separate Draft is created with
`renewed_from_arrangement_id` metadata, received amount reset to zero and
Private recognition. Projections accept only verified direct links for the
same Sponsor, expose bounded predecessor/successor summaries, and do not infer
lineage from matching names, dates or amounts.

Database constraints cover identity shape, exclusive agreement scope,
non-negative monetary values, received-not-greater-than-agreed amounts,
date ordering, active-branding uniqueness, active-suppression uniqueness and
historical recognition/source uniqueness. Eligibility, authorization,
historical cutoff resolution, privacy and transition rules remain deliberately
service/model validation concerns. Current source and isolated PostgreSQL
regression evidence support the implementation; operational database
migration or production-record verification is not claimed here.
The current Elevate-owned models are:

- `people.Person`
- `accounts.User`
- `memberships.Membership`
- `professional_profiles.Industry`
- `professional_profiles.ProfessionalProfile`
- `skills.Skill`
- `skills.PersonSkill`
- `interests.Interest`
- `interests.PersonInterest`
- `tags.Tag`
- `tags.PersonTag`
- `audit.AuditEvent`
- `external_references.ExternalPersonReference`
- `staff_access.StaffRole`
- `staff_access.StaffRoleAssignment`
- `staff_access.CapabilityDefinition`
- `staff_access.RoleCapabilityDefault`
- `staff_access.StaffCapabilityAssignment`
- `staff_access.StaffCapabilityRestriction`
- `staff_access.CapabilityPolicyState`
- `staff_access.CapabilityProposal`
- `staff_access.CapabilityProposalDecision`
- `staff_access.StaffAdministratorProposal`
- `staff_access.StaffAdministratorProposalDecision`
- `staff_access.StaffInvitation`
- `staff_access.StaffEmailChangeRequest`
- `data_imports.ImportBatch`
- `data_imports.ImportRecord`
- `events.Event`
- `events.EventParticipation`
- `events.EventRegistrationConfig`
- `events.Ticket`
- `events.ExternalEventReference`
- `events.EventCategory`
- `events.EventTag`
- `events.Venue`
- `events.EventSeries`
- `events.EventSeriesExcludedOccurrence`
- `events.EventMedia`
- `events.EventDeletionEvidence`
- `events.EventPublicationSchedule`
- `community.JoinSubmissionReceipt`
- `community.CommunityAccountInvitation`
- `community.CommunityProfile`

## Phase 3B Event registration and ticket foundation

Migration `events.0021_registration_ticket_foundation` is additive and
backward-compatible. `EventRegistrationConfig` is one-to-one with a concrete
Event and stores registration method, policy JSON, capacity, timing, pause and
revision metadata. `EventParticipation` retains its historical status and
`ticket_quantity` fields and gains nullable lifecycle/method foundation fields;
existing rows are not converted. `Ticket` is append-only history with a
database partial unique constraint allowing at most one `is_current` row per
participation, including dynamically suspended tickets. Credential storage
columns are reserved for Phase 3D and do not imply that credentials are yet
generated or retrievable.

Migration `notifications.0007_event_resource_jobs` extends the durable email
job resource shape to participation and ticket rows, adds resource versioning
and deduplication, and preserves exactly-one-resource integrity. No worker or
registration service is activated in Phase 3B. Migration application and
automated tests remain deferred to final hardening.

The schema does not store suspension reasons in a separate ticket table.
“Suspended ticket” is a derived validity result from authoritative identity,
Event, participation and ticket state; `Ticket` remains history plus
current-row integrity only.

## Administrator approval persistence

Migration `staff_access.0010_staff_administrator_proposals` adds the dedicated
`StaffAdministratorProposal` and immutable `StaffAdministratorProposalDecision`
tables. The proposal stores durable foreign keys to the target User, requested
CRM role, proposer, optional approver, resulting assignment and future
invitation reference; it also stores operation, mandatory reason, policy
version, minimal expected target state, expiry and lifecycle timestamps.
Submission fields are immutable and proposal rows are append-only. Lifecycle
constraints prevent terminal proposals from returning to an actionable state,
and indexes support status/expiry and target/status lookups. The migration is
additive, has been validated through isolated test-database migration
execution, and remains unapplied to the persistent database.

## Capability Foundation

Status: Implemented foundation and governance schema; governance migration
execution, baseline capture and focused PostgreSQL tests are verified in an
isolated test database. Production deployment remains unverified.

The privacy capability foundation is additive to the existing operational role
model. It does not replace `StaffRole` or `StaffRoleAssignment`, and it does
not change existing API endpoint authorization.

### Capability tables

- `CapabilityDefinition` stores the 40 current source capability identifiers and
  their descriptions. The ordinary CRM disclosure projection contains 39 codes;
  `PERSON_RESTRICTED_ACCESS` is intentionally excluded as an exceptional backend gate.
  The original six-capability capability-foundation catalogue remains represented by
  its historical baseline event, while later capability additions are separately audited.
  References to definitions use `PROTECT`, and definitions may be deactivated without
  deleting historical references.
- `RoleCapabilityDefault` maps a role to an enabled or disabled capability.
  The `(role, capability)` pair is unique through
  `staff_role_capability_default_unique`; the explicit role-evaluation index is
  `(role, is_enabled)`.
- `StaffCapabilityAssignment` stores individual capability grant history. Its
  states are `ACTIVE`, `SUSPENDED`, and `REVOKED`. Only one active or suspended
  current assignment is permitted for a `(user, capability)` pair; revoked
  rows remain as history.
- `StaffCapabilityRestriction` stores explicit restriction history. Only one
  active restriction is permitted for a `(user, capability)` pair. Removing a
  restriction does not alter the underlying assignment state.

### Field and integrity reference

`CapabilityDefinition` fields are `code` (unique, max 64), `name`,
`description`, `is_active`, `created_at`, and `updated_at`.

`RoleCapabilityDefault` contains `role` and `capability` foreign keys using
`PROTECT`, `is_enabled`, and creation/update timestamps. The `(role,
capability)` pair is unique through `staff_role_capability_default_unique`.

`StaffCapabilityAssignment` contains `user` and `capability` foreign keys
using `PROTECT`, `state`, grant timestamp/actor, suspension timestamp/actor,
revocation timestamp/actor, and creation/update timestamps. Actor references
use `SET_NULL`. Only one `ACTIVE` or `SUSPENDED` row may exist for a `(user,
capability)` pair. Revoked rows remain historical records.

`StaffCapabilityRestriction` contains `user` and `capability` foreign keys
using `PROTECT`, active state, restriction/removal timestamps and actors, and
creation/update timestamps. Actor references use `SET_NULL`. Only one active,
non-removed restriction may exist for a `(user, capability)` pair.

### Implemented capability indexes

The capability migration implements these explicit capability indexes:

| Model | Index name | Indexed fields | Purpose |
| --- | --- | --- | --- |
| `RoleCapabilityDefault` | `staff_role_cap_default_idx` | `(role, is_enabled)` | Role-default evaluation lookup |
| `StaffCapabilityAssignment` | `staff_cap_assignment_idx` | `(user, capability, state)` | User/capability assignment-state lookup |
| `StaffCapabilityAssignment` | `staff_cap_state_cap_idx` | `(state, capability)` | Assignment-state and capability lookup |
| `StaffCapabilityRestriction` | `staff_cap_restriction_idx` | `(user, capability, is_active)` | User/capability restriction-state lookup |

Capability integrity also includes the unique `CapabilityDefinition.code`
field, `staff_role_capability_default_unique`, the conditional
`staff_capability_one_current_assignment` constraint, and the conditional
`staff_capability_one_active_restriction` constraint. These are documented as
constraints rather than additional explicit `Meta.indexes`.

The schema is introduced by `staff_access.0006_capability_foundation`, which
depends on `staff_access.0005_staff_email_delivery`. Its seed reverse
operation is intentionally a no-op, but reversing the schema operations would
drop the four capability tables and their rows. The migration must therefore
not be reversed in production as a routine rollback. Recovery requires an
approved backup or export, explicit data-preservation review, and a
forward-compatible recovery plan.
Canonical capability seed data and the approved initial role defaults are
created by that migration. No privacy governance mutation API or Django Admin
surface is introduced in this foundation; such mutations remain deferred until the
approved governance workflow and mandatory audit handling are implemented.

The audit action `PRIVACY_SUPERUSER_BYPASS` is added by
`audit.0020_alter_auditevent_action`. The audit migration preserves the
existing action choices and appends the new action.

The generated `audit.0024_alter_auditevent_action` migration appends
`PRIVACY_PERSON_DISCLOSED` for deliberate protected Person detail and overview
disclosures. It changes the action-choice metadata only; it creates no table,
index or data rows and has not been applied. Disclosure events reuse the
existing `AuditEventSubject` association and privacy audit service. Applying
the migration and runtime verification remain deferred to final GDPR hardening.

The capability-and-audit extension extends the catalogue through
`staff_access.0008_legal_hold_admin`, which depends on both
`staff_access.0007_capability_governance` and
`audit.0022_auditeventsubject_legalhold_legalholdreleaserequest_and_more`.
The audit migration creates normalized subjects and legal-hold structures;
its subject backfill verifies Person existence in batches, skips missing,
malformed, dangling, or ambiguous references, and logs only aggregate
unresolved counts. The staff migration atomically creates or confirms
`LEGAL_HOLD_ADMIN`, advances `CapabilityPolicyState.version`, and records one
`CAPABILITY_CATALOG_EXTENDED` event with `MIGRATION` provenance. It preserves
the original six-capability baseline, existing defaults, assignments,
restrictions, and history; it creates no role default for the new capability.

`AuditEventSubject` is a normalized, protected Person association. Valid
historical references are backfilled; unresolved references remain on the
original event without an invented Person and are excluded from retention
eligibility. The backfill is transactional with the migration and does not
access external services or write personal data to logs.

### Capability governance persistence

Status: **Historical intermediate status; superseded by the authoritative final
validation status below.** The corrected governance models and migrations were
present in the working tree. The intermediate capability-foundation and
CRM-admin concurrency subsets passed, while the intermediate governance suite
had one baseline-fixture failure; the expanded individual-state baseline and
revised superuser behavior were subsequently verified by the final isolated
run.

`CapabilityPolicyState` is a singleton policy baseline with a unique,
non-editable `singleton_key` fixed to `1`, unique `key` fixed to
`capability-governance`, `version`, `updated_at`, non-editable
`baseline_captured_at`, non-editable `baseline_snapshot`, optional `updated_by`,
and a free-form `reason`. The source defines
`staff_cap_policy_singleton_key` and `staff_cap_policy_singleton_name` check
constraints. `baseline_snapshot` is a JSON snapshot of the role-capability
defaults and existing individual assignments and restrictions present when the
baseline is captured.

`CapabilityProposal` stores a unique public UUID, operation, status, optional
role or target user, capability, proposer, reason, policy version, expected
target-state JSON snapshot, expiry, resolution metadata, and a controlled
recovery flag. Operations are `ROLE_DEFAULT_ENABLE`,
`ROLE_DEFAULT_DISABLE`, `INDIVIDUAL_GRANT`, `INDIVIDUAL_RESTORE`,
`INDIVIDUAL_SUSPEND`, `INDIVIDUAL_REVOKE`, `INDIVIDUAL_RESTRICT`, and
`INDIVIDUAL_UNRESTRICT`. Statuses are `PENDING`, `APPROVED`, `REJECTED`,
`CANCELLED`, `EXPIRED`, and `INVALIDATED`.

The source defines these proposal constraints:

- `staff_cap_proposal_target_shape` requires role-default operations to have a
  role and no target user, and individual operations to have a target user and
  no role;
- `staff_cap_proposal_resolution_state` requires pending proposals to have no
  resolution timestamp and terminal proposals to have one;
- `staff_cap_proposal_expiry_after_creation` requires expiry after creation;
- `staff_cap_one_pending_role_proposal` permits one pending role/capability
  role-default proposal;
- `staff_cap_one_pending_user_proposal` permits one pending user/capability
  individual proposal.

The explicit proposal indexes are `staff_cap_prop_status_exp_idx`
(`status`, `expires_at`), `staff_cap_prop_user_idx` (`target_user`,
`capability`, `status`), and `staff_cap_prop_role_idx` (`role`, `capability`,
`status`).

`CapabilityProposalDecision` is a protected one-to-one relation to a proposal.
It stores outcome (`APPROVED`, `REJECTED`, `CANCELLED`, `EXPIRED`, or
`INVALIDATED`), deciding actor, reason, policy version, and creation timestamp.
The model rejects updates to an existing decision, preserving decision
immutability in source.

`staff_access.0007_capability_governance` depends on
`staff_access.0006_capability_foundation` and `audit.0021_alter_auditevent_action`.
It creates the three governance tables, applies the listed constraints and
indexes, and seeds the singleton policy baseline at version `1`, including
`baseline_captured_at` and `baseline_snapshot` from the existing
`RoleCapabilityDefault`, `StaffCapabilityAssignment`, and
`StaffCapabilityRestriction` rows. Individual snapshots preserve internal row
and actor identifiers, states, timestamps, and capability codes without
copying email addresses or other person attributes. The seed also records the
`CAPABILITY_POLICY_BASELINED` audit event with source metadata and policy
version; its reverse is a no-op. `audit.0021_alter_auditevent_action` depends on
`audit.0020_alter_auditevent_action` and adds the governance audit action
choices, including proposal lifecycle, permission mutation, assignment
suspension/restoration, emergency suspend/revoke/restrict, and controlled
recovery approval, and policy-baseline capture actions.

**Historical intermediate note (superseded):** earlier migration and seed
details were verified during isolated PostgreSQL test-database creation, while
the expanded baseline correction then required a focused rerun. Production and
staging execution remain unverified.

### Local validation evidence

Target: local PostgreSQL at `localhost:5432`, database `elevate`. No
credentials or personal data are recorded here.

The following recorded evidence includes the previously implemented capability
foundation and the capability-foundation governance verification. It does not verify
production, staging, deployment or cross-repository runtime behavior.

- **Source-inspected:** capability models and migration definitions were
  inspected in `staff_access/models.py` and
  `staff_access/migrations/0006_capability_foundation.py`.
- **Source-inspected governance:** corrected governance models, service, and
  migrations were inspected in `staff_access/models.py`,
  `staff_access/governance.py`, `staff_access/migrations/0007_capability_governance.py`,
  and `audit/migrations/0021_alter_auditevent_action.py`.
- **Backup-verified:** a local database backup was created and verified
  locally before validation. The backup artifact is not retained in this
  documentation.
- **Migration-validated:** isolated PostgreSQL test database creation applied
  the complete migration graph, including `audit.0021` and
  `staff_access.0007`, without unexpected operations or migration errors.
- **Historical capability-foundation data validation:** the isolated foundation database
  contained exactly six baseline capability definitions and the approved
  role-default matrix. The current capability-and-audit catalogue contains seven
  definitions; its extension and policy-version audit evidence are verified by
  the current focused migration tests.
- **Verified:** `manage.py check --fail-level ERROR` passed, and
  `manage.py makemigrations --check --dry-run` reported `No changes detected`.
- **Test-executed / Verified locally:**
  `staff_access.tests.CapabilityFoundationTests --keepdb` ran 13 tests in
  34.658 seconds and returned `OK` against the local PostgreSQL test database;
  the local test database was preserved.
- **Deployment-unverified:** production, staging, deployment behavior, and
  live migration safety remain unverified.
- **Stage 2A local migration verification:** the authorized local PostgreSQL
  database was confirmed as `elevate` on `localhost:5432`; the approved
  catalogue migrations were applied successfully after a verified local
  backup. No staging or production database was accessed.
- **Historical runtime evidence (superseded):** the final 21-test governance suite passed in
  166.170 seconds; the combined focused run of governance, capability
  foundation, and final CRM-admin concurrency tests passed 35 tests in
  146.862 seconds. This covered baseline initialization, constraints,
  transactional audit rollback, proposal lifecycle, concurrency and the
  documented authorization boundaries.

## Final capability-foundation validation status (authoritative)

This status supersedes earlier intermediate 21-test and 35-test evidence and
the incomplete intermediate run.
Synthetic pre-`0007` migration verification and the final isolated focused run
passed. The final run passed 41/41 tests across governance, capability
foundation, and CRM-admin concurrency coverage. Production deployment and
operational database migrations remain unapplied and unverified.

## Historical Import Staging

Historical migration is a durable, staged subsystem with a staff-facing batch lifecycle:

```text
Historical source -> ImportBatch -> ImportRecord staging -> normalization
-> identity resolution -> staff review where needed -> explicit commit -> authoritative CRM
```

- `raw_data` preserves source evidence; `normalized_data` is a separate future-adapter projection
- staging does not create or modify `Person`, `Membership`, or other authoritative CRM data
- batch statuses are `PROCESSING`, `STAGED`, `READY_FOR_REVIEW`, `READY_FOR_IMPORT`, `IMPORTED`, and `FAILED`
- identity analysis is internal processing, not a staff-actionable resting state
- `STAGED` means source records were parsed and normalized but identity analysis has not completed; Eventbrite uploads use this explicit inspection state
- `READY_FOR_REVIEW` means unresolved identity decisions need CRM_ADMIN action
- `READY_FOR_IMPORT` means all identity decisions are resolved and the batch is eligible for the future authoritative import operation
- `IMPORTED` is reserved for the future terminal success state after that authoritative import operation completes
- matching, review decisions, and the future authoritative import are separate responsibilities
- future operational API/UI access will require `CRM_ADMIN`; Django Admin remains technical administration
- future commit actions, rather than staging, will explicitly write relevant audit history

Membership Form ingestion currently stops after normalization and identity analysis:

```text
Membership workbook -> MembershipForm adapter -> raw row preservation
-> normalization and validation -> ImportRecord staging -> STOP
```

- `source_timestamp` is preserved but is not applied to `Membership.joined_at`
- Industry remains source text and is not resolved to the CRM Industry taxonomy
- staging does not create or update `Person` or `Membership`
- batches with unresolved identity decisions finish `READY_FOR_REVIEW`; all others finish `READY_FOR_IMPORT`
- repeated file ingestion deliberately creates a new batch

Identity analysis now classifies staged rows without committing CRM changes:

```text
PROCESSING ImportBatch / STAGED ImportRecord -> identity analyzer
  -> unique exact email without contradiction: AUTO_MATCH
  -> ambiguous or contradictory strong evidence: REVIEW_REQUIRED
  -> no strong candidate: NO_MATCH
```

- names alone never produce candidates; mobile-only candidates require review in V1
- job title, industry, location, age, gender, and LinkedIn drift are not identity contradictions
- analysis does not mutate Person, Membership, or ProfessionalProfile
- CRM_ADMIN reconciliation transitions a batch from `READY_FOR_REVIEW` to `READY_FOR_IMPORT` only after the final required identity decision
- no current API endpoint transitions a batch to `IMPORTED`; the backend-only authoritative import service does so only after a successful whole-batch import

### Authoritative Membership Form Import Service

The backend-only Membership Form import service is the first authoritative historical import operation. It accepts only a `READY_FOR_IMPORT` Membership Form batch and performs one whole-batch transaction under an `ImportBatch` row lock.

- `AUTO_MATCH` and `STAFF_MATCH` reuse the resolved Person; only missing Person and ProfessionalProfile values are filled, and current nonblank CRM values are never overwritten.
- `NO_MATCH` and `STAFF_CREATE_NEW` create a normal `BUSINESS` Person from normalized canonical data.
- a new Membership is `ACTIVE`, uses `membership_source=MEMBERSHIP_FORM` to record its Membership Form business origin, and uses the source submission timestamp as `joined_at`. `ImportRecord` remains the authoritative provenance for the specific historical batch and row.
- an existing `ACTIVE` Membership is reused unchanged; an existing `FORMER` Membership blocks the entire batch and is never reactivated.
- active Industry definitions are matched safely by exact name or canonical slug. Unmapped spreadsheet industry text neither creates an Industry nor blocks the batch.
- `INVALID` ImportRecords remain invalid and are marked with the existing `SKIPPED` outcome without CRM mutation.
- successful valid records become `COMMITTED` with their final Person, outcome, and timestamp; the batch transitions `READY_FOR_IMPORT` to `IMPORTED` only after every record succeeds.
- existing audit actions record Person, Membership, and ProfessionalProfile mutation with identifier-only import provenance; `IMPORT_BATCH_IMPORTED` records batch completion.
- the service is idempotent by batch status: an `IMPORTED` batch is not importable again.

### Authoritative Eventbrite Import Service

The Eventbrite importer accepts only a fully reconciled `READY_FOR_IMPORT` Eventbrite batch and uses the same whole-batch transaction, row-locking, create-new collision revalidation, and Person fill-missing policy as the Membership Form importer.

- matched buyers reuse their resolved BUSINESS Person; create-new buyers create a BUSINESS Person. Existing nonblank Person fields are not overwritten.
- Eventbrite imports never create, change, reactivate, end, or otherwise inspect Membership lifecycle as an eligibility condition.
- Eventbrite Event ID creates or reuses one provider-neutral `Event` through `ExternalEventReference(provider="EVENTBRITE", reference_type="EVENT")`. Event names are not identity, and existing Event fields are only filled when blank.
- each buyer produces at most one `EventParticipation` for an Event. New rows are `REGISTERED`; existing `REGISTERED`, `ATTENDED`, and `CANCELLED` rows are retained unchanged.
- ticket quantity and Order ID are source provenance only. They neither create additional participations nor create an `ExternalEventReference` with `reference_type="PARTICIPATION"`.
- successful valid records are committed and invalid rows are marked skipped. The batch becomes `IMPORTED` only after the complete transaction succeeds; the existing `IMPORT_BATCH_IMPORTED` audit action records safe aggregate counts without source PII, order, payment, or workbook data.

## Events Domain

Status: **Implemented / source-inspected; runtime behavior and automated tests unverified.** The current Events model definitions are in `events/models.py`. The schema changes are additive and preserve existing records and compatibility fields. See [Events V1](EVENTS.md) for API behavior, access controls, limitations, and recorded verification status.

The current Events app contains these models:

Phase 2.2 adds the following additive governance fields through
`events.0019_consumer_content_governance`: `Event.public_promotion_enabled`
(default `False`), `Event.promotional_summary` (blank, maximum 500
characters), `Event.promotional_cover_media` (nullable protected relation to an
EventMedia cover), and `Speaker.consumer_visibility_enabled` (default
`False`). Existing rows remain private/unapproved. The cover relation is
validated by the domain service for same-Event ownership, active cover-image
status and eligible media access mode; it does not create a consumer media
delivery path. Migration application and rollback have not been performed.
Rollback must first withdraw governance state and verify no later consumer
projection depends on these fields before reversing the additive schema change.

Phase 2.3 discovery uses existing Event fields, relationships and query
indexes; it adds no Next Event designation or database field. Consumer
discovery filters and a request-time Next Event selector are implemented in
the current API worktree without a schema change. Migration application and
runtime/query verification remain unverified.

- `Event`: provider-neutral event content, time and timezone, optional series/category/venue, tags, online joining information, visibility, lifecycle/publication state, and actor/timestamps. It has an optional protected `EventSeries`, `EventCategory`, and `Venue` relation, plus many-to-many `EventTag`.
- `EventParticipation`: protected many-to-one links to `Event` and `people.Person`; one participation per Person/Event. Status defaults to `REGISTERED`; ticket quantity and registration time are optional.
- `ExternalEventReference`: external provider identity and optional `data_imports.ImportRecord` provenance, linked to an Event and optionally a participation. Its provider/type/external ID tuple is unique; `EVENT` references must have no participation and `PARTICIPATION` references must have one.
- `EventCategory` and `EventTag`: unique-slug lookup taxonomies with backend-maintained normalized names, database uniqueness, active state and timestamps. Events and series may reference one category and multiple tags; taxonomy rows are lifecycle-managed rather than permanently deleted.
- `Venue`: primary aggregate with structured address, paired optional latitude/longitude, website, parking, capacity, lifecycle state, general accessibility/directions, and protected restricted-arrival/internal notes. Permanent deletion is prohibited; `is_active` remains a compatibility representation of ACTIVE versus INACTIVE/ARCHIVED. Event and series retain server-managed historical `venue_snapshot` JSON values.
- `VenueSpace`: optional room/hall/subdivision owned by a Venue. It has independent capacity and lifecycle state and inherits the parent Venue geography by relationship rather than duplicating address/coordinates. Permanent deletion is prohibited.
- `FacilityCategory`: configurable protected category catalogue with immutable UUID, normalized name, optional description, active lifecycle, display order and timestamps. Normalized names are unique across active and inactive rows.
- `LayoutType`: protected central layout catalogue with immutable UUID, backend-owned slug, normalized name, description, allowlisted icon identifier, active lifecycle, display order and timestamps.
- `VenueLayoutCapacity` and `VenueSpaceLayoutCapacity`: positive capacities linked to required `LayoutType` rows with unique `(venue, layout_type)` or `(space, layout_type)` pairs. Assignments retain capacity and use soft removal through `is_active`; `all_objects` is available for controlled discovery.
- `VenueHireRate` and `VenueSpaceHireRate`: independently maintained rates with currency, unit, charging basis (`FIXED`, `STARTING_FROM`, `FREE`, or `QUOTE_REQUIRED`), optional amount, conditions, and VAT notes; protected ownership and unique owner/name/unit tuples apply. Currency codes are normalized to uppercase and validated against the application-owned ISO 4217 alphabetic registry in `events/currency.py`, based on the ISO 4217 Maintenance Agency (SIX Group) code list. `GBP` remains the default; the registry requires review when the standard is amended.
- `FacilityDefinition`, `VenueFacility`, and `VenueSpaceFacility`: reusable facility definitions and independent Venue/Space assignments with protected references and unique owner/facility pairs. Facility definitions retain their existing primary keys and now use an optional protected `FacilityCategory` relationship plus a backend-normalized name key.
- `VenueContact`, `VenuePhoto`, and `VenueSpacePhoto`: parent-owned contacts and storage-object photo metadata with protected ownership. Venue and Space photos support at most one active cover each. Photo upload/replacement/delivery is documented in the current API contract.
- `EventSeries`: reusable occurrence definition with category/tags/venue, optional protected `venue_space`, controlled `location_source`/`location_details` editor fields, server-managed historical snapshots, recurrence JSON, timezone, finite or rolling generation bounds, format, visibility, and actor/timestamps. Generated Events copy the series location foundation while preserving historical snapshots.
- `Event`: retains `location_name`, `venue`, and server-managed `venue_snapshot`; adds nullable protected `venue_space`, controlled `location_source`, and validated `location_details`. Compatibility readers and serializers expose only allowlisted general details; restricted arrival instructions remain capability-gated.
- `EventSeriesExcludedOccurrence`: series-owned excluded occurrence key and optional reason; unique per `(series, occurrence_key)`.
- `EventMedia`: media owned by exactly one Event or EventSeries, optionally linked to a protected source-media row for occurrence copies. It stores upload or external-video metadata, presentation/access fields, a server-managed monotonic revision for stale-mutation protection, and uploader/timestamps.
- `EventDeletionEvidence`: durable deletion evidence containing unique Event public ID, name, actor reference, confirmation text, eligibility data, and deletion time; it retains a snapshot rather than a foreign key to the deleted Event.
- `EventPublicationSchedule`: Event-owned publish/unpublish action, execution time, status, unique idempotency key, attempts, processing result fields, and timestamps.

Key relational and database integrity rules defined by the models/migrations:

- Event end time, when present, must follow its start time. A generated occurrence key is unique within a non-null series.
- Participation is unique on `(event, person)`; a supplied ticket quantity must be positive. Both Event and Person foreign keys use `PROTECT`.
- External references are unique on `(provider, reference_type, external_id)` and have indexes by Event/type and participation/type. Event and participation references use protected relations; optional ImportRecord provenance also uses `PROTECT`.
- Event public ID and slug, series public ID, category slug, and tag slug are unique.
- `events.0011_event_taxonomy_foundation` adds normalized-name backfill, non-empty and uniqueness constraints, active/name indexes, and deterministic starter data (ten categories and fifteen tags). It fails before constraint creation when existing rows collide after normalization, preserves unrelated rows, and records idempotent migration provenance. `staff_access.0016_event_taxonomy_capabilities` follows the catalogue capability migration and seeds the independent category/tag management capabilities for `CRM_ADMIN`.
- Event media must have exactly one owner; covers must be uploaded images; source metadata must match upload or external-video mode. Conditional uniqueness permits at most one active cover for each Event and each series. Event/series ownership cascades media deletion; copied source media is protected.
- Publication schedule idempotency keys are unique and `(status, execute_at)` is indexed for due-work lookup. Schedule rows cascade with their Event.
- Series excluded-occurrence rows cascade with their series and are unique by series/key.
- Venue/Space lifecycle checks keep the compatibility `is_active` flag aligned with ACTIVE versus INACTIVE/ARCHIVED. Coordinates are all-null or both present; capacities are null or positive; active Venue contacts have at most one primary contact per Venue. Venue/Space ownership and all location-management references use `PROTECT`.
- Event/Series Space assignments are validated so the Space belongs to the selected Venue. Existing venue snapshots and legacy location fields are not backfilled or rewritten.
- Catalogue names use Unicode NFKC normalization, case folding and removal of non-letter/non-number formatting characters. This treats capitalization, surrounding/repeated whitespace and common formatting such as `Wi-Fi`/`wifi` as equivalent. Empty normalized names are rejected and database uniqueness covers active and inactive rows. The strategy can intentionally collide semantically different punctuation-only variants, which require manual naming resolution.
- Facility categories, facilities and layout types use non-destructive model/queryset deletion safeguards. Layout assignments are soft-removed and remain uniquely identified by parent plus layout type, including inactive rows. Historical assignment access is provided through a non-deleting all-rows manager, so queryset deletion cannot bypass the safeguard. Catalogue and assignment lifecycles remain independent.
- Venue coordinates, website, parking, lifecycle, and Space identity are general Events-read metadata under the approved current staff-wide catalog. Restricted arrival instructions, internal notes, contacts, rates, facilities, storage keys, and photo metadata remain outside ordinary projections. New assignments, publication, scheduling, and occurrence generation reject inactive Spaces; historical references are retained.

### Catalogue foundation migration 0009

**Implemented / applied and verified on the authorized local development
database; not applied to staging or production.**
Migration `events.0009_catalogue_foundation` depends on
`events.0008_stage5_venue_photo_security_and_ordering` and:

- creates `FacilityCategory` and `LayoutType`;
- adds normalized facility-name and category relationship fields;
- verifies both legacy layout-capacity tables are empty before removing `layout_code`;
- replaces layout text storage with protected `LayoutType` relationships;
- adds soft-removal state to layout assignments;
- adds normalized uniqueness, ordering indexes and non-empty constraints;
- seeds four categories, 23 facilities and nine layout types only when missing.

The migration uses historical models and does not fabricate audit actors or
events. It preserves existing facilities and free-text categories when a safe
conversion is possible; normalized facility-name conflicts or non-empty layout
tables abort the transaction. The migration is intentionally irreversible:
because it removes legacy layout columns and changes the category
representation, Django refuses to reverse it before any schema rollback can
occur. Recovery requires a verified pre-application backup and an explicitly
approved recovery plan; it must not be treated as a routine rollback. The
migration is atomic under Django's migration executor (and the supported
PostgreSQL deployment), so a failed layout precondition or category conflict
rolls back the schema and data work performed by this migration.
Existing API `layout_code` payloads are compatibility readers/writers backed by the
central `LayoutType.slug`; only active layout types/categories can be selected
for new writes, while existing assignments and inactive catalogue rows remain
readable. Catalogue services and assignment workflows are implemented in the
Events API; the CRM catalogue interface remains a downstream dependency.

Migration `events.0010_catalogue_initialization_audit` records one idempotent
actorless system event after the foundation migration, using actual execution
time and resulting row counts. It does not fabricate a staff actor or historical
user action.

Stage 2A verification confirmed the local preflight conditions before execution:
both legacy layout-capacity tables were empty, facility and assignment tables
contained no rows, and no normalized facility-name/category or assignment-pair
conflicts existed. A secure local PostgreSQL custom-format backup was created
and verified readable before migration execution. The four approved migrations
completed successfully, and the post-migration catalogue contains four active
categories, 23 active facility definitions and nine active layout types. The
initialization audit event has no actor, uses the actual migration timestamp,
and exists exactly once. No automated tests were executed.

### Operational database impact

**Implemented / source-inspected; migration application, runtime checks, and
automated tests remain unverified.** The operational changes extend the existing Venue/Space
domain additively. Space arrival/accessibility/internal-note fields, rate
charging-basis fields, facility categories, and active-cover flags are
nullable or defaulted where required for existing rows. Rate shape constraints
prevent invalid amount/basis combinations; active cover uniqueness is scoped to
each Venue or Space. No existing Event, Series, Venue, Space, or snapshot row
is deleted or rewritten, and Event deletion policy is unchanged.

Service-level invariants include parent-scoped Space ownership, active-parent
requirements for reactivation and new Event/Series assignment, capacity
reduction checks against layouts and child Spaces, reasoned lifecycle changes,
and protected-field projections. Venue and Space deletion remains prohibited.

### Migration integrity closure

The lifecycle ordering defect was corrected after stakeholder confirmation that
the relevant migrations have not been applied to any database. The lifecycle
field is introduced, existing `is_active` values are deterministically mapped,
and the Venue lifecycle consistency constraint is then applied. The correction
does not alter IDs, relationships, snapshots, timestamps, Eventbrite
provenance, or operational history. Migration `0006` remains additive and
continues to depend on `0005`. Rollback remains unverified and requires the
normal backup/recovery approval gate.

The models also validate IANA timezones, online joining information, finite/rolling series bounds and supported recurrence frequencies/intervals, and media source requirements in model/serializer code. These validation rules are not all database constraints.

The API source exposes CRM-session, capability-controlled Event routes and the
source-inspected anonymous/Community-session/Mobile-JWT consumer list, detail
and Next Event routes; see [API](API.md) and [Events V1](EVENTS.md). Community
and Mobile client integration remains absent from the inspected frontend
sources. EventParticipation remains separate from Membership lifecycle.

```text
External source -> ExternalEventReference -> Event
                                      `-> EventParticipation -> Person
EventSeries -> generated Event
Event or EventSeries -> EventMedia
```

- External identity is typed as `EVENT` or `PARTICIPATION`; provider IDs are not stored on the core Event or participation records.
- `EventParticipation` represents one Person/Event relationship and is distinct from Membership. The Eventbrite historical importer behavior and provenance rules are documented in [Historical Import Staging](historical-imports-backend.md).
- The schema supports Event Series and media ownership. It does not establish public or consumer access merely because Event visibility/access-mode fields exist; those workflows remain subject to their implemented API and delivery boundaries.

### Events migration history

The current model declarations are **source-inspected**. Existing records, compatibility fields, and historical snapshots remain preserved.

### Venue and Event location database impact

**Implemented / source-inspected; migration application, runtime and test verification unverified.**

- Schema changes are additive: they create the new Venue/Space domain tables and add nullable Event/Series location fields, so existing rows remain valid.
- Existing `Venue.is_active`, Event/Series `venue`, `location_name`, and `venue_snapshot` values are preserved. The data operation only maps the compatibility boolean to the new lifecycle state; it does not archive, delete, refresh, or rewrite snapshots.
- `location_source` and `location_details` accept only the controlled editor vocabulary through the existing location service validation. `venue_snapshot` remains server-managed and client writes are rejected. Responses project allowlisted general details; restricted arrival instructions, contacts, internal notes, rates, facilities, and photo metadata are not exposed without their applicable capability.
- Venue and Space deletion is blocked at model and existing Admin boundaries; related objects use protected foreign keys. Event deletion behavior is unchanged.

### Prerequisite database impact

**Implemented / source-inspected; runtime and migration verification unverified.**

- No tables, columns, indexes, constraints, or data migrations were added by
  prerequisite hardening.
- Existing `Venue`, `Event.venue`, `EventSeries.venue`, `location_name`, and
  `venue_snapshot` storage remain compatible and are not rewritten.
- Existing Venue rows retain their `is_active` representation. New or changed
  assignments are service-validated against active Venues; historical
  references may remain after a Venue becomes inactive.
- API snapshot projection filters unknown legacy JSON keys at response time;
  it does not backfill, redact, reclassify, or rewrite stored JSON.
- Audit safeguards affect newly created audit payloads only. Historical
  `AuditEvent` rows are append-only and were not rewritten.

## Community Domain

The Community domain owns the durable state created by native Community onboarding and account activation. It extends the authoritative `people.Person` record without moving identity, membership, or authentication ownership into the Community app.

```text
Person 1 ---- 0..1 CommunityProfile
Person 1 ---- 0..* CommunityAccountInvitation
```

- `JoinSubmissionReceipt` stores only idempotency key hash, canonical request digest, outcome, and timestamps; raw submission PII is not persisted there.
- `CommunityAccountInvitation` stores the activation lifecycle for a Person. Only the token hash is persisted; raw activation tokens are never stored.
- A Person may have at most one current, non-used, non-revoked, non-superseded invitation.
- `CommunityProfile` is the Community-owned presentation/onboarding extension of a Person and is created at most once per Person.
- `person_preexisted_community` records whether the Person already existed when the Community profile was established. It is not user-editable.
- A pre-existing Community profile requires review until `review_acknowledged_at` is recorded; a newly created profile does not.
- `CommunityProfile.bio` is optional plain text with a maximum length of 400 characters.

## Model: `community.JoinSubmissionReceipt`
Database table: `community_joinsubmissionreceipt`

Purpose:
- Provides durable idempotency protection for anonymous Community join submissions without retaining raw request data.

### Fields
| Field | Type | Null / Blank | Default / Automatic | Notes |
| --- | --- | --- | --- | --- |
| `id` | `BigAutoField` | not null | auto-created primary key | Django default primary key |
| `key_hash` | `CharField(max_length=64)` | not null | none | Unique one-way hash of the client idempotency key |
| `request_digest` | `CharField(max_length=64)` | not null | none | Digest of canonical validated submission data |
| `status` | `CharField(max_length=20)` | not null | none | Currently `ACCEPTED` |
| `created_at` | `DateTimeField` | not null | `auto_now_add=True` | Set automatically on create |
| `updated_at` | `DateTimeField` | not null | `auto_now=True` | Updated automatically on save |

### Constraints and Behavior

- `key_hash` is unique.
- Rows are ordered newest first by `created_at`, then `id`.
- The table contains no submitted name, email, mobile, location, job, consent, or other raw PII.
- Reuse of a key with the same canonical digest replays safely; reuse with a different digest is rejected.

## Model: `community.CommunityAccountInvitation`
Database table: `community_communityaccountinvitation`

Purpose:
- Represents the durable invitation and activation lifecycle for one Community account associated with a Person.

### Fields
| Field | Type | Null / Blank | Default / Automatic | Notes |
| --- | --- | --- | --- | --- |
| `id` | `BigAutoField` | not null | auto-created primary key | Django default primary key |
| `public_id` | `UUIDField` | not null | `uuid.uuid4` | Public invitation identifier; unique and immutable |
| `person` | `ForeignKey(people.Person)` | not null | none | Required Person; `PROTECT` on delete |
| `intended_email` | `EmailField` | not null | none | Email intended for activation delivery |
| `token_hash` | `CharField(max_length=64)` | null, blank | none | One-way activation token hash; raw token is not stored |
| `created_at` | `DateTimeField` | not null | `auto_now_add=True` | Invitation creation time |
| `expires_at` | `DateTimeField` | not null | none | Invitation expiry time |
| `used_at` | `DateTimeField` | null, blank | none | Set when activation succeeds |
| `revoked_at` | `DateTimeField` | null, blank | none | Set when invitation is revoked |
| `superseded_at` | `DateTimeField` | null, blank | none | Set when replaced by a later invitation |
| `updated_at` | `DateTimeField` | not null | `auto_now=True` | Updated automatically on save |

### Constraints and Behavior

- `public_id` is unique.
- Default ordering is newest first by `created_at`, then `id`.
- Indexes support token-hash lookup and Person/lifecycle-state lookup.
- A conditional unique constraint permits only one current invitation per Person where `used_at`, `revoked_at`, and `superseded_at` are all null.
- `is_current` requires all three lifecycle timestamps to be null.
- `is_usable` additionally requires a stored token hash and an expiry later than the current time.
- Invitation activation does not restore archived Persons or reactivate former Memberships.

## Model: `community.CommunityEmailChangeRequest`

Database table: `community_communityemailchangerequest`

Purpose:
- Stores the request-only lifecycle for an authenticated member's verified
  email change. It does not itself change either canonical email field.

### Fields
| Field | Type | Null / Blank | Default / Automatic | Notes |
| --- | --- | --- | --- | --- |
| `id` | `BigAutoField` | not null | auto-created primary key | Internal row identity |
| `public_id` | `UUIDField` | not null | `uuid.uuid4` | Public verification-request identifier; unique and immutable |
| `person` | `ForeignKey(people.Person)` | not null | none | Canonical Person; `PROTECT` |
| `user` | `ForeignKey(accounts.User)` | not null | none | Authenticated Community owner; `PROTECT` |
| `previous_email` | `EmailField` | not null | none | Normalized email at request time |
| `requested_email` | `EmailField` | not null | none | Normalized proposed new email |
| `token_hash` | `CharField(max_length=64)` | null, blank | none | SHA-256 hash; raw token is never persisted |
| `created_at` / `updated_at` | `DateTimeField` | not null | automatic | Lifecycle timestamps |
| `expires_at` | `DateTimeField` | not null | none | Default 60-minute validity |
| `used_at` | `DateTimeField` | null, blank | none | Reserved for later completion flow |
| `revoked_at` | `DateTimeField` | null, blank | none | Lifecycle invalidation marker |
| `superseded_at` | `DateTimeField` | null, blank | none | Set when a later request replaces it |

### Constraints and behavior

- A conditional unique constraint permits one current request per Person while
  `used_at`, `revoked_at`, and `superseded_at` are null.
- `token_hash` is indexed; raw verification tokens and complete URLs are not
  stored in the request or audit metadata.
- Durable `notifications.TransactionalEmailJob` rows reference the request;
  one request may have its verification-delivery job and, after completion,
  its old-email security-notification job. Each job still requires exactly one
  of an activation invitation or email-change request.
- A5.1 creates the request without changing canonical emails. A5.2 completion
  atomically updates both canonical email fields, marks `used_at`, and queues
  the migration/security work.

### A5.2 completion invariants

- The verification endpoint performs the final snapshot, eligibility, collision,
  and advisory-lock checks inside one transaction.
- `used_at` is written only with the canonical identity update. A used request
  cannot be completed again.
- The migration job stores immutable previous/requested email snapshots;
  notification jobs store no token or URL.

## Model: `community.CommunityProfile`
Database table: `community_communityprofile`

Purpose:
- Stores Community-owned presentation and onboarding state for a Person.

### Fields
| Field | Type | Null / Blank | Default / Automatic | Notes |
| --- | --- | --- | --- | --- |
| `id` | `BigAutoField` | not null | auto-created primary key | Django default primary key |
| `person` | `OneToOneField(people.Person)` | not null | none | Required Person; `PROTECT` on delete |
| `asset_namespace_id` | `UUIDField` | not null | random UUID; unique; immutable | Stable non-PII storage namespace for Community profile-owned assets; not an authentication identifier |
| `directory_id` | `UUIDField` | not null | random UUID; unique; immutable | Stable non-sequential member-facing Directory/QR route identifier; separate from asset storage ownership |
| `directory_visible` | `BooleanField` | not null | `True` | Whole-profile Directory visibility; eligible profiles are discoverable by default and members may opt out |
| `attendance_visible` | `BooleanField` | not null | `True` for new profiles | Event attendee identity visibility; explicit opt-outs remain false |
| `email_visible` | `BooleanField` | not null | `False` | Independent opt-in for canonical Person email in future Directory projection |
| `mobile_visible` | `BooleanField` | not null | `False` | Independent opt-in for canonical Person mobile in future Directory projection |
| `bio` | `TextField(max_length=400)` | not null, blank allowed | empty string | Optional plain-text Community bio |
| `photo` | `ImageField` | null, blank allowed | none | Opaque generated reference to the normalized private profile-photo object under the profile-owned asset namespace |
| `person_preexisted_community` | `BooleanField` | not null | `False` | Immutable provenance flag; not editable by users |
| `review_acknowledged_at` | `DateTimeField` | null, blank | none | Set when required review is acknowledged |
| `created_at` | `DateTimeField` | not null | `auto_now_add=True` | Set automatically on create |
| `updated_at` | `DateTimeField` | not null | `auto_now=True` | Updated automatically on save |

### Constraints and Behavior

- The one-to-one relationship permits at most one Community profile per Person.
- `bio` is limited to 400 characters and is validated as plain text.
- `review_required` is true only when `person_preexisted_community=True` and `review_acknowledged_at` is null.
- A new Community profile defaults to no review requirement.
- CommunityProfile is not a replacement for Person, Membership, User, or ProfessionalProfile data.
- Directory and contact-sharing preferences are Community-owned settings. Canonical email and mobile remain on Person and are not copied.
- Eligible Community profiles are discoverable by default. Email and mobile sharing remain hidden by default and require independent opt-in. Disabling Directory visibility does not clear the independent contact preferences.
- D2 Directory reads enforce the eligible active Community account, active Membership, non-archived BUSINESS Person, CommunityProfile, and `directory_visible` conditions in the queryset before serialization. Directory DTOs never expose `asset_namespace_id` or internal database identifiers.

### Profile V1 composition and ownership

Authenticated Community My Profile is composed from this CommunityProfile
extension together with canonical shared records:

- `Person` for name and location;
- `ProfessionalProfile` for professional fields and canonical Industry;
- `Membership` for the existing Elevate relationship;
- `PersonSkill`/`Skill` and `PersonInterest`/`Interest` for taxonomy
  relationships.

CommunityProfile owns only Community-specific extension state: `bio`, the
normalized profile-photo reference,
`person_preexisted_community` provenance flag, review acknowledgement state,
and timestamps. It does not duplicate canonical Person, professional,
membership, taxonomy, account, or provider data.

The authenticated self-service Profile V1 mutation boundary is:

- Person: `first_name`, `last_name`, `location`;
- ProfessionalProfile: `job_title`, `company`, `industry`, `career_stage`,
  `linkedin_url`;
- CommunityProfile: `bio`;
- relationships: `skills`, `interests`.

Email, mobile, demographics, membership state, marketing preferences, tags,
notes, staff roles, account state, provider state, and review provenance are
not writable through Profile V1. Profile writes and their append-only
`COMMUNITY_SELF_SERVICE` audit events are transactional. Effective first/last
name changes also create the existing coalesced asynchronous `PERSON_PROFILE`
sync job; the job stores no profile snapshot.

## Model: `community.CommunityConnection`

`CommunityConnection` stores one mutual Community relationship between two
canonical `people.Person` records. It is not owned by `User`, does not copy
contact data, and does not represent a follower/following relationship.

### Fields

| Field | Type | Null/blank | Default | Meaning |
| --- | --- | --- | --- | --- |
| `public_id` | `UUIDField` | not null | random UUID; unique; immutable | Client-facing relationship identifier |
| `person_low` | `ForeignKey(Person)` | not null | — | Lower Person key in the canonical unordered pair |
| `person_high` | `ForeignKey(Person)` | not null | — | Higher Person key in the canonical unordered pair |
| `requester` | `ForeignKey(Person)` | not null | — | Person who made the current request; recipient is derived as the other pair member |
| `status` | `CharField` | not null | — | `PENDING`, `ACCEPTED`, `DECLINED`, or `DISCONNECTED` |
| `requested_at` | `DateTimeField` | not null | current time | Current request timestamp |
| `accepted_at` | `DateTimeField` | nullable | null | Acceptance timestamp |
| `declined_at` | `DateTimeField` | nullable | null | Decline timestamp |
| `disconnected_at` | `DateTimeField` | nullable | null | Removal timestamp |
| `created_at` | `DateTimeField` | not null | automatic | Row creation time |
| `updated_at` | `DateTimeField` | not null | automatic | Last state update time |

### Constraints and behavior

- `(person_low, person_high)` is unique, so A-B and B-A cannot become separate rows.
- Database checks prevent self-pairs and non-canonical ordering.
- A database check requires `requester` to be one of the two pair participants.
- Person foreign keys use `PROTECT`.
- Indexes support participant/status and requester/status request queries.
- `recipient` is derived from the pair and persisted `requester`; it is not a second stored relationship field.
- Declined and disconnected rows remain for provenance and audit continuity. A later request reopens the existing pair row.
- Current effective access requires both participants to remain eligible Community members.
- Contact values, directory IDs, profile data, User IDs, Membership IDs, provider data, and audit payloads are not stored on this model.

### Concurrency

Connection mutations run in a transaction, lock both Person rows in ascending
primary-key order, then lock the pair row before applying a transition. The
database uniqueness constraint remains the final protection against concurrent
pair creation.

Django-managed framework tables also exist because this project uses Django authentication, permissions, content types, admin, and server-side sessions. Those framework tables are not documented field-by-field here.

## Identity Relationship
Current rules:

- A `Person` may exist without a `User`.
- A `User` must belong to exactly one `Person`.
- `Person` is the authoritative record for human/profile identity.
- `User` is the authentication account.
- A `Person` may also have zero or one `ProfessionalProfile`.
- A `ProfessionalProfile` may optionally reference one canonical `Industry`.
- A `Person` may also have zero or many assigned `Skill` definitions through `PersonSkill`.
- A `Person` may also have zero or many assigned `Interest` definitions through `PersonInterest`.
- A `Person` may also have zero or many internal CRM `Tag` classifications through `PersonTag`.
- A `Person` may have zero or many `EventParticipation` records across zero or many Events.
- An authenticated `User` may also be referenced as the actor on zero or many immutable `AuditEvent` rows.

Information deliberately stored on `Person` instead of `User`:

- Human name: `first_name`, `last_name`
- Person record classification: `record_type`
- Person contact/profile details: `primary_email`, `mobile`, `location`
- Person demographic/profile placeholders: `age_range`, `gender`
- Person lifecycle metadata: `archived_at`, `created_at`, `updated_at`

Information deliberately stored on `User`:

- Authentication email
- Password hash
- Django framework account flags such as `is_active`, `is_staff`, `is_superuser`
- Django auth/permission relationships

## Relationship Diagram
```text
+-------------------+         0..1 <----- 1..1         +--------------------+
| people_person     |----------------------------------| accounts_user      |
+-------------------+          user.person_id          +--------------------+
| id (PK)           |                                  | id (PK)            |
| first_name        |                                  | email (unique)     |
| last_name         |                                  | password           |
| primary_email     |                                  | is_active          |
| mobile            |                                  | is_staff           |
| location          |                                  | is_superuser       |
| age_range         |                                  | last_login         |
| gender            |                                  | date_joined        |
| archived_at       |                                  | person_id (O2O)    |
| created_at        |                                  +--------------------+
| updated_at        |                                           |
+-------------------+                                           | 1
         |                                                      |
         | 0..1                                                  | 0..*
         |                                                      |
         | 1                                                    |
+--------------------------+                  +----------------------------------+
| memberships_membership   |                  | staff_access_staffroleassignment |
+--------------------------+                  +----------------------------------+
| id (PK)                  |                  | id (PK)                          |
| person_id (O2O)          |                  | user_id (FK)                     |
| status                   |                  | role_id (FK)                     |
| joined_at                |                  | is_active                        |
| ended_at                 |                  | assigned_at                      |
| membership_source        |                  | assigned_by_id (FK, null)        |
| created_at               |                  | revoked_at (null)                |
| updated_at               |                  | revoked_by_id (FK, null)         |
+--------------------------+                  | created_at                       |
                                              | updated_at                       |
                                              +----------------------------------+
                                                            |
                                                            | 0..*
                                                            |
                                                            | 1
                                              +--------------------------+
                                              | staff_access_staffrole   |
                                              +--------------------------+
                                              | id (PK)                  |
                                              | code (unique)            |
                                              | name                     |
                                              | is_active                |
                                              | created_at               |
                                              | updated_at               |
                                              +--------------------------+
```

## Model: `people.Person`
Database table: `people_person`

Purpose:
- Stores the core human/person record independently from Django authentication.

### Fields
| Field | Type | Null / Blank | Default / Automatic | Notes |
| --- | --- | --- | --- | --- |
| `id` | `BigAutoField` | not null | auto-created primary key | Django default primary key |
| `record_type` | `CharField(max_length=20)` | not null, `blank=False` | `COMMUNITY` | Permanent identity-domain classification: Community, Staff, or Technical |
| `first_name` | `CharField(max_length=150)` | not null, `blank=False` | none | Required |
| `last_name` | `CharField(max_length=150)` | not null, `blank=False` | none | Required |
| `primary_email` | `EmailField` | `null=True`, `blank=True` | none | Optional, not unique |
| `mobile` | `CharField(max_length=50)` | not null, `blank=True` | empty string if left blank through forms/model defaults | Optional |
| `location` | `CharField(max_length=255)` | not null, `blank=True` | empty string if left blank through forms/model defaults | Optional free text |
| `age_range` | `CharField(max_length=100)` | not null, `blank=True` | empty string if left blank through forms/model defaults | Optional controlled demographic band: `UNDER_25`, `25_29`, `30_34`, `35_39`, `40_45`, `OVER_45` |
| `gender` | `CharField(max_length=100)` | not null, `blank=True` | empty string if left blank through forms/model defaults | Optional controlled value: `MALE`, `FEMALE`, `NON_BINARY`, `TRANSGENDER`, `OTHER` |
| `archived_at` | `DateTimeField` | `null=True`, `blank=True` | none | Optional archive marker |
| `created_at` | `DateTimeField` | not null | `auto_now_add=True` | Set automatically on create |
| `updated_at` | `DateTimeField` | not null | `auto_now=True` | Updated automatically on each save |

### Constraints and Behavior
Current implementation:

- Default primary key on `id`
- `record_type` choices:
  - `COMMUNITY` (`BUSINESS` remains a source-compatibility alias)
  - `STAFF`
  - `TECHNICAL`
- No unique constraints beyond the primary key
- Default model ordering is `last_name`, `first_name`, `id`
- `__str__()` returns `"first_name last_name"`

### Relationships
| Related Model | Relationship | Direction | on_delete | Notes |
| --- | --- | --- | --- | --- |
| `accounts.User` | one-to-one via `User.person` | reverse relation `person.user` | `PROTECT` on the `User` side | A person may have no user; at most one linked user |

### Domain Rules
Currently implemented rules:

- A person can exist without any linked authentication account.
- A person name is authoritative for display/name identity.
- The CRM People directory derives relationship from the optional Membership row rather than storing a relationship column on Person.
- Directory classification filters use canonical Industry, Interest, Skill, and Tag identifiers; active `PersonTag` state determines current Tag membership.
- `record_type=COMMUNITY` is the default for newly created people.
- `COMMUNITY`, `STAFF`, and `TECHNICAL` remain explicit identity
  classifications. An active Django superuser may change `record_type` through
  the audited Django Admin correction boundary, including Staff/Technical
  transitions. Classification changes do not assign roles, Memberships, or
  privacy grants; they preserve existing relationships and revoke linked
  credentials so future authorization uses the new classification.
- A person may have separate Community and Staff identities represented by
  separate `Person` and `User` rows; automatic linking and merging are not
  performed.
- `record_type=TECHNICAL` is available for bootstrap or technical identities that still need a `Person`.
- `record_type` and `archived_at` are independent.
- `Person` owns the canonical demographic vocabulary. `age_range` records the supplied demographic band and is not an exact age or a value recalculated over time.
- Membership Form ingestion maps its display labels and safe spacing/dash variants to Person's canonical demographic values. Unsupported nonblank values remain uncommitted staging evidence and make the import row invalid.
- `Membership` is restricted to Community People, and ordinary Staff roles are
  restricted to Staff People. Classification remains distinct from the
  authorization or Membership grant itself.
- Staff/Technical classification targets cannot have Membership records, and a
  target cannot be classified as Community while it has active CRM roles.
  These integrity checks are enforced by the correction service.
- No hard-delete behavior is implemented at the application level.
- Archiving is represented only by the optional `archived_at` field. No automatic archive workflow exists.

Planned, not yet implemented:

- Richer profile, membership, staff-role, interest, tagging, note, event, and engagement structures

Future People-view filtering rules:

- Normal People: `record_type = BUSINESS` and `archived_at IS NULL`
- Archived People: `record_type = BUSINESS` and `archived_at IS NOT NULL`
- `TECHNICAL` people are excluded from both normal and archived CRM People views

## Professional Profile Relationship
Current relationship:

```text
Person 0..1 ProfessionalProfile many..1 Industry
```

Current rules:

- ProfessionalProfile is current professional state, not employment history
- ProfessionalProfile belongs to `Person`, not `User`
- ProfessionalProfile is independent of `Membership` and `StaffRoleAssignment`
- Company remains plain text in V1
- Career Stage is a small controlled application taxonomy implemented with Django `TextChoices`
- Career Stage is not a separately managed database entity
- `FOUNDER_BUSINESS_OWNER` is the stable stored code for the approved label `Founder / Business Owner`
- No ProfessionalProfile is auto-created when a `Person`, `User`, `Membership`, or staff assignment is created
- Industry is controlled canonical data and referenced with `PROTECT`
- Industry records should be deactivated rather than treated as disposable taxonomy values
- new or changed Industry assignments must use an active Industry
- an existing ProfessionalProfile may remain linked to an Industry that later becomes inactive
- successful ProfessionalProfile create and real update mutations are audited separately from the authoritative row state

## Skill Relationship
Current relationship:

```text
Person 0..* PersonSkill *..1 Skill
```

Current rules:

- Skill is a canonical taxonomy
- PersonSkill is the assignment relationship
- `unique(person, skill)` prevents duplicate assignment rows
- Skills mean what a Person can do
- Skills do not imply interest or willingness to participate
- V1 Skills carry no proficiency, years-of-experience, ranking, verification, or endorsement metadata
- inactive Skill definitions remain referentially valid through existing `PersonSkill` rows
- inactive Skill definitions are excluded from normal active CRM reads
- Skill definitions should be deactivated rather than treated as disposable taxonomy rows
- removing a `PersonSkill` deletes only the relationship row, not the canonical `Skill`
- successful PersonSkill assignment and removal mutations are audited separately from the authoritative relationship row

## Interest Relationship
Current relationship:

```text
Person 0..* PersonInterest *..1 Interest
```

Current rules:

- Interest is a canonical taxonomy
- PersonInterest is the assignment relationship
- `unique(person, interest)` prevents duplicate assignment rows
- Interests mean what a Person is interested in
- Interests are distinct from Skills and Tags
- V1 Interests do not encode willingness, availability, mentoring direction, ranking, or commitment
- inactive Interest definitions remain referentially valid through existing `PersonInterest` rows
- inactive Interest definitions are excluded from normal active CRM reads
- Interest definitions should be deactivated rather than treated as disposable taxonomy rows
- removing a `PersonInterest` deletes only the relationship row, not the canonical `Interest`
- successful PersonInterest assignment and removal mutations are audited separately from the authoritative relationship row

## Internal Note Relationship
Current relationship:

```text
Person 0..* InternalNote *..1 User(created_by)
Person 0..* InternalNote 0..1 User(archived_by)
```

Current rules:

- InternalNote is sensitive internal CRM context authored by staff about a Person
- InternalNote belongs directly to `Person`
- InternalNote does not require Membership, ProfessionalProfile, or a linked User on the Person
- body is plain text only in V1
- body remains authoritative on `InternalNote` and is never copied into `AuditEvent`
- `created_by` preserves original authorship
- normal lifecycle is active, archive, and restore; no hard delete
- archived state is derived from `archived_at`
- restore clears `archived_at`, `archived_by`, and `archive_reason`
- `archive_reason` remains authoritative on `InternalNote` and is not copied to generic audit payloads
- Notes are a separate sensitive domain and are intentionally excluded from Person Overview
- only `CRM_ADMIN` and `CRM_MANAGER` may access CRM Notes endpoints
- note mutations and their required audit rows share one transaction

## Tag Relationship
Current relationship:

```text
Person 0..* PersonTag *..1 Tag
```

Current rules:

- Tag is an internal CRM classification taxonomy
- PersonTag is the lifecycle-preserving assignment relationship
- `unique(person, tag)` prevents duplicate rows and reassignment reactivates the same row
- active assignments have `removed_by = null` and `removed_at = null`
- inactive assignments retain the row plus removal attribution
- new assignment creates the row with current assignment attribution
- removal preserves the row, sets `is_active = False`, and records `removed_by` plus `removed_at`
- reactivation preserves the row, sets `is_active = True`, refreshes `assigned_by` plus `assigned_at`, and clears `removed_by` plus `removed_at`
- Tags are distinct from Skills and Interests
- Tags do not imply completed workflows, tasks, reminders, availability, or commitment
- inactive Tag definitions and inactive assignments are excluded from normal CRM reads
- Tag definitions should be deactivated rather than treated as disposable taxonomy rows
- Tags must not be exposed on public or member-facing surfaces
- explicit AuditEvent integration is deferred

## Model: `professional_profiles.Industry`
Database table: `professional_profiles_industry`

Purpose:
- Stores the canonical Industry taxonomy reusable across professional profiles, filtering, onboarding, and analytics.

### Fields
| Field | Type | Null / Blank | Default / Automatic | Notes |
| --- | --- | --- | --- | --- |
| `id` | `BigAutoField` | not null | auto-created primary key | Django default primary key |
| `name` | `CharField(max_length=255)` | not null, `blank=False` | none | Required canonical label |
| `slug` | `SlugField` | not null, `blank=False` | none | Required unique machine-readable identifier |
| `is_active` | `BooleanField` | not null | `True` | Inactive values remain stored but are excluded from the read API |
| `display_order` | `PositiveIntegerField` | not null | `100` | Controls deterministic presentation order |
| `created_at` | `DateTimeField` | not null | `auto_now_add=True` | Set automatically on create |
| `updated_at` | `DateTimeField` | not null | `auto_now=True` | Updated automatically on save |

### Constraints and Behavior
Current implementation:

- `slug` is unique
- default ordering is `display_order`, `name`, `id`
- the approved initial 29-row taxonomy is seeded by migration
- canonical rows are updated by slug if they already exist
- unrelated rows are not deleted by the seed migration

## Model: `professional_profiles.ProfessionalProfile`
Database table: `professional_profiles_professionalprofile`

Purpose:
- Stores a person's current professional state independently from authentication, membership, and staff access.

### Fields
| Field | Type | Null / Blank | Default / Automatic | Notes |
| --- | --- | --- | --- | --- |
| `id` | `BigAutoField` | not null | auto-created primary key | Django default primary key |
| `person` | `OneToOneField(Person)` | not null, `blank=False` | none | Required; a Person may have at most one ProfessionalProfile |
| `job_title` | `CharField(max_length=255)` | not null, `blank=True` | empty string | Optional plain-text job title |
| `company` | `CharField(max_length=255)` | not null, `blank=True` | empty string | Optional plain-text company field in V1 |
| `industry` | `ForeignKey(Industry)` | `null=True`, `blank=True` | none | Optional canonical industry reference |
| `career_stage` | `CharField(max_length=255)` | `null=True`, `blank=True` | none | Optional controlled code from a small Django `TextChoices` taxonomy |
| `linkedin_url` | `URLField` | not null, `blank=True` | empty string | Optional LinkedIn profile URL |
| `created_at` | `DateTimeField` | not null | `auto_now_add=True` | Set automatically on create |
| `updated_at` | `DateTimeField` | not null | `auto_now=True` | Updated automatically on save |

### Constraints and Behavior
Current implementation:

- one-to-one uniqueness on `person`
- `person` uses `PROTECT`, so deleting a referenced `Person` is blocked
- `industry` uses `PROTECT`, so deleting a referenced Industry is blocked
- default ordering is `person_id`
- `career_stage` accepts only:
  - `STUDENT`
  - `EARLY_CAREER`
  - `MID_CAREER`
  - `SENIOR`
  - `LEADERSHIP`
  - `FOUNDER_BUSINESS_OWNER`
  - `OTHER`

## Model: `skills.Skill`
Database table: `skills_skill`

Purpose:
- Stores the canonical Skill taxonomy reusable across person assignment, filtering, onboarding, and analytics.

### Fields
| Field | Type | Null / Blank | Default / Automatic | Notes |
| --- | --- | --- | --- | --- |
| `id` | `BigAutoField` | not null | auto-created primary key | Django default primary key |
| `name` | `CharField(max_length=255)` | not null, `blank=False` | none | Required canonical label |
| `slug` | `SlugField` | not null, `blank=False` | none | Required unique machine-readable identifier |
| `description` | `TextField` | not null, `blank=True` | empty string | Optional description |
| `is_active` | `BooleanField` | not null | `True` | Inactive values remain stored but are excluded from normal active CRM reads |
| `display_order` | `PositiveIntegerField` | not null | `100` | Controls deterministic presentation order |
| `created_at` | `DateTimeField` | not null | `auto_now_add=True` | Set automatically on create |
| `updated_at` | `DateTimeField` | not null | `auto_now=True` | Updated automatically on save |

### Constraints and Behavior
Current implementation:

- `slug` is unique
- default ordering is `display_order`, `name`, `id`
- the approved initial 27-row taxonomy is seeded by migration
- canonical rows are updated by slug if they already exist
- unrelated rows are not deleted by the seed migration
- existing descriptions are preserved during canonical reseeding because no approved descriptions are seeded in V1

## Model: `skills.PersonSkill`
Database table: `skills_personskill`

Purpose:
- Stores the narrow Skill assignment relationship between a `Person` and a canonical `Skill`.

### Fields
| Field | Type | Null / Blank | Default / Automatic | Notes |
| --- | --- | --- | --- | --- |
| `id` | `BigAutoField` | not null | auto-created primary key | Django default primary key |
| `person` | `ForeignKey(people.Person)` | not null, `blank=False` | none | Required Person target |
| `skill` | `ForeignKey(skills.Skill)` | not null, `blank=False` | none | Required canonical Skill target |
| `created_at` | `DateTimeField` | not null | `auto_now_add=True` | Set automatically on create |

### Constraints and Behavior
Current implementation:

- unique constraint on `person` + `skill`
- `person` uses `PROTECT`, so deleting a referenced Person is blocked
- `skill` uses `PROTECT`, so deleting a referenced Skill is blocked
- default ordering is `person_id`, `skill_id`, `id`

### Domain Rules
Currently implemented rules:

- a Person may have zero or many Skill assignments
- the same Skill may belong to many different People
- a Person must not receive the same Skill twice
- the join intentionally carries no proficiency, years, source, notes, or endorsement metadata
- deleting a `PersonSkill` does not delete the canonical `Skill`
- inactive `Skill` rows may continue to have stored `PersonSkill` references until explicitly removed

## Model: `interests.Interest`
Database table: `interests_interest`

Purpose:
- Stores the canonical Interest taxonomy reusable across person assignment, overview display, onboarding, and analytics.

### Fields
| Field | Type | Null / Blank | Default / Automatic | Notes |
| --- | --- | --- | --- | --- |
| `id` | `BigAutoField` | not null | auto-created primary key | Django default primary key |
| `name` | `CharField(max_length=255)` | not null, `blank=False` | none | Required canonical label |
| `slug` | `SlugField` | not null, `blank=False` | none | Required unique machine-readable identifier |
| `description` | `TextField` | not null, `blank=True` | empty string | Optional description |
| `is_active` | `BooleanField` | not null | `True` | Inactive values remain stored but are excluded from normal active CRM reads |
| `display_order` | `PositiveIntegerField` | not null | `100` | Controls deterministic presentation order |
| `created_at` | `DateTimeField` | not null | `auto_now_add=True` | Set automatically on create |
| `updated_at` | `DateTimeField` | not null | `auto_now=True` | Updated automatically on save |

### Constraints and Behavior
Current implementation:

- `slug` is unique
- default ordering is `display_order`, `name`, `id`
- the approved initial 19-row taxonomy is seeded by migration
- canonical rows are updated by slug if they already exist
- unrelated rows are not deleted by the seed migration
- existing descriptions are preserved during canonical reseeding because no approved descriptions are seeded in V1

## Model: `interests.PersonInterest`
Database table: `interests_personinterest`

Purpose:
- Stores the narrow Interest assignment relationship between a `Person` and a canonical `Interest`.

### Fields
| Field | Type | Null / Blank | Default / Automatic | Notes |
| --- | --- | --- | --- | --- |
| `id` | `BigAutoField` | not null | auto-created primary key | Django default primary key |
| `person` | `ForeignKey(people.Person)` | not null, `blank=False` | none | Required Person target |
| `interest` | `ForeignKey(interests.Interest)` | not null, `blank=False` | none | Required canonical Interest target |
| `created_at` | `DateTimeField` | not null | `auto_now_add=True` | Set automatically on create |

### Constraints and Behavior
Current implementation:

- unique constraint on `person` + `interest`
- `person` uses `PROTECT`, so deleting a referenced Person is blocked
- `interest` uses `PROTECT`, so deleting a referenced Interest is blocked
- default ordering is `person_id`, `interest_id`, `id`

### Domain Rules
Currently implemented rules:

- a Person may have zero or many Interest assignments
- the same Interest may belong to many different People
- a Person must not receive the same Interest twice
- the join intentionally carries no direction, ranking, source, notes, willingness, availability, or commitment metadata
- inactive `Interest` rows may continue to have stored `PersonInterest` references until explicitly removed
- deleting a `PersonInterest` does not delete the canonical `Interest`

## Model: `tags.Tag`
Database table: `tags_tag`

Purpose:
- Stores the canonical internal CRM Tag taxonomy used for staff classification and relationship management.

### Fields
| Field | Type | Null / Blank | Default / Automatic | Notes |
| --- | --- | --- | --- | --- |
| `id` | `BigAutoField` | not null | auto-created primary key | Django default primary key |
| `name` | `CharField(max_length=255)` | not null, `blank=False` | none | Required canonical label |
| `slug` | `SlugField` | not null, `blank=False` | none | Required unique stable identifier |
| `description` | `TextField` | not null, `blank=True` | empty string | Optional description |
| `is_active` | `BooleanField` | not null | `True` | Inactive values remain stored but are excluded from normal active CRM reads |
| `display_order` | `PositiveIntegerField` | not null | `100` | Controls deterministic presentation order |
| `created_at` | `DateTimeField` | not null | `auto_now_add=True` | Set automatically on create |
| `updated_at` | `DateTimeField` | not null | `auto_now=True` | Updated automatically on save |

### Constraints and Behavior
Current implementation:

- `slug` is unique
- default ordering is `display_order`, `name`, `id`
- the approved initial 9-row taxonomy is seeded by migration
- canonical rows are updated by slug if they already exist
- unrelated rows are not deleted by the seed migration
- existing descriptions are preserved during canonical reseeding because no approved descriptions are seeded in V1

## Model: `tags.PersonTag`
Database table: `tags_persontag`

Purpose:
- Stores the lifecycle-preserving internal CRM Tag assignment relationship between a `Person` and a canonical `Tag`.

### Fields
| Field | Type | Null / Blank | Default / Automatic | Notes |
| --- | --- | --- | --- | --- |
| `id` | `BigAutoField` | not null | auto-created primary key | Django default primary key |
| `person` | `ForeignKey(people.Person)` | not null, `blank=False` | none | Required Person target |
| `tag` | `ForeignKey(tags.Tag)` | not null, `blank=False` | none | Required canonical Tag target |
| `is_active` | `BooleanField` | not null | `True` | Active lifecycle flag |
| `assigned_by` | `ForeignKey(accounts.User)` | not null, `blank=False` | none | Required assigning actor |
| `assigned_at` | `DateTimeField` | not null | `timezone.now` | Assignment timestamp |
| `removed_by` | `ForeignKey(accounts.User)` | `null=True`, `blank=True` | none | Required when inactive |
| `removed_at` | `DateTimeField` | `null=True`, `blank=True` | none | Required when inactive |

### Constraints and Behavior
Current implementation:

- unique constraint on `person` + `tag`
- `person` uses `PROTECT`, so deleting a referenced Person is blocked
- `tag` uses `PROTECT`, so deleting a referenced Tag is blocked
- `assigned_by` uses `PROTECT`, so deleting the assigning actor is blocked while referenced
- `removed_by` uses `PROTECT`, so deleting the removing actor is blocked while referenced
- default ordering is `person_id`, `tag_id`, `id`
- model validation enforces:
  - active assignments must have `removed_by` and `removed_at` unset
  - inactive assignments must have both `removed_by` and `removed_at` populated

### Domain Rules
Currently implemented rules:

- a Person may have zero or many Tag assignments
- the same Tag may belong to many different People
- a Person must not receive the same Tag twice
- PersonTag preserves assignment/removal lifecycle state rather than behaving like a disposable join row
- Tag assignment does not delete historical lifecycle state
- re-assignment reactivates the same row instead of creating a new row
- active rows require `removed_by = null` and `removed_at = null`
- inactive rows require both `removed_by` and `removed_at`
- normal CRM reads expose only active PersonTag assignments whose Tag definition is active

## Model: `memberships.Membership`
Database table: `memberships_membership`

Purpose:
- Stores the first Elevate membership relationship record for a person.

### Fields
| Field | Type | Null / Blank | Default / Automatic | Notes |
| --- | --- | --- | --- | --- |
| `id` | `BigAutoField` | not null | auto-created primary key | Django default primary key |
| `person` | `OneToOneField(Person)` | not null, `blank=False` | none | A person has zero or one Membership in V1 |
| `status` | `CharField(max_length=20)` | not null, `blank=False` | none | Allowed values: `ACTIVE`, `FORMER` |
| `joined_at` | `DateField` | not null, `blank=False` | none | Historical business join date |
| `ended_at` | `DateField` | `null=True`, `blank=True` | none | End-of-membership business date for former members |
| `membership_source` | `CharField(max_length=30)` | not null, `blank=False` | none | Allowed values: `WEBSITE_FORM`, `MEMBERSHIP_FORM`, `STAFF`, `COMMUNITY_PLATFORM`, `OTHER` |
| `created_at` | `DateTimeField` | not null | `auto_now_add=True` | Set automatically on create |
| `updated_at` | `DateTimeField` | not null | `auto_now=True` | Updated automatically on each save |

### Constraints and Behavior
Current implementation:

- One-to-one uniqueness on `person`
- `person` uses `PROTECT`, so deleting a referenced `Person` is blocked
- Default ordering is `-joined_at`, `id`
- `__str__()` returns a person-oriented membership summary

### Relationships
| Related Model | Relationship | Direction | on_delete | Notes |
| --- | --- | --- | --- | --- |
| `people.Person` | `OneToOneField` | forward relation `membership.person` | `PROTECT` | Membership belongs to Person, not User |

### Validation Rules
Current implementation:

- `status` choices:
  - `ACTIVE`
  - `FORMER`
- `membership_source` choices:
  - `WEBSITE_FORM`
  - `MEMBERSHIP_FORM`
  - `STAFF`
  - `COMMUNITY_PLATFORM`
  - `OTHER`
- `ended_at` cannot be before `joined_at`
- `ACTIVE` membership cannot carry `ended_at`
- `FORMER` membership requires `ended_at`

### Domain Rules
Currently implemented rules:

- A `Person` may exist without a Membership and is then still a Contact
- Membership belongs to `Person`, not `User`
- A `User` may exist without a Membership
- Staff access does not imply Membership
- Membership is independent from Django `is_staff` / `is_superuser`
- No Membership is auto-created when a `Person`, `User`, or staff assignment is created
- Creating a Membership does not create a `User` or alter `StaffRoleAssignment`
- Ending a Membership reuses the same Membership row and does not modify `Person`, `User`, or `StaffRoleAssignment`.
- Membership ending is governed by `memberships.services.end_membership()` / `end_memberships()` for the Staff CRM API. Django Admin is explicitly excluded from this phase and remains a known direct-mutation bypass; no Admin files or behavior were changed. The service locks `User → Person → Membership → Event → EventRegistrationConfig → EventParticipation → Ticket → TransactionalEmailJob`, cancels applicable native members-only participation, revokes current tickets, releases derived capacity, queues one cancellation notification, and records audit events atomically. Non-member-eligible and external/Eventbrite participation is preserved. Runtime concurrency verification remains deferred.
- Significant Event changes materialize overdue `PENDING_RECONFIRMATION` participation expiry before applying any new reconfirmation deadline. The existing locked expiry path revokes the current ticket, releases derived capacity, records expiry audit history, and excludes the expired participation from later Event-change notifications. Non-expired pending deadlines retain their existing behavior; runtime concurrency verification remains deferred.
- Eligibility-policy changes use the existing `EventRegistrationConfig.revision` and require a non-persistent, server-signed 15-minute impact token when active native or Staff-created native registrations would become ineligible. Confirmation locks the canonical identity, Event, configuration, participation, ticket and notification rows, then applies policy, cancellation, ticket revocation, derived-capacity release, notification and audit effects atomically. No new table or migration is introduced; runtime concurrency and replay verification remain deferred.
- No rejoin-history model exists yet
- Relationship labels such as Contact, Active Member, and Former Member are derived later rather than stored
- The CRM Person Overview projection derives relationship classification from Membership and does not persist `relationship_type`, `relationship_status`, or `is_member`

Consciously deferred:

- ending/reactivating/correcting memberships
- audit/history beyond the current model timestamps
- rejoin-history support

## Model: `accounts.User`
Database table: `accounts_user`

Purpose:
- Stores the Django authentication account for a person.

### Fields
| Field | Type | Null / Blank | Default / Automatic | Notes |
| --- | --- | --- | --- | --- |
| `id` | `BigAutoField` | not null | auto-created primary key | Django default primary key |
| `email` | `EmailField(max_length=254, unique=True)` | not null, `blank=False` | none | Authentication identifier |
| `password` | `CharField(max_length=128)` | not null | set via Django password hashing APIs | Stores password hash, not raw password |
| `last_login` | `DateTimeField` | `null=True`, `blank=True` | none | Managed by Django auth |
| `is_superuser` | `BooleanField` | not null | `False` | Django framework/admin flag |
| `is_staff` | `BooleanField` | not null | `False` | Django admin access flag |
| `is_active` | `BooleanField` | not null | `True` | Active/inactive account flag |
| `account_lifecycle_state` | `CharField(max_length=24)` | not null | `ACTIVE` | Explicit `ACTIVE`, `PENDING_ACTIVATION` or `DISABLED` lifecycle state |
| `date_joined` | `DateTimeField` | not null | `django.utils.timezone.now` | Managed by Django account model |
| `person` | `OneToOneField(Person)` | not null, `blank=False` | none | Required link to `Person` |
| `groups` | `ManyToManyField(auth.Group)` | `blank=True` | none | Django auth framework relationship |
| `user_permissions` | `ManyToManyField(auth.Permission)` | `blank=True` | none | Django auth framework relationship |

Fields deliberately not present on this custom user model:

- `username`
- `first_name`
- `last_name`

### Constraints and Behavior
Current implementation:

- `email` is unique
- `person` is one-to-one and required
- `USERNAME_FIELD = "email"`
- `REQUIRED_FIELDS = []`
- `save()` normalizes email before persisting
- `get_full_name()` and `get_short_name()` read from the linked `Person`
- `__str__()` returns the normalized email
- `account_lifecycle_state` distinguishes pending activation from an existing
  globally disabled account; it does not replace `is_active` as Django's
  authentication eligibility flag

### Relationships
| Related Model | Relationship | Direction | on_delete | Notes |
| --- | --- | --- | --- | --- |
| `people.Person` | `OneToOneField` | forward relation `user.person` | `PROTECT` | A user must always point to one person |
| `auth.Group` | many-to-many | forward relation `user.groups` | Django-managed join table | Optional framework permissions grouping |
| `auth.Permission` | many-to-many | forward relation `user.user_permissions` | Django-managed join table | Optional framework permissions |

### Manager Behavior
Current `accounts.UserManager` behavior:

- Normalizes authentication email with `normalize_email_address()`
- `create_user()` requires either:
  - an existing `person`, or
  - `person_first_name` and `person_last_name`
- If no `person` is supplied, the manager creates one
- `create_superuser()` also ensures:
  - `is_staff=True`
  - `is_superuser=True`
  - `person_primary_email` defaults to the normalized auth email
  - newly auto-created linked people default to `record_type=TECHNICAL`
- Natural-key lookup is normalized by email, so authentication and createsuperuser duplicate checks use normalized email

### Domain Rules
Currently implemented rules:

- Every `User` belongs to exactly one `Person`.
- A linked `Person` is required in the database and manager workflow.
- User email is normalized to lowercase before storage.
- Email uniqueness is enforced on the normalized stored value.
- Human names are not duplicated onto `User`; `Person` remains authoritative.
- `Person.record_type` does not control whether the linked user can authenticate.

Planned, not yet implemented:

- broader Elevate operational authorization beyond the current staff role foundation

## Model: `staff_access.StaffRole`
Database table: `staff_access_staffrole`

Purpose:
- Stores canonical operational staff role definitions for backend authorization.

### Fields
| Field | Type | Null / Blank | Default / Automatic | Notes |
| --- | --- | --- | --- | --- |
| `id` | `BigAutoField` | not null | auto-created primary key | Django default primary key |
| `code` | `CharField(max_length=100, unique=True)` | not null, `blank=False` | none | Stable machine-readable authorization identifier |
| `name` | `CharField(max_length=255)` | not null, `blank=False` | none | Human-readable role name |
| `family` | `CharField(max_length=100)` | `null=True`, `blank=True` | none | Role-family integrity metadata; canonical CRM roles use `CRM` |
| `is_active` | `BooleanField` | not null | `True` | Inactive roles are excluded from active authorization evaluation |
| `created_at` | `DateTimeField` | not null | `auto_now_add=True` | Set automatically on create |
| `updated_at` | `DateTimeField` | not null | `auto_now=True` | Updated automatically on save |

### Constraints and Behavior
Current implementation:

- `code` is unique
- default ordering is by `code`
- canonical roles are seeded deterministically by migration:
  - `CRM_ADMIN`
  - `CRM_MANAGER`
  - `CRM_VIEWER`
- canonical CRM roles have `family="CRM"`; role-family metadata is used by
  the active-assignment integrity constraint and backend role services

### Relationships
| Related Model | Relationship | Direction | on_delete | Notes |
| --- | --- | --- | --- | --- |
| `staff_access.StaffRoleAssignment` | foreign key target | reverse relation `role.assignments` | `PROTECT` on the assignment side | Role deletion is blocked while referenced |

### Domain Rules
Currently implemented rules:

- `code` is the stable backend authorization identifier
- role activity is part of access evaluation
- Django Groups are not the primary Elevate operational role model

## Model: `staff_access.StaffRoleAssignment`
Database table: `staff_access_staffroleassignment`

Purpose:
- Grants canonical staff roles to specific authenticated users.

### Fields
| Field | Type | Null / Blank | Default / Automatic | Notes |
| --- | --- | --- | --- | --- |
| `id` | `BigAutoField` | not null | auto-created primary key | Django default primary key |
| `user` | `ForeignKey(accounts.User)` | not null, `blank=False` | none | Subject account receiving the role |
| `role` | `ForeignKey(staff_access.StaffRole)` | not null, `blank=False` | none | Assigned canonical role |
| `role_family` | `CharField(max_length=100)` | `null=True`, `blank=True` | derived from role | Denormalized role-family integrity metadata |
| `is_active` | `BooleanField` | not null | `True` | Inactive assignment is excluded from authorization |
| `assigned_at` | `DateTimeField` | not null | `timezone.now` | Assignment timestamp |
| `assigned_by` | `ForeignKey(accounts.User)` | `null=True`, `blank=True` | none | Audit field for actor who assigned; nullable for bootstrap/system |
| `revoked_at` | `DateTimeField` | `null=True`, `blank=True` | none | Set when assignment is revoked |
| `revoked_by` | `ForeignKey(accounts.User)` | `null=True`, `blank=True` | none | Audit field for actor who revoked |
| `created_at` | `DateTimeField` | not null | `auto_now_add=True` | Set automatically on create |
| `updated_at` | `DateTimeField` | not null | `auto_now=True` | Updated automatically on save |

### Constraints and Behavior
Current implementation:

- unique constraint on `user` + `role`
- conditional unique constraint on `user` + `role_family` for active,
  unrevoked, non-null families; this permits at most one active CRM-family
  role while preserving historical assignments and future complementary families
- default ordering is `user_id`, `role__code`, `id`
- active authorization evaluation requires:
  - `is_active=True`
  - `revoked_at IS NULL`
  - `role.is_active=True`

### Relationships
| Related Model | Relationship | Direction | on_delete | Notes |
| --- | --- | --- | --- | --- |
| `accounts.User` | `ForeignKey` | forward relation `assignment.user` | `PROTECT` | Subject user deletion is blocked while assignments exist |
| `staff_access.StaffRole` | `ForeignKey` | forward relation `assignment.role` | `PROTECT` | Role deletion is blocked while assignments exist |
| `accounts.User` | `ForeignKey` | forward relation `assignment.assigned_by` | `SET_NULL` | Audit field may be null for bootstrap/system or if actor user is removed |
| `accounts.User` | `ForeignKey` | forward relation `assignment.revoked_by` | `SET_NULL` | Audit field may be null if actor user is removed |

### Lifecycle Rules
Currently implemented rules:

- normal lifecycle uses revocation rather than hard-delete behavior
- `revoke()` sets `is_active=False`, records `revoked_at`, and optionally records `revoked_by`
- manager method `assign_role(...)` reuses an existing user-role row when reactivating
- reactivation clears revocation state and restores `is_active=True`
- assignments belong to `User`, not `Person`
- a user may retain multiple historical or complementary-family roles, but may
  hold only one active, unrevoked role in the CRM family
- duplicate rows for the same `user` + `role` pair are prevented
- current Django Admin lifecycle writes immutable audit history for successful grant, reactivation, and revocation

## Django-Managed Framework Tables
Current project features imply framework-managed tables such as:

- authentication and permissions tables from `django.contrib.auth`
- content type tables from `django.contrib.contenttypes`
- admin log tables from `django.contrib.admin`
- session tables from `django.contrib.sessions`

These exist to support Django's framework behavior and are separate from Elevate's domain model.

## Model: `audit.AuditEvent`
Database table: `audit_auditevent`

Purpose:
- Stores append-only cross-domain history that an important security or business event occurred.

Authoritative-boundary rules:

- domain models remain authoritative for current state
- `AuditEvent` is not a replacement for lifecycle fields such as `PersonTag`
- `AuditEvent` is not a generic log dump or revision engine
- historical audit rows are not fabricated for actions that occurred before audit capture was deployed

### Fields
| Field | Type | Null / Blank | Default / Automatic | Notes |
| --- | --- | --- | --- | --- |
| `id` | `BigAutoField` | not null | auto-created primary key | Django default primary key |
| `actor_user` | `ForeignKey(accounts.User)` | `null=True`, `blank=True` | none | Authenticated actor when known; may be null for unauthenticated events such as `LOGIN_FAILED` |
| `action` | `CharField(max_length=100)` | not null, `blank=False` | none | Controlled action identifier from Django `TextChoices` |
| `entity_type` | `CharField(max_length=100)` | not null, `blank=False` | none | Stable resource/domain label such as `User` or `Authentication` |
| `entity_id` | `CharField(max_length=255)` | `null=True`, `blank=True` | none | Generic identifier stored as string when present |
| `changes` | `JSONField` | not null, `blank=True` | `dict` | Small structured mutation summary; defaults to `{}` |
| `metadata` | `JSONField` | not null, `blank=True` | `dict` | Small non-secret contextual data; defaults to `{}` |
| `request_id` | `CharField(max_length=255)` | `null=True`, `blank=True` | none | Reserved for future trusted request correlation |
| `ip_address` | `GenericIPAddressField` | `null=True`, `blank=True` | none | Optional schema support only; current auth audit does not populate it |
| `occurred_at` | `DateTimeField` | not null | `timezone.now` | Event timestamp |

### Indexes and Ordering
Current implementation:

- default ordering is newest first: `occurred_at DESC`, then `id DESC`
- `action` is indexed
- `occurred_at` is indexed
- `(entity_type, entity_id)` has a composite index for future lookup use
- `actor_user` uses Django's normal foreign-key index

### Append-Only Protections
Current implementation:

- normal model `save()` permits initial insert only
- normal model updates are rejected after creation
- normal model `delete()` is rejected
- queryset `update()` is rejected
- queryset `delete()` is rejected
- Django Admin is read-only for inspection and does not allow add, edit, or delete

Application-level meaning:

- normal application workflows must only append new rows
- any future business mutation should write its audit row deliberately, not through magical implicit signals
- future business mutations should write audit in the same transaction as the authoritative mutation where practical
- required audit persistence failure rolls back the authoritative mutation rather than allowing state to commit without its audit record

### Security and Privacy Rules
Current implementation rules:

- generic audit payloads must never contain passwords, password hashes, session IDs, cookies, CSRF tokens, authorization headers, or reset tokens
- sensitive Note bodies must not later be copied into generic audit payloads
- failed login audit currently does not retain attempted email
- current auth audit also leaves `request_id` and `ip_address` null because no explicit trusted infrastructure/policy has been established yet

### Current Integrated Mutation Auditing
Current successful business audit capture:

- `PERSON_CREATED` for successful Contact or composite Add Member Person creation
- `PERSON_UPDATED` for a Person PATCH that persists one or more Person-owned fields
- `PERSON_ARCHIVED` for successful Person archive
- `PERSON_RESTORED` for successful Person restore
- `MEMBERSHIP_CREATED` for successful Make Member
- `MEMBERSHIP_ENDED` for successful ACTIVE -> FORMER transitions
- `PROFESSIONAL_PROFILE_CREATED` for successful ProfessionalProfile creation
- `PROFESSIONAL_PROFILE_UPDATED` for successful ProfessionalProfile updates that persist at least one real business-field change
- `SKILL_ASSIGNED` for successful `PersonSkill` creation
- `SKILL_REMOVED` for successful `PersonSkill` deletion
- `INTEREST_ASSIGNED` for successful `PersonInterest` creation
- `INTEREST_REMOVED` for successful `PersonInterest` deletion
- `NOTE_CREATED` for successful `InternalNote` creation
- `NOTE_UPDATED` for successful `InternalNote` body edits that persist a real change
- `NOTE_ARCHIVED` for successful `InternalNote` archive
- `NOTE_RESTORED` for successful `InternalNote` restore
- `STAFF_ROLE_ASSIGNED` for successful new `StaffRoleAssignment` creation
- `STAFF_ROLE_REACTIVATED` for successful reuse of an existing revoked `StaffRoleAssignment` row
- `STAFF_ROLE_REVOKED` for successful `StaffRoleAssignment` revocation
- `TAG_ASSIGNED` for first-time active `PersonTag` creation
- `TAG_REACTIVATED` for reusing an existing inactive `PersonTag`
- `TAG_REMOVED` for active -> inactive `PersonTag` removal

Current conventions:

 - `Membership`, `ProfessionalProfile`, `PersonSkill`, `PersonInterest`, `InternalNote`, and `PersonTag` remain authoritative for current state
- `StaffRoleAssignment` also remains authoritative for current operational access state
 - `AuditEvent.entity_type` uses the mutated resource: `Membership`, `ProfessionalProfile`, `PersonSkill`, `PersonInterest`, `InternalNote`, `StaffRoleAssignment`, or `PersonTag`
- `AuditEvent.entity_id` stores that mutated row's primary key as a string
- `metadata.person_id` stores the related Person primary key as a string for future cross-domain Person audit history
- the Person Audit History API scopes history to one Person using `metadata.person_id` and also allows direct `entity_type = "Person"` / `entity_id = "{person_id}"` rows when present
- Skill lifecycle events also store `metadata.skill_id` as the canonical Skill primary key string
- Interest lifecycle events also store `metadata.interest_id` as the canonical Interest primary key string
- Internal Note lifecycle events store only compact note-state context such as `person_id` and body-changed markers
- Person Audit History is a safe read projection over immutable `AuditEvent` rows, not a new authoritative model or table
- `CRM_VIEWER` Person Audit History excludes Internal Note audit rows before pagination/count so note activity cannot be inferred from totals
- Staff Access lifecycle events store `metadata.target_user_id` and `metadata.staff_role_id`, and may also include stable `metadata.staff_role_code`
- Tag lifecycle events also store `metadata.tag_id` as the canonical Tag primary key string
- ProfessionalProfile create events store only the persisted writable business fields using compact before/after values
- ProfessionalProfile update events store only fields that actually changed after persistence; no-op PATCH produces no update event
- Internal Note events must never store note body or archive_reason in `changes` or `metadata`
- Skill and Interest removal events may continue to reference a deleted historical relationship row through `AuditEvent.entity_id`
- Staff Access audit `actor_user` is the administrator performing the mutation, not the target user whose access changed
- `changes` remains compact and records only the business transition that occurred
- required audit persistence failure rolls back the same authoritative mutation transaction instead of silently dropping audit history
- no historical membership, professional profile, skill, interest, note, staff access, or tag events are fabricated for mutations that predated audit deployment

### Person Lifecycle and Duplicate Detection

- CRM Person write workflows always create and manage `BUSINESS` records; `record_type` is server-controlled for operational APIs
- `primary_email` intentionally remains non-unique at the database level because historical CRM identity ambiguity can exist
- staff creation uses application-level duplicate detection against active and archived BUSINESS people: normalized exact email and conservative normalized mobile; name alone is not a blocking key
- this operational check is not equivalent to a database uniqueness constraint and cannot completely eliminate a simultaneous-create race
- Add Member creates Person and ACTIVE Membership atomically; a failed Membership or required audit write rolls back the new Person
- archive is the Person lifecycle and does not hard-delete or implicitly change Membership, User, Staff Access, ProfessionalProfile, Skills, Interests, Tags, Notes, or AuditEvents

## Model: `notes.InternalNote`
Database table: `notes_internalnote`

Purpose:
- Stores sensitive internal staff-authored free-text context about a Person inside the CRM domain.

### Fields
| Field | Type | Null / Blank | Default / Automatic | Notes |
| --- | --- | --- | --- | --- |
| `id` | `BigAutoField` | not null | auto-created primary key | Django default primary key |
| `person` | `ForeignKey(people.Person)` | not null, `blank=False` | none | Required Person target |
| `body` | `TextField` | not null, `blank=False` | none | Required plain-text note body |
| `created_by` | `ForeignKey(accounts.User)` | not null, `blank=False` | none | Required original author |
| `archived_at` | `DateTimeField` | `null=True`, `blank=True` | none | Archive marker |
| `archived_by` | `ForeignKey(accounts.User)` | `null=True`, `blank=True` | none | Actor who archived the note |
| `archive_reason` | `TextField` | not null, `blank=True` | empty string | Optional archive explanation retained on InternalNote |
| `created_at` | `DateTimeField` | not null | `auto_now_add=True` | Set automatically on create |
| `updated_at` | `DateTimeField` | not null | `auto_now=True` | Updated automatically on save |

### Constraints and Behavior
Current implementation:

- default ordering is newest first: `created_at DESC`, then `id DESC`
- `person` uses `PROTECT`
- `created_by` uses `PROTECT`
- `archived_by` uses `PROTECT`
- body must not be blank or whitespace-only
- active note requires `archived_at = null` and `archived_by = null`
- active note also clears `archive_reason`
- archived note requires `archived_by`
- normal application hard-delete is blocked at model and queryset level
- no revision table exists in V1

## Audit, retention and legal-hold schema

Implemented and locally verified for the audit, retention and legal-hold migration chain.
`AuditEvent` carries immutable contract,
provenance, audit-domain, retention-class, and retention-policy-version
fields. `AuditEventSubject` normalizes zero-or-more Person associations per
event with a unique `(event, subject_type, person)` constraint and indexed
Person/event lookups. The migration performs only conservative legacy
association backfill from unambiguous Person identifiers; unresolved events
remain unassociated for later review.

`RetentionPolicyState` provides monotonic policy versions and
`RetentionPolicyVersion` is immutable and unique per domain, retention class,
and version. The evaluator requires an authorized `LEGAL_HOLD_ADMIN` actor
and treats unresolved privacy subjects as non-eligible.
`LegalHold` supports event and Person targets, overlap, and retained release
history. `LegalHoldReleaseRequest` permits one pending request per hold.
Named constraints and indexes are defined in
`audit/migrations/0022_auditeventsubject_legalhold_legalholdreleaserequest_and_more.py`.
No disposal or operational-database migration is enabled by this implementation.

Current targeted evidence: isolated PostgreSQL migration and schema checks
passed, the remediation subset passed 9/9, and the broader authorized focused
set passed 69/69. The configured operational database was not migrated.
### Release rejection migration

Migration `audit.0023_legalhold_release_rejection` adds the `REJECTED` release
request state and immutable rejection actor, timestamp, and reason fields.
Existing pending and approved records are preserved. The existing conditional
unique constraint continues to allow one pending request per hold while
permitting a new request after rejection. Migration application remains
unverified in this implementation.

### Legal-hold release-request cancellation

The generated `audit.0027_legalhold_release_cancellation` migration adds
nullable cancellation actor, timestamp, and reason fields to preserve terminal
cancellation history without altering existing records. The generated
`audit.0028_alter_auditevent_action` migration adds the
`LEGAL_HOLD_RELEASE_CANCELLED` audit action choice. The dependent
`audit.0029_alter_legalholdreleaserequest_status` migration adds the terminal
`CANCELLED` status. Migrations 0027, 0028, and 0029 were applied and verified
in the isolated `elevate_gdpr_phase1a4c_manual` UAT database; they have not
been applied to an operational database. Cancellation is available only to
the original requester of a pending request while its hold remains active; it
does not end retention protection and permits a later request.

### People privacy schema impact

The People privacy projection adds no model, index, or data constraint. Privacy capability
evaluation is applied at the API projection, search, and write-validation
boundaries over existing Person and related account data. No database values
are rewritten or masked in storage. The two capability definitions and their
role defaults are existing capability-foundation data. The generated
`audit.0024_alter_auditevent_action` migration adds only the
`PRIVACY_PERSON_DISCLOSED` action choice; it is not applied. Runtime disclosure
behavior is documented in `AUTHORIZATION.md`, `API.md`, and `GDPR.md`.

Status: **Implemented / source-inspected; database checks and tests unexecuted**.

## Staff Management V1 schema impact

Role-family integrity adds migration `staff_access.0009_role_family_integrity` (created,
not applied to any persistent database). It adds nullable `family` metadata to
`StaffRole` and matching `role_family` metadata to `StaffRoleAssignment`.
Canonical CRM roles are backfilled to the explicit `CRM` family; historical
assignments are preserved. A conditional unique constraint enforces at most
one active, unrevoked assignment per User and non-null role family while
allowing future complementary families.

The migration is additive and has a reverse data operation, but role-family
metadata introduced by future roles must be reviewed before rollback. No
destructive reconciliation or persistent data preparation was performed.

The approved architecture is documented in
[STAFF_MANAGEMENT.md](STAFF_MANAGEMENT.md). Staff Management migrations
`0009_role_family_integrity` and `0010_staff_administrator_proposals` have
been created and validated in isolated test databases, but have not been
applied to the persistent database.

Migration `accounts.0004_account_lifecycle_state` adds the explicit account
lifecycle state and classifies existing inactive rows as `DISABLED`, because
the previous schema could not distinguish pending activation from deliberate
global disablement. The migration is additive, preserves User identity and is
not applied to the persistent database.

Migration `staff_access.0011_staffinvitation_target_and_reason` adds explicit
target-User linkage, operation and reason fields to `StaffInvitation`, while
preserving its single-use digest, expiry, cancellation and supersession
lifecycle. Migration `staff_access.0012_staffemailchangerequest_integrity`
adds the integrity constraints required by the Staff email-change workflow.
Both migrations are additive and remain **unapplied to the operational
database**; they were applied through the isolated test-database migration
graph used for final hardening.

`StaffEmailChangeRequest` adds `existing_email`, mandatory administrative
`reason`, and `cancelled_at` to preserve the login-email workflow's immutable
recipient snapshot and cancellation state. The associated migration is created
but not applied. The request is additive and does not rewrite existing
`User.email` or `Person.primary_email` values. Completion updates only
`User.email` after authenticated ownership and collision checks, under a row
lock; the raw verification token is never stored.

Shared token primitives live in `accounts.email_change`; they do not introduce
a polymorphic request table. Staff and Community request rows remain
domain-owned, while completion invalidates incompatible pending requests for
the same User and cancels their queued verification jobs.
## Events V1 recovery persistence

The API source includes an additive `EventSeriesRecovery` persistence record
for durable recurrence recovery state. It stores the Series, `REQUIRED` or
`RESOLVED` status, privacy-safe reason code, source and preview revisions,
detection/resolution timestamps, and the resolving user. It does not store
restricted location values or occurrence payloads. The additive migration
definition exists in the API repository and has not been executed; no
operational database was accessed.

Existing Event and EventSeries JSON snapshots remain historical records. Freshness
uses deterministic source revisions for comparison and never rewrites stored
snapshots automatically. Publication schedule failure state continues to use
the existing durable schedule row and records `LOCATION_VALIDATION_FAILED`
without provider data or protected location values.

## Events V1 photograph database impact

The unexecuted additive photograph migration adds opaque per-Venue and per-Space photo namespaces; photo caption, file size, width, height, and updated-by metadata; and active-gallery ordering constraints for `VenuePhoto` and `VenueSpacePhoto`. Existing namespace values are generated per row before the fields become non-null and unique. Existing IDs, parent relationships, timestamps, snapshots, and provenance are preserved. Active non-cover gallery rows are deterministically normalized by owner. Reverse migration is schema-only for the added fields and constraints; it does not restore pre-normalization order or remove storage objects. No operational database was accessed and no migration was executed.

## Events V1 Speaker foundation

The additive `events.0012_speaker_foundation` migration defines the independent
Events-owned `Speaker` record and `SpeakerSkill` through model. Speaker stores
required name fields, optional professional profile fields, protected Industry
and Skill catalogue relations, archive/privacy state, responsible staff
references, timestamps, and a monotonic revision. It has no Person identity,
Membership, or ProfessionalProfile relation; User relations are limited to
nullable staff attribution fields. The migration has not been
applied; no operational database was accessed.

Phase 2 adds no model or migration changes. The API uses the existing Speaker
indexes and `SpeakerSkill` relation, applies `distinct()` for skill-filtered
directory queries, and keeps duplicate review as a signed service-level
confirmation rather than a uniqueness constraint. Operational migration,
database locking behavior, and endpoint runtime evidence remain deferred to
final hardening.

## Events V1 Speaker assignment database impact

Migration `events.0013_eventseriesspeaker_eventspeaker` adds independent
`EventSpeaker` and `EventSeriesSpeaker` records. Each uses protected parent and
Speaker foreign keys, a controlled `SpeakerAssignmentRole`, soft-removal
metadata, actor attribution, a monotonic revision and timestamps. A database
uniqueness constraint preserves one assignment identity per parent/Speaker pair,
including removed rows; active/history indexes support parent and Speaker
queries. Reinstatement reuses the existing row rather than creating a duplicate.
Event and Event Series assignments do not inherit or propagate to one another.
The migration is source-present but operational application and runtime locking
evidence remain unverified.

## Events V1 Speaker photograph database impact

The additive `events.0014_speaker_photo` migration creates `SpeakerPhoto` with a
database-enforced one-to-one `PROTECT` ownership relation to `Speaker`, unique
opaque storage namespace and storage key, image metadata, independent photo
revision, attribution, and timestamps. Zero or one photo is valid for each
Speaker. The migration has not been applied; no operational database was accessed.

## Phase 3C lifecycle schema extension

Migration `events.0022_participation_reconfirmation_fields` additively adds
participation registration and reconfirmation versions, a reconfirmation
deadline, and an optional registration expiry. Positive/non-negative database
checks protect the version fields. There is no data migration: historical
participations remain untouched, and no historical tickets are generated.

Lifecycle services derive occupied capacity under an Event row lock and use the
existing partial unique constraint to preserve at most one current Ticket per
participation, including a currently suspended ticket. No TicketSuspension,
Order, Payment, Checkout, or Attendance table is introduced. Migration
application and database constraint execution remain deferred.

## Phase 3D credential and notification schema

The additive `notifications.0008_event_notification_kind` migration records the
versioned Event notification purpose without storing credentials or provider
payloads. Existing resource, version and deduplication constraints remain in
force. Ticket ciphertext, nonce, key version and digest remain protected model
fields; no schema stores plaintext credentials. Migration application and
database execution remain deferred.

The additive `notifications.0010_processing_started_at` migration adds a
nullable durable processing-start timestamp. It is populated when a job is
claimed and is distinct from the transient `locked_at` lease. Existing rows are
not backfilled; application of the migration remains subject to the normal
operational migration approval gate.
