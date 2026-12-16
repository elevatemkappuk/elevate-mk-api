# Elevate MK Authorization
Status: Living Documentation

## Approved security decision: AUTH-001 risk acceptance

**Decision status: Approved / Accepted Risk.** AUTH-001 is intentionally not
remediated. The existing Django superuser capability bypass and Django
Admin's unrestricted privileged-administration functionality are preserved as
explicit stakeholder decisions. This does not weaken authorization for
non-superuser staff: active roles, capabilities, restrictions, ownership
scope, backend enforcement, audit requirements and failure handling remain
unchanged. Existing database integrity constraints also remain unchanged.

The accepted risk is that a privileged Django Admin or superuser operation
may bypass governed application workflows, including lifecycle transitions,
notification preparation/delivery and mandatory business audit side effects.
Those consequences can produce lifecycle, notification or audit
inconsistencies and remain the responsibility of the authorized administrator.
This risk acceptance removes AUTH-001 remediation and Django Admin
Membership-ending lifecycle governance from the Phase 9 remediation backlog;
it does not remove historical findings or their evidence. Historical status
statements below are retained for traceability and are superseded by this
decision. Release acceptance must record the accepted risk, preserve the
superuser/Admin boundary, and confirm that all non-superuser controls and
database constraints remain intact.

## Phase 2.4 consumer related-content authorization

Consumer content reuses the existing authentication and Event eligibility
selectors. Series occurrences, Speaker engagements, Sponsor recognitions,
Agenda items and location sections are independently rechecked. Projections
omit private Person data, financial/agreement data, restricted location data,
online credentials, internal IDs and media storage references. Runtime
verification remains outstanding.

## H7 Speaker creation and assignment matrix

The current backend is authoritative for these capability combinations; the CRM
must not infer them from role names:

| Workflow | Required effective capabilities |
| --- | --- |
| Standalone Speaker creation | `EVENTS_READ` + `EVENTS_CREATE` |
| Inline Speaker creation from an Event | `EVENTS_READ` + `EVENTS_CREATE` + `EVENTS_EDIT` |
| Inline Speaker creation from an Event Series | `EVENTS_READ` + `EVENTS_CREATE` + `EVENTS_SERIES_MANAGE` |
| Assign an existing Speaker to an Event | `EVENTS_READ` + `EVENTS_EDIT` |
| Assign an existing Speaker to an Event Series | `EVENTS_READ` + `EVENTS_SERIES_MANAGE` |

`SPEAKER_PRIVACY_MANAGE` is an independent restricted capability and is not a
default role grant. Parent ownership checks, effective capability resolution,
session authentication, privacy-history authorization, denial handling and
audit requirements remain backend responsibilities. Mobile JWT authorization
and Community authorization are separate boundaries.
Last Updated: 2026-12-05

## Scope
This document describes the currently implemented staff authorization foundation for the Elevate MK Django API.

Business readers should use the CRM's [Privacy and Permissions Business Guide](../../elevate-mk-crm/docs/privacy-and-permissions-business-guide.md); this document remains the authoritative technical authorization contract.

## Technical API documentation authorization

API documentation routes are not CRM resources and do not use operational CRM
roles or privacy capabilities. Their shared backend permission requires an
active Django session and the dedicated `accounts.access_api_documentation`
permission, with the approved active Django superuser exception. Mobile JWTs,
Community sessions, anonymous callers, inactive users, `is_staff`, and ordinary
CRM roles do not grant access. The raw schema endpoint and both rendered
documentation interfaces use the same permission boundary.

## Current Authorization Architecture
Authentication and staff authorization are separate concerns:

- `accounts.User` identifies the authenticated account
- `staff_access.StaffRole` defines canonical operational role codes
- `staff_access.StaffRoleAssignment` grants operational roles to users

Current backend rule:

- staff authorization is evaluated from active `StaffRoleAssignment` rows whose linked `StaffRole` is also active
- ordinary CRM Staff access requires the linked `Person` to be classified
  `STAFF`; Person classification alone never grants CRM authority
- the separately approved eligible Django superuser exception remains narrow
  and does not convert the technical identity into a Staff identity

### Governed Membership ending

Membership ending requires an active `CRM_ADMIN` or `CRM_MANAGER` role and is
backend-authoritative through `memberships.services.end_membership()` and
`end_memberships()` for the Staff CRM API. Django Admin is explicitly excluded
from this phase and remains an existing direct mutation path that can bypass
the governed lifecycle effects and auditing; no Admin files or behavior were
changed.
The service preserves the existing actor in Membership, participation, ticket
and cancellation audit records and applies members-only Event consequences in
one transaction. Authorization, lock behavior and rollback tests are added but
runtime verification remains deferred until Phase 9.

### Phase 2.1 consumer Event audience policy

The consumer Event selector is backend-authoritative and separate from CRM
capabilities. It requires `publication_status=PUBLISHED` and
`is_archived=False`, excludes invitation-only Events, and exposes public Events
to anonymous callers. Members-only Events require a non-archived Community
Person with an `ACTIVE` Membership; staff role, `is_staff`, and `is_superuser`
do not bypass this check. The consumer selector does not consume the Phase 2.2
governance fields, so anonymous members-only previews remain denied. Detail
lookup uses the same filtered queryset to avoid disclosing hidden Event
existence.

### Phase 2.2 consumer content governance

Consumer promotion and related-content approval are separate from Event
audience and publication. Mutations require the narrowly scoped
`EVENTS_CONSUMER_CONTENT_MANAGE` capability; CRM manager/viewer defaults do
not receive it, while the existing CRM administrator default does. Promotion
requires a members-only Event and an explicit sanitized promotional summary.
The approved cover is a same-Event active cover image and is stored by asset
identity, so cover replacement or removal cannot silently inherit approval.
Archived or privacy-restricted Speakers cannot receive positive consumer
visibility approval. No governance field grants anonymous access by itself;
the Phase 2.1 consumer selector remains the effective public-access boundary.

### Phase 2.3 discovery and Next Event boundary

CRM Event discovery is a separate authenticated, capability-controlled query
surface. It supports backend filtering and pagination over existing Event
records; it does not grant consumer visibility or change the Community/Mobile
audience selector. The Phase 2.3 consumer list now applies validated discovery
filters after the backend audience selector, and
`/api/v1/community/events/?next_event=true` returns a normal one-item result
for the earliest eligible future scheduled Event; an empty result means none
exists. Next Event is derived at request time; it is not a persisted designation.
The worktree implementation is source-inspected
but runtime and test verification remain unverified.

## Canonical V1 Roles
Currently implemented canonical roles:

- `CRM_ADMIN`
- `CRM_MANAGER`
- `CRM_VIEWER`

These are seeded deterministically by migration and are intended to be stable machine-readable backend role codes.

## Active Role Evaluation
A role code currently counts as active for a user only when all of the following are true:

- the user is authenticated
- the assignment row has `is_active=True`
- `revoked_at` is null
- the linked `StaffRole` has `is_active=True`

Returned role codes are sorted deterministically by `StaffRole.code`.

## Revocation and Reactivation
Current lifecycle behavior:

- revocation sets `is_active=False`
- revocation records `revoked_at`
- revocation may record `revoked_by`
- reactivation reuses the same assignment row
- reactivation clears revocation fields and restores `is_active=True`
- successful Django Admin grant, reactivation, and revocation also append immutable `AuditEvent` history rows

### CRM Administrator Continuity

At least one active operational `CRM_ADMIN` assignment must remain at all times.

- an operational CRM administrator has an active, unrevoked `StaffRoleAssignment` linked to the active `CRM_ADMIN` `StaffRole`
- Django `is_staff` and `is_superuser` do not satisfy this requirement
- revoking the final active `CRM_ADMIN` assignment is rejected
- self-revocation is permitted only when another active operational `CRM_ADMIN` assignment remains
- the canonical `CRM_ADMIN` role definition cannot be deactivated
- supported Staff Access revoke operations are serialized so concurrent revocations cannot remove every operational administrator
- `actor_user` in those audit rows is the administrator performing the mutation, not the target user receiving or losing access

No hard-delete lifecycle is implemented as the normal authorization path.

## 401 vs 403
Current permission semantics:

- anonymous user: `401 Unauthorized` when endpoint authentication is required
- authenticated user without a qualifying active staff role: `403 Forbidden`

## Permission Foundation
Currently implemented reusable backend helpers:

- `get_active_staff_role_codes_for_user(user)`
- `user_has_any_active_staff_role(user, allowed_role_codes=None)`
- `HasAnyActiveStaffRole`
- `HasActiveStaffRoleCodes`

These are intended to support future Staff CRM endpoints without introducing a large authorization framework.

### Administrator approval foundation

Operational CRM Administrator appointments use the dedicated
`StaffAdministratorProposal` service boundary. Active CRM Administrators and
eligible active Django Superusers may propose and approve, but approval must
come from a different authorized User and never from the target. Existing
Manager/Viewer promotion is effected atomically only after approval. New
onboarding and reactivation approvals remain pending authority until their
future invitation workflows consume them.

Proposal expiry, proposer authorization, target eligibility, expected-state
and policy-version checks are enforced on the server at approval time. Proposal
submission fields are immutable, terminal rows are append-only, and each
transition is transactionally audited. The workflow does not modify Django
privilege flags, Membership, Community access or privacy grants.

Example future usage shape:

- any active staff role
- manager-or-admin role gate
- admin-only role gate

## /me/ Exposure
Current behavior:

- `GET /api/v1/auth/me/` includes `staff_roles`
- `staff_roles` contains only active operational staff role codes
- authenticated non-staff users receive `staff_roles: []`

## Backend Authoritativeness
Current rule:

- backend role evaluation is authoritative

Client-provided role claims are not part of the current architecture.

## Authorization and Person Classification
Current identity boundary:

- `COMMUNITY`, `STAFF`, and `TECHNICAL` are explicit identity classifications
- Community identities cannot receive ordinary CRM Staff roles
- Staff identities cannot receive Community access or Memberships
- classification alone never grants Staff authority; active Staff roles remain
  required
- active Django superusers may change `Person.record_type` through the audited
  Django Admin boundary, including Staff/Technical transitions; the operation
  does not assign roles, memberships, or privacy grants
- ordinary CRM, Community, Mobile, and public API consumers cannot change
  `Person.record_type`; the CRM display remains read-only
- classification changes preserve existing User/Person relationships and
  assignments, but revoke credentials so subsequent authentication evaluates
  the new classification
- Staff/Technical targets cannot have Membership records, and a Community
  target with active CRM roles is rejected by the correction service
- protected Django technical accounts remain governed by the narrow superuser
  exception and protected-account safeguards

## Person Write Lifecycle

- `CRM_ADMIN` and `CRM_MANAGER` may create Contacts, create Members, edit active BUSINESS Persons, archive Persons, and restore Persons
- `CRM_VIEWER` is read-only and receives `403 Forbidden` for all Person write endpoints
- authenticated users with no qualifying active CRM role receive `403 Forbidden`; anonymous callers receive `401 Unauthorized`
- Django `is_staff` and `is_superuser` alone do not grant operational Person write authority

## Currently Implemented vs Planned
Currently implemented:

- canonical staff role model
- user-role assignment model
- deterministic role seeding
- active-role evaluation helpers
- reusable DRF permission classes
- `/api/v1/auth/me/` role exposure
- `/api/v1/staff/access/me/` effective-access projection for authenticated CRM sessions with an active operational CRM role
- `/api/v1/people/{person_id}/audit-history/` read access for `CRM_ADMIN`, `CRM_MANAGER`, and permission-filtered `CRM_VIEWER`
- Internal Notes are restricted to `CRM_ADMIN` and `CRM_MANAGER`
- `CRM_VIEWER` has no Internal Notes read or write access

### Events venue/location capability foundation

Status: **Implemented / source-inspected; operational migration and runtime
authorization remain Unverified.** The capability vocabulary is now consumed by
the Venue, Space, location, photo, catalogue and refresh services; it is not only
a future definition.

The API now defines these additive capability codes:

- `EVENTS_VENUE_OPERATIONS_READ` / `EVENTS_VENUE_OPERATIONS_MANAGE`
- `EVENTS_VENUE_CONTACT_READ` / `EVENTS_VENUE_CONTACT_MANAGE`
- `EVENTS_LOCATION_RESTRICTED_READ` / `EVENTS_LOCATION_RESTRICTED_MANAGE`
- `EVENTS_LOCATION_SNAPSHOT_REFRESH`
- `EVENTS_VENUE_ARCHIVE` / `EVENTS_VENUE_RESTORE`

The capability-definition migration gives `CRM_MANAGER` the operations,
contact, and restricted-location read/manage defaults. `CRM_ADMIN` receives all
listed defaults. `CRM_VIEWER` receives none of these additions. The codes are
included in the backend effective-access disclosure allowlist so the CRM can
project them through the existing capability infrastructure.

Current source includes backend-authoritative Venue/Space lifecycle, structured
location, snapshot freshness/refresh, contact, operational, photo and catalogue
boundaries. Each endpoint must retain resource-parent checks, request-time
capability evaluation, safe projections and transactional audit behavior. Any
remaining consumer/public delivery or broader privacy-contact workflow is outside
this contract.

Access-control acceptance status for this foundation:

| Control | Status | Evidence / limitation |
| --- | --- | --- |
| Least privilege and deny by default | Implemented | Additive codes are seeded only to approved Manager/Admin defaults; no Viewer defaults. Runtime migration/evaluator execution is unverified. |
| Backend-authoritative enforcement | Implemented | Capability definitions/defaults and disclosure allowlist are server-side. No client capability claims are trusted. |
| Ownership/resource scope | Implemented / runtime Unverified | Venue, Space, Event and Event Series services bind related identifiers and refresh selections to their owning records; endpoint execution remains unverified. |
| Horizontal/vertical escalation protection | Implemented / runtime Unverified | No new bypass is introduced; existing authorization evaluation remains the boundary. Regression execution is deferred. |
| Revocation | Implemented / runtime Unverified | Existing capability evaluator remains authoritative and request-time; no new cached grant path is added. |
| Security-sensitive failure logging | Not applicable | No new protected mutation/read endpoint is introduced by this capability vocabulary section. |
| Privileged-operation auditing | Implemented / execution Unverified | Lifecycle, refresh, photo and catalogue mutations use service-owned transactional audit paths; executed coverage remains pending. |
| Permission-aware data exposure | Implemented / runtime Unverified | New codes are exposed only through the existing allowlisted effective-access projection. |
| Functional authorization regression coverage | Implemented / execution Unverified | Existing Staff Access expectations are updated; tests are written but not executed. |

The generic Django-superuser capability-evaluator bypass remains a separately
deferred prior finding and is not remediated by this capability vocabulary change.

## Person Audit History Visibility
Current backend rule:

- `GET /api/v1/people/{person_id}/audit-history/` is read-only operational CRM history for one `BUSINESS` Person
- `CRM_ADMIN` may view full permitted Person Audit History, including Internal Note lifecycle events
- `CRM_MANAGER` may view full permitted Person Audit History, including Internal Note lifecycle events
- `CRM_VIEWER` may view Person Audit History, but cannot see Internal Notes and therefore cannot see Internal Note `AuditEvent` rows
- audit visibility cannot bypass the access rules of the underlying domain

Current filtering rule:

- Person-scoped audit rows are filtered at the queryset level before pagination and count
- forbidden Internal Note audit rows are excluded for `CRM_VIEWER` before totals and pages are calculated
- Viewer responses therefore do not leak hidden note activity through `count`, `next`, `previous`, or page gaps

## Django Admin and Audit Inspection
Current clarification:

- Django Admin technical privileges remain separate from Elevate CRM operational authorization
- read-only inspection of `audit.AuditEvent` in Django Admin is a technical administration capability, not a CRM role grant
- future CRM Audit History access should be implemented separately with explicit operational authorization rules
- Django `is_staff` and `is_superuser` still do not become Elevate CRM roles
- recording Staff Access audit history does not make Django `is_staff` or `is_superuser` an operational CRM role

### Events Django Admin Authorization Amendment

Status: **Implemented / source-inspected; runtime and end-to-end Admin parity
remain unverified.** The reviewed implementation is in API commit `cd7da29`.
The approved Events V1 amendment supersedes the earlier Events Admin capability
gate. Django Admin is a separate administrative boundary:

- authenticated, active Django superusers with Admin access have full Events
  administrative authority without CRM roles or `EVENTS_*` capabilities;
- ordinary active Django staff use standard Django Admin authentication and
  model permissions, without CRM role or Events-capability requirements;
- the Events Admin mixin delegates to standard Django model-permission checks;
  it does not create an Events-capability gate;
- `EventAdmin` create, update, and ordinary delete operations use the Events
  services and remain subject to normal model/service eligibility rules;
- superuser-only exceptional lifecycle and deletion actions are explicit,
  reason-bearing Admin actions routed through Events services;
- the override action menu is limited to Django superusers, while the service
  boundary additionally requires an authenticated active superuser in the
  active account lifecycle state;
- override deletion additionally requires explicit confirmation;
- override services preserve model and database integrity, legal holds,
  referential protections, storage cleanup, and transactional audit
  persistence;
- related Admin models follow ordinary model permissions unless their Admin
  class is read-only or disables deletion.

This amendment does not grant CRM API authority, change mobile JWT isolation,
or make Django staff/superuser status an Elevate CRM role.

Planned, not yet implemented:

- Staff CRM resource endpoints
- finer-grained operational permission policies beyond role-code checks
- additional non-staff authorization domains

## Capability Foundation

Status: Implemented foundation; corrected capability governance models and
services are source-inspected, with focused PostgreSQL migration and runtime
validation verified in isolation. Endpoint activation and field enforcement
remain unverified or deferred.

The original capability-foundation baseline contained six capability codes:

- `PERSON_CONTACT_READ`
- `PERSON_DEMOGRAPHIC_READ`
- `PERSON_EXPORT`
- `PERSON_RESTRICTED_ACCESS`
- `PRIVACY_AUDIT_READ`
- `STAFF_CAPABILITY_ADMIN`

The historical capability-and-audit foundation contains those six baseline capabilities plus
`LEGAL_HOLD_ADMIN`. The current source catalogue additionally contains the Events capability
definitions introduced by `staff_access.0013_events_capabilities`,
`staff_access.0014_events_venue_location_capabilities`, and
`staff_access.0016_event_taxonomy_capabilities`. The current source therefore defines
40 capability codes in `CapabilityDefinition`; the ordinary CRM disclosure allowlist contains
39 codes because `PERSON_RESTRICTED_ACCESS` remains an exceptional backend gate and is not
disclosed through `GET /api/v1/staff/access/me/`.

Migration `staff_access.0008_legal_hold_admin` advances the
existing policy version and records one audited `CAPABILITY_CATALOG_EXTENDED`
event with explicit migration provenance. It does not alter the original
`CAPABILITY_POLICY_BASELINED` event, role defaults, assignments, restrictions,
or historical records, and it does not grant `LEGAL_HOLD_ADMIN` by default.

The approved initial role-default matrix is:

| Role | Default capabilities |
| --- | --- |
| `CRM_VIEWER` | `PERSON_DEMOGRAPHIC_READ` |
| `CRM_MANAGER` | `PERSON_CONTACT_READ`, `PERSON_DEMOGRAPHIC_READ` |
| `CRM_ADMIN` | `PERSON_CONTACT_READ`, `PERSON_DEMOGRAPHIC_READ`, `PERSON_EXPORT`, `STAFF_CAPABILITY_ADMIN` |

The additive role-default correction is defined in
`staff_access.0020_people_read_role_defaults`. It grants
`PERSON_DEMOGRAPHIC_READ` to `CRM_MANAGER` and `CRM_VIEWER` without changing
individual grants or restrictions. The migration was applied and verified in
the isolated local development database; staging and production were not
modified. Focused People authorization regression coverage passed for the
three CRM roles, while full-suite and deployment acceptance remain deferred.

`PERSON_RESTRICTED_ACCESS` and `PRIVACY_AUDIT_READ` are not ordinary CRM-role
defaults. `PERSON_RESTRICTED_ACCESS` remains an additional gate for future
explicitly approved exceptional workflows; no such workflow is exposed in
the current implementation.

The backend evaluator combines active role defaults with active individual
assignments, excludes suspended and revoked assignments, and subtracts active
explicit restrictions. Removing a restriction does not reactivate a suspended
or revoked assignment. For ordinary, non-superuser evaluation, individual
capability evaluation also requires an active staff role, preserving the
existing Person/User and operational staff boundary. The approved Django
superuser exception is evaluated before this ordinary-user rule and is
separately audited.

The reusable `HasCapability` DRF permission class delegates to this evaluator
for future endpoint adoption. No existing endpoint has been switched from its
role-based permission class; capability endpoint enforcement remains deferred.

### Current catalogue status

**Implemented in source:** the 40 current `CapabilityDefinition` codes and the
39-code CRM disclosure allowlist described above. `EVENTS_CATEGORY_MANAGE` and
`EVENTS_TAG_MANAGE` are independent Event taxonomy management capabilities;
`EVENTS_TAXONOMY_MANAGE` remains a compatibility grant. `EVENTS_FACILITY_CATALOGUE_MANAGE`
and `EVENTS_LAYOUT_CATALOGUE_MANAGE` are independent capabilities, defaulted to
`CRM_ADMIN` by `staff_access.0015_events_catalogue_capabilities`, and evaluated
at request time for individual grants, restrictions and revocation.

Catalogue reads accept either the existing `EVENTS_VENUE_OPERATIONS_READ`
capability or the corresponding catalogue-management capability. Catalogue
management remains independent: facility catalogue management does not grant
layout management or Venue/Space operational access, and layout catalogue
management does not grant facility management or Venue/Space operational access.
Catalogue mutations, impact projections and individual catalogue activity remain
gated by their dedicated management capability; the combined initialization
activity projection requires both management capabilities.

The CRM compatibility release must be deployed before the API begins disclosing
the two new codes through the ordinary capability projection.

### Capability governance activation boundary

Status: **Historical intermediate status; superseded below.** Governance model
and service semantics are present in the working tree. The focused validation
passed the capability foundation and CRM-admin concurrency subsets, but the
governance suite has one baseline-fixture failure; revised superuser runtime
acceptance remains unverified. No public API or Admin activation is evidenced.

This document remains authoritative for evaluator semantics: active role
defaults and active individual assignments are additive, suspended and revoked
assignments are ineffective, active restrictions subtract capabilities, and the
approved superuser bypass is audited transactionally.

The ordinary governance service requires an active, non-superuser STAFF actor
with an unrestricted `STAFF_CAPABILITY_ADMIN` capability. Ordinary targets must
be active STAFF users with an active canonical CRM role and cannot be the
acting user. Reasons are required and limited to 4,000 characters. Proposal
expiry is 30 days from creation.

Role-default operations and individual `STAFF_CAPABILITY_ADMIN` grant, restore,
or `INDIVIDUAL_UNRESTRICT` operations require a distinct second approver. Other
supported operations use the single-admin path. Approval revalidates proposer authority,
target eligibility, policy version, expected target state, expiry, and active
restrictions before mutation. The service uses transactional locking, records
proposal and mutation audit events, bumps policy version after mutation, and
stores an immutable decision. Existing pending proposals remain subject to this
ordinary workflow and are never silently converted into superuser operations.

Active Django superusers use the explicit `apply_superuser_capability_change`
service path. It permits self-administration, inactive/non-STAFF targets,
restriction bypass, direct role-default changes, and direct capability changes
without two-person approval. It still requires active authentication, a
justification, transactional before/after audit events, database constraints,
and the existing lock order. Audit failure rolls back the mutation. Inactive
superusers and ordinary administrators cannot invoke this path.

The service also provides direct individual-change and urgent
`STAFF_CAPABILITY_ADMIN` suspend/restrict/revoke wrappers, role-loss
reconciliation that suspends active individual grants, and expiry processing.
These are source behaviors only; execution and caller coverage remain
unverified.

### Historical intermediate governance gate status (superseded)

The following gate record preserves the intermediate review state. The GOV-004
controlled-recovery and replacement-path status below is superseded by the
authoritative final validation section; the remaining findings are restated
there as current blockers.

#### Historical intermediate open governance activation gates

The following findings remain open and unresolved from the current read-only
security review; the source implementation and migration definitions do not
resolve them:

- **GOV-003 — Direct ORM bypass:** direct ORM writes or privileged management
  scripts may bypass the governance service boundary until all callers are
  constrained and reviewed. The three governance persistence models are registered in
  Django Admin only behind the active-superuser boundary and route supported
  mutations through audited governance services; raw deletion is disabled.
  Trusted migration, maintenance, and
  database-administrator paths remain explicit trust boundaries rather than
  operational interfaces.
- **GOV-004 — Recovery disabled:** controlled recovery remains disabled pending
  predicate is superseded by the approved full Django superuser authority
  decision. The replacement direct path is implemented but remains
  runtime-unverified. The historical recovery-disabled label above is
  superseded by this direct-superuser authority decision; it is retained only
  for architectural history.
- **GOV-005 — Actorless reconciliation:** the current service requires an
  attributable actor for reconciliation and rejects actorless invocation.
  Caller coverage and operational scheduling remain unverified before
  activation.
- **GOV-006 — Cross-path lock order:** lock ordering across proposal,
  authorization, capability, and reconciliation paths remains open for
  concurrency review.

The current targeted remediation resolves the reviewed application-level
actor and Admin-write defects; remaining full-suite, operational, and uncovered
privileged-writer verification is preserved below. GOV-004 is superseded by the
approved superuser authority decision. GOV-003 residual trusted-writer/operational
verification, the uncovered privileged-writer portion of GOV-006, and
operational coverage for GOV-005 block operational governance activation.
`AUTH-001` is the approved Accepted Risk recorded above; `AUTH-002` remains
open.

Active Django superusers receive the approved full privacy-capability evaluation
bypass. Each requested bypass is recorded transactionally as
`PRIVACY_SUPERUSER_BYPASS`; if the audit write fails, the bypass fails. This
evaluation exception and the direct mutation path do not make a Django
superuser an operational CRM role or change existing endpoint permission
classes. The direct mutation path additionally records actual before/after
state, actor, target, operation, justification, and superuser authority usage.

The current documentation records the constrained Django Admin governance
surface; it does not claim unrestricted capability administration endpoints.
Masking, Person projections, search/export
enforcement, CRM UI enforcement, automatic disposal, and any exceptional
restricted-access workflow remain deferred. Source service behavior does not
establish public activation.

### Final validation status (authoritative)

The final isolated capability-foundation validation passed 41/41 tests, including revised
superuser authority, governance, capability foundation, and concurrency
coverage. Synthetic pre-`0007` migration verification also passed. Earlier
intermediate validation counts are historical and superseded. Operational
activation, production/staging behavior, and deployment remain unverified.

The former controlled-recovery finding is superseded by the approved direct
superuser authority decision; runtime validation of the replacement path is
complete in isolation. Mandatory transactional audit, before/after recording,
and rollback on audit failure remain required. GOV-003, GOV-005, uncovered
GOV-006 writer paths, and AUTH-002 remain open; AUTH-001 is the approved
Accepted Risk recorded above.

Source and validation evidence: the catalog and defaults are defined in
`staff_access/models.py` and seeded by
`staff_access/migrations/0006_capability_foundation.py`; evaluation is in
`staff_access/permissions.py`; the audit action is in `audit/models.py` and
`audit/migrations/0020_alter_auditevent_action.py`; focused tests are in
`staff_access/tests.py`. Foundation and governance validation evidence is
retained in `DATABASE.md` and `GDPR.md`; isolated PostgreSQL migration and
focused test execution are verified, while production migration, governance
endpoint integration, and live compatibility remain unverified. Governance source is in
`staff_access/governance.py`, `staff_access/migrations/0007_capability_governance.py`,
and `audit/migrations/0021_alter_auditevent_action.py`.

The implemented anonymous Community join endpoint is an explicit public
submission boundary, not a CRM authorization exception. It uses its own DTO,
service, response projection, CSRF protection, and anonymous throttle. It does not
grant access to People, Membership, ProfessionalProfile, audit, or other CRM APIs.

## Effective Staff Access projection (historical contract)

Status: **Implemented / source-inspected; runtime verification not claimed.**

`GET /api/v1/staff/access/me/` is a read-only Staff CRM projection with exactly
two response fields: `capability_codes` and `policy_version`.

Admission is session-only through `CRM_SESSION_AUTHENTICATION_CLASSES`, followed
by authentication and an active operational `CRM_ADMIN`, `CRM_MANAGER`, or
`CRM_VIEWER` role. Anonymous callers receive `401`; authenticated users without
one of those roles receive `403`. A mobile JWT, Django `is_staff`, or Django
`is_superuser` alone does not satisfy endpoint admission.

Historically, the CRM capability disclosure allowlist was intentionally empty
at that point. The endpoint therefore returned `capability_codes: []` for every
admitted caller. This historical contract is superseded by the coordinated
The coordinated capability disclosure described below.

`policy_version` is the current capability-policy version observed for the
evaluation. It is informational only: it is not a grant, token, client-controlled
precondition, or authorization decision. The view locks the singleton policy
state and performs the allowlisted evaluator call in one transaction, returning
the policy version associated with that consistent read without mutating policy
state.

The response sets `Cache-Control: private, no-store`. An admitted Django
superuser still follows the existing audited superuser evaluator path and emits
the transactional `PRIVACY_SUPERUSER_BYPASS` audit event, but does not bypass the
CRM-role admission boundary or expand the empty response allowlist.

Evidence classification: **Implemented / Source-inspected** from
`staff_access/urls.py`, `views.py`, `serializers.py`, and `permissions.py`.
The focused API suite passed 34/34 against isolated PostgreSQL database
`test_elevate_gdpr_phase1a4a_20261124`; `manage.py check` passed;
`makemigrations --check --dry-run` reported `No changes detected`;
`migrate --plan` reported no planned migration operations; and `git diff --check`
was clean. No schema or migration files changed or were applied. Broader
runtime, deployment, CRM tests/build/runtime, and cross-repository consumption
remain unverified.

## Privacy-audit authorization

Implemented and locally verified in isolated PostgreSQL validation.
`PRIVACY_AUDIT_READ` gates privacy-audit projections and
`LEGAL_HOLD_ADMIN` governs retention-policy, legal-hold, and dry-run
operations. Raw `AuditEvent` Django Admin visibility is restricted to active
Django superusers and remains read-only. The approved full superuser privacy
authority remains audited and transactional. No public governance endpoint,
CRM permission screen, or writable governance Admin surface is introduced.
The non-destructive retention evaluator also requires an active authorized
`LEGAL_HOLD_ADMIN` actor; unresolved privacy subjects fail closed from
eligibility.

Current targeted evidence: the isolated PostgreSQL focused authorization and
privacy regression set passed 69/69, including the 9/9 remediation subset.
This verifies the local implementation only; operational activation and
cross-repository runtime behavior remain unverified.
## Privacy and legal-hold authorization

The privacy-audit history endpoint requires CRM session authentication, an
active operational CRM role, `PRIVACY_AUDIT_READ`, and an authorized Community,
Business-compatible, or Staff Person scope. Technical Persons are denied.
`LEGAL_HOLD_ADMIN` independently authorizes hold administration and does not
require `PRIVACY_AUDIT_READ`. Django superuser operations remain the approved
audited exception and still require CRM admission.

For a pending release request, only its original requester may invoke the
governed cancellation action, and the hold must still be active. Cancellation
requires a reason, leaves retention protection unchanged, records an immutable
terminal outcome, and is rechecked inside the service transaction. Approvals,
rejections, and direct superuser releases retain their separate authorization
rules.

Authorization and Person scope are enforced before filtering, counts, and
pagination. Denials use safe opaque references and reason codes. Mobile JWT
authentication and `/auth/me/` remain unchanged. The coordinated CRM rollout
now consumes the backend allowlist containing `STAFF_CAPABILITY_ADMIN`,
`PRIVACY_AUDIT_READ`, and `LEGAL_HOLD_ADMIN`; older CRM clients must not be
activated against this disclosure.

Privacy audit history denies admitted CRM users without
`PRIVACY_AUDIT_READ` with `403 Forbidden` before filtering, pagination, or
projection. Legal-hold list/detail responses expose only safe release-request
summaries and backend-calculated approval/rejection actions; self-approval is
denied for ordinary governed administrators, while the approved audited
Django-superuser exception remains in force. Release-request hardening also suppresses duplicate release-request
actions while a request is pending and revalidates `LEGAL_HOLD_ADMIN` and
target scope for contextual Person and event hold actions.

Legal-hold Person selection uses a dedicated capability-protected projection
containing only active non-technical Person identifiers and names; it does not
reuse the broader contact/demographic People directory projection.

## People privacy enforcement

## Marketing privacy enforcement

Marketing audience and Campaign endpoints retain their existing CRM-role
permission classes. `PERSON_CONTACT_READ` is an additional backend projection
and search boundary, not a replacement for campaign authorization or consent.
Audience selection omits contact clauses when the capability is ineffective;
this applies before counts, pagination, and result serialization. Campaign
recipient snapshots and stored audience criteria are projected through the
same effective capability state, while internal provider preparation may still
use the protected snapshot required for its authorized server-side operation.

Unknown, inactive, restricted, or revoked capabilities fail closed through the
existing evaluator. Angular may hide contact search and display masked values,
but Django remains authoritative for direct requests, manipulated filters, and
response projections. Marketing privacy changes add no new capability or
parallel authorization path.

## Export authorization

`GET /api/v1/people/export/` requires the existing CRM session, active People
record scope, and effective `PERSON_EXPORT`. Contact and demographic output is
independently controlled by `PERSON_CONTACT_READ` and
`PERSON_DEMOGRAPHIC_READ`; export capability never implies either permission.
The queryset applies the same role and record-type restrictions as the People
directory, and contact search remains capability-gated before filtering and
counting. The backend rejects direct unauthorized requests regardless of CRM
button visibility. No bulk mutation or alternate export path was added.

Export authorization, revocation after capability loss, mandatory audit
persistence, and safe denied-operation auditing are implemented in source but
remain unexecuted/unverified until final hardening. Superuser exports retain
the approved audited exception; export capability does not grant contact or
demographic access.

`PERSON_CONTACT_READ` controls Person email/mobile disclosure, contact search,
and contact-field submissions. `PERSON_DEMOGRAPHIC_READ` controls age-range and
gender disclosure and submissions. The backend evaluates these capabilities
after the existing CRM role and Person-scope checks; Django superusers retain
their approved audited exception.

Without the relevant capability, contact values are deterministically masked,
demographics use the `Restricted` representation, and the response includes
`privacy.contact_restricted` or `privacy.demographic_restricted`. Contact
search is removed from the queryset for callers without contact capability,
including counts and pagination. Protected fields supplied manually are
rejected server-side, while unrelated fields remain independently writable
where the existing Person role permits it.

Approved protected disclosures through the existing Django-superuser bypass
path are recorded with the dedicated `PRIVACY_PERSON_DISCLOSED` action before
the protected response is returned. The existing privacy audit service supplies
trusted provenance and a normalized Person subject; metadata is limited to safe
operation, disclosure category, capability, outcome and superuser-authority
fields. Audit failure fails closed. Ordinary authorized detail, overview and
directory reads, masked responses and list reads are not blanket disclosure
events. No new reveal workflow was introduced, and comprehensive Person access
auditing remains the deferred `GDPR-FUTURE-001` enhancement.

### Security implementation and activation status

The accepted authorization integration preserves the separation between Django
Staff CRM sessions and mobile JWT authentication, with capability enforcement,
revocation, privacy governance, and safe API projections remaining backend
authoritative. Legacy reconciliation is explicitly skipped for the
test-only dataset; new Staff role assignment is limited to active STAFF users,
or the approved active Django superuser exception, and active canonical roles.

Ordinary Django Admin self-assignment and direct editing of existing
`StaffRoleAssignment` rows are blocked. Active authenticated Django
superusers are the approved exception: through the authorized Django Admin
boundary they may manage staff roles and privacy permissions, including their
own assignments, without ordinary CRM justification or two-person approval.
Every such operation still requires an attributable authenticated actor,
durable automatic audit, before/after state where applicable, outcome, and a
privileged-bypass indicator; absence of business justification is recorded as
absent rather than fabricated. System audit events now discard
caller-supplied request context unless an explicit trusted provenance is used;
HTTP provenance continues to use the server-generated request identifier.
Focused regression tests were added and the affected targeted cases are
**Verified**; the complete bounded suite remains unrerun after the final
corrections. Remaining operational writer coverage,
reconciliation integration, deployment/migration validation, and any legal or
privacy approvals remain activation dependencies.

### Final targeted remediation status

Application role assignment, deactivation, and revocation services now reject
missing actors and cannot disable their mandatory audit path. Django Admin uses
the audited service path. Trusted provenance now requires an internal
server-bound authority marker; caller-constructed `trusted=True` provenance is
rejected. Targeted endpoint coverage includes schema, Swagger, and ReDoc under
the same session and technical-permission policy. These corrections have
targeted evidence only; the complete GDPR security gate remains open for
GOV-005 caller/scheduling verification, uncovered GOV-006 writers, and the
remaining AUTH-001/AUTH-002 disposition work.

The approved Django superuser exception is intentionally not classified as a
GOV-003 bypass. Active authenticated Django superusers using the registered
Django Admin boundary may administer staff roles and privacy permissions,
including their own, without ordinary justification or two-person approval.
The direct privacy-permission Admin boundary admits only active superusers;
ordinary `is_staff` users and CRM administrators do not receive this exception.
Automatic audit persistence remains mandatory and records an empty
justification when none was supplied.

The reconciliation service has no active non-test application caller or
scheduler in this repository. It rejects actorless invocation and remains safe
at its service boundary. No new scheduler is introduced; integrating a caller
and its activation controls is a production prerequisite if future role-loss
workflows require automatic reconciliation.

## Staff Management V1 — Authorization foundation

The authoritative feature contract is in [STAFF_MANAGEMENT.md](STAFF_MANAGEMENT.md).
The reusable backend policy is implemented in
`staff_access.authorization` and routes the existing Staff Admin permission,
supported invitation/lifecycle service authority checks, and Django Admin
Staff role-assignment boundary through it.

The policy recognizes either an active CRM Administrator with a canonical active
assignment or an authenticated, active Django Superuser with a non-archived
linked Person. The Superuser exception is Staff Management-specific: it does
not grant general CRM, People, Marketing, Moderation or Privacy Administration
authority, create a CRM role, or alter Django privilege flags. Django
`is_staff` alone remains insufficient.

Reusable predicates include `can_access_staff_management`,
`is_eligible_staff_superuser`, `is_protected_staff_target`, `is_self_target`,
and operation-specific `authorize_staff_operation`. Current User privilege
flags classify technical targets; Person classification alone does not.
Ordinary CRM administrators are denied self-targeted administrative operations
and prohibited mutations against `is_staff` or `is_superuser` targets. Eligible
Superusers remain subject to self-target restrictions and later governance
checks.

Authorization denials at the policy boundary record a safe,
attributable `STAFF_AUTHORIZATION_DENIED` audit event. No passwords, tokens,
emails, raw payloads or unnecessary personal data are recorded. Audit failure
remains fail-closed. This is not complete lifecycle audit coverage.

The `StaffAdminPermission` route boundary now records the same event for
authenticated operators who fail the Staff Management admission predicate.
Anonymous denials are intentionally not persisted to avoid audit amplification
from ordinary public traffic. Route denials use a fixed operation and source
and do not include request bodies, query values, credentials, tokens or target
identifiers. Mutation-service denials remain independently audited at their
authoritative service boundary, so a single denied request is not recorded by
both layers.

The legacy public
`POST /api/v1/staff/invitations/<invitation_id>/<token>/redeem/` endpoint uses
the configured `staff_invitation_accept` scoped throttle (`10/hour`). Token
digest verification, expiry, single-use and privacy-safe error behavior remain
unchanged. The newer public inspection and acceptance endpoints retain their
existing separate throttle scopes.

Security finding status: **STAFF-AUTH-002 Implemented / Verified (focused)**
for route-boundary denial auditing, with focused regression coverage prepared
and executed for authenticated, anonymous and audit-persistence-failure paths.
**STAFF-AUTH-003 Implemented / Verified (scope/configuration)** for legacy invitation
redemption throttling; token, expiry, single-use and activation compatibility
are covered by focused regression evidence. **STAFF-AUTH-001 remains Confirmed / Intentionally
Retained by explicit project-owner exception**: Django Admin password mutation
behavior is unchanged, and this exception is not security remediation. FE-002
and FE-003 remain Deferred — Post V1.

Historical authorization-foundation verification: the focused Staff Management authorization, staff
lifecycle and invitation regression set passed **79/79**; the affected
authentication, session-revocation, GDPR privacy-governance and audit set
passed **39/39**. These results are local isolated test evidence only.

The current implementation enforces one active CRM-family role, two-person
approval for CRM Administrator authority, protected technical accounts,
final-Administrator continuity, independent staff/account lifecycles, and
automatic suspension of individual privacy grants on staff deactivation.
Full-suite and deployment verification remain separate acceptance evidence.

CRM role-family integrity adds explicit family metadata. Canonical CRM roles carry
the `CRM` family; supported role assignment, reactivation, revocation and
replacement paths use the authoritative services and preserve historical
assignments. One active, unrevoked assignment per User and non-null role family
is database-constrained by `staff_access_one_active_role_family` after
`staff_access.0009_role_family_integrity` is applied.

Final Administrator continuity uses active User state, non-archived Person
linkage, active canonical CRM_ADMIN role and active unrevoked assignment.
Superuser status alone is not sufficient. CRM_ADMIN row locking serializes
supported continuity decisions. This does not implement Administrator approval
or account lifecycle workflows.

Django Admin role assignment, reactivation and revocation actions invoke the
same protected-target and self-target policy before calling the authoritative
services. Direct unrestricted database administration remains outside the
application trust boundary.

### Privacy permission projections

The reusable privacy projection is read-only and derives from the centralized
evaluator. Ordinary permissions require an active account in `ACTIVE` lifecycle
state, `STAFF` identity and an active canonical CRM role. Active restrictions
override active grants and role defaults; suspended and revoked grants remain
ineffective. The audited superuser bypass additionally requires an active,
non-archived Person and `ACTIVE` account lifecycle state. Staff Detail uses the
existing governed privacy-read boundary; Staff Management access alone does not
disclose capability assignments or permission sources. Role previews are
hypothetical and never authorize or persist the eventual role change.

Staff reactivation is backend-authoritative and requires evidence of prior
operational Staff access. Viewer and Manager restoration is immediate only for
an active eligible account; Administrator restoration remains independently
approved. Existing pending invitation-backed reactivation requests are not
automatically consumed or activated by this rule.
## Events V1 location safeguards

Location freshness and snapshot refresh are backend-authoritative. Freshness
requires `EVENTS_LOCATION_SNAPSHOT_REFRESH`; restricted differences are exposed
only with `EVENTS_LOCATION_RESTRICTED_READ`, and applying a refresh that changes
restricted content additionally requires `EVENTS_LOCATION_RESTRICTED_MANAGE`.
Preview revisions are checked again under row locks, and bulk refresh validates
all selected records before writing any snapshot. Event and EventSeries Admin
create/update paths call the same location services, so source consistency,
Venue/Space availability, server-owned snapshots and publication checks are
not bypassed by those forms. No Django superuser issue is changed here.

## Events V1 photograph authorization

CRM Venue and Space photograph reads and protected delivery require both `EVENTS_READ` and `EVENTS_VENUE_OPERATIONS_READ`. CRM upload, metadata update, cover replacement, reorder, and soft removal require both `EVENTS_VENUE_MANAGE` and `EVENTS_VENUE_OPERATIONS_MANAGE`. Backend lookups bind every CRM operation to the requested parent and photo ID. Django Admin remains a trusted administrative and technical interface governed by standard Django Admin authentication and model permissions; it is not subject to these CRM capability gates. This does not alter ordinary CRM API authorization. Runtime authorization and regression execution remain unverified.

## Events V1 Speaker, assignment and photograph authorization

Speaker domain services reuse backend Events create/edit/archive/restore
capabilities for staff-wide management and perform request-time capability
evaluation. Privacy restriction changes use the narrowly scoped
`SPEAKER_PRIVACY_MANAGE` capability, registered by `staff_access.0017` without
role defaults; no role is silently activated by this phase. Privacy operations
require a mandatory normalized justification, lock the Speaker row, recheck
capability and lifecycle state, check the required expected revision, and write
a privacy-domain audit event atomically. Denials are safely audited and fail
closed. The Phase 2 staff API maps directory/detail reads to `EVENTS_READ`, creation to
`EVENTS_CREATE`, profile updates to `EVENTS_EDIT`, lifecycle actions to
`EVENTS_ARCHIVE`/`EVENTS_RESTORE`, privacy actions to
`SPEAKER_PRIVACY_MANAGE`, and protected privacy history to
`PRIVACY_AUDIT_READ`. Speaker serializers expose explicit allowlists and all
API writes delegate to domain services. Ordinary activity is operational-only;
protected history uses the privacy queryset and hashed authorization target
scope. Event and Event Series assignment services add parent/Speaker ownership,
revision, archive/privacy eligibility and transactional audit checks; Event
assignments use `EVENTS_EDIT`, Series assignments use `EVENTS_SERIES_MANAGE`,
and reads use `EVENTS_READ`. Speaker photographs use `EVENTS_EDIT` for mutation,
`EVENTS_READ` for protected delivery, and the same Speaker ownership and
revision boundary. Runtime authorization and executed regression coverage remain
**Unverified** until final hardening. No public, Mobile or Community Speaker
endpoint is introduced.

## Agenda archived-Event write boundary

**Implemented; focused runtime verification passed.** `EVENTS_READ` continues
to permit historical Agenda reads, while the backend rechecks the locked Event
inside every Agenda-affecting write service. `EVENTS_EDIT` does not override an
archived Event: item create/update/removal, Agenda publish/unpublish, schedule
validation/rescheduling, and Event Speaker assignment changes are rejected
with a privacy-safe controlled error until the Event is restored. Ownership and
capability checks remain authoritative and run within the existing service
transactions. There is no bulk Agenda mutation endpoint; the tested nested and
alternative service paths share the same parent lifecycle boundary.

## Sponsor profile API authorization and denial handling

Sponsor profile endpoints use CRM session authentication and active CRM role
admission. CRM Admin and Manager may manage profiles; CRM Viewer is read-only
and receives privacy-safe projections. Archive and restoration are Admin-only.
Sponsor authorization denials are recorded with the existing append-only audit
service using safe operation and reason codes, hashed resource references and
no request payload or restricted field values. Denial auditing is duplicate
guarded and cannot convert a denied operation into an authorized one. Sponsor
directory, detail, mutation, duplicate-review and activity responses enforce
`Cache-Control: private, no-store`.

Sponsorship arrangement and nested contribution/commitment endpoints use the
same CRM-session admission boundary. Admins and Managers may perform
commercial mutations with revision protection; Viewers receive only the
non-confidential read projection. Financial amounts, agreement terms,
estimated values and private notes are omitted for Viewers, and submitted
restricted fields are rejected rather than silently accepted. Cross-arrangement
child identifiers are parent-scoped. Arrangement denials use the same safe,
duplicate-guarded audit pattern and all arrangement responses are private and
non-cacheable.

Arrangement directory search is role-projected: CRM Viewers cannot search or
infer agreement summaries, private commercial notes or restricted fields;
Admins and Managers retain authorized private-term search. Nested arrangement
mutations distinguish new obligations from historical fulfilment. New child
records are denied for archived Sponsors, naturally ended arrangements and
terminated or cancelled arrangements. Existing obligations may receive
authorized fulfilment-status updates after expiry or closure, with parent and
child revision checks; ordinary historical rewriting remains restricted.
### Sponsor media authorization

Sponsor branding metadata and protected image access require an authenticated
active CRM role. CRM Admin and CRM Manager capabilities are required for
branding and agreement-document upload, replacement, metadata mutation and
soft removal. CRM Viewers do not receive agreement-document metadata or
binary access, and cannot mutate branding. Every media route rechecks the
Sponsor or arrangement parent scope, lifecycle restrictions and current
session capability; denial events use privacy-safe operation and reason codes.

### Public Sponsor recognition

Public recognition is a separate unauthenticated read surface, not a Sponsor
directory or arbitrary Sponsor lookup. The API rechecks public Event or Series
visibility, publication/lifecycle state, arrangement dates, explicit
authorization, exclusions, suppression, Sponsor lifecycle and historical
withdrawal before returning a row or logo. Public serializers never reuse CRM
projections or disclose private commercial, representative, audit, revision,
provenance or storage-key data.
Historical descriptions and websites are current public-safe Sponsor fields by
approved contract; historical display names, branding and ordering remain
snapshot-derived and are never reconstructed from current Sponsor data.

## Phase 3B participation and ticket capabilities

Migration `staff_access.0019_event_participation_capabilities` registers the
additive capabilities `EVENTS_PARTICIPATION_READ`,
`EVENTS_PARTICIPATION_MANAGE`, `EVENTS_TICKET_RESEND`,
`EVENTS_TICKET_REPLACE` and `EVENTS_PARTICIPATION_OVERRIDE`. CRM Viewer
defaults to read-only participation access and receives none of the mutation,
replacement or override capabilities. Manager defaults include participation
read/manage and ticket resend; replacement and override remain separately
grantable through existing governed capability assignment and audit workflows.
CRM Admin receives all five defaults. No endpoint is introduced or activated
in Phase 3B, so backend enforcement and runtime revocation remain unverified.
The evaluator also fails closed for individual participation/ticket mutation
grants when the active CRM role is Viewer-only; a Viewer cannot be elevated by
an explicit grant. Manager/Admin governed grants remain evaluated normally.

## Phase 3C lifecycle service authorization

Lifecycle mutation is backend-authoritative and remains behind the existing
capability framework. Owner registration/cancellation/reconfirmation paths are
identity-scoped; staff Contact reconfirmation requires
`EVENTS_PARTICIPATION_MANAGE`; administrative lifecycle overrides require
`EVENTS_PARTICIPATION_OVERRIDE` and a bounded justification. CRM Viewer remains
strictly read-only. Every privileged lifecycle mutation records an audit event.

The mandatory access-control checklist is implemented at the service boundary
for deny-by-default capability checks, owner/resource scope, stale account
revalidation, and privileged-operation auditing. Endpoint-level 401/403,
horizontal/vertical escalation, response exposure, and executed functional
regression evidence remain **Unverified** because Phase 3C adds no routes and
tests are intentionally not executed. Exact stakeholder 124-criterion numbered
traceability remains outstanding; no numbered coverage is claimed.

## Phase 3F.4D reconfirmation expiry authorization

Significant Event changes materialize overdue pending reconfirmations through
the existing locked expiry service before evaluating a new reconfirmation
window. This preserves ticket revocation, derived-capacity release and audit
attribution; expired participation cannot be revived by Event configuration
changes. Runtime concurrency and end-to-end authorization verification remain
unverified until Phase 9.

## Phase 3F.5B eligibility impact authorization

Eligibility-impact preview and confirmation reuse `EVENTS_EDIT` and require
`EVENTS_PARTICIPATION_READ` for affected-participant projections. No new
capability or role-default change was introduced. The backend binds signed
15-minute confirmation tokens to the actor, Event, configuration revision and
proposed policy. Contact details and ticket credentials are excluded. Ordinary
configuration updates are rejected when they would invalidate existing native
participation without explicit impact confirmation. Runtime authorization,
concurrency and token replay verification remain unverified until Phase 9.

## Phase 3D credential and notification authorization

Ticket retrieval and credential verification require an authenticated owner or
the existing `EVENTS_PARTICIPATION_READ` capability. Replacement requires
`EVENTS_TICKET_REPLACE` plus a bounded justification; resend requires
`EVENTS_TICKET_RESEND` and is rate limited. Resource scope is checked after
locking the Event and Participation, and effective validity is re-evaluated at
use time. CRM Viewer receives no replacement, resend or override mutation
capabilities. No public ticket-sharing endpoint is introduced.

Credential and provider failures fail closed without logging secrets. Event
notification jobs revalidate recipient and resource state after claim, detect
obsolete versions, and never perform provider network calls while holding
database locks. Runtime endpoint verification and executed security tests remain
**Unverified** because no endpoints are activated and tests are deferred.

## Phase 3F.7 personal participation authorization

The Community participation read endpoint uses an explicit
`CommunitySessionAuthentication` boundary and `IsAuthenticated`. It derives
Person identity only from the authenticated User, requires active account,
active Membership and eligible non-archived Person state, and rejects CRM
sessions and Mobile JWT credentials. It returns only the caller's NATIVE/STAFF
native participation; Event discovery and owner-scoped access to unpublished or
subsequently hidden Events remain separate concerns.

The projection is privacy-safe and read-only: no numeric identifiers, contact
details, other participants, capacity counts, historical tickets, credentials
or cryptographic metadata are returned. Authorization denials use the existing
privacy-safe audit path. Runtime endpoint and executed regression verification
remain **Unverified** because tests are deferred.

## Phase 3F.8 participation mutation authorization

Join, Cancel, Rejoin and Reconfirm use the same explicit
`CommunitySessionAuthentication` boundary as the personal read projection.
Person identity is derived only from the authenticated User; no client-supplied
Person or participation owner is accepted. Each command resolves the Event and
caller-owned NATIVE/STAFF native participation server-side, rejects CRM and
Mobile credentials, and reuses the existing lifecycle services for in-transaction
eligibility, capacity, ticket, audit and notification enforcement.

The mutation responses contain only the Phase 3F.7 privacy-safe projection.
Conflict and stale-version errors are controlled; credentials and internal
metadata are not returned. CSRF enforcement remains provided by the Django
session authenticator. Runtime and PostgreSQL concurrency verification remain
**Unverified** because tests are deferred.

## Phase 3F.9 My Events authorization

The My Events queryset requires the Community session boundary, active account,
active Membership and eligible non-archived Person. It derives the Person only
from the authenticated User and filters participation ownership before category
classification, counting or pagination. CRM sessions, Mobile JWTs and anonymous
requests are rejected; unpublished or subsequently hidden Events are included
only when they have the caller's native participation.

The response reuses the bounded personal projection and contains no other
participants, contact details, capacity counts, internal identifiers, CRM
metadata or credentials. Authorization denials retain the existing privacy-safe
audit path. Runtime and query-efficiency verification remain **Unverified**.
