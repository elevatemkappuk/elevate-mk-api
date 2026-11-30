# Events V1

Events V1 is a CRM-owned event-content foundation. It supports event and series records, finite and rolling recurrence metadata, reusable venues with occurrence snapshots, controlled taxonomy, publication scheduling, lifecycle/archive state, sanitized rich text, and event/series media metadata.

All CRM API routes use the existing Django session authentication boundary. Reads require `EVENTS_READ`; mutations require the narrow capability for the operation. Online joining information is a separately protected field and requires `EVENTS_ONLINE_ACCESS_READ` in the eventual public projection.

Lifecycle mutations are service-backed and emit operational audit events. Archive is an overlay and does not rewrite the underlying lifecycle or publication state. Permanent deletion is intentionally not exposed by the initial API foundation; an eligibility/evidence workflow remains required before enabling it.

Deferred from V1: HYBRID format, registration/ticketing, Stripe, attendance, networking, push notifications, live Eventbrite synchronization, video transcoding, resumable uploads, and Community/Mobile integration.

Migration `events.0002_eventcategory_eventmedia_eventpublicationschedule_and_more` is created but must be reviewed and applied through the project’s normal migration approval gate. `staff_access.0008_events_capabilities` seeds the approved viewer/manager/admin defaults.
