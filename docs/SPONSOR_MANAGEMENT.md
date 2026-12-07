# Sponsor Management V1 — Database Foundation

Status: Implemented database foundation; API, services and CRM workflows remain out of scope for Phase 1.

## Models and relationships

The `sponsors` Django app owns the eleven-model foundation:

- `Sponsor` is an independent individual or organization identity. It has no Person, User or Membership relationship. Display name is derived from the appropriate identity fields.
- `SponsorBranding` stores protected branding references and retains inactive historical records. A conditional unique constraint permits at most one active record per Sponsor.
- `SponsorshipArrangement` belongs to a Sponsor and targets exactly one Event, Event Series or organization-wide scope. Its persisted workflow state is Draft, Confirmed, Terminated or Cancelled; Scheduled, Active and Ended are derived states.
- `SponsorshipContribution`, `ElevateCommitment` and `SponsorshipAgreementDocument` are arrangement-owned child records. An arrangement may have many of each.
- `EventSponsorshipExclusion` excludes an Event Series arrangement from one Event.
- `EventRecognitionSuppression` suppresses public recognition for one arrangement/Event pair without removing the relationship.
- `HistoricalEventSponsorRecognition` preserves one historical Event/Sponsor relationship, including approved display and branding references, ordering and publication facts.
- `HistoricalEventSponsorshipSource` records multiple direct or inherited arrangement sources for a historical recognition.
- `EventSponsorRecognitionSnapshot` preserves the targeted presentation facts needed by future historical reconstruction.

## Database integrity

The initial migration enforces identity shape, arrangement scope shape, non-negative monetary values, received amount not exceeding the agreed amount, date ordering, active-branding uniqueness, active-suppression uniqueness, historical recognition uniqueness and historical source uniqueness. Foreign keys use `PROTECT` for commercial, identity and historical records; no Sponsor foundation relationship uses destructive cascade deletion.

Revision fields default to one on mutable aggregate and child records. Revision increments, expected-revision enforcement, audit transactions, archive eligibility, confirmation rules, historical capture, publication decisions, media validation and storage cleanup remain service-level responsibilities for later implementation phases.

Financial amounts use exact GBP decimal storage. Zero-valued draft arrangements are representable; the requirement for a positive amount on first Financial/Mixed confirmation is intentionally not encoded as a database constraint because authorized later zero-value amendments are valid.

## Migration and verification

Migration: `sponsors.0001_initial`, dependent on the existing Event and Event Series schema and user model. The migration graph and Django system checks were validated. Phase 1 model tests run against a disposable PostgreSQL test database with process-scoped test settings; API, public exposure, media delivery and CRM behavior were not implemented or verified.

## Deferred lifecycle enhancement

Automatic Event completion remains deferred as `EVENTS-AUTO-COMPLETION-001`. Phase 1 does not create completion commands, snapshot-generation services, scheduled jobs or competing Event lifecycle states.
