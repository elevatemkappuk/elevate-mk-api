# Elevate MK — Future Enhancements

## Purpose

This document tracks approved future enhancements that are intentionally excluded from the current implementation scope.

An enhancement recorded here does not constitute authorization to implement it. Each enhancement requires separate requirements review, architectural assessment and explicit implementation approval.

## Enhancement Register

| ID     | Enhancement                                 | Status   | Target  |
| ------ | ------------------------------------------- | -------- | ------- |
| FE-001 | Unified Physical Identity & Account Linking | Deferred | Post V1 |
| FE-002 | Exceptional Account Recovery                | Deferred | Post V1 |
| FE-003 | Django Admin Password Security Hardening    | Deferred | Post V1 |
| EVENTS-AUDIT-001 | Protected denial-audit durability during audit persistence failure | Deferred | Final Events Foundation hardening |
| EVENTS-REVISION-001 | General Event optimistic revision protection | Deferred | Separately authorized future Events hardening |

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

## Documentation Rules

- Assign a stable identifier to each future enhancement.
- Record its objective, scope, constraints, dependencies and status.
- Clearly distinguish deferred proposals from approved implementations.
- Preserve existing enhancement identifiers.
- Do not duplicate existing technical documentation.
- Do not include temporary numbered development milestone references.
- Do not implement enhancements without explicit user approval.
