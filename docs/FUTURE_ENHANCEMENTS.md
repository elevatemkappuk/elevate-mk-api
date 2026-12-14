# Elevate MK — Future Enhancements

## Purpose

This document tracks approved future enhancements that are intentionally excluded from the current implementation scope.

An enhancement recorded here does not constitute authorization to implement it. Each enhancement requires separate requirements review, architectural assessment and explicit implementation approval.

## Official Elevate MK email branding redesign

Status: **Deferred.** The Event notification templates currently use an
approved interim participant-facing design: text-only ELEVATE MK branding,
inline email-safe styling, and a constrained palette. A future official
branding and email identity redesign may replace this interim treatment after
brand assets, typography, accessibility, responsive email-client behavior,
support identity and cross-channel consistency are separately approved.
The interim Step 27A.6 design must remain functional and must not be treated as
the final official brand system.

## Community mockup functional gap assessment

Assessment status: **Completed read-only assessment; not an implementation
authorization.** This checkpoint records the comparison of the supplied
Community landing mockup with the current API, Community and CRM capabilities.
It uses the following classifications: **Implemented**, **Partial**,
**Backend/domain only**, **Not implemented**, and **Deferred/proposed**.

### Current implemented domains

- **Identity and member access:** Join, membership eligibility, account setup,
  authenticated sessions, guarded Community routes, password recovery and
  account management are available.
- **Member profile:** My Profile, Edit Profile, Account & Preferences, profile
  completion, private profile photos and the shared Community design system
  improvements are retained as completed application work.
- **Directory and connections:** Privacy-aware member discovery, profiles,
  connection requests and accepted-connection contact access are available.
- **Community Feed:** Purpose-led asks, offers, opportunities and updates,
  audience visibility, replies, reporting and bounded moderation are available.
- **Event content and discovery:** Authorized Event discovery, detail content,
  related Speakers, Sponsors and Series, media, calendar download, sharing and
  the request-time Next Event selection are implemented/source-inspected.
  Next Event is based on the earliest eligible published upcoming Event and
  excludes cancelled and postponed Events; it is not staff-selected promotion.

### Partial or domain-only functionality

- **Community landing integration:** A limited member dashboard/feed preview is
  available, while full feed filtering and pagination remain in the dedicated
  Community workspace. The unified landing redesign and its runtime acceptance
  are temporarily paused.
- **Event promotion:** Event governance, promotional fields and approved media
  exist in backend/CRM work. Community authenticated members receive full
  authorized Event content; the future guest/Mobile/Public-site promotional
  preview experience is not a general Community member-offers or advertising
  system.
- **Search:** Directory member search and Event-specific search are available;
  cross-domain global search is not.
- **Business management:** CRM staff People, business, Sponsor and sponsorship
  workflows exist, but no member-facing Community business-management or
  ownership experience is integrated.
- **EventParticipation:** Backend records support existing domain/import needs,
  but no consumer registration, Going, participation or attendee API/UI is
  available.

### Missing mockup functionality

The following capabilities shown or implied by the mockup are not currently
implemented for Community: member Event Participation/Going, Saved Events,
attendee visibility, ticketing, payments/refunds, waiting lists, attendance or
QR check-in, Event networking, direct messaging, unread/push notifications,
Event reminders/change notices, personalized People-to-meet recommendations,
member-facing business management, cross-domain global search, and partner or
member advertising placements. These gaps must not be represented by empty or
fabricated cards.

Event promotional previews are a separate, sanitized audience-authorized
representation of an Event for future guest/Mobile/Public-site use. They are
not Featured Event designation, future member offers, or partner advertising.
Member offers require separate business, moderation, privacy and attribution
requirements. Partner advertising requires separate commercial, CRM,
disclosure and campaign-governance requirements. None is authorized by this
assessment.

### Cross-domain dependencies and proposed sequence

The following is a proposed planning sequence only and does not approve any
work:

1. Complete Phase 2 implementation and Phase 2.12 hardening: runtime Event
   detail and related-resource verification, authentication/authorization
   failure states, protected media, canonical URL/origin behavior, migration
   parity, browser acceptance and documentation consistency.
2. Define a shared Participation contract across API, Community and Mobile,
   including privacy, capacity, cancellation and revocation rules.
3. Add ticketing, payments/refunds and waiting lists only after Participation,
   finance, reconciliation and audit contracts are approved.
4. Add attendance/QR check-in, notifications and Event reminders with explicit
   retention, consent and operational controls.
5. Add Event networking using the existing Connections foundation, followed by
   member-facing business workflows with CRM/API ownership boundaries.
6. Add privacy-aware global search and separately review promotional previews,
   member offers and partner advertising.
7. Resume Mobile Event development only after shared Participation, notification
   and media contracts are stable and explicitly authorized.

The unified Community homepage redesign and Mobile implementation are
temporarily deferred for stakeholder review. Existing Profile, Edit Profile,
Account & Preferences and shared design-system work is preserved and is not
reclassified as deferred.

### Outstanding Phase 2 implementation and verification

The assessment does not close the remaining Phase 2 acceptance work. The
outstanding record includes runtime/authenticated verification of Event detail,
related-resource authorization and failure handling; protected media behavior;
canonical sharing/origin integration; migration and deployment parity; and
final cross-repository documentation consistency. Automated tests, browser UAT
and final hardening remain subject to the project testing policy and must not be
reported as passed without execution evidence.

## H7 deferral reconciliation

These entries remain open deferrals, not resolved findings or permanent risk
acceptance. Their detailed sections retain the original evidence,
severity/confidence, mitigations, future requirements, regression expectations,
release-blocker assessment and re-evaluation conditions. H7 also preserves the
separately tracked Event Series revision enhancement, Venue booking-conflict or
reservation behavior, and incomplete legacy CRM shared-component adoption.
None is implemented or silently reclassified by the documentation stage.

## Enhancement Register

| ID     | Enhancement                                 | Status   | Target  |
| ------ | ------------------------------------------- | -------- | ------- |
| FE-001 | Unified Physical Identity & Account Linking | Deferred | Post V1 |
| SPONSOR-IDENTITY-001 | Optional cross-domain identity linkage | Deferred — not authorized for Sponsor Management V1 | Future separately approved identity-integration phase |
| FE-002 | Exceptional Account Recovery                | Deferred | Post V1 |
| FE-003 | Django Admin Password Security Hardening    | Deferred | Post V1 |
| EVENTS-AUDIT-001 | Protected denial-audit durability during audit persistence failure | Deferred | Final Events Foundation hardening |
| EVENTS-MEDIA-001 | Server-authoritative media content validation | Implemented for JPEG/PNG/WebP/PDF; MP4 remains framing-only | Phase 9.3 residual media hardening |
| EVENTS-MEDIA-002 | Media concurrency and stale-update protection | Implemented for Event/Event Series EventMedia; service boundary and post-commit cleanup remediated | Phase 9.3 evidence and release verification |
| EVENTS-MEDIA-003 | Audience-based media authorization | Deferred - stakeholder-approved open risk | Future Events media authorization phase / H8 risk review |
| EVENTS-REVISION-001 | General Event optimistic revision protection | Deferred | Separately authorized future Events hardening |
| EVENTS-AUTO-COMPLETION-001 | Automatic completion of eligible Events | Deferred | Separately authorized Events lifecycle enhancement |

## FE-001 — Unified Physical Identity & Account Linking

### Status

Deferred — Not authorized for implementation.

### Background

Elevate MK supports independent Staff and Community identities.

The same physical individual may have separate Person and User records for their professional staff responsibilities and personal Community membership.

Each identity maintains its own authentication credentials, permissions, relationships and account lifecycle.

### Objective

Introduce a controlled identity-linking mechanism that allows multiple independent Person and User records to be associated with the same physical individual without merging their operational identities.

### Proposed Capabilities

- Link Staff and Community identities belonging to the same physical individual.
- Preserve existing Person and User identifiers.
- Support authorized linking and unlinking.
- Require appropriate identity verification.
- Maintain complete audit history.
- Enforce privacy-aware access to linked identity relationships.
- Support coordinated GDPR data-subject requests.
- Support accurate reporting of unique physical individuals.
- Support future cross-application identity management.

### Architectural Constraints

- Preserve independent login emails and passwords.
- Preserve independent authentication sessions.
- Preserve independent account lifecycles.
- Preserve Staff roles and privacy capabilities.
- Preserve Community memberships and relationships.
- Never automatically inherit or transfer permissions between linked identities.
- Never grant access to another account merely because an identity relationship exists.
- Do not automatically link identities based on matching names, email addresses or telephone numbers.
- Do not automatically merge Person or User records.

The future identity-linking layer must complement rather than replace the existing identity architecture.

### Future Design Considerations

Before implementation, assess:

- Identity-linking data model and relationship constraints.
- Identity verification requirements.
- Linking and unlinking authorization.
- GDPR implications and lawful processing basis.
- Field-level privacy controls.
- Audit and historical relationship retention.
- Reporting and unique-person aggregation.
- API, CRM, Community and Mobile integration.
- Security implications and account isolation.

### Dependencies

- Stable Staff and Community identity separation.
- Established account-security infrastructure.
- Existing privacy and authorization controls.
- Centralized audit infrastructure.

### Implementation Authorization

Not authorized.

This enhancement does not block current Staff Management or Community development.

### Scope boundary

FE-001 covers future linking of existing Staff and Community identities. It
does not authorize or require linkage for Speakers or Sponsors. Optional
Speaker-to-Person and individual-Sponsor-to-Person linkage is tracked
separately under `SPONSOR-IDENTITY-001`.

## SPONSOR-IDENTITY-001 — Optional cross-domain identity linkage

### Status

Deferred — not authorized for Sponsor Management V1.

### Background

People, Speakers and Sponsors maintain independent domain identities where
appropriate. External Speakers and individual Sponsors must not be required to
register as Community Members or create canonical Person records solely to
participate in their respective domains.

The same individual may independently exist across multiple domains, creating
potential opportunities for future identity reconciliation. This enhancement
is separate from `FE-001`, which concerns future Staff and Community identity
linking.

### Proposed capabilities

- Optional Speaker-to-Person linkage.
- Optional individual Sponsor-to-Person linkage.
- Linking existing independent profiles to existing Person records.
- Controlled identity reconciliation.
- Permission-aware cross-domain relationship discovery.
- Unified views of an individual's involvement with Elevate MK.
- Improved support for personal-data access and privacy requests.
- Audited linking and unlinking operations.
- Independent domain-specific contact information and lifecycle management.

### Architectural safeguards

- Person linkage remains optional for Speakers and individual Sponsors.
- External individuals remain registrable without Person records.
- No automatic Person, Membership, User, staff-access or marketing-subscription creation.
- No automatic identity matching, merging or contact synchronization.
- Linking records do not automatically grant cross-domain access.
- Existing authorization, privacy and publication boundaries remain effective.
- Archiving or unlinking one record does not automatically archive unrelated domain records.
- Organizations are not represented as Person records.

### Sponsor Management V1 exclusion

Sponsor Management V1 must not introduce:

- Sponsor-to-Person foreign keys.
- Representative-to-Person foreign keys.
- Speculative nullable linkage fields.
- Cross-domain identity-reconciliation services.
- Automatic synchronization infrastructure.
- Changes to the existing Speaker identity model.

### Implementation prerequisites

- Demonstrated business requirements.
- Separate stakeholder approval.
- Architecture review.
- Security and privacy review.
- Explicit data ownership and lifecycle rules.
- Controlled migration and reconciliation planning.

Implementation is not authorized. This entry records deferred future
functionality and does not change the approved independent identity boundary
for Sponsor Management V1.

## FE-002 — Exceptional Account Recovery

### Status

Deferred — Post V1.

### Implementation Authorization

Not authorized.

### Objective

Provide a secure, controlled internal recovery mechanism for accounts whose
owners have lost access to their registered login email and existing
authentication credentials.

### Previously Approved Requirements

- Initiation by an eligible Django superuser only.
- Independent identity verification.
- Mandatory recovery reason.
- Structured, privacy-safe verification evidence.
- Second eligible superuser approval for protected technical accounts.
- Independent authorized Administrator approval for non-technical CRM Administrator accounts.
- No self-approved privileged recovery.
- Verification of the replacement login email.
- Account-owner password setup.
- Secure, expiring, single-use recovery credentials.
- Global credential and session invalidation.
- Mandatory audit persistence.
- Preservation of User and Person identifiers.
- Preservation of Staff roles, Membership and authorization history.
- Preservation of privacy restrictions.
- No automatic restoration of suspended privacy grants.
- No automatic account enablement or Staff reactivation.
- Strict separation of Staff and Community identities.
- Restricted internal operator interface.
- No standard CRM recovery interface unless separately approved.

### Architectural Constraints

- Reuse existing account-security, authorization, credential-revocation, audit and transactional-email infrastructure where appropriate.
- Do not merge Staff and Community identities or change their independent authentication boundaries.
- Do not expose recovery credentials, passwords, tokens or unnecessary identity evidence to operators or clients.
- Preserve Staff roles, Membership, privacy restrictions, account lifecycle state and historical audit evidence.
- Require explicit eligibility, independent approvals and server-side authorization for every privileged recovery action.
- Do not automatically enable disabled accounts, reactivate Staff access or restore suspended privacy grants.
- Do not treat ordinary Django Admin password or email editing as the permanent recovery architecture.

### Temporary V1 Recovery Boundary

Existing restricted Django Admin functionality may remain available as a
temporary internal operational boundary only where its current permissions and
field restrictions allow it. It is not a substitute for the approved
exceptional recovery requirements above. The Django Admin password-change path
requires separate security review because standard password hashing and
validation do not, by themselves, provide the project’s complete credential
revocation, pending-request invalidation and lifecycle-audit guarantees.

### Dependencies

- Stable Staff and Community identity separation.
- Established account-security and credential-revocation infrastructure.
- Existing Staff authorization, administrator continuity and approval governance.
- Centralized audit and transactional email infrastructure.
- Independent identity and replacement-email verification design.

### Implementation Authorization

Not authorized. This enhancement does not block current Staff Management or
Community development.

## FE-003 — Django Admin Password Security Hardening

### Status

Deferred — Post V1.

### Implementation Authorization

Not authorized.

### Background

The Django Admin security review identified that direct administrative password
changes bypass several established account-security controls.

### Known Security Gaps

- Ordinary CRM Administrators can directly change User passwords.
- Shared credential-revocation services are not invoked.
- Mobile credentials are not explicitly revoked.
- CRM session-version invalidation is missing.
- Mandatory recovery reasons and lifecycle audit evidence are missing.
- Protected technical-account safeguards are incomplete.
- Disabled and pending-activation account restrictions are not enforced.
- Pending email-change requests and incompatible governance records are not invalidated.

### Future Requirements

- Restrict direct administrative password changes to eligible Django superusers.
- Enforce protected-account and account lifecycle safeguards.
- Require a mandatory reason.
- Reuse shared credential-revocation infrastructure.
- Invalidate incompatible pending security requests.
- Require transactional audit persistence.
- Preserve Django password validation and hashing.
- Preserve account identity, roles, Membership and privacy permissions.
- Prevent unauthorized direct login-email changes.
- Prepare permanent security regression tests.

### Dependencies

Coordinate with FE-002 — Exceptional Account Recovery to avoid duplicate
implementation.

### Interim Operational Guidance

Prefer the existing administrative password-reset workflow.

Direct Django Admin password changes are not equivalent to secure exceptional
account recovery.

The identified security gaps remain unresolved and must remain visible during
final security review.

Deferral does not constitute security remediation or acceptance of residual
risk for production release.

---

## EVENTS-MEDIA-001 — Server-authoritative media content validation

### Status, severity and confidence

- Status: Deferred — stakeholder-approved open risk; remediation pending.
- Severity: Medium.
- Confidence: High; confirmed by independent H3A OWASP source inspection.
- Target: H8 explicit risk review and separately authorized Events hardening.
- Deferral is not remediation or permanent risk acceptance.

### Original finding and OWASP evidence

The original OWASP finding is that Event and Event Series upload validation
relies on client-declared MIME values without independently verifying file
contents. H3A confirmed the current implementation at:

- `elevate-mk-api/events/services.py:1364-1376`, where the allowlist, format
  checks and size decisions use `uploaded_file.content_type`.
- `elevate-mk-api/events/services.py:1449-1452`, where that value is persisted
  as `media.mime_type`.
- `elevate-mk-api/events/views.py:663-670`, where protected preview responses
  use the persisted media type.

Runtime exploitability, deployed browser interpretation and storage behaviour
were not verified. The finding remains open and has not been remediated.

### Current behaviour and mitigating controls

Current Event/Event Series media uploads enforce an allowed declared MIME
allowlist, media-kind compatibility and file-size limits. Event and Series
ownership, active-cover uniqueness and creation transactions provide additional
database and transaction controls. Protected delivery checks authentication,
capability, parent ownership and active media state, and uses private response
headers. Existing Speaker photograph and Venue/Space image paths independently
parse and re-encode supported images through the existing Pillow-based
infrastructure; those safeguards remain preserved and are not deferred here.

These controls do not establish that Event/Event Series bytes match the
declared type, reject every malformed file, or make a verified type authoritative.
The remaining risks include content confusion, unsafe downstream handling,
incorrect browser interpretation and resource-consumption exposure.

### Stakeholder-approved deferral and future approach

The stakeholder explicitly deferred implementation until H8. The future change
must reuse the existing validated image infrastructure where appropriate and
must:

- Validate file contents server-side and persist only the verified content type.
- Validate JPEG, PNG and WebP using the existing image validation/re-encoding
  infrastructure.
- Add safe MP4 and PDF content validation appropriate to their supported formats.
- Reject malformed files, unsupported formats and declared/content mismatches.
- Preserve JPEG, PNG, WebP, MP4 and PDF support restrictions.
- Preserve file-size, dimension, decompression and other resource-consumption
  safeguards.
- Preserve compatibility with legitimate existing uploads.

No migration is expected if the existing media metadata fields remain sufficient,
but storage metadata, backfill or contract changes must be assessed before
implementation. Separate implementation authorization is required.

### Required verification and earlier reassessment

H8 must include targeted security and regression tests for valid uploads,
malformed files, MIME spoofing, content mismatch, MP4/PDF handling, size and
resource limits, detected-type persistence and protected delivery. Reassess
earlier if media becomes publicly or member accessible, a content-handling
incident occurs, storage or preview behaviour changes, or new upload formats
are introduced.

---

## EVENTS-MEDIA-002 — Media concurrency and stale-update protection

### Status, severity and confidence

- Status: Deferred — stakeholder-approved open risk; remediation pending.
- Severity: Medium.
- Confidence: High; confirmed by independent H3A OWASP source inspection.
- Target: H8 explicit risk review and separately authorized Events hardening.
- Deferral is not remediation or permanent risk acceptance.

### Original finding and OWASP evidence

The original OWASP finding is that ordinary Event/Event Series media mutations
do not consistently use target-row locking or stale-revision protection. H3A
confirmed the current implementation at:

- `elevate-mk-api/events/services.py:1482-1511`, where ordinary media updates
  (This specific EventMedia finding was remediated in Phase 9.3 through
  `EventMedia.revision`, expected-revision API validation and owner-first row
  locking; the historical finding is retained here for provenance.)
- `elevate-mk-api/events/services.py:1580-1590`, where removal lacks target-row
  locking and stale-state protection.
- `elevate-mk-api/events/views.py:581-590`, where the target is first obtained
  through an ordinary read.

Runtime PostgreSQL race behaviour and storage failure behaviour were not
verified. The finding remains open and has not been remediated.

### Current behaviour and mitigating controls

Media creation and selected cover/reorder operations use transactions and owner
or sibling locking. Active-cover database constraints, parent ownership filters,
transactionally coupled audit writes and some post-commit storage cleanup reduce
the risk. Existing Speaker photograph and Venue/Space image mutation paths retain
their established Speaker revision, row-locking, image validation and cleanup
safeguards; this deferral does not weaken them.

The remaining risks are stale metadata overwrites, unintended concurrent removal
or restoration, cover-state conflicts, inconsistent database/storage state and
cleanup of an object changed by another operation.

### Stakeholder-approved deferral and future approach

The stakeholder explicitly deferred implementation until H8. The future change
must assess the shared media mutation boundary and should:

- Apply consistent media-row locking for update, replacement, removal,
  restoration and related cleanup operations.
- Define and document a standardized lock acquisition order across parent,
  media and related cover rows.
- Introduce independent media revision protection where required.
- Reject stale mutations with controlled conflict responses using existing API
  conventions.
- Preserve active-cover consistency under concurrent replacement/removal.
- Use transaction-aware storage cleanup, including post-commit deletion and
  safe handling of cleanup failures.
- Preserve audit rollback when database or audit persistence fails.

Independent media revisions would likely require a database migration, API
expected-revision contract, CRM compatibility work and a controlled rollout.
Those dependencies must be designed and authorized separately; no migration or
contract change is included in this deferral.

### Required verification and earlier reassessment

H8 must include PostgreSQL concurrency tests for simultaneous media update,
replacement, removal, restoration, cover replacement and reorder operations;
stale-revision conflict tests; storage cleanup failure tests; audit rollback
tests; and database/storage consistency checks. Reassess earlier if a stale
mutation, unintended removal, cover inconsistency, storage cleanup incident or
related data-integrity defect is observed.

---

## EVENTS-MEDIA-003 — Audience-based media authorization

### Status and evidence

- Status: Deferred — stakeholder-approved future backend enforcement; not
  remediated.
- Severity/confidence: Severity remains to be assigned during the explicit H8
  risk review; confidence is unverified because the exact future audience
  policy has not been approved.
- Original audit concern: `EventMedia.access_mode` may be presented as an
  audience boundary without a corresponding audience-specific authorization
  decision.
- Current implementation: `access_mode` is descriptive metadata. Existing
  protected media access continues to use the current authenticated staff,
  capability and parent-resource authorization rules; `access_mode` is not
  currently an independent audience authorization boundary.

### Future requirements and controls

The future phase must approve a complete audience matrix before implementation,
covering supported audiences, staff, members, public access, parent-resource
visibility, publication and lifecycle interaction, protected delivery, signed
URLs, cache and permission invalidation, and permission-aware API projections.
Backend-authoritative eligibility and authorization regression tests are
required. Existing protected delivery controls and current media visibility are
preserved until that separate authorization is approved.

The exact `access_mode` values must not be treated as a complete permission
policy. Earlier reassessment is required if UI wording implies audience
enforcement, a public/member-facing media workflow is introduced, or an
access-mode mismatch exposes media outside the current protected delivery
policy. No migration is currently required by this documentation-only
deferral; future persistence or projection changes may require a separately
reviewed migration.

---

## EVENTS-AUDIT-001 — Protected denial-audit durability during audit persistence failure

### Status

Deferred — remediation pending.

### Severity and target

- Severity: Medium.
- Target: Final Events Foundation hardening.
- Separate implementation authorization is required before remediation.

### Finding and verified source evidence

The original OWASP finding is that denial-audit evidence may not remain durable
when audit persistence fails. The Phase 2 source review verified the following:

- `elevate-mk-api/events/speaker_services.py:107-126` re-raises
  `PermissionDenied` after attempting the denial audit.
- `elevate-mk-api/events/speaker_views.py:34-54` uses the corresponding safe
  helper for API admission and capability denials.
- Unauthorized operations remain denied, no protected mutation is committed,
  and no protected data is returned by the denial path.
- Privacy-safe operational diagnostics are emitted without request bodies,
  credentials, justifications, or unnecessary personal data.
- Successful protected privacy mutations remain transactionally dependent on
  their privacy audit write; the write and state change are handled together at
  `elevate-mk-api/events/speaker_services.py:326-341`.

The authorization decision is fail-closed, but durable denial-audit evidence is
not guaranteed when the shared audit store is unavailable. Runtime exploitability
has not been verified and the finding has not been remediated.

### Deferral conditions

- The finding was identified through read-only OWASP source inspection.
- The user approved deferral until final Events Foundation hardening.
- Deferral is not permanent risk acceptance.
- The finding must be revisited before final Events Foundation acceptance.
- Future remediation must assess the shared audit infrastructure rather than
  introduce a Speaker-specific queue, retry system, or fallback store.
- Future work must define durable denial handling, privacy-safe diagnostics,
  outage behavior, and targeted denial-audit failure and successful-mutation
  rollback tests.

The corrected behavior is consistent with `docs/AUTHORIZATION.md`: anonymous
admission denials remain denied without persistent audit records, while
authenticated admission and capability denials remain audited. Audit failure
does not permit the protected action.

### Deferred future enhancement: Independently Durable Privacy and Security Audit Infrastructure

**Status: Deferred.** This is a future enhancement associated with
`EVENTS-AUDIT-001`, not a resolution, exception, or risk acceptance. The
original finding, severity, evidence, release-blocking classification and
history above remain unchanged. The finding remains release-blocking pending a
separate release-readiness decision.

**Objective:** Preserve mandatory privacy and security audit evidence during
primary PostgreSQL database outages while preserving the current fail-closed
authorization and audit behavior.

Redis is already available in the staging environment and should be evaluated
before introducing additional infrastructure. Redis is a candidate solution,
not an approved architectural decision. The evaluation must consider:

- existing Redis configuration and availability;
- Redis persistence and durability guarantees;
- Redis Streams versus transient Pub/Sub;
- eviction policies and capacity behavior;
- failure isolation from PostgreSQL;
- reliable audit replay and reconciliation;
- idempotency and duplicate prevention;
- audit ordering and integrity;
- GDPR, retention and deletion requirements;
- monitoring, alerting and operational recovery;
- production infrastructure and ownership requirements; and
- alternative durable storage if Redis is insufficient.

No Redis-based auditing, infrastructure configuration, dependency, migration or
application behavior change is authorized by this entry. Any future design
must remain centralized in the shared audit infrastructure, avoid sensitive
payloads, preserve rollback semantics for mandatory success audits, and add
focused outage, replay, ordering, duplicate and retention verification before
release consideration. Until then, denial authorization remains fail-closed
and audit persistence failures continue to be recorded as an unresolved
durability limitation rather than silently treated as resolved.

---

## EVENTS-REVISION-001 -- General Event optimistic revision protection

### Status

Deferred -- stakeholder-approved scope amendment; not authorized for current
hardening implementation.

### Background and verified limitation

The H2A Event revision architecture investigation is complete and remains an
accepted architecture investigation. Current Event ordinary updates,
lifecycle transitions, rescheduling and publication-worker processing use
transactional row locking and state validation, but the Event model has no
revision field and the API has no client-supplied `expected_revision` contract
or Event-specific stale-write conflict response.

Consequently, transactional locking reduces concurrent write races but does not
provide general optimistic stale-form detection for every Event mutation. A
stale authorized request may still overwrite a newer compatible Event state in
workflows that do not otherwise reject the transition. This limitation is
documented, not remediated, and runtime concurrency exploitability has not
been independently verified in this documentation update.

### Explicit deferral boundary

The following are intentionally excluded from the current hardening scope:

- Event revision fields or migrations.
- Mandatory Event `expected_revision` request contracts.
- Event-specific HTTP 409 revision conflicts.
- CRM Event revision integration or compatibility rollout.
- General Event Series revision protection.

Existing Speaker, Speaker assignment and Speaker photograph revision
protection remains in scope and must not be weakened.

This deferral is not permanent risk acceptance and is not a completed
concurrency control. Separate requirements review, architecture assessment,
API/CRM compatibility planning, migration authorization and targeted
concurrency validation are required before implementation.

### Future implementation considerations

Any separately authorized implementation should preserve current lifecycle
integrity, transactional audit behavior, publication-worker coordination,
Speaker assignment integrity and existing API compatibility. It should define
the Event/Series compatibility rollout and controlled stale-write response
before changing the contract. No new revision mechanism should be introduced
as part of unrelated final-hardening work.

---

## EVENTS-AUTO-COMPLETION-001 -- Automatic completion of eligible Events

### Status

Deferred. Automatic Event completion is not implemented and is not authorized
by the Sponsor Management V1 database-foundation phase.

### Future scope

Assess automatic or hybrid completion of eligible Events using the existing
`COMPLETED` lifecycle state. Any implementation must preserve manual completion,
idempotency, recovery after worker failure, timezone-aware scheduling, explicit
authorization boundaries, transactional audit behavior and the historical
Sponsor recognition capture requirements. It must not silently rewrite Speaker
assignments, publication state or historical sponsorship facts.

### Dependencies and reassessment

This enhancement depends on an approved Event completion command, historical
recognition capture service, publication-worker coordination and PostgreSQL
concurrency verification. It requires separate product, architecture, security
and implementation authorization before work begins.

---

## Documentation Rules

- Assign a stable identifier to each future enhancement.
- Record its objective, scope, constraints, dependencies and status.
- Clearly distinguish deferred proposals from approved implementations.
- Preserve existing enhancement identifiers.
- Do not duplicate existing technical documentation.
- Do not include temporary numbered development milestone references.
- Do not implement enhancements without explicit user approval.
