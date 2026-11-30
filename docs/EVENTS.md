# Events V1

Events V1 is a CRM-owned event-content foundation. It supports event and series records, finite and rolling recurrence generation, reusable venues with occurrence snapshots, controlled taxonomy, publication scheduling and execution, lifecycle/archive state, sanitized rich text, and event media metadata.

All CRM API routes use the existing Django session authentication boundary. Reads require `EVENTS_READ`; mutations require the narrow capability for the operation. Online joining information is a separately protected field and requires `EVENTS_ONLINE_ACCESS_READ` in the eventual public projection.

Lifecycle mutations are service-backed and emit operational audit events. Archive is an overlay and does not rewrite the underlying lifecycle or publication state. Scheduled publication processing is bounded and idempotent by schedule key, with retry recovery after three attempts. The management command is `process_event_publication_schedules` and is intended to be invoked by the project’s existing operational scheduler.

Recurrence rules are JSON objects with `frequency` (`WEEKLY`, `MONTHLY`, or `ANNUALLY`) and a positive `interval`. Finite series use `generation_until`; rolling series use `rolling_horizon_days`. Occurrence identity is the timezone-aware local start ISO value and is protected by a series/key uniqueness constraint. Excluded occurrence rows prevent regeneration. Preview and bounded generation endpoints are available; future-series update application remains unimplemented.

Media supports uploaded JPEG, PNG, WebP, MP4 and PDF files, structured YouTube/Vimeo references, one active cover, up to 50 active gallery items, ordering and metadata edits. Uploads use the configured Django storage backend. Media access projection and signed consumer delivery remain incomplete; media routes are staff-management routes and do not expose consumer authorization paths. External providers are not treated as securely restricted content.

Permanent deletion is available only through the canonical deletion service and API contract. It requires `DELETE EVENT`, an unpublished never-published scheduled event, no participation, and no pending publication schedule. Durable deletion evidence and an audit event are written transactionally before the event is removed. Legal-hold integration, broader operational-history checks, and a complete Admin deletion action remain acceptance work.

Deferred or incomplete from V1: HYBRID format, registration/ticketing, Stripe, attendance, networking, push notifications, live Eventbrite synchronization, video transcoding, resumable uploads, consumer signed media delivery, future-occurrence update application, complete Admin lifecycle actions, and full CRM series/media management screens. Community/Mobile integration remains intentionally absent.

Migration `events.0002_eventcategory_eventmedia_eventpublicationschedule_and_more` is created but must be reviewed and applied through the project’s normal migration approval gate. `staff_access.0008_events_capabilities` seeds the approved viewer/manager/admin defaults.
