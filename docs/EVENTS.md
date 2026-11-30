# Events V1

Status: **Implemented / source-inspected; not accepted as fully verified.**
This document records the Stage 1 implementation visible on 30 November 2026.
The API repository contains additional uncommitted Events changes, so the
working tree is not a reproducible committed baseline.

The API repository is authoritative for the Events data model, HTTP contract,
capability checks, lifecycle services, publication worker, deletion rules, and
integration boundaries. The Staff CRM repository owns the frontend workflow;
see its [Events frontend documentation](../../elevate-mk-crm/docs/events-frontend.md).

## Implemented API foundation

The Django `events` app currently contains:

- `Event`, `EventParticipation`, and provider-neutral
  `ExternalEventReference` records;
- `EventCategory`, `EventTag`, and reusable `Venue` records, including venue
  snapshots on events and series;
- `EventSeries` with finite or rolling generation metadata, weekly/monthly/
  annual recurrence, bounded preview/generation, occurrence keys, and excluded
  occurrence rows;
- `EventMedia` for uploaded JPEG, PNG, WebP, MP4, and PDF files plus structured
  YouTube/Vimeo references; active-cover and gallery-count constraints are
  implemented for event media, with the series-cover constraint present in the
  current uncommitted migration;
- lifecycle and publication state, sanitized event rich text, publication
  schedules, durable deletion evidence, and operational audit events.

The current API routes are:

| Method | Route | Source capability or boundary |
| --- | --- | --- |
| `GET` / `POST` | `/api/v1/events/` | CRM session; `EVENTS_READ` for reads, `EVENTS_CREATE` for creation; the source contains a Django-superuser read branch |
| `GET` / `PATCH` | `/api/v1/events/{id}/` | CRM session; `GET` requires `EVENTS_READ`, and `PATCH` requires `EVENTS_EDIT` in the current uncommitted source |
| `POST` | `/api/v1/events/{id}/{publish\|unpublish\|cancel\|postpone\|archive\|restore}/` | CRM session plus the capability mapped to the transition |
| `GET` / `POST` | `/api/v1/events/{id}/publication-schedules/` | `EVENTS_READ` / `EVENTS_PUBLISH` |
| `POST` | `/api/v1/events/{id}/publication-schedules/{schedule_id}/cancel/` | `EVENTS_PUBLISH`; pending or failed schedules only |
| `GET` / `POST` | `/api/v1/events/{id}/media/` | `EVENTS_READ` / `EVENTS_MEDIA_MANAGE`; event media only at the HTTP layer |
| `PATCH` / `DELETE` | `/api/v1/events/{id}/media/{media_id}/` | `EVENTS_MEDIA_MANAGE` |
| `DELETE` | `/api/v1/events/{id}/delete/` | `EVENTS_DELETE`; explicit `DELETE EVENT` confirmation and deletion eligibility checks |
| `GET` / `POST` | `/api/v1/event-series/` | `EVENTS_READ` / `EVENTS_SERIES_MANAGE`; there is no series detail/update/delete route |
| `GET` | `/api/v1/event-series/{id}/recurrence-preview/` | `EVENTS_READ` |
| `POST` | `/api/v1/event-series/{id}/generate/` | `EVENTS_SERIES_MANAGE` |

There are no Events public, Community, or Mobile routes. Taxonomy and venue
models are registered in Django Admin and capabilities are seeded, but no
taxonomy or venue CRUD API is currently exposed. Series media and excluded
occurrence management are service/Admin concerns rather than completed CRM API
workflows.

## Behavior and operational limits

Lifecycle transitions are service-backed and emit `EVENT_*` audit events.
Archive is an overlay and does not rewrite lifecycle or publication state.
Publication scheduling uses an idempotency key, bounded processing, and up to
three attempts through `process_event_publication_schedules`; the command must
be invoked by the existing operational scheduler. Schedule execution and
recovery are implemented in source but remain untested at runtime.

Recurrence rules are JSON objects with `frequency` (`WEEKLY`, `MONTHLY`, or
`ANNUALLY`) and a positive `interval`. Finite series use `generation_until`;
rolling series use `rolling_horizon_days`. Occurrence identity is the
timezone-aware local-start ISO value and is protected by a series/key
uniqueness constraint. Excluded rows prevent regeneration. Generation is
bounded to the requested limit and the service is idempotent. Applying a
future-series edit to already generated occurrences is not implemented.

Media validation enforces the supported upload types, image/video/document
shape, configured image/video size limits, one active event cover, and a
maximum of 50 active gallery items. Uploads use the configured Django storage
backend; removal attempts storage cleanup. There is no consumer media delivery
endpoint, signed URL projection, transcoding, resumable upload, or enforcement
of `access_mode` at a consumer boundary. External video references are
structured metadata, not securely restricted content.

Permanent deletion is exposed only through the API deletion service. It
requires `DELETE EVENT`, a scheduled event that has never been published, no
participation, and no pending or processing publication schedule. The service
stores deletion evidence and an `EVENT_DELETED` audit event transactionally
before deleting the event and uploaded storage objects. Active legal holds and
referential dependencies remain protected. Django Admin has an explicit
superuser override action requiring a reason and deletion confirmation; normal
Admin deletion still uses the standard eligibility service.

## Capability and privacy boundary

Events use the existing Django CRM session boundary. Mobile JWTs are not an
authentication path for these routes. The `0013_events_capabilities` data
migration seeds the event capability catalog and role defaults:

- `CRM_VIEWER`: `EVENTS_READ`;
- `CRM_MANAGER`: read/create/edit/series/media/venue/online-access;
- `CRM_ADMIN`: all seeded Events capabilities, including publication,
  cancellation, archive/restore, taxonomy, and deletion.

The backend is authoritative; CRM capability checks are presentation hints.
Event and series response serialization removes `online_join_url` and
`online_access_instructions` when the request has no
`EVENTS_ONLINE_ACCESS_READ` in the current uncommitted source. The projection
fix is source-inspected but not runtime-verified.

### Django Admin authorization amendment

Django Admin is a separate authorization boundary. Active Django superusers
with Admin access have full Events administrative authority without CRM roles
or Events capabilities. Ordinary active Django staff use standard Django Admin
authentication and model permissions and do not require CRM roles or Events
capabilities. Ordinary saves remain subject to normal Events business rules.

Superuser-only exceptional lifecycle and deletion actions are explicit Admin
actions routed through transactional services. They require an administrative
reason; deletion additionally requires explicit confirmation. Audit metadata
records the actor, operation, affected record, reason, timestamp, and state
changes. Database constraints, legal holds, referential integrity, and storage
cleanup remain enforced.

### Access-control acceptance status

| Control | Status | Evidence or limitation |
| --- | --- | --- |
| Least privilege | Implemented | Per-operation capability mapping is in `events/views.py`; capability boundary tests are not executed |
| Deny by default | Implemented | Current uncommitted source checks `EVENTS_READ` on event detail retrieval; endpoint regression tests remain unexecuted |
| Backend authority | Implemented | API authentication and capability checks are server-side; CRM checks do not authorize requests |
| Ownership/resource scope | Not applicable | Stage 1 is a single staff-wide event catalog and models no tenant or owner scope; this must be revisited before multi-tenant use |
| Horizontal escalation | Unverified | No endpoint regression coverage or runtime review is recorded; related-resource scope checks remain incomplete |
| Vertical escalation | Unverified | Source mapping is present, but authorized/denied role combinations have not been executed |
| Revocation | Implemented | Capabilities are evaluated from current backend state on each request; runtime revocation evidence is absent |
| Security-sensitive failure logging | Unverified | Event views return denials, but no Events-specific denial-audit evidence is recorded |
| Privileged-operation auditing | Unverified | Event create/update/lifecycle/delete audit calls exist; media, schedule, series, and Admin operations are not equivalently evidenced |
| Permission-aware data exposure | Implemented | Current uncommitted source projects online fields for both Event and EventSeries; runtime verification remains outstanding |
| Functional authorization regression coverage | Unverified | Focused Events authorization tests are not present in the reviewed test file and no suite was executed |
| OWASP review | Unverified | No independent OWASP Events review or sign-off is present in the available workspace evidence |

## Migrations and source state

Events schema changes are represented by `0001_initial`,
`0002_eventcategory_eventmedia_eventpublicationschedule_and_more`,
`0003_eventdeletionevidence_eventseriesexcludedoccurrence`, and the current
uncommitted `0004_eventmedia_series_one_active_cover`. The capability seed is
`staff_access.0013_events_capabilities`; earlier references to
`0008_events_capabilities` were incorrect. Migration application and
operational rollback have not been verified and remain subject to the normal
migration approval gate.

The API implementation baseline is commit `4e10142`, with current uncommitted
changes to `audit/models.py`, `events/admin.py`, `events/models.py`,
`events/serializers.py`, `events/services.py`, `events/tests.py`,
`events/views.py`, and new migrations `audit.0031` and `events.0004`. These
working-tree changes must be reviewed, tested, and committed by the API owner
before this documentation can describe a stable release baseline.

## Deferred or incomplete Stage 1 work

HYBRID format, registration/ticketing, Stripe, attendance, networking, push
notifications, live Eventbrite synchronization, video transcoding, resumable
uploads, signed consumer media delivery, future-occurrence update application,
full taxonomy/venue HTTP management, complete Admin lifecycle/deletion actions,
full CRM series/media screens, and Community/Mobile integration remain
deferred or incomplete. See [Events V1 verification status](EVENTS_TESTING.md)
for evidence and required validation.
