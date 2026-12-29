# Elevate MK media delivery standard

H7 documentation reconciliation: `access_mode` is an intended-audience
metadata field, not audience-specific authorization. Current protected access
still revalidates authenticated parent-scoped staff authorization on every API
request. Future consumer audience enforcement remains deferred and is tracked in
the Events deferred-enhancement register. Do not describe local or deployed
cross-origin/storage behavior as verified unless backed by environment evidence.

Status: **Approved and implemented in the current API/CRM source; deployed staging acceptance remains environment-dependent.**

This is the cross-repository reference for protected media delivery. The API owns authorization and storage access; each client selects the least complex delivery mechanism appropriate for the media type.

## Delivery matrix

| Media use | Delivery | Credential/storage boundary |
| --- | --- | --- |
| Public images | Native browser image rendering | Public contract of the owning API; no JavaScript binary loader |
| Protected Venue and Space photographs | Native `<img>` to the authenticated API `/preview/` endpoint | API session credentials are sent only to the API; the API streams configured storage and does not expose a storage URL |
| Protected Speaker photographs | Native `<img>` to the authenticated API `/preview/` endpoint | Speaker ownership, `EVENTS_READ`, active-photo state and current session authorization are rechecked by the API; no direct storage URL is exposed |
| Protected Event/Event Series images | Native browser image rendering through the existing protected `/preview/` route | Parent-scoped API authorization remains authoritative; S3 redirect behavior is owned by the API |
| Uploaded Event/Event Series video | Native browser `<video>` playback through the existing protected preview route | Do not use JavaScript whole-file buffering for ordinary playback |
| PDF.js documents | Protected binary retrieval through `/access/` followed by validated API-stream or signed-storage fetch | Signed-storage fetch omits credentials, rejects redirects, requires an exact HTTPS `MEDIA_STORAGE_ORIGINS` match, and caps access at 300 seconds |
| Protected document download/open-in-new-tab | The same protected binary retrieval service | Fresh access is requested for each operation; object URLs are temporary and revoked after consumption |
| Protected Sponsor branding | Authenticated API `/api/v1/sponsors/{id}/branding/{branding_id}/preview/` or `/access/` | Sponsor parent authorization is rechecked by the API; storage keys and provider URLs are not exposed in metadata |
| Protected Sponsor agreement documents | Authenticated API `/api/v1/sponsors/arrangements/{id}/documents/{document_id}/preview/` or `/access/` | CRM Manager/Admin access is required; CRM Viewers receive no document metadata or binary access |
| External YouTube/Vimeo | Existing provider integration, loaded only after an explicit user action | Provider privacy and access rules remain separate from Elevate MK authorization |

JavaScript binary retrieval is an exception for consumers that need bytes, such as PDF.js and downloads. It is not the default for ordinary image display or video playback.

## API contract and authorization

The API checks the authenticated CRM session, active staff access, the required Events capability, active media state, and the requested parent identity on every protected request. Event media is scoped to its Event or Event Series; Venue and Space photographs are scoped to their owning Venue or Space. API preview responses use `Cache-Control: private, no-store` and `Referrer-Policy: no-referrer`.

For binary consumers, `/access/` returns only `delivery`, `url`, and `expires_in`. Local storage returns a relative authorized API preview route. Private S3 storage returns a fresh short-lived signed URL, capped at 300 seconds and created by the existing storage signer. The CRM validates the destination against its exact HTTPS `MEDIA_STORAGE_ORIGINS` allowlist before a credential-free storage request. Missing or malformed configuration fails closed for signed delivery.

Sponsor media writes create an opaque pending marker before the storage object
is written. The marker is removed after the surrounding database transaction
commits. Rollback or crash paths may leave a marker and object; recovery must
delete only objects with no database reference and must never remove historical
branding or agreement-document assets. This is compensation and recovery
support, not cross-system atomicity.

## Shared PDF upload validation

Sponsor agreement uploads and replacements, Event resource uploads, Event
Series resource uploads, and Django Admin Event media uploads use the shared
`events.pdf_validation` service. It requires the server-declared
`application/pdf` MIME type to match the PDF signature, checks the terminal EOF
marker, and parses the document with `pypdf==7.3.0` before any permanent
storage write. The validator rejects malformed, truncated and encrypted PDFs,
and applies a 100 MiB byte limit, 500-page limit, 10,000-object limit, three
second parser timeout and best-effort 256 MiB POSIX parser-worker address-space
limit. These controls are structural validation only; they are not malware
scanning and do not provide cross-system storage atomicity. Upstream pypdf
security advisories must be reviewed during dependency maintenance.

The Sponsor branding and agreement-document workflows additionally use
pending markers and reference-safe compensation for database rollback and
crash recovery. Event and Event Series EventMedia removal now defers storage
deletion until the database transaction commits, preventing a rolled-back
mutation from deleting the still-referenced object. This is not cross-system
atomicity or orphan recovery; provider cleanup and real-S3 behaviour remain
release verification requirements.

An already issued signed URL remains usable until its expiry; revoking CRM capability cannot recall bytes already delivered to a browser. No storage keys, credentials, signed URLs, or protected payloads may be logged or persisted.

## Browser and storage requirements

Credentialed native image requests to API preview endpoints require the exact CRM origin in the API CORS allowlist and `Access-Control-Allow-Credentials`. They do not require the S3 bucket CORS rule because the browser is not sent directly to S3 by the Venue/Space API preview implementation.

JavaScript signed-storage retrieval requires narrowly scoped S3 CORS for the approved CRM origins and the request/response headers documented in [`DEPLOYMENT.md`](DEPLOYMENT.md). It must not use wildcard origins or browser credentials. `MEDIA_STORAGE_ORIGINS` is a CRM build-time trust list for storage destinations, not an API CORS or S3 bucket configuration.

Native rendering may use more API bandwidth for S3-backed images because the API streams through Django and may not provide byte-range support. This is an intentional trade-off for ordinary protected image display; large binary consumers retain the signed/binary path. Removing an element or clearing CRM state cannot recall pixels already rendered by the browser.

## Consumer inventory

- CRM Venue and Space cover/gallery photographs use authenticated native image previews with retry and permission-loss state handling.
- CRM Speaker photographs use the authenticated native API preview route; the
  response is a protected staff projection and is not a public/member media path.
- CRM Event and Event Series cover/gallery images use native protected preview rendering; uploaded video uses native video playback; external video uses the existing privacy-preserving provider flow.
- CRM Event and Event Series PDF preview and protected document download use `ProtectedMediaService` and the locally bundled PDF.js worker.
- Community profile photos use API-only delivery URLs. The API rechecks the
  current Community context on every request and streams normalized JPEG/PNG
  bytes; projections never expose storage URLs or signed storage query strings.
  Profile, directory, accepted-connection, feed, and Event-attendee contexts
  are bound to their current authorization selectors. Event-attendee delivery
  retains the existing Community-session-only boundary.
- Mobile media consumers are inspected-only in this implementation stage; mobile changes are outside scope.

## Required regression evidence

The affected API and CRM suites must cover authorization, parent isolation, inactive/removed media, capability revocation, local and S3 storage, preview failure/retry, native Venue/Space/Speaker rendering, Event/Event Series media, PDF.js/download behavior, exact-origin signed retrieval, and Community profile-photo context binding. Community profile-photo checks must include own-profile, directory, accepted connection, feed post/reply, Event attendee, deactivation, visibility changes, missing objects, private headers, mobile-JWT header authentication, CRM-session rejection, and absence of direct storage URLs in projections. Source and synthetic browser checks do not prove deployed staging cookie, CORS, or storage behavior; staging acceptance must verify those paths against the deployed origins without disclosing credentials or signed URL query strings.

See [`EVENTS.md`](EVENTS.md), [`DEPLOYMENT.md`](DEPLOYMENT.md), and the CRM [`events-frontend.md`](../../elevate-mk-crm/docs/events-frontend.md) for repository-specific contracts and evidence.

## Public Sponsor recognition branding

Public Sponsor logos use dedicated eligibility-checked native image routes under
`/api/v1/public/.../sponsors/{sponsor_id}/logo/` and the historical recognition
logo route. They expose no storage key or signed URL and never expose agreement
documents. Responses use `Cache-Control: no-store` to avoid intermediary
retention after withdrawal or replacement. Bytes already delivered to a browser
cannot be recalled. Production routing, CDN/CORS and public exposure remain
deployment review items.

## Phase 2.5 consumer delivery

Consumer Event media uses separate backend authorization and API-streamed
preview routes. Each request rechecks publication, parent ownership, active
state, media kind, upload source and public/current-member audience. Consumer
routes never return storage keys or signed URLs. Promotional covers require an
approved public asset for anonymous preview. Event/Series media, Speaker photo,
Sponsor logo and `.ics` calendar routes are implemented; Agenda media,
participation, subscriptions and deep-link clients remain deferred.
