# Events V1

Status: **Implemented / source-inspected; not accepted as fully verified.**
This document records the committed Stage 1 reference at API commit `cd7da29`.
The API worktree is not clean during this review: `events/models.py`,
`events/serializers.py`, `events/services.py`, and the Events routing source have
uncommitted changes. The route and workflow claims below
therefore describe the committed reference, not an accepted working-tree
baseline. Runtime and full acceptance evidence remain incomplete; see
[Events V1 verification status](EVENTS_TESTING.md).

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
  committed migration;
- lifecycle and publication state, sanitized event rich text, publication
  schedules, durable deletion evidence, and operational audit events.

The current API routes are:

| Method | Route | Source capability or boundary |
| --- | --- | --- |
| `GET` / `POST` | `/api/v1/events/` | CRM session; `EVENTS_READ` for reads, `EVENTS_CREATE` for creation |
| `GET` / `PATCH` | `/api/v1/events/{id}/` | CRM session; `GET` requires `EVENTS_READ`, and `PATCH` requires `EVENTS_EDIT` |
| `GET` | `/api/v1/events/{id}/activity/` | CRM session; requires `EVENTS_READ`; returns authorised Event audit history |

When directory query parameters are supplied, `GET /api/v1/events/` returns
the standard `{count, next, previous, results}` pagination envelope. Supported
parameters are `q`, `status`, `publication_status`, `format`, `visibility`,
`category`, `series`, `from_date`, `to_date`, `ordering` (`name`, `-name`,
`start_at`, `-start_at`, `updated_at`, `-updated_at`), `page` and `page_size`
(maximum 100). A request without query parameters retains the legacy list
array contract for existing non-directory callers.
| `POST` | `/api/v1/events/{id}/{publish\|unpublish\|cancel\|postpone\|archive\|restore}/` | CRM session plus the capability mapped to the transition |
| `GET` / `POST` | `/api/v1/events/{id}/publication-schedules/` | `EVENTS_READ` / `EVENTS_PUBLISH` |
| `POST` | `/api/v1/events/{id}/publication-schedules/{schedule_id}/cancel/` | `EVENTS_PUBLISH`; pending or failed schedules only |
| `GET` / `POST` | `/api/v1/events/{id}/media/` | `EVENTS_READ` / `EVENTS_MEDIA_MANAGE` |
| `PATCH` / `DELETE` | `/api/v1/events/{id}/media/{media_id}/` | `EVENTS_MEDIA_MANAGE` |
| `GET` | `/api/v1/events/{id}/media/{media_id}/preview/` | `EVENTS_READ`; active media owned by the event |
| `DELETE` | `/api/v1/events/{id}/delete/` | `EVENTS_DELETE`; explicit `DELETE EVENT` confirmation and deletion eligibility checks |
| `GET` / `POST` | `/api/v1/event-series/` | `EVENTS_READ` / `EVENTS_SERIES_MANAGE` |
| `GET` / `PATCH` | `/api/v1/event-series/{id}/` | `EVENTS_READ` / `EVENTS_SERIES_MANAGE` |
| `POST` | `/api/v1/event-series/{id}/future-update/` | `EVENTS_SERIES_MANAGE` |
| `GET` | `/api/v1/event-series/{id}/recurrence-preview/` | `EVENTS_READ` |
| `POST` | `/api/v1/event-series/{id}/generate/` | `EVENTS_SERIES_MANAGE` |
| `GET` / `POST` | `/api/v1/event-series/{id}/media/` | `EVENTS_READ` / `EVENTS_MEDIA_MANAGE` |
| `PATCH` / `DELETE` | `/api/v1/event-series/{id}/media/{media_id}/` | `EVENTS_MEDIA_MANAGE` |
| `GET` | `/api/v1/event-series/{id}/media/{media_id}/preview/` | `EVENTS_READ`; active media owned by the series |

There are no Events public, Community, or Mobile routes. Taxonomy and venue
models are registered in Django Admin and capabilities are seeded; the CRM API
now exposes active lookup/create routes for taxonomy and venues. Excluded-
occurrence management remains a service/Admin concern rather than a completed
CRM API workflow.

## Stage 1 workflow coverage

The API foundation currently supports these source-backed workflows:

- **Event authoring:** create and partial-update events through the CRM session
  API. Rich text is sanitized by the service and event create/update operations
  record audit events.
- **Lifecycle:** publish, unpublish, cancel, postpone, archive, and restore
  through the transition service. Cancellation requires a reason; archive is an
  overlay and does not rewrite lifecycle or publication state.
- **Publication scheduling:** create an idempotent publish/unpublish schedule,
  list schedules, cancel pending or failed schedules, and process due work with
  the existing `process_event_publication_schedules` management command. The
  command is operational infrastructure, not a CRM screen.
- **Event media:** list active media, add an upload or structured YouTube/Vimeo
  reference, update metadata, deactivate media, and preview uploaded media for
  both events and series.
- **Staff media preview:** preview requests recheck the authenticated CRM
  session and `EVENTS_READ`, then validate the active media owner. Configured
  local files stream through the API without exposing storage paths. Private
  S3 storage returns a storage-generated URL using `AWS_QUERYSTRING_EXPIRE`
  (900 seconds by default). Local requests are reauthorized each time; an S3
  URL remains usable until expiry, so capability changes cannot be described
  as immediate revocation of already-issued URLs.
- **Recurring events:** create/list a series, preview bounded occurrences, and
  generate bounded occurrences idempotently. Series update/delete and excluded
  occurrence HTTP workflows are not present.
- **Deletion:** permanently delete an eligible never-published draft through
  the API with `DELETE EVENT` confirmation and durable deletion evidence.

These are implementation statuses, not runtime verification claims. Endpoint
authorization, boundary behavior, scheduler recovery, recurrence edge cases,
media validation, deletion races, and Admin parity remain unverified unless
the evidence register says otherwise.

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
`EVENTS_ONLINE_ACCESS_READ` in the current source. The projection
fix is source-inspected but not runtime-verified.

### Django Admin authorization amendment

Django Admin is a separate authorization boundary. Active Django superusers
with Admin access have full Events administrative authority without CRM roles
or Events capabilities. Ordinary active Django staff use standard Django Admin
authentication and model permissions and do not require CRM roles or Events
capabilities. The Events Admin mixin delegates to Django's normal
model-permission checks; it does not add an Events capability gate.

The `EventAdmin` create, update, and ordinary delete paths use the Events
services. Ordinary Admin deletion therefore remains subject to normal deletion
eligibility. Superuser-only exceptional lifecycle and deletion actions are
explicit Admin actions routed through transactional services. The override
action menu is exposed only to Django superusers; the service additionally
requires an authenticated active superuser in the active account lifecycle
state. Overrides require an administrative reason, and override deletion also
requires explicit confirmation. Audit metadata records the actor, operation,
affected record, reason, timestamp, and state changes. Database constraints,
legal holds, referential integrity, and storage cleanup remain enforced.

Related Event Admin models use ordinary Django model permissions unless their
Admin class explicitly makes them read-only or disables deletion. This includes
read-only deletion evidence and non-deletable participation, external-reference,
series, and publication-schedule records. This Admin boundary does not grant
CRM API authority or make Django staff/superuser status an operational CRM role.

### Access-control acceptance status

| Control | Status | Evidence or limitation |
| --- | --- | --- |
| Least privilege | Implemented | Per-operation capability mapping is in `events/views.py`; capability boundary tests are not executed |
| Deny by default | Implemented | Current source checks `EVENTS_READ` on event detail retrieval; endpoint regression tests remain unexecuted |
| Backend authority | Implemented | API authentication and capability checks are server-side; CRM checks do not authorize requests |
| Ownership/resource scope | Not applicable | Stage 1 is a single staff-wide event catalog and models no tenant or owner scope; this must be revisited before multi-tenant use |
| Horizontal escalation | Unverified | No endpoint regression coverage or runtime review is recorded; related-resource scope checks remain incomplete |
| Vertical escalation | Unverified | Source mapping is present, but authorized/denied role combinations have not been executed |
| Revocation | Implemented | Capabilities are evaluated from current backend state on each request; runtime revocation evidence is absent |
| Security-sensitive failure logging | Unverified | Event views return denials, but no Events-specific denial-audit evidence is recorded |
| Privileged-operation auditing | Unverified | Event create/update/lifecycle/delete, schedule, media, and superuser override audit paths are present in `events/services.py` and `events/admin.py`; no executed end-to-end evidence demonstrates complete coverage for every related Admin operation |
| Permission-aware data exposure | Implemented | Current source projects online fields for both Event and EventSeries; runtime verification remains outstanding |
| Functional authorization regression coverage | Unverified | Focused endpoint authorization tests are not present in the reviewed test file and no suite was executed |
| OWASP review | Unverified | No independent OWASP Events review or sign-off is present in the available workspace evidence |

## Migrations and source state

Events schema changes are represented by `0001_initial`,
`0002_eventcategory_eventmedia_eventpublicationschedule_and_more`,
`0003_eventdeletionevidence_eventseriesexcludedoccurrence`, and the current
committed `0004_eventmedia_series_one_active_cover`. The capability seed is
`staff_access.0013_events_capabilities`; earlier references to
`0008_events_capabilities` were incorrect. Migration application and
operational rollback have not been verified and remain subject to the normal
migration approval gate.

The reviewed API implementation baseline is commit `cd7da29`, including the
Events authorization, Admin override, audit, media-constraint, and migration
changes. The baseline is committed, but the current working-tree changes must
be reconciled by the API owner before they can be documented as an accepted
implementation. The listed regression, runtime, and specialist evidence also
remains required.

## Deferred or incomplete Stage 1 work

HYBRID format, registration/ticketing, Stripe, attendance, networking, push
notifications, live Eventbrite synchronization, video transcoding, resumable
uploads, signed consumer media delivery, excluded-occurrence HTTP management,
full CRM taxonomy/venue editor screens, and Community/Mobile integration remain
deferred or incomplete. Series update and future-occurrence application are
implemented in the API; focused endpoint and concurrency evidence remains.
Django Admin lifecycle and deletion override
actions are implemented at source level; their end-to-end parity remains an
evidence gap rather than an unimplemented workflow. See [Events V1 verification
status](EVENTS_TESTING.md) for evidence and required validation.

The current uncommitted API changes add further series validation and service
operations while the routing source is changing. Those changes are therefore
**Unverified / not accepted** and must not be treated as an active HTTP
workflow until the API owner reconciles and validates the routing changes.

The current source contract exposes read/create/update/delete media operations
for both `/events/<id>/media/` and `/event-series/<id>/media/`, with reads gated
by `EVENTS_READ` and mutations gated by `EVENTS_MEDIA_MANAGE`. A live local
server probe on 2 December 2026 still advertised `POST` only for the event
media and publication-schedule collection URLs, confirming that the running
process was stale relative to the checked-in source; no source authorization
bypass was introduced. Restart/reload of that local process remains an
operational validation step.
