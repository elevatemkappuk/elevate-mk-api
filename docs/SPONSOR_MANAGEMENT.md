# Sponsor Management V1 — Database Foundation

Status: Phase 1 database foundation and Phase 2 Sponsor profile backend implemented. Arrangement, branding, recognition and CRM frontend workflows remain future phases.

## Phase 2 profile API

The backend exposes:

- `GET/POST /api/v1/sponsors/` for the paginated directory and Sponsor creation.
- `GET/PATCH /api/v1/sponsors/{id}/` for detail and revision-protected profile updates.
- `POST /api/v1/sponsors/{id}/lifecycle/` for justified administrator archive/restore.
- `GET /api/v1/sponsors/{id}/activity/` for a safe contextual audit projection.

CRM Admin and CRM Manager may read and mutate profiles; CRM Viewer receives a read-only projection with individual contact and representative information removed while general organization contact fields remain available. Archive and restoration are CRM Admin-only. Duplicate review includes archived records and uses a signed, payload-bound confirmation token. Successful mutations and their audit records share a transaction, and stale expected revisions return a controlled conflict.

Sponsor classification is derived from arrangement state and dates and is not persisted. No Person linkage, membership creation, marketing synchronization or mobile credential access is introduced.

The Phase 1 model does not contain an organization website/domain field. Organization website-domain duplicate matching therefore remains a documented contract gap until that field is separately authorized; organization name and available organization contact email matching are enforced now. No speculative schema field was added in Phase 2.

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

Revision fields default to one on mutable aggregate and child records. Phase 2 applies expected-revision enforcement and transactional audit persistence to Sponsor profile mutations and lifecycle changes. Arrangement, historical capture, publication decisions, media validation and storage cleanup remain later-phase service responsibilities.

Financial amounts use exact GBP decimal storage. Zero-valued draft arrangements are representable; the requirement for a positive amount on first Financial/Mixed confirmation is intentionally not encoded as a database constraint because authorized later zero-value amendments are valid.

## Migration and verification

Migration: `sponsors.0001_initial`, dependent on the existing Event and Event Series schema and user model. No Phase 2 migration was required. Django checks, migration-drift checks and 12 Sponsor model/API tests were run against a disposable PostgreSQL test database with process-scoped test settings.

## Deferred lifecycle enhancement

Automatic Event completion remains deferred as `EVENTS-AUTO-COMPLETION-001`. Phase 1 does not create completion commands, snapshot-generation services, scheduled jobs or competing Event lifecycle states.
