# Sponsor Management V1 — Database Foundation

Status: Phase 1 database foundation, Phase 2 Sponsor profile backend and Phase 3 sponsorship arrangement backend implemented. Branding, recognition and CRM frontend workflows remain future phases.

## Phase 3 sponsorship arrangement API

Staff CRM arrangement endpoints are available under `/api/v1/sponsors/arrangements/`. They provide paginated directory/detail access, draft creation and editing, confirmation, justified amendments, termination, cancellation, renewal, and nested contribution and Elevate commitment management. Arrangement workflow facts remain `DRAFT`, `CONFIRMED`, `TERMINATED` or `CANCELLED`; `SCHEDULED`, `ACTIVE` and `ENDED` are derived from inclusive dates.

Financial amounts are exact GBP decimal strings in the private management projection. Outstanding balance, financial status and overdue handling are derived; termination and cancellation preserve financial facts. CRM Viewers receive non-confidential read-only projections and cannot mutate arrangements or access commercial terms and amounts. Admins and Managers require the current arrangement or child revision for protected mutations. All arrangement endpoints use private no-store responses, privacy-safe denial auditing, ordered row locking and transactional audit persistence. Public recognition, inheritance resolution, attachments and payment workflows remain out of scope.

Arrangement search uses role-specific allowlists: Viewers may search non-confidential Sponsor identity fields only, while Admins and Managers may search authorized private agreement terms. New contributions and commitments are ordinary commercial mutations and are blocked for archived Sponsors, naturally ended arrangements, and terminated or cancelled arrangements. Existing child obligations remain historically manageable after expiry or closure for fulfilment-status updates; non-status rewriting requires an active, authorized arrangement context and current revisions.

Phase 3 findings `SPONSOR-P3-001` and `SPONSOR-P3-002` were remediated with these controls and independently reassessed by the OWASP auditor. No public recognition or payment workflow is activated by this phase.

## Phase 2 profile API

The backend exposes:

- `GET/POST /api/v1/sponsors/` for the paginated directory and Sponsor creation.
- `GET/PATCH /api/v1/sponsors/{id}/` for detail and revision-protected profile updates.
- `POST /api/v1/sponsors/{id}/lifecycle/` for justified administrator archive/restore.
- `GET /api/v1/sponsors/{id}/activity/` for a safe contextual audit projection.

CRM Admin and CRM Manager may read and mutate profiles; CRM Viewer receives a read-only projection with individual contact and representative information removed while general organization contact fields remain available. Archive and restoration are CRM Admin-only. Duplicate review includes archived records and uses a signed, payload-bound confirmation token. Successful mutations and their audit records share a transaction, and stale expected revisions return a controlled conflict.

Sponsor classification is derived from arrangement state and dates and is not persisted. No Person linkage, membership creation, marketing synchronization or mobile credential access is introduced.

Phase 2.1 adds the approved `website_url` profile field and normalizes its hostname (including the common `www.` variant) for organization duplicate detection. The field is included in the authorized CRM profile projection and remains independent of Person identity.

## Phase 2 security remediation

`SPONSOR-API-001` was remediated by applying a centralized Sponsor API response policy: sensitive directory, detail, mutation, duplicate-review and activity responses set `Cache-Control: private, no-store`, `Pragma: no-cache` and `Expires: 0`.

`SPONSOR-API-002` was remediated with privacy-safe authorization-denial audit events. Authenticated admission, management and lifecycle denials record a hashed Sponsor reference where available, safe operation and reason codes, actor and outcome. Request payloads and restricted values are excluded. Denial auditing is guarded against duplicate records, and audit failures cannot turn a denied request into an authorized mutation.

Both remediations were verified by the Sponsor PostgreSQL regression suite and independent read-only OWASP review.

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
