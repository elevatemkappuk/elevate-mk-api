# Elevate MK — Future Enhancements

## Purpose

This document tracks approved future enhancements that are intentionally excluded from the current implementation scope.

An enhancement recorded here does not constitute authorization to implement it. Each enhancement requires separate requirements review, architectural assessment and explicit implementation approval.

## Enhancement Register

| ID     | Enhancement                                 | Status   | Target  |
| ------ | ------------------------------------------- | -------- | ------- |
| FE-001 | Unified Physical Identity & Account Linking | Deferred | Post V1 |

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

---

## Documentation Rules

- Assign a stable identifier to each future enhancement.
- Record its objective, scope, constraints, dependencies and status.
- Clearly distinguish deferred proposals from approved implementations.
- Preserve existing enhancement identifiers.
- Do not duplicate existing technical documentation.
- Do not include temporary numbered development phase references.
- Do not implement enhancements without explicit user approval.
