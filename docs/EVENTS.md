# Events V1

## Phase 2.5 Consumer Media and Utility Services

**Implemented/source-inspected; tests, storage validation and deployment
acceptance remain deferred to Phase 9.** Anonymous discovery may include an
eligible members-only promotional preview, but never restricted descriptions,
venue details, speakers, sponsors, agenda or online access. Next Event applies
the same authorization and excludes cancelled or postponed Events.

Consumer binary delivery is separate from CRM authorization and streams through
API preview routes. Speaker and Sponsor consumer routes use stable public UUIDs
populated by additive migrations. Calendar export contains no joining
credentials and uses an exact configured HTTPS origin when available. Featured
Event controls remain deferred.

Status: **Implemented / source-inspected; targeted local migration and Event
detail verification completed 11 December 2026; not accepted as fully
verified.**
This document records the committed reference and the approved source implementation.
Prerequisite hardening is recorded below as source-inspected. The connected
local API database has now applied `events.0020_speaker_public_id` and
`sponsors.0009_sponsor_public_id`; deployed/staging migration parity and the
remaining runtime gates are still unverified.
Runtime and full acceptance evidence remain incomplete; see
[Events V1 verification status](EVENTS_TESTING.md).

The H7 supplied final-hardening API and CRM suites passed **1,812/1,812** and
**885/885** respectively, with zero failures, errors, or skipped tests. These
counts are supplied acceptance evidence and were not rerun during the
documentation-only H7 reconciliation. Earlier counts remain historical. The H7
baseline is the current supplied aggregate evidence for the H5 API and H6 CRM
source scope; focused per-stage counts are not separately reported. Operational
migrations, live runtime authorization, browser/UAT, storage CORS and deployment
remain separate unverified gates.

The current committed source references are API `ec84fc4` and CRM `8988092`.
The API repository is authoritative for the Events data model, HTTP contract,
capability checks, lifecycle services, publication worker, deletion rules, and
integration boundaries. The Staff CRM repository owns the frontend workflow;
see its [Events frontend documentation](../../elevate-mk-crm/docs/events-frontend.md).

## Phase 2.1 Consumer API Foundation

**Implemented / source-inspected; automated tests are added but not executed.**
The read-only consumer contract is available at:

- `GET /api/v1/community/events/`
- `GET /api/v1/community/events/{event_public_id}/`

The list is paginated and orders by start time. The list and detail routes use the existing
stable Event UUID and an explicit consumer serializer; CRM serializers,
publication controls, online join details, internal IDs and staff attribution
are not exposed. Requests may be anonymous, use a valid Community session, or
use a valid Mobile JWT. A presented invalid bearer credential fails rather than
downgrading to anonymous, and recognized session/bearer combinations are
rejected as conflicting credentials. CRM sessions do not authenticate this
consumer boundary.

Phase 2.1 exposes published, non-archived public Events to guests and the same
plus members-only Events to users with a current active Community membership.
Invitation-only Events remain hidden. The current source also adds the Phase
2.3 discovery and Next Event behavior below. Members-only promotional previews
remain unavailable because governance fields are not exposed by the consumer
projection; Featured Events remain deferred. Runtime, browser, deployment and
final hardening verification remain outstanding.

## Phase 2.2 Consumer Content Governance

**Implemented / source-inspected; migration application, automated tests and
runtime acceptance remain outstanding.** Events now have additive governance
fields: `public_promotion_enabled` (default `false`), a separate sanitized
`promotional_summary` limited to 500 characters, and an asset-specific
`promotional_cover_media` relation. Promotion is valid only for members-only
Events with a nonblank summary. Covers must be active Event cover images and
must belong to the same Event; replacement, removal and reassignment do not
transfer approval automatically.

Governance mutations require the dedicated
`EVENTS_CONSUMER_CONTENT_MANAGE` capability. Governance updates also require
the current `expected_updated_at` concurrency value. The capability is enabled
for CRM admins by
the additive capability migration and is not granted to managers or viewers.
Event governance changes use the existing transactional Event service and
privacy-safe `EVENT_UPDATED` audit records with operation metadata. A positive
`Speaker.consumer_visibility_enabled` approval is also available through the
CRM API and is denied for archived or privacy-restricted Speakers.

These fields establish governance only. Phase 2.2 does not expose anonymous
promotional previews, media delivery, related consumer content, or CRM UI
controls. Phase 2.1 anonymous members-only denial remains effective.

## Phase 2.3 Discovery and Next Event status

**CRM discovery and consumer discovery/Next Event: Implemented / source-
inspected in the current API and CRM worktrees; runtime and tests remain
unverified.** The CRM Event directory uses the authenticated
`/api/v1/events/` contract with `EVENTS_READ`. Supplying query parameters
returns `{count, next, previous, results}` pagination; an empty query preserves
the legacy array response for existing callers. The supported CRM query
parameters are `q`, `status`, `publication_status`, `format`, `visibility`,
`category`/`categories`, `tag`/`tags`, `series`, `from_date`, `to_date`,
`ordering`, `page`, and `page_size` (maximum 100). Category IDs are ORed within
their group, tag IDs are ORed within their group, and the groups are combined
with AND. Supported ordering is `name`, `-name`, `start_at`, `-start_at`,
`updated_at`, or `-updated_at`.

The consumer list now accepts validated `q`, `from_date`, `to_date`,
`category`, `format`, `location`, `audience`, `series`, `status`, `lifecycle`,
`next_event`, `page`, and `page_size` parameters. `lifecycle` defaults to
`upcoming` and
also supports `ongoing`, `past`, and `all`; past results reverse the
chronological ordering. Category IDs accept repeated or comma-separated
values. Audience and publication/membership filtering are applied before
discovery filters. The consumer response adds the date-derived `lifecycle`
classification and remains an explicit non-CRM projection.

`GET /api/v1/community/events/?next_event=true` returns a normal one-item
paginated result for the earliest audience-authorized future Event whose status
is `SCHEDULED`, ordered by `start_at` and `public_id`. An empty result means no
eligible Event exists. Next Event is request-time derived, not a stored field or
staff designation. Community and Mobile do not yet consume
the updated query. Featured
Events, promotional previews, media delivery and related consumer content
remain deferred.

Phase 2.2 governance remains API-only: promotion and Speaker visibility
approval fields exist and are capability-controlled, and the CRM now exposes
capability-gated source controls; they are not exposed by the consumer
serializer. Promotional preview/media delivery remains deferred.

## Speaker Management V1 Phase 1 foundation

**Implemented / source-inspected; tests and migration application are deferred to
final Events Foundation hardening.** This phase adds an Events-owned `Speaker`
record and independent `SpeakerSkill` through model. Speaker records are not
linked to `Person`, `Membership`, or `ProfessionalProfile`; nullable `User`
relations are limited to staff attribution. The only catalogue relation is the
protected `professional_profiles.Industry` foreign key, and expertise uses
`skills.Skill` through `SpeakerSkill`.

The domain service supports validated profile creation/update, archive/restore,
monotonic `revision` checks, and direct `privacy_restricted` state. Mutations
lock the Speaker row, revalidate current lifecycle and catalogue state, and
write audit events in the same transaction. Archived profiles cannot be edited
until restored, and restoration does not remove privacy restriction. Privacy
changes require the narrowly scoped `SPEAKER_PRIVACY_MANAGE` capability and a
non-empty normalized justification; the privacy-domain audit stores the
readable justification in protected metadata plus a digest, with the existing
`PRIVACY_AUDIT` retention class. Ordinary operational activity does not expose
this field. The capability is registered without a role default and is not
activated for any role by this phase. All existing-record mutations require a
matching revision and recheck capability after locking; no-op updates do not
increment revision or create profile-update audit events.

## Speaker Management V1 Phase 2 API

**Implemented / source-inspected; API tests remain unexecuted.** Staff CRM
Speaker APIs are available under `/api/v1/speakers/` and use CRM session
authentication plus active operational staff access. Reads require
`EVENTS_READ`; creation uses `EVENTS_CREATE`; profile updates use `EVENTS_EDIT`;
archive and restore use `EVENTS_ARCHIVE` and `EVENTS_RESTORE`; privacy actions
use `SPEAKER_PRIVACY_MANAGE`; protected privacy history uses
`PRIVACY_AUDIT_READ`.

The implemented routes are:

- `GET`/`POST` `/api/v1/speakers/`
- `GET`/`PATCH` `/api/v1/speakers/{id}/`
- `POST` `/api/v1/speakers/{id}/lifecycle/` with `archive` or `restore`
- `POST` `/api/v1/speakers/{id}/privacy/restrict/`
- `POST` `/api/v1/speakers/{id}/privacy/restore/`
- `GET` `/api/v1/speakers/{id}/activity/`
- `GET` `/api/v1/speakers/{id}/privacy/activity/`

The directory defaults to active records and supports `q`, `lifecycle`,
`privacy`, `industry`, `skill`, `ordering`, `page`, and `page_size`. Ordering is
deterministic and skill joins are distinct before pagination. Responses are
explicit allowlists and exclude protected justifications, digests, storage
keys, assignments, and internal authorization metadata. Phase 4 adds only the
safe photograph projection described below.

Creation performs backend-authoritative exact normalized name and exact
normalized LinkedIn duplicate review across active and archived Speakers. A
possible duplicate returns `409 DUPLICATE_REVIEW_REQUIRED` with safe candidate
summaries and a short-lived signed confirmation token. Explicit confirmation is
revalidated inside the service transaction and audited; no merge or People
record is created.

All writes delegate to `events.speaker_services`; serializers reject unknown or
protected fields. Revision checks, lock-time authorization, privacy
justification requirements, transactional audit behavior, and no-op update
behavior remain service-owned. Ordinary activity is operational-only and
redacted. Protected privacy history is filtered by the Phase 1B privacy-audit
policy and scoped to the requested Speaker, including the protected readable
justification only for users with `PRIVACY_AUDIT_READ`.

No Event/Event Series assignment, public/mobile/community, or CRM frontend
functionality is implemented in Phase 2. The two deferred media findings remain tracked as
`EVENTS-MEDIA-001` and `EVENTS-MEDIA-002` and are not remediated here.

## Speaker Management V1 Phase 3 assignments

**Implemented / source-inspected; automated tests and migration application remain
deferred to final Events Foundation hardening.** Phase 3 adds independent
`EventSpeaker` and `EventSeriesSpeaker` assignment models. Each assignment has
one backend-authoritative `SpeakerAssignmentRole`, a monotonic assignment
revision, creation/update attribution, and soft-removal metadata. Database
uniqueness is enforced for each parent/Speaker pair regardless of removal state;
reinstatement reuses the original row.

Assignment writes are service-owned and use the lock order parent resource,
Speaker, then assignment. Event assignment management reuses `EVENTS_EDIT`;
Event Series assignment management reuses `EVENTS_SERIES_MANAGE`; reads require
`EVENTS_READ`. New assignments and reinstatements reject archived or
privacy-restricted Speakers. Role changes, removal, and reinstatement require
the assignment revision. No-op role changes do not increment revision or write
an audit event.

The shared role order is Keynote Speaker, Host, MC, Guest Speaker, Speaker,
Moderator, Panellist, Workshop Leader, Facilitator, Interviewer, and
Interviewee. Within a role, API line-ups order by case-insensitive surname,
case-insensitive first name, and stable Speaker/assignment identifiers.
Event and Event Series assignments do not inherit or propagate to one another.

The assignment APIs are:

- `GET`/`POST` `/api/v1/events/{id}/speakers/`
- `GET`/`PATCH`/`DELETE` `/api/v1/events/{id}/speakers/{assignment_id}/`
- `POST` `/api/v1/events/{id}/speakers/{assignment_id}/reinstate/`
- equivalent `/api/v1/event-series/{id}/speakers/` routes
- `GET` `/api/v1/speakers/{id}/assignments/`

Speaker assignment history preserves the existing safe assignment fields and
additively includes Event `end_at`, `timezone`, and `publication_status` values
alongside the existing `start_at` and lifecycle `status`. Event Series rows
retain their lifecycle status and timezone but expose `end_at` and
`publication_status` as null; Series status is not derived from Event dates.

POST accepts an existing `speaker_id` or an inline reusable Speaker profile.
Inline creation reuses signed duplicate-review confirmation and runs Speaker
creation, assignment creation, and mandatory audit writes in one transaction.
Assignment history and parent/Speaker activity projections use explicit safe
allowlists. The Speaker directory supports `event` and `event_series` filters
and active assignment counts without duplicate rows.

Speaker archive responses include safe warnings for active assignments on
upcoming Events and active Event Series. Archiving never removes assignments,
unpublishes parents, or changes privacy state. Photograph management,
frontend/public/mobile/community integration, programme/session models,
invitations, bookings, and attendance remain outside Phase 3.

## Speaker Management V1 Phase 4 photographs

**Implemented / source-inspected; automated tests, migration application, storage
runtime, and deployed browser delivery remain unverified.** `SpeakerPhoto` is a
dedicated one-to-one Events model with a protected Speaker owner, opaque storage
namespace/key, image metadata, independent photo revision, and staff attribution.
The additive migration is `events.0014_speaker_photo`; it has not been applied.

Photograph upload/replacement/removal is service-owned and uses `EVENTS_EDIT`.
Each mutation locks the Speaker first and the existing photo second, rechecks the
capability, requires the current Speaker `expected_revision`, rejects archived
Speakers, increments the Speaker revision, and writes a mandatory operational audit
event. New assets are deleted on transaction failure; the previous replacement asset
is deleted only after commit. Removal deletes the association while retaining the
Speaker and all assignments. Privacy restriction does not create a public delivery
path; authorized staff `EVENTS_READ` access remains server-side and archived photos
are retained.

The staff routes are:

- `POST`/`DELETE` `/api/v1/speakers/{id}/photo/` (multipart upload/replacement or
  removal; removal supplies `expected_revision`)
- `GET` `/api/v1/speakers/{id}/photo/preview/` (authenticated native-image API stream)
- `GET` `/api/v1/speakers/{id}/photo/access/` (revocation-aware API-stream
  descriptor for the same protected image route; no direct S3 browser fetch)

Ordinary Speaker directory/detail responses contain only safe photo metadata and a
relative preview route; they never expose storage keys, photograph bytes, or signed
URLs. Preview responses use `private, no-store` and `no-referrer`. Exact-origin
credentialed CORS and deployed cookie/storage behavior remain deployment acceptance
gates under `docs/MEDIA_DELIVERY.md` and `docs/DEPLOYMENT.md`. No frontend or
consumer-facing Speaker photograph API was added.

## Venue and location foundation

**Implemented in the current working tree; runtime and migration verification
are pending.** The compatibility and security foundation for venue/location
work is implemented additively in the API
source.

- `Event.venue_snapshot` and `EventSeries.venue_snapshot` are server-owned.
  Explicit client submissions are rejected, and create/replacement flows derive
  snapshots from the selected Venue on the server.
- Editing unrelated fields, or submitting the same Venue ID again, does not
  refresh a snapshot. An explicit Venue replacement does refresh it. Existing
  snapshots remain historical values when a Venue is later edited.
- `events.location_contract.LocationSource` defines the persisted,
  compatibility-safe vocabulary `ONLINE`, `REUSABLE_VENUE`,
  `ONE_OFF_STRUCTURED`, and `LEGACY_UNSTRUCTURED`. `location_source` and the
  controlled `location_details` editor payload are accepted through the
  existing service validation; `venue_snapshot` remains server-managed.
- Event and EventSeries add an optional protected VenueSpace relation and
  controlled location source/details fields; `location_name`, Venue IDs, and
  historical snapshots remain compatible. Location details are allowlisted in
  responses, with restricted arrival instructions capability-gated.
- Venue remains the aggregate root. VenueSpace is optional and independently
  stores subdivision identity, lifecycle, and capacity. Layouts, hire rates,
  facilities, contacts, and photo metadata are independently maintained and
  protected from ordinary Events response exposure.
- Venue and Space permanent deletion is blocked at model level. The migration
  maps existing `is_active` values to Venue lifecycle state without rewriting
  snapshots or archiving records.
- The additive capability foundation defines venue operations, venue contact,
  restricted location, snapshot refresh, venue archive, and venue restore
  capabilities. Manager defaults receive operational/contact/restricted
  management capabilities; Admin defaults receive the venue/location
  capabilities. Viewer defaults are unchanged.
- Ordinary Venue permanent deletion is disabled in Django Admin, including
  bulk-delete hooks. There is no Venue delete API route. Event deletion rules
  are unchanged.

### Venue catalogue foundation

**Implemented / applied and verified on the authorized local development database;
the historical H1-H4 supplied API suite passed 1,735/1,735.** The current H7
supplied baseline is 1,812/1,812. Operational migration and
runtime verification remain separate acceptance gates.
The Events bounded context now contains protected `FacilityCategory` and
`LayoutType` catalogues. Facility definitions use normalized backend-owned
name keys and optional category relationships. Layout capacity assignments use
required layout-type references, positive-capacity validation, unique
parent/layout-type pairs and soft removal. Existing `layout_code` API fields
remain compatibility projections of the backend-owned layout slug.

Migration `events.0009_catalogue_foundation` is an irreversible guarded schema
transition. It
fails safely if either legacy layout table contains records, preserves
existing facility category text where unambiguous, and seeds only missing
starter records. It is intentionally irreversible because the legacy layout
columns are removed; recovery therefore requires a verified pre-application
backup rather than a routine Django rollback. Migration
`events.0010_catalogue_initialization_audit` records one idempotent,
actorless system initialization event using the actual migration execution time
and resulting catalogue counts; it does not fabricate a staff actor or
historical timestamp. Compatibility writes resolve
existing active backend-owned slugs/categories only, never create catalogue
rows, and inactive catalogue entries remain readable for historical
assignments. Catalogue management capabilities, catalogue list/detail/lifecycle,
ordering, impact, activity and bulk-assignment endpoints are implemented in the
backend; CRM catalogue interfaces remain outside this stage.

Catalogue mutation requires independent `EVENTS_FACILITY_CATALOGUE_MANAGE` or
`EVENTS_LAYOUT_CATALOGUE_MANAGE` capability authority. Venue operations
management does not imply catalogue management. Assignment mutation continues
to require `EVENTS_VENUE_OPERATIONS_MANAGE`, and removed assignments require
explicit reactivation. Impact responses expose authorized aggregate counts only.
Catalogue list and detail reads accept either `EVENTS_VENUE_OPERATIONS_READ` or
the corresponding catalogue-management capability; this read alternative does
not grant operational Venue/Space information.
Bulk assignment uses a read-only owner-scoped impact preview and state-bound
impact token; the mutation requires that token, an explicit confirmation and a
reason, then recomputes the token under the owner lock before committing.

Stage 2A local verification applied `audit.0032_alter_auditevent_action`,
`events.0009_catalogue_foundation`,
`events.0010_catalogue_initialization_audit`, and
`staff_access.0015_events_catalogue_capabilities` successfully. The local
database contained four active categories, 23 active facility definitions and
nine active layout types after initialization, with no generated assignments.

## Prerequisite hardening

**Implemented / source-inspected; automated tests, migration application, and
runtime endpoint verification remain unverified.** The existing Venue response
is an explicit general-information projection and is available to authorized
`EVENTS_READ` users; creation and updates remain separately managed. Event and
Series responses project only the known legacy `venue_snapshot` keys, so future
or arbitrary JSON keys are not exposed through ordinary responses. Stored
snapshots are not rewritten.

New Venue assignments and explicit replacements reject inactive Venues. Existing
historical references remain valid for unrelated edits and unchanged Venue
submissions. Immediate publication, scheduled publication, and recurrence
generation cannot create new published/occurrence state against an inactive
Venue. Existing published Events are not unpublished, and Venue reactivation
does not automatically resume recurrence or publication retries.

Location-shaped audit payloads are recursively reduced to change markers for
snapshot, address, directions, and accessibility fields. Activity responses
continue to use explicit allowlists and do not expose raw audit metadata. This
does not inspect or rewrite historical audit rows, and it cannot determine
whether approved legacy free-text values contain misclassified restricted
content. A governed inventory of legacy location text and snapshots remains a
release gate before protected projections.

The generic Django-superuser authorization bypass remains explicitly outside
this remediation. Django Admin authorization remains a separate boundary.

Focused serializer, service, compatibility, and Admin regression tests are
written in `events/tests.py`, but are intentionally **not executed** in this
implementation. The capability migration is definition-only in this worktree and has
not been applied to a database.
media MIME/locking hardening remain outstanding deferred work. The generic
Django-superuser capability bypass remains deferred; this implementation
introduces no new bypass.

## Implemented API foundation

## Venue operations

**Implemented / source-inspected; tests, runtime checks, and operational database
changes remain unexecuted.** Venue management is API-only in this implementation and
uses CRM session authentication with capability checks on every request.

- `GET /api/v1/venues/` provides a compatibility-preserving directory; it
  defaults to ACTIVE and INACTIVE venues, supports explicit lifecycle filters,
  search, optional pagination, and facility filtering for operations readers.
- Venue and nested Space detail, dependency, association, activity, duplicate,
  layout, rate, facility, and contact routes are available under the venue
  routes listed below. There are no delete routes for Venues or Spaces.
- Venue and Space lifecycle changes require the dedicated manage capability,
  an explicit action, a reason, and confirmation. Archive is blocked when
  upcoming Events or active Series depend on the record; restoration returns
  the record to INACTIVE. Reactivating a Space requires an active parent Venue.
- General identity/address/capacity data, operational notes, and restricted
  arrival instructions have separate write/read capability boundaries. Mutation
  responses are reduced to an identifier when the caller lacks the matching
  read capability. Activity projections redact location-shaped audit payloads.
- Rate unit/pricing type remains independent from charging basis: unit supports
  hourly, daily, session, event, and other, while charging basis supports
  fixed, starting-from, free, and quote-required states with database and
  service validation. Currency codes use the application ISO 4217 registry.
  Cover flags are unique among active Venue and Space photos. Venue and Space
  photo upload, replacement, and protected preview routes are implemented; the
  CRM's approved native image preview uses the authenticated `/preview/`
  endpoint directly. The photo preview does not use a storage signed URL.
- Event and EventSeries location assignment paths lock the selected Venue and
  Space during validation and continue to preserve historical snapshots. No
  structured Event/Series write, refresh, or recovery workflow is added here.

## Event and EventSeries location integration

**Implemented / source-inspected; historical H1-H4 supplied API and CRM suites
passed 1,735/1,735 and 795/795; current H7 supplied baseline is 1,812/1,812
and 885/885.** Runtime authorization, browser/UAT, operational
migration and deployment verification remain unverified. Event and EventSeries
accept the four approved location sources through the existing JSON persistence
fields. Reusable Venue and optional Space assignments are validated and locked
transactionally; one-off structured locations remain non-reusable and default a
missing country to GB.

New assignments capture schema-versioned server snapshots. Unrelated edits and
unchanged Venue/Space identifiers preserve existing snapshots; the CRM omits an
empty location-details override for reusable assignments, so unrelated edits do
not clear existing snapshot or override data. Snapshot
projections exclude operational, contact, rate, facility, photo, website,
storage, and signed-URL data; restricted arrival information is capability
gated. Existing restricted arrival instructions are preserved when an update
omits them without restricted-location manage capability; only an authorized
restricted-location manager can explicitly clear or replace that field. Explicit
snapshot preview/apply and selected-record bulk refresh require
refresh capability, management authorization, confirmation, reason, revision
validation, and transactional audit metadata.

Location navigation uses snapshot coordinates first and structured postal data
second to create an HTTPS Google Maps destination. No geocoding, paid Maps
dependency, device permission, Community integration, or Mobile integration was
added. Physical publication requires structured address completeness; online
publication retains existing online-access validation.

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
| `GET` | `/api/v1/events/{id}/activity/` | CRM session; requires `EVENTS_READ`; participation, ticket and registration-setting rows additionally require `EVENTS_PARTICIPATION_READ` |
| `GET` | `/api/v1/event-series/{id}/activity/` | CRM session; requires `EVENTS_READ`; returns authorised Event Series and Series-media history |

When directory query parameters are supplied, `GET /api/v1/events/` returns
the standard `{count, next, previous, results}` pagination envelope. Supported
parameters are `q`, `status`, `publication_status`, `format`, `visibility`,
`category` (repeatable), `tag`/`tags` (repeatable), `series`, `from_date`,
`to_date`, `ordering` (`name`, `-name`, `start_at`, `-start_at`, `updated_at`,
`-updated_at`), `page` and `page_size` (maximum 100). Category IDs are ORed
within the category group, tag IDs are ORed within the tag group, and the two
groups are ANDed. Tag joins are distinct before pagination. Event Series uses
the same category/tag filters and paginated contract. A request without query
parameters retains the legacy list array contract for existing non-directory
callers.

| Method | Route | Source capability or boundary |
| --- | --- | --- |
| `POST` | `/api/v1/events/{id}/{publish\|unpublish\|cancel\|postpone\|archive\|restore}/` | CRM session plus the capability mapped to the transition |
| `GET` / `POST` | `/api/v1/events/{id}/publication-schedules/` | `EVENTS_READ` / `EVENTS_PUBLISH` |
| `POST` | `/api/v1/events/{id}/publication-schedules/{schedule_id}/cancel/` | `EVENTS_PUBLISH`; pending or failed schedules only |
| `GET` / `POST` | `/api/v1/events/{id}/media/` | `EVENTS_READ` / `EVENTS_MEDIA_MANAGE` |
| `PATCH` / `DELETE` | `/api/v1/events/{id}/media/{media_id}/` | `EVENTS_MEDIA_MANAGE` |
| `GET` | `/api/v1/events/{id}/media/{media_id}/preview/` | `EVENTS_READ`; active media owned by the event |
| `GET` | `/api/v1/events/{id}/media/{media_id}/access/` | Additive working-tree JSON access contract; CRM session and active owned upload |
| `DELETE` | `/api/v1/events/{id}/delete/` | `EVENTS_DELETE`; explicit `DELETE EVENT` confirmation and deletion eligibility checks |
| `GET` / `POST` | `/api/v1/event-series/` | `EVENTS_READ` / `EVENTS_SERIES_MANAGE` |
| `GET` / `PATCH` | `/api/v1/event-series/{id}/` | `EVENTS_READ` / `EVENTS_SERIES_MANAGE` |
| `GET` / `POST` | `/api/v1/venues/` | `EVENTS_READ` / `EVENTS_VENUE_MANAGE` |
| `GET` / `POST` | `/api/v1/venues/duplicates/` | `EVENTS_READ` / `EVENTS_VENUE_MANAGE` |
| `GET` / `PATCH` | `/api/v1/venues/{id}/` | `EVENTS_READ` / `EVENTS_VENUE_MANAGE` |
| `POST` | `/api/v1/venues/{id}/lifecycle/` | `EVENTS_VENUE_ARCHIVE` or `EVENTS_VENUE_RESTORE` |
| `GET` | `/api/v1/venues/{id}/{dependencies\|associations\|activity}/` | `EVENTS_READ`; protected projections are capability-aware |
| `GET` / `POST` | `/api/v1/venues/{venue_id}/spaces/` | `EVENTS_READ` / `EVENTS_VENUE_MANAGE` |
| `GET` / `PATCH` | `/api/v1/venues/{venue_id}/spaces/{id}/` | `EVENTS_READ` / `EVENTS_VENUE_MANAGE` |
| `POST` | `/api/v1/venues/{venue_id}/spaces/{id}/lifecycle/` | Venue lifecycle capability boundary |
| `GET` / `POST` | `/api/v1/venues/{venue_id}/layouts/`, `/spaces/{space_id}/layouts/` | Operations management/read |
| `GET` / `POST` | `/api/v1/venues/{venue_id}/rates/`, `/spaces/{space_id}/rates/` | Operations management/read |
| `GET` / `POST` | `/api/v1/facilities/`, `/api/v1/venues/{venue_id}/facilities/` | Operations management/read |
| `GET` / `POST` | `/api/v1/venues/{venue_id}/contacts/` | Venue contact management/read |
| `GET` | `/api/v1/events/{id}/location/navigation/` | `EVENTS_READ`; snapshot-only HTTPS Maps destination |
| `POST` | `/api/v1/events/{id}/location-refresh/{preview\|apply}/` | `EVENTS_EDIT` plus `EVENTS_LOCATION_SNAPSHOT_REFRESH` |
| `GET` | `/api/v1/event-series/{id}/location/navigation/` | `EVENTS_READ`; snapshot-only HTTPS Maps destination |
| `POST` | `/api/v1/event-series/{id}/location-refresh/{preview\|apply}/` | `EVENTS_SERIES_MANAGE` plus refresh capability |
| `POST` | `/api/v1/location-refresh/{events\|event-series}/bulk/` | Explicit selected-record atomic refresh |
| `POST` | `/api/v1/event-series/{id}/future-update/` | `EVENTS_SERIES_MANAGE` |
| `GET` | `/api/v1/event-series/{id}/recurrence-preview/` | `EVENTS_READ` |
| `POST` | `/api/v1/event-series/{id}/generate/` | `EVENTS_SERIES_MANAGE` |
| `GET` / `POST` | `/api/v1/event-series/{id}/media/` | `EVENTS_READ` / `EVENTS_MEDIA_MANAGE` |
| `PATCH` / `DELETE` | `/api/v1/event-series/{id}/media/{media_id}/` | `EVENTS_MEDIA_MANAGE` |
| `GET` | `/api/v1/event-series/{id}/media/{media_id}/preview/` | `EVENTS_READ`; active media owned by the series |
| `GET` | `/api/v1/event-series/{id}/media/{media_id}/access/` | Additive working-tree JSON access contract; CRM session and active owned upload |

The source-inspected consumer list, detail and Next Event routes are documented
in the Phase 2.3 section above; no Community or Mobile frontend feature
consumes them yet. Taxonomy and venue models are registered in Django Admin and
capabilities are seeded; the CRM API exposes active lookup, management, impact
and activity routes for Event classification and venues. Excluded-occurrence
management remains a service/Admin concern rather than a completed CRM API
workflow.

### Event categories and tags

**Status: Implemented in API source; runtime and automated validation remain
unverified.** The CRM session API exposes Event categories and tags as active
lookup resources with independent management capabilities. The legacy combined
`EVENTS_TAXONOMY_MANAGE` capability remains accepted for compatibility.

| Method | Route | Authorization |
| --- | --- | --- |
| `GET` | `/api/v1/event-categories/` | `EVENTS_READ` |
| `POST` | `/api/v1/event-categories/` | `EVENTS_CATEGORY_MANAGE` or legacy combined capability |
| `GET` / `PATCH` | `/api/v1/event-categories/{id}/` | `EVENTS_READ` for active reads; category or legacy combined capability for unrestricted read/update |
| `POST` | `/api/v1/event-categories/{id}/lifecycle/` | Category or legacy combined capability |
| `GET` | `/api/v1/event-categories/{id}/impact/` | Category or legacy combined capability |
| `GET` | `/api/v1/event-categories/{id}/activity/` | Category or legacy combined capability |
| `GET` | `/api/v1/event-tags/` | `EVENTS_READ` |
| `POST` | `/api/v1/event-tags/` | `EVENTS_TAG_MANAGE` or legacy combined capability |
| `GET` / `PATCH` | `/api/v1/event-tags/{id}/` | `EVENTS_READ` for active reads; tag or legacy combined capability for unrestricted read/update |
| `POST` | `/api/v1/event-tags/{id}/lifecycle/` | Tag or legacy combined capability |
| `GET` | `/api/v1/event-tags/{id}/impact/` | Tag or legacy combined capability |
| `GET` | `/api/v1/event-tags/{id}/activity/` | Tag or legacy combined capability |

GET responses contain active rows only by default. Management callers may use
`is_active=true|false|all` (or the `active` alias), `search`/`q`, and the
allowlisted `ordering` values; inactive/all states require the independent
category/tag management capability (or the legacy combined capability).
Explicit `page` and `page_size` return the standard pagination envelope.
Category and tag rows return `id`, `name`, `slug`, `description`, and
`is_active`; `id` and `is_active` are read-only in mutation serializers.
Category and tag names have backend-maintained normalized values and unique
database constraints; slugs are also unique. Create and update operations
normalize names/slugs, reject empty normalized names, and convert uniqueness
integrity failures to field validation errors. Taxonomy creation, update and
lifecycle changes are performed by the backend service and record immutable
audit events. Authorization failures write a safe denial audit event without
exposing request secrets.

PATCH requests accept the writable taxonomy fields plus command metadata where
required: `reason`, `confirm`, `expected_updated_at`, and `impact_token`.
Lifecycle requests require `action` set to `deactivate` or `reactivate` and
use the same confirmation/freshness fields. Deactivation is non-destructive;
existing Event and Event Series references remain preserved, while inactive
rows are excluded from ordinary lookup and cannot be newly assigned.

Impact responses expose only authorized aggregate counts for referenced Events,
active Events, Event Series and active Series, together with the current
`updated_at` and a state-bound `impact_token`. Impact-sensitive rename and
lifecycle mutations require a reason, explicit confirmation, a matching
`expected_updated_at` and, when references exist, the matching impact token.
Activity responses are limited to the latest 100 taxonomy audit rows and redact
impact tokens and internal audit metadata.

Event create and update requests accept one nullable category ID and a list of
tag IDs. The service resolves only active taxonomy rows, so unknown or inactive
IDs cannot be used for new or updated event classification. Event Series has
the same fields; Series create/update and future-series updates resolve active
category/tag IDs, and generated/future Events retain the Series classification
according to the existing Series update rules.

### Taxonomy migration ordering and safeguards

The additive taxonomy foundation migration is
`events.0011_event_taxonomy_foundation`, after `events.0010_catalogue_initialization_audit`
and `audit.0032_alter_auditevent_action`. It backfills normalized names before
adding non-empty checks, uniqueness constraints and active/name indexes. A
duplicate normalized name raises a migration error before the constraints are
created; the migration does not silently rename or reactivate existing rows.
It then idempotently seeds ten categories—Celebrations, Community events,
Conferences, Exhibitions, Networking, Seminars, Social events, Webinars and
Workshops—and fifteen tags—Business growth, Career development, Community,
Digital skills, Entrepreneurship, Finance, Health and wellbeing, Innovation,
Investment, Leadership, Marketing, Mentoring, Personal development,
Professional development and Technology—without deleting unrelated rows, and records one provenance-
identified initialization audit event.

The independent capability seed is
`staff_access.0016_event_taxonomy_capabilities`, after
`staff_access.0015_events_catalogue_capabilities`. It creates or re-enables
`EVENTS_CATEGORY_MANAGE` and `EVENTS_TAG_MANAGE` and enables them for the
`CRM_ADMIN` default. The existing combined taxonomy capability is retained as
a compatibility grant. Both independent codes are included in the backend
effective-access disclosure allowlist and the current CRM source registry.
Clients must not infer grants from missing codes. Deployment must introduce the
CRM capability-registry/parser support before an API rollout can disclose the
independent codes to deployed clients; during a rolling deployment, retain the
combined capability compatibility behavior until all supported CRM clients are
compatible. Apply the API migrations in dependency order before enabling the
corresponding API workflows: audit `0032`, Events `0010` then `0011`, and staff
access `0015` then `0016`.

## Workflow coverage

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
  S3 storage now uses the shared protected-media signer, capped at 300 seconds
  while honoring shorter configured expiry, with `private, no-store`. Local
  requests are reauthorized each time; an S3
  URL remains usable until expiry, so capability changes cannot be described
  as immediate revocation of already-issued URLs. The additive JSON access
  route and existing preview route share this signing policy.
- **Recurring events:** create/list a series, preview bounded occurrences, and
  generate bounded occurrences idempotently. Series update/delete and excluded
  occurrence HTTP workflows are not present.
- **Deletion:** permanently delete an eligible never-published draft through
  the API with `DELETE EVENT` confirmation and durable deletion evidence.

These are implementation statuses, not runtime verification claims. Endpoint
authorization, boundary behavior, scheduler recovery, recurrence edge cases,
media validation, deletion races, and Admin parity remain unverified unless
the evidence register says otherwise.

### Agenda archived-Event lifecycle enforcement

**Implemented and runtime-verified for Increment 1A.** An archived Event is
historical and read-only for Agenda-affecting writes. The locked Event is
revalidated before agenda item create, update, removal, publication changes,
reschedule application, ordinary schedule changes, and postponed-event
rescheduling. The non-mutating reschedule preview is advisory and rechecks the
current Event on application. Event Speaker assignment services already apply
the same archived parent rejection. The backend returns a controlled validation error and does
not create or modify Agenda rows; `GET` Agenda history remains available.
Restoring the Event re-enables otherwise permitted mutation. The Event row lock
is acquired before Agenda locks, preserving the existing transaction ordering
for archive-versus-mutation races. No new restrictions were added for completed,
cancelled, postponed, or published Events beyond the existing workflows.

Migration `0017_fix_agenda_ownership_triggers` preserves the Agenda database
integrity guards while replacing the original shared ownership trigger with
table-specific functions. This avoids PostgreSQL `OLD`/`NEW` record-shape
errors when enforcing immutable ownership on EventAgenda, EventAgendaItem and
EventSpeaker rows. The deferred cross-Event Agenda-item/Speaker constraint
remains in place.

## Behavior and operational limits

Lifecycle transitions are service-backed and emit `EVENT_*` audit events.
Archive is an overlay and does not rewrite lifecycle or publication state.
Publication scheduling uses an idempotency key, bounded processing, and up to
three attempts through `process_event_publication_schedules`; the command must
be invoked by the existing operational scheduler. Schedule execution and
recovery are implemented in source but remain untested at runtime. Lifecycle,
scheduling, postponement and worker paths acquire the Event lock before
publication-schedule locks; cancellation follows the same order so concurrent
schedule cancellation cannot introduce the previously identified inverse lock
ordering.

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

Multipart Event and EventSeries creation validates the parsed request data
without copying uploaded file objects. Storage receives the upload from its
beginning through Django's chunked file interface, and the service restores the
file's prior position after storage. A failed model save or audit write triggers
cleanup of the newly stored object. Source implementation and focused regression
specifications are present; the regression specifications remain unexecuted in
this implementation.

### Media gallery ordering

**Implemented / source-inspected; validation Unverified.** The existing media
`PATCH` request shape is unchanged. When `display_order` is supplied, it is a
zero-based insertion position among active media with the same Event or
EventSeries owner and the same purpose. Reordering rejects inactive media and
positions outside the active collection. The operation locks the owning record
and its active same-purpose media rows in a transaction, then compacts the
resulting positions to zero-based consecutive values. The moved item receives
one audit event recording its logical `from` and `to` position; sibling
compaction does not produce duplicate entries, and a no-op does not produce a
position-change audit entry.

The existing `EVENTS_MEDIA_MANAGE` capability and parent ownership checks
continue to guard updates. The CRM exposes ordering controls for gallery items;
resource items have no reorder control. Backend tests exist in the worktree but
have not been executed, and browser UAT is outstanding. See the [CRM Events
frontend documentation](../../elevate-mk-crm/docs/events-frontend.md#media-gallery-ordering)
for the client workflow.

### Media audit activity projection (2026-12-03)

**Implemented / source-inspected; system/schema checks and regression suites
pending.** Media create, cover replacement, metadata/access changes, restore,
reorder, and deactivation now write one operational audit record per logical
mutation through the existing audit service in the same database transaction.
No-op metadata updates and repeated deactivation do not create duplicate
records. Reorder records the moved media's old/new zero-based position once,
not a separate history row for every sibling. Cover replacement captures the
prior cover summary in the replacement record. Django Admin media adds, edits,
single deletes, and bulk deletes are routed through the same media services;
ordinary Django Admin model permissions remain the gate.

The Event and Event Series activity routes return bounded (newest-first, maximum
100 row) arrays. Each projection combines parent-owned audit rows with media
audit rows whose `EventMedia.event_id` or `EventMedia.series_id` matches that
parent. Series activity intentionally excludes generated occurrence activity.
Existing history remains readable where the owning media row still establishes
the parent relationship. Old media audits without a reliable historical
snapshot are not enriched from today's media state, and no history is backfilled.

The response adds `entity_type`, `operation`, `media`, and `previous_media`
alongside the existing activity fields. Media summaries are immutable audit
snapshots containing display identity/type/purpose/provider/access/position,
not storage keys or retrieval locations. The API projects only explicit safe
change fields; it does not return raw audit metadata, signed URLs, storage
credentials/keys, external video IDs, online access credentials, or HTML
descriptions. Alternative-text changes are represented only as a changed flag.
Preview, playback and download are not added to the operational timeline.

The existing `EVENTS_READ` permission is retained; media mutation permissions
remain `EVENTS_MEDIA_MANAGE`. Parent media association is enforced in the query,
not inferred from untrusted client input. Regression specifications cover
parent isolation, read authorization, sanitized projection, service audit
semantics, Admin service parity, and rollback behavior; they are written but
must remain **not executed** until final hardening. Source-only control status:
least privilege, deny-by-default session capability checks, backend-authority,
parent ownership filtering, no privilege elevation, and permission-aware
projection are **Implemented**; runtime enforcement, revocation, denial-log
assertions, and audit rollback remain **Unverified** pending regression
execution.

Access-control acceptance checklist for the new activity reads:

| Control | Status | Evidence / remaining verification |
| --- | --- | --- |
| Least privilege and deny by default | Implemented | `EVENTS_READ` plus existing authenticated CRM operational-role admission in `events/views.py`; missing capability returns forbidden. |
| Backend-authoritative enforcement | Implemented | Both activity views evaluate capability server-side; frontend capability checks only control presentation. |
| Ownership and horizontal scope | Implemented | `_activity_response()` filters media through the selected parent's `event_id` or `series_id`; Series excludes occurrence-owned media. Regression specs are written, not executed. |
| Vertical escalation and revocation | Implemented / runtime Unverified | No superuser or client-supplied role bypass; capability is resolved on each request. Executed revocation regression remains pending. |
| Security-sensitive failure logging | Implemented / execution Unverified | `ActivityDenialLoggingMixin` logs owner type/id and authenticated actor id only; denial-log assertions are written, not executed. |
| Privileged-operation audit | Not applicable to these reads | Activity endpoints perform no privileged mutation or authority grant. Media mutations use transactional operational audit; Django Admin writes use standard model permissions and shared services. |
| Permission-aware data exposure | Implemented / execution Unverified | Explicit projection allowlists omit raw metadata, storage references, external video IDs, online credentials and HTML; projection specs are written, not executed. |
| Functional authorization regression coverage | Implemented / execution Unverified | Event/Series read-role and parent-isolation specs are present in `events/tests.py`; suite execution is reserved for final hardening. |

Lightweight validation on 2026-12-03: `manage.py check` passed. OpenAPI
generation exited successfully and identified the activity response serializers
without Events-specific serializer errors, but project-wide output still
contains unrelated existing errors and custom-session authenticator warnings;
the overall generated schema is not clean.

### Event participation activity projection (2026-12-12)

The Event activity endpoint now includes authorized participation, ticket-operation,
registration-setting, and administrative-override audit rows. Existing requests
without query parameters retain the legacy newest-first array response used by
the CRM. Requests with query parameters use the standard `{count, next,
previous, results}` envelope and support `category` (`EVENT_MANAGEMENT`,
`REGISTRATION_SETTINGS`, `PARTICIPATION`, `TICKET_OPERATIONS`, or
`ADMINISTRATIVE_OVERRIDES`), `q`, `page`, and `page_size` (maximum 100).

Participation and ticket rows are scoped through the EventParticipation relation,
and configuration rows through the EventRegistrationConfig relation. Results are
ordered by `occurred_at` descending and then audit id descending. Search matches
safe action, actor-name, and participant-name fields only. The projection exposes
participant identity, operation title, safe previous/resulting values, recorded
restriction, capacity released, ticket public reference, and (only for staff
with `EVENTS_PARTICIPATION_OVERRIDE`) the recorded override justification. Raw
metadata, credentials, ciphertext, digests, QR payloads, and secrets are never
returned. Older records with incomplete metadata remain readable with null
structured fields; values are not inferred or backfilled. Ticket issuance is
represented by the existing registration-confirmed/rejoined audit operation
because no separate ticket-issuance audit action exists.

The endpoint excludes participation-related rows before pagination and counts
when the caller lacks `EVENTS_PARTICIPATION_READ`; it does not introduce a new
capability or alter existing audit records. Regression specifications were added
but remain unexecuted under the pre-Phase-9 testing policy.

### Protected staff media access (2026-12-02)

**Approved / Implemented, source-inspected; local and mocked-storage browser
flows Verified; actual S3 browser delivery blocked by CORS.** The additive
`GET .../media/{media_id}/access/` routes for Event
and Event Series return exactly three fields:

| Field | S3 delivery | Local delivery |
| --- | --- | --- |
| `delivery` | `signed-url` | `api-stream` |
| `url` | Storage-generated signed HTTPS URL | Relative, authorized API `/preview/` URL for the same parent and media |
| `expires_in` | Positive integer seconds, at most `300` | `null` |

#### Protected media delivery matrix

| Media use | Browser request | Local storage | S3 storage | Storage-origin allowlist |
| --- | --- | --- | --- | --- |
| Venue photograph preview | Native `<img crossorigin="use-credentials">` requests `GET /api/v1/venues/{venue_id}/photos/{photo_id}/preview/` with the API session cookie; browser rendering requires exact-origin API CORS permission and `Access-Control-Allow-Credentials: true` | API streams the file with `FileResponse` | API preview route serves the file through Django storage; it does not redirect the browser to S3 | API `CORS_ALLOWED_ORIGINS` exact CRM origin; no S3 or CRM storage-origin allowlist |
| Space photograph preview | Native `<img crossorigin="use-credentials">` requests `GET /api/v1/venues/{venue_id}/spaces/{space_id}/photos/{photo_id}/preview/` with the API session cookie; browser rendering requires exact-origin API CORS permission and `Access-Control-Allow-Credentials: true` | API streams the file with `FileResponse` | API preview route serves the file through Django storage; it does not redirect the browser to S3 | API `CORS_ALLOWED_ORIGINS` exact CRM origin; no S3 or CRM storage-origin allowlist |
| Event/Event Series binary media (including PDF.js) | CRM obtains an `/access/` grant and JavaScript fetches the full binary | Authenticated API `/preview/` stream | Short-lived signed URL fetched by JavaScript | Required for exact HTTPS storage origins used by signed binary retrieval |

Venue and Space `/access/` routes retain the legacy response shape for
compatibility but now return an API-stream descriptor in both storage modes.
Native photograph consumers therefore revalidate the API session and
capabilities on every preview request; they do not receive a storage bearer URL.

**Venue/Space image performance trade-off — source/architecture note:** with
S3-backed storage, the preview view opens the stored object and returns it via
Django `FileResponse`; image bytes therefore pass through the API tier, which
handles the response bandwidth and streaming. The view does not provide Range
request support. This trade-off applies only to Venue/Space image previews.

**API source behavior — Verified by source inspection:** Venue and Space
preview routes use the CRM session authenticator and operational admission;
the read check requires `EVENTS_READ` and
`EVENTS_VENUE_OPERATIONS_READ`. The response, including handled errors, sets
`Cache-Control: private, no-store` and `Referrer-Policy: no-referrer`. The
CRM image element uses `crossorigin="use-credentials"`. Existing API
`CORS_ALLOWED_ORIGINS` configuration must allow the exact CRM origin and
credentialed CORS must return `Access-Control-Allow-Credentials: true` for the
browser to expose/render the image. This uses existing API CORS configuration;
it adds no API contract and does not change S3 bucket CORS. An unlisted-origin
image request may still be sent, but the browser blocks access to its response
and the image does not render. The preview view scopes the active photo lookup
to the requested Venue or Space.
It does not reject a photo because its parent Venue or Space is archived: an
active photo remains previewable when ownership and the read capabilities
pass. **Browser behavior — Verified only for the supplied isolated synthetic
Chrome check:** a credentialed native image request across localhost ports
carried the HttpOnly session cookie from the exact allowlisted CRM origin and
rendered; from an unlisted synthetic origin, Chrome reported `naturalWidth` 0
and did not render the image. The request may still be sent from that origin.
Authenticated deployment and staging behavior remain **Unverified**; see the
staging acceptance gate in [Deployment](DEPLOYMENT.md#venue-space-credentialed-image-cors).

The signer honors the shorter of 300 seconds, `AWS_QUERYSTRING_EXPIRE`, and the
storage instance expiry. It does not change the shared storage configuration.
Unsigned storage configuration, an unsigned custom domain, invalid expiry, or
provider failure fails closed with `503`; missing/inactive uploads, wrong parent,
external references, or missing files return `404`. Authentication/CRM admission
and capability denials use `401`/`403`. Provider exceptions are not exposed.

Least privilege, deny by default and backend authority require the existing CRM
session, active operational CRM role and backend `EVENTS_READ` evaluation; mobile
JWTs and Django technical status alone do not admit callers. Event/series media
is looked up by active media ID **and** its requested parent ID. These resource
scope and permission-aware response controls are **Implemented**, with horizontal
and vertical authorization regression validation **Unverified**. See
[authorization](AUTHORIZATION.md) and [privacy governance](GDPR.md).

**Approved / Implemented, source-inspected:** protected media reads confer no
CRM API privileges from Django `is_superuser`. `can_read_media()` intentionally
evaluates a copy with that flag cleared, preserving ordinary effective capability
defaults, grants and restrictions after active CRM-role admission. An admitted
superuser therefore still needs effective `EVENTS_READ`; the flag does not bypass
a restriction. The approved Events superuser override is limited to Django Admin.
Generic audited capability bypasses elsewhere do not authorize an exception here
and are unchanged. Privileged-operation auditing is **Not applicable to
this additive read endpoint**: it introduces no privileged operation or override.
Authorization regression execution remains **Unverified**; source security review
is complete. Security-sensitive failure logging remains required.

API access/preview responses, including handled errors, set
`Cache-Control: private, no-store` and `Referrer-Policy: no-referrer`. The shared S3
signer supplies `ResponseCacheControl=private, no-store`. Main's supplied actual
storage-header check is **Verified** for that signing parameter: `200`,
`application/pdf`, and `Cache-Control: private, no-store`; no document body was
read. This does not verify the deployed endpoint or actual S3 browser delivery.
The historical pre-change signed URL had no `Cache-Control`.
Security-sensitive failures are logged with
operation, status and resource IDs, without signed URLs, credentials or provider
payloads (**Implemented**; executed failure-log validation **Unverified**).

Revocation is **Implemented** at the next authorization request; already issued
S3 URLs retain bearer access until expiry, with residual TTL at most 300 seconds
on both routes. The existing `/preview/` stream/redirect contract is retained for
older callers and image/video/open/download paths, but its S3 redirect now shares
`media_access_payload()` with `/access/`: newly issued URLs use the same
300-second/configured-shorter cap and `ResponseCacheControl=private, no-store`.
The earlier 900-second/no-cache-override preview description is **Superseded**.
Previously issued URLs retain their original expiry; downloaded bytes cannot be
revoked. Runtime revocation checks remain **Unverified**.

The CRM retrieves fresh JSON access before binary loading; direct browser S3
GET requires bucket CORS independent of Django CORS. The approved minimal local
rule is **Proposed operational configuration / not applied**; see the single
[deployment procedure and JSON example](DEPLOYMENT.md#events-protected-media-browser-cors).
Main's actual signed GET header observations still show no
`Access-Control-Allow-Origin` for localhost or null origins; actual S3 browser
delivery remains **Blocked by CORS**. Main owns the safe header-inspection script
[`scripts/inspect_media_cors.py`](../scripts/inspect_media_cors.py); this
documentation task did not execute it or contact storage.

Source: [`events/urls.py`](../events/urls.py),
[`events/views.py`](../events/views.py),
[`events/serializers.py`](../events/serializers.py),
[`events/media_access.py`](../events/media_access.py), and
[`staff_access/permissions.py`](../staff_access/permissions.py).
Architect confirmed the minimal CORS rule. Backend added 31 regression specs in
[`events/test_media_access.py`](../events/test_media_access.py), including signing,
both parent routes, session/capability/restriction boundaries, no superuser
bypass, revocation, safe failures and legacy preview signing. Status:
**Implemented / not executed**; source inspection confirms 31 test methods.
Main reports Django system check: **Verified, 0 issues**.

**Verified, focused schema evidence supplied by Main:**
[`scripts/validate_media_access_schema.py`](../scripts/validate_media_access_schema.py)
uses `SchemaGenerator` restricted to the two new access routes and
`validate_schema`; execution exited `0` with **no warnings or errors**. Both
paths declare `sessionAuth`, responses `200/401/403/404/503`, and the exact
`delivery`/`url`/`expires_in` projection. This involved no database queries,
mutations or test-suite execution. Separately, repository-wide schema generation
exited `0` while reporting **244 warnings (188 unique) and 189 errors (42
unique)**. That global result is **not clean schema validation**; it does not
invalidate the separately clean focused check or establish repository-wide
schema correctness.

**Verified with synthetic browser data, final evidence supplied by Main:** a
full Playwright Chromium run (`channel: 'chromium'`) passed local API streaming
and mocked signed-storage scenarios for Event and Event Series, including PDF
page rendering, text selection, page navigation, zoom increase from fit,
resize/fullscreen alignment, retry with a fresh grant, byte-identical download,
open-in-new-tab Blob navigation, and abort on close. The CRM zoom
source/spec correction is complete; parent capability-loss abort specs are
added but have only spec type-check evidence and remain unexecuted. See the authoritative
[frontend evidence](../../elevate-mk-crm/docs/events-frontend.md#pdf-preview-runtime-investigation-2026-12-02).
Actual S3 browser delivery remains **Blocked by missing
`Access-Control-Allow-Origin`**. `GetBucketCors` returned `AccessDenied`, leaving
existing bucket rules **Unknown / Unverified**; no storage configuration was
changed. The production CRM origin remains **Unverified**. Source security review
is complete; automated authorization regression tests remain **Unexecuted**.
The newly added CRM parent capability-loss abort specs are also **Unexecuted**
(spec type-check only). Synthetic browser responses do not verify live S3 CORS
or live authorization. No application checks, suites or browser harness were
rerun for this documentation update.

### Permanent deletion

Permanent deletion is exposed only through the API deletion service. It
requires `DELETE EVENT`, a scheduled event that has never been published, no
participation, and no pending or processing publication schedule. The service
stores deletion evidence and an `EVENT_DELETED` audit event transactionally
before deleting the event and uploaded storage objects. Active legal holds and
referential dependencies remain protected. Django Admin has an explicit
superuser override action requiring a reason and deletion confirmation; normal
Admin deletion still uses the standard eligibility service.

## Capability and privacy boundary

### Freshness and controlled recovery

Location freshness is exposed for eligible future Events and active Series at
`GET /api/v1/events/{id}/location/freshness/` and
`GET /api/v1/event-series/{id}/location/freshness/`. The caller needs the
corresponding Events read capability and `EVENTS_LOCATION_SNAPSHOT_REFRESH`.
The response reports `general_changed`; `restricted_changed` is returned only
with `EVENTS_LOCATION_RESTRICTED_READ`, otherwise it is `null`. No hashes,
counts or protected values are returned. Freshness never updates a snapshot.

Controlled recurrence recovery is available at
`POST /api/v1/event-series/{id}/recovery/preview/` and
`POST /api/v1/event-series/{id}/recovery/apply/`, using
`EVENTS_SERIES_MANAGE`. Apply requires an explicit selected Series, preview
`expected_revision`, reason and confirmation. It locks the Series, revalidates
the current active Venue/Space, creates only missing future occurrences, and
leaves customized, completed, cancelled, archived and existing occurrences
unchanged. A durable `EventSeriesRecovery` row blocks ordinary generation
until explicit recovery succeeds; reactivation or replacement does not resume
generation automatically.

Scheduled publication location failures are persisted as `FAILED` with the
privacy-safe `LOCATION_VALIDATION_FAILED` code. The worker does not silently
retry those failures; staff must create an explicit new schedule. Existing
publication schedule identities and event records are preserved.

Snapshot refresh apply revalidates permissions, eligibility, the selected
source and the preview `candidate_revision` under transaction locking; apply
must submit that source revision returned by preview. Restricted changes
require both restricted read for inspection and restricted management for
apply. Bulk refresh locks and previews every selected record before any write,
so a failed target aborts the complete operation.

Events use the existing Django CRM session boundary. Mobile JWTs are not an
authentication path for these routes. The Event capability catalog and role
defaults are additive across the capability migrations: `0013_events_capabilities`
introduces the initial Event capabilities, `0014` and `0015` add venue/location
and catalogue capabilities, and `0016_event_taxonomy_capabilities` adds the
independent category/tag management capabilities. The resulting defaults are:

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
| Ownership/resource scope | Implemented | Staff-wide catalog has no tenant scope; protected media checks active media ID against the requested Event or EventSeries parent in `ProtectedMediaReadView.get_media()`; runtime scope validation remains Unverified |
| Horizontal escalation | Unverified | Parent-bound media lookup and existing preview ownership assertions are present; new access-route and related-resource regression execution remains pending |
| Vertical escalation | Unverified | Source mapping is present, but authorized/denied role combinations have not been executed |
| Revocation | Implemented | Capabilities are evaluated from current backend state on each request; runtime revocation evidence is absent |
| Security-sensitive failure logging | Implemented (protected media); execution Unverified | `ProtectedMediaReadView.finalize_response()` logs safe operation/status/resource IDs for protected media failures; failure-log regression specs exist but remain unexecuted. This does not establish coverage of other Events operations |
| Privileged-operation auditing | Unverified | Existing mutation/Admin audit paths in `events/services.py` and `events/admin.py` still require executed coverage. Not applicable to the additive media read endpoint: it introduces no privileged operation or superuser override; `can_read_media()` enforces ordinary capabilities and restrictions |
| Permission-aware data exposure | Implemented | Current source projects online fields for both Event and EventSeries; runtime verification remains outstanding |
| Functional authorization regression coverage | Implemented (protected media); execution Unverified | 31 new specs in `events/test_media_access.py` supplement preview assertions in `events/tests.py`; authorization/revocation assertions are source-inspected but not executed, so acceptance remains pending QA |
| OWASP/source security review | Verified at source | Source-level security review is complete; automated authorization tests remain unexecuted, and actual S3 CORS delivery remains blocked |

## Migrations and source state

Events schema changes are represented by `0001_initial`,
`0002_eventcategory_eventmedia_eventpublicationschedule_and_more`,
`0003_eventdeletionevidence_eventseriesexcludedoccurrence`, the committed
`0004_eventmedia_series_one_active_cover`, and the current additive
`0011_event_taxonomy_foundation`. The taxonomy migration depends on
`events.0010_catalogue_initialization_audit` and `audit.0032_alter_auditevent_action`;
the independent capability seed `staff_access.0016_event_taxonomy_capabilities`
depends on `staff_access.0015_events_catalogue_capabilities`. The earlier
reference to `staff_access.0008_events_capabilities` was incorrect. Migration
application and operational rollback have not been executed for this change
and remain subject to the normal migration approval gate.

The last committed API source reference is `47eb1ea`; the current working tree
contains additional API and test-source changes beyond that commit. Final
historical supplied validation passed **1,735/1,735 API tests**, with TypeScript, build and
diff validation also passing for the reviewed changes. Operational migration,
live runtime, browser, and deployment verification are not established by those
results and remain unverified.

## Deferred or incomplete work

HYBRID format, registration/ticketing, Stripe, attendance, networking, push
notifications, live Eventbrite synchronization, video transcoding, resumable
uploads, signed consumer media delivery, excluded-occurrence HTTP management,
and Community/Mobile integration remain deferred or incomplete. Event
taxonomy management, Event create/update classification, and Series
classification/future-occurrence application are implemented in source;
focused endpoint, migration and concurrency evidence remains unverified.
Django Admin lifecycle and deletion override
actions are implemented at source level; their end-to-end parity remains an
evidence gap rather than an unimplemented workflow. See [Events V1 verification
status](EVENTS_TESTING.md) for evidence and required validation.

Any future source changes affecting series validation, service operations or
routing require separate source and runtime verification before being treated as
an active HTTP workflow.

The current source contract exposes read/create/update/delete media operations
for both `/events/<id>/media/` and `/event-series/<id>/media/`, with reads gated
by `EVENTS_READ` and mutations gated by `EVENTS_MEDIA_MANAGE`. A live local
server probe on 2 December 2026 still advertised `POST` only for the event
media and publication-schedule collection URLs, confirming that the running
process was stale relative to the checked-in source; no source authorization
bypass was introduced. Restart/reload of that local process remains an
operational validation step.

## Events V1 venue and space photographs

The source implementation is present and the delivery behavior is verified by
source inspection and focused regression coverage; deployed migration and
staging-browser verification remain separate acceptance gates. Venue and
VenueSpace photographs are independently owned, soft-removed, and stored under
opaque per-owner namespaces. Uploads are server-decoded with Pillow, limited to
JPEG, PNG, or WebP, bounded by size and dimensions, EXIF-transposed, and
re-encoded without source metadata. API projections exclude storage keys,
original filenames, uploader identities, and provider details.

Parent-scoped routes cover list/create, detail update/soft removal, protected access, local preview, and gallery reorder for both Venues and nested Spaces. CRM reads require `EVENTS_READ` plus `EVENTS_VENUE_OPERATIONS_READ`; CRM writes require `EVENTS_VENUE_MANAGE` plus `EVENTS_VENUE_OPERATIONS_MANAGE`. Venue, Space, capacity, rate, facility, contact, and photo Admin registrations use the existing domain services and data-integrity validation. Django Admin remains trusted and uses standard Admin authentication and model permissions; CRM capability gates do not apply to Admin. Permanent deletion remains disabled. The additive photo-security migration backfills opaque namespaces per row, normalizes gallery order, and adds ordering constraints; it has not been executed. Dedicated Admin workflows for freshness, snapshot refresh, bulk refresh, recurrence recovery, and publication recovery remain deferred.

Photograph listing accepts optional `status=active`, `status=inactive`, or
`status=all` query values for both Venue and nested Space collections. Omitted
status remains active-only for compatibility; invalid values return `400`.
Inactive rows expose only the safe photograph projection and do not grant
protected binary access. Reactivation uses the existing detail `PATCH`
contract, and a replacement multipart `file` is required when the stored
object has been cleaned up. Owner scoping, capabilities, archived-record
restrictions, cover uniqueness, gallery ordering and audit history remain
service-enforced.

The current Event and Event Series location contract supports `ONLINE`,
`REUSABLE_VENUE`, `ONE_OFF_STRUCTURED`, and `LEGACY_UNSTRUCTURED` sources,
optional Venue Spaces, controlled source/details inputs, server-managed snapshots, navigation, freshness,
controlled preview/apply refresh, atomic bulk refresh, future-series updates,
recurrence recovery, and scheduled publication recovery. `venue_snapshot` is
never client-writable; response projection remains capability-aware and legacy
free-text records remain readable through compatibility readers.

## Manual completion and Sponsor historical capture

`POST /api/v1/events/{id}/complete/` is a manual, explicitly confirmed
`EVENTS_EDIT` operation. It requires a justification and a timezone-aware end
time (or uses the stored end time/current time when valid), rejects archived,
cancelled, postponed and future Events, and returns an already completed Event
without creating duplicate historical records. Completion stores actor and
timestamp metadata and captures approved Sponsor recognition facts in the
same transaction. Recognition uses the Event-local scheduled date and
revalidates direct, Event Series and organization-wide arrangements,
exclusions and suppression after deterministic Event → Sponsor → arrangement
locking (Event Series first when present). No public recognition delivery is activated by this command.

Inherited Sponsor relationships can be excluded or restored per Event through
the authenticated staff endpoints documented in `docs/SPONSOR_MANAGEMENT.md`.
Recognition suppression uses the same scoped relationship and does not remove
the underlying arrangement. Both operations require a current revision and
justification; direct and organization-wide arrangements remain independently
applicable.

Event and Event Series upload writes use pending markers, rollback
compensation, post-commit marker cleanup and reference-safe orphan recovery.
Production PostgreSQL upload and recovery operations coordinate on a stable
per-object transaction advisory lock before checking references or deleting
objects; this prevents recovery from racing a transaction that can still
commit a valid reference. This does not make external storage atomic with the
database: provider failures and crash-window orphan markers remain operational
recovery cases.

## Postponement and rescheduling

`POST /api/v1/events/{id}/postpone/` is an authenticated `EVENTS_CANCEL`
operation from `SCHEDULED` only and requires a non-empty staff reason. It
preserves the Event record, schedule, publication state, assignments and
content. Pending automatic `PUBLISH` schedules are cancelled atomically;
pending `UNPUBLISH` schedules are preserved. The reason and automatic schedule
actions are recorded in the staff-only Event activity projection.

`POST /api/v1/events/{id}/reschedule/` requires both `EVENTS_EDIT` and
`EVENTS_CANCEL`, accepts a future replacement `start_at`, optional `end_at`,
an IANA `timezone`, and a mandatory reason, and is valid from `POSTPONED` only.
It returns the Event to `SCHEDULED`, preserves publication state and does not
reinstate cancelled publication schedules. Venue and Space activity and
location validation are rechecked inside the transaction.

Ordinary Event updates reject scheduling-field changes while an Event is
postponed; callers must use the reschedule workflow. Event revision tokens and
stale-form conflict responses remain deferred to final Events Foundation
hardening, so row locking and state revalidation are the current concurrency
controls. Date-based venue/space availability and booking conflict management
remain Future Enhancements.

## Phase 2.4 consumer Event content services

Implemented/source-inspected; automated execution and runtime acceptance remain
unverified. Event detail adds explicit `media`, `speakers`, `sponsors`,
`agenda`, `venue_details`, `series`, `online` and nullable HTTPS `canonical_url`
sections. Empty lists are
empty and unavailable singular sections are null. CRM fields, internal IDs,
storage references, online credentials and raw URLs are excluded.

Read-only related routes are `/api/v1/community/event-series/{series_public_id}/`,
`/api/v1/community/speakers/{speaker_public_id}/` and
`/api/v1/community/sponsors/{sponsor_public_id}/`. Event/Series/Speaker/Sponsor
UUIDs are reused;
Speaker/Sponsor consumer lookup routes use persisted public UUIDs; existing CRM
management routes retain their numeric primary-key URLs.
and response bodies omit those internal identifiers. Related content is
independently audience-authorized. Online information fails closed. Media is
metadata-only. The internal promotional projection is not routable and
anonymous promotional access remains disabled pending Phase 2.5.

## Phase 3B schema and capability foundation

**Implemented schema foundation; registration, ticket issuance and runtime
authorization remain unverified and inactive.** Migration
`events.0021_registration_ticket_foundation` adds the one-to-one
`EventRegistrationConfig` for each concrete Event occurrence, additive nullable
registration lifecycle/method fields on `EventParticipation`, and immutable
history rows in `Ticket`. Existing `REGISTERED`, `ATTENDED`, `CANCELLED` and
`ticket_quantity` semantics are unchanged; no historical conversion or ticket
generation is performed.

`Ticket` enforces at most one current row per participation, including a
currently suspended ticket. Credential digest, ciphertext, nonce and key
version columns are reserved but remain empty until the approved Phase 3D
cryptography implementation. Validity is planned to remain dynamically
derived and uses no TicketSuspension table.

`notifications.0007_event_resource_jobs` adds participation/ticket resource
foreign keys, a resource version and unique deduplication key, while retaining
the existing exactly-one-resource integrity constraint. Event notification
workers are not activated by this phase; the existing worker fails closed and
cancels any reserved Event job rather than routing it through a legacy template.

## Phase 3C backend lifecycle services

**Implemented service boundary; native activation remains disabled.**
`events.registration_services` is the authoritative boundary for registration,
rejoin, cancellation, reconfirmation, expiry, staff Contact reconfirmation,
controlled lifecycle overrides, and registration configuration changes. No HTTP
routes are activated in Phase 3C and no Contact creation is performed by these
services; a failed registration cannot roll back an independently successful
Contact creation.

The legacy `status` field retains `REGISTERED`, `ATTENDED`, and `CANCELLED`
semantics. Native lifecycle is represented separately as `CONFIRMED`,
`PENDING_RECONFIRMATION`, `EXPIRED`, or `CANCELLED`. Confirmed and pending
reconfirmation registrations occupy derived capacity only while a pending
reconfirmation deadline is effective. Cancellation and expiry release capacity;
they do not delete historical participation or alter `ticket_quantity`.

Reconfirmation uses separate participation and reconfirmation versions.
Significant configuration changes create a new pending version with a fixed
48-hour deadline capped at Event start. Stale versions are rejected and expiry
is enforced at command time, independently of scheduled processing.

Registration and cancellation serialize through the PostgreSQL Event row lock
after authenticated identity state is revalidated. Derived counts avoid
maintained counters. Ticket validity is evaluated dynamically from Event,
Participation, Person, and User state; account deactivation or Person archival
suspends effective validity without releasing capacity. Ticket history is not
deleted, and permanently invalidated credentials are never reactivated.

Administrative participation lifecycle overrides write append-only
`EVENT_REGISTRATION_OVERRIDE` metadata for new operations. The audit row's
top-level actor, timestamp and `EventParticipation` entity identify the
decision; metadata records the Event, operation type, justification, previous
and resulting lifecycle/status values, the overridden restriction, the
effective cancellation deadline, capacity reservations released, and the
affected ticket public identifier when applicable. Configuration restriction
overrides similarly record the Event, overridden restriction names, previous
and resulting safe configuration values, effective cancellation deadline and
justification. These fields are not backfilled onto older audit rows, which
retain their historical shape.

Secure ticket issuance is an injected Phase 3D boundary. Phase 3C fails closed
when that issuer is unavailable or returns incomplete credential material, so
native registration cannot commit without an atomically issued secure ticket.
No QR encryption, retrieval, replacement, notification delivery, or historical
conversion is activated here.

## Phase 3D secure credentials and notifications

**Implemented with production activation disabled.** `events.credentials` uses
32-byte random credentials, AES-GCM, a 12-byte random nonce, SHA-256 digest
lookup, versioned keys and authenticated context binding to the Ticket public
identity. Active and previous keys are configuration-only; issuance uses the
active key and decryption accepts active or configured previous versions. Missing,
malformed, unknown or unauthenticated key material fails closed. Raw credentials
are decrypted only through an authorized service call and are not model fields,
serializer fields, audit metadata, logs or exports.

Registration, rejoin and replacement create complete encrypted Ticket rows in
the same transaction as the participation mutation. Replacement locks the Event,
Participation and current Ticket, permanently supersedes the old row, and
preserves participation and capacity. No public ticket-sharing or QR-scanning
endpoint exists. QR rendering accepts only an injected renderer and an opaque
payload. The pinned `qrcode==8.2` dependency uses the existing Pillow
dependency and produces PNG bytes in memory; no QR image is persisted.

Event notification jobs are durable database rows created in the business
transaction. The worker prepares and validates recipient, participation version,
current ticket and effective validity under database locks, commits, then calls
Brevo without locks. Delivery is disabled by default; obsolete, invalid or
unsupported jobs are cancelled without reversing the business mutation. Rate
limiting is enforced before resend enqueueing. Provider uncertainty retains the
existing delivery-uncertain state and is never automatically retried.

The approved repository-owned Event email foundation is documented in
[`docs/EVENT_EMAIL_TEMPLATES.md`](EVENT_EMAIL_TEMPLATES.md). Django-owned
templates and their inactive notification-kind mapping now exist under
`notifications/templates/notifications/events/`; Event preparation now selects
the direct HTML path while the existing master delivery safeguard remains
enabled only by explicit operational configuration. Existing Brevo-hosted
Event template settings remain preserved for compatibility. The foundation
does not process or rewrite historical jobs, and it does not change non-Event
Brevo integrations.

The Step 27A.3 context builder now constructs an explicit, presentation-safe
allowlist and injection-safe subject in memory. It formats Event times in the
configured IANA timezone, preserves only explicitly supplied authoritative
historical details and participant-facing cancellation reasons, and reuses
ticket effective-validity evaluation without generating QR bytes. Online access
and action URLs remain fail-closed and require explicit authorization inputs;
Community access is not inferred from User or Membership existence. This is
context construction only: active worker delivery, Brevo integration and
historical job processing remain unchanged and disabled.

The Step 27A.4 delivery amendment is additive: the existing Brevo template-ID
provider method and Event configuration remain authoritative for current jobs.
An explicit direct-HTML provider/service method now supports future Django
rendering without requiring a template ID, while reusing sender, reply-to,
attachment and provider-error infrastructure. No existing caller is switched,
no automatic fallback exists. Event preparation explicitly selects the
Django-rendered path when `EVENTS_NOTIFICATION_DELIVERY_ENABLED` permits
processing. That existing setting remains the sole master safeguard and
defaults to false; no separate HTML-selection setting is used. Operational
Event direct-HTML activation remains deferred by that safeguard. A final
Event-specific revalidation now runs after preparation and before the provider
call, including the master safeguard, participation version, normalized equality
between the prepared recipient and the current authoritative recipient, and
ticket validity checks. Notification-specific lifecycle checks additionally
require pending, unexpired reconfirmation for change/reconfirmation/reinstatement
notifications, a cancelled registration for registration-cancellation
notifications, and a cancelled Event for Event-cancellation notifications.
The recipient is never silently substituted into an already-prepared message.
This narrows the database-to-provider race window but cannot provide
exactly-once external delivery; an interruption after provider acceptance can
still leave the durable job outcome uncertain.

When the master safeguard is false, the worker does not call Brevo through
either delivery method. A job is only transitioned to `CANCELLED` if a worker
actually claims and evaluates it; disabling delivery does not itself rewrite,
process or change the 31 existing pending historical Event jobs.

For controlled development acceptance, the transactional email command supports
an explicit exact-job invocation:

```text
python manage.py process_transactional_email_jobs --job-id JOB_ID
```

The targeted path accepts only an Event-owned, pending, available job and
claims only that primary key. Missing, locked, non-Event, unavailable or
already-processed jobs are refused without queue fallback. It cannot be
combined with `--watch`, `--limit`, `--poll-seconds` or `--batch-size`; the
general queue and combined background worker retain their existing behavior.
The master safeguard remains required and is not enabled by the command.

Before any controlled submission, stop and verify all background workers, take
a read-only snapshot of the 31 historical pending Event job identities, verify
the target belongs to the approved synthetic Event and participant, and confirm
the authoritative recipient through the existing participation association.
The target command does not print recipient addresses, rendered HTML, QR
credentials or provider responses. A process-scoped override of the existing
master setting may be used only for the one authorized invocation; the normal
development configuration remains false.

Targeted processing reuses the existing claim, lifecycle eligibility,
rendering, QR, provider-acceptance and uncertainty pipeline. Provider calls
remain outside database transactions, so the acknowledged race between final
validation and external submission remains.

### Read-only notification history projection

The capability-gated participation responses now include additive
`notification_history` rows sourced from `TransactionalEmailJob.participation`.
Each row exposes only `notification_id`, `notification_kind`, the persisted
`status`, `resource_version`, an optional authorized public `ticket_reference`,
creation/completion timestamps, provider-acceptance timestamp (`sent_at`),
retry counters and `available_at` for pending work, plus an allowlisted
`failure_category`. Recipient addresses, payloads, template parameters,
provider responses, provider identifiers, credentials and raw error messages
are excluded. Historical jobs remain associated with their original
participation and optional ticket; they are not replaced by the current ticket
or registration version.

The existing `EVENTS_PARTICIPATION_READ` authorization continues to guard the
projection. `SENT` is represented in the CRM as **Provider accepted**, never
Delivered or Read: Brevo acceptance does not establish inbox delivery or
participant reading. The projection is read-only and does not add resend,
retry, cancellation or administration operations.

The response also includes additive `notification_history_total` and
`notification_history_truncated` fields. The total is the authoritative count
of associated notification jobs before the bounded projection is applied;
`notification_history_truncated` is `true` when older rows were omitted from
the response. Both fields are nullable for compatibility with older response
construction paths and clients must tolerate their absence or `null` value.

## Phase 3E staff CRM integration

Staff CRM participation endpoints are capability-gated and call the shared
registration services. Event participant responses distinguish `total_going`
from `occupied_capacity` and `remaining_capacity`; attendee projections are
paginated and expose only Person contact fields permitted to the Events staff
workflow. Ticket projections contain only an opaque public reference, current
state, effective-validity result and privacy-safe timestamps. Credential
digests, ciphertext, nonces, key versions and raw QR credentials are never
returned by these endpoints.

The staff routes are additive: Event registration configuration is available
under `/api/v1/events/<event-id>/registration/`, Event-centric participants
under `/api/v1/events/<event-id>/participants/`, participation commands under
`/api/v1/participations/<participation-id>/<action>/`, and Person-centric
history under `/api/v1/people/<person-id>/event-participations/`. Mutations
remain disabled in production through the existing native-registration and
notification feature flags. CRM viewers receive read-only projections; ticket
replacement and lifecycle overrides require their dedicated capabilities and
justification through the authoritative service layer.
Registration restriction overrides use a separate POST action and are limited
to opening, closing, cancellation deadline and pause. They require
`EVENTS_PARTICIPATION_OVERRIDE`, explicit confirmation and bounded
justification; eligibility, capacity, event cancellation/start, identity,
duplicate-registration and permanently invalidated-credential decisions cannot
be overridden. Eligibility remains independent from Event visibility, and
policy changes preserve existing confirmed participation.

Nullable registration-window values are evaluated dynamically rather than
backfilled. A null opening is closed until a scheduled Event is published;
once published, it opens when the remaining eligibility, pause and capacity
rules allow it. A null closing time and cancellation deadline both resolve to
the Event start, which remains a hard cutoff even when an explicit override
contains a later datetime. An explicit opening window may still support an
authorized staff registration on an unpublished scheduled Event. Registration
configuration updates affect subsequent registration decisions only; they do
not independently request participant reconfirmation or alter existing
participation, ticket, reservation, or registration-timestamp state.

## Notification hardening notes

Event notification lifecycle enqueueing is idempotent for the same
participation, lifecycle kind, resource version and ticket. Ticket resend is
the exception: each explicitly authorized resend attempt receives a distinct
attempt identity, while the existing cooldown and no-automatic-retry rules
remain in force. Legacy or unsupported kinds are cancelled safely rather than
rendered through the current Event templates.

Cancellation covers confirmed registrations and eligible pending
reconfirmations. Rescheduling invokes the existing significant-change
reconfirmation workflow. The worker treats `EVENTS_NOTIFICATION_DELIVERY_ENABLED`
as a permanent Event-delivery kill switch: disabled workers leave Event jobs
pending and continue processing non-Event queues; targeted Event processing
refuses without changing the job. A provider request already submitted cannot
be withdrawn, so the setting narrows but cannot eliminate that external race.

Before provider submission, Event eligibility and the normalized prepared
recipient are compared with current authoritative state. A mismatch makes the
prepared notification obsolete; the newer address is never silently substituted
into that job. The final check still has the unavoidable validation-to-provider
submission race window.

`processing_started_at` records the timestamp of the latest worker claim for
the job. It is an operational history marker, not the stale-lease authority;
`locked_at` remains the lease timestamp used by stale-processing recovery. The
field is retained when a job completes, is cancelled, or becomes uncertain so
operators can distinguish the most recent processing claim without introducing
another database field.

## Phase 3F.7 Community participation read

`GET /api/v1/community/events/<event-public-id>/participation/` is a
Community-session-only personal projection. It requires an active User, active
Membership and eligible non-archived Person derived from the authenticated
session; CRM sessions and Mobile JWTs are rejected. Existing NATIVE/STAFF native
participation is owner-scoped and remains readable after publication or
visibility changes without widening Event discovery. External and Eventbrite
participation is excluded.

The response exposes essential Event lifecycle data, explicit
no-participation, reconfirmation state, registration availability, an opaque
current ticket reference, effective ticket validity and backend action flags.
It excludes numeric identifiers, other participants, contact details, capacity
counts, historical tickets and credentials. Responses are private and no-store;
the endpoint is read-only. Mutation and My Events are implemented separately;
PDF and resend are implemented separately; delivery runtime verification remains deferred.
The `<event-public-id>` is the stable Event `public_id` UUID returned by Event
discovery and My Events. Personal routes do not accept internal numeric Event
primary keys; malformed or unknown UUIDs return a controlled not-found response.

## Phase 3F.8 Community participation commands

Community-session-only POST commands at
`/api/v1/community/events/<event-public-id>/participation/` and its command
subroutes reuse the native registration and
participation lifecycle services. Join creates only a new native registration,
requires current eligibility, registration availability and capacity, and
returns the same privacy-safe projection as the read endpoint. Cancel is owner
scoped, revokes the current ticket and is available until Event start even when
registration closing has passed. Rejoin is explicit for cancelled or expired
registrations and issues a new ticket only after current eligibility and
capacity checks. Reconfirm requires the current reconfirmation version and
restores effective validity without issuing a replacement ticket.

All commands derive Person from the authenticated User, require the Community
session boundary and CSRF protection, exclude external/Eventbrite records, and
preserve existing audit, capacity, notification and transaction guarantees.
My Events is implemented separately. The Community current-ticket PDF download
and self-service ticket resend are implemented separately.

The PDF download is a Community-session-only, owner-scoped
`GET /api/v1/community/events/<event-public-id>/ticket/download/` response. It uses
the API-owned Elevate MK logo and pinned `reportlab==4.4.4` to generate a
single-page in-memory PDF containing the current ticket metadata and existing
secure QR. It returns `application/pdf` with private/no-store and no-referrer
headers, never persists the document or exposes credentials, and revalidates
the current ticket after rendering. Runtime and Phase 9 verification remain
outstanding.

Community self-service resend is available at
`POST /api/v1/community/events/<event-public-id>/ticket/resend/`. It reuses the
current ticket, server-resolves the owner's email, preserves the existing
cooldown and duplicate-job protections, and records the existing resend audit
event. It returns a queued/requested status only; provider delivery remains
independent and unverified. Client-supplied recipient addresses are not used.

## Phase 3F.9 My Events API

`GET /api/v1/community/my-events/` is a Community-session-only, owner-scoped
read API. It accepts `category=upcoming|past|cancelled`, `page` and
`page_size` (bounded to 50), and returns `{count, page, page_size, results}`.
Results contain essential Event lifecycle data, participation lifecycle and
status, reconfirmation deadline, current ticket status/effective validity and
backend-authoritative actions. Ticket credentials, historical ticket rows,
contacts, capacity counts, internal IDs and other participants are excluded.

The endpoint includes native Community and Staff-created native registrations,
but excludes external/Eventbrite participation. Upcoming includes active
registrations and Events cancelled by Elevate MK before their scheduled date;
Past uses timezone-aware completion rules and treats no-end Events as past at
start; Cancelled includes member/staff cancellation, expired reconfirmation and
Events cancelled after their scheduled date. Reads do not materialize expiry,
issue tickets or enqueue notifications.
### Community reconfirmation version contract

Community participation, My Events and current ticket detail responses include
`participation.reconfirmation_version` as a nullable integer. The field is the
authoritative current version only for pending reconfirmation; otherwise it is
`null`. Clients must submit that value to the reconfirmation command and must
surface the existing stale-version response rather than retrying with a derived
or cached value.

## Phase 3F consolidated acceptance record

The numbered requirements and all 24 approved stakeholder decisions are
maintained in [EVENTS_PHASE_3F.md](EVENTS_PHASE_3F.md). Phase 3F backend
source implements policy-specific Membership eligibility, governed
Membership-ending consequences, reconfirmation expiry correction, CRM
eligibility-impact preview/confirmation, Community personal participation and
My Events APIs, current-ticket/QR/PDF delivery and self-service resend.

The Community personal routes use public UUIDs, Community sessions and
owner-scoped projections. They include Staff-created native registrations and
exclude Eventbrite/external participation. Effective ticket validity, Event
cancellation precedence, available actions and reconfirmation versions are
backend-authoritative. ReportLab 4.4.4 renders PDFs in memory using the
API-owned branding asset; generated samples and temporary diagnostics are not
release artifacts. `EVENTS_NATIVE_REGISTRATION_ENABLED` and
`EVENTS_NOTIFICATION_DELIVERY_ENABLED` remain deployment-controlled and were
not activated here. The notification worker, Brevo configuration, templates
and provider responses must be verified before delivery acceptance; queued or
requested is not delivered.

Manual verification found and source corrections addressed eligibility-impact
bypass and digest/stale-preview handling, effective status and Event
cancellation projections, Staff-registration rejoin, the My Events Cancelled
empty-ticket failure and PDF rendering. These are corrected findings, not a
blanket manual pass; only explicitly successful retests are accepted. Added
automated tests were not executed. Phase 9 requires full API/CRM/Community
regression suites and browser/UAT, PostgreSQL concurrency/rollback and
duplicate-side-effect verification, independent OWASP review, complete
authorization/CSRF/ownership/credential/cache/resend/runtime checks, and all
outstanding build/system checks. AUTH-001 is an approved Accepted Risk, not a
Phase 9 remediation item. The existing Django superuser bypass and
unrestricted Django Admin functionality remain unchanged; privileged Admin
operations may bypass governed lifecycle, notification and audit workflows.
This consequence is recorded for release acceptance, while all non-superuser
authorization and database-integrity controls remain required. Deployment,
feature activation and final acceptance require explicit approval.

# Phase 3H attendee discovery

The approved Community attendee-discovery requirements, API contracts,
privacy, authorization and transaction boundaries are documented in
[EVENTS_PHASE_3H.md](EVENTS_PHASE_3H.md). Phase 3H.4 schema and policy
foundation plus the Phase 3H.5 read-only preview and attendee-list API are
implemented; runtime acceptance remains pending. Phase 3F personal
participation and ticket contracts remain authoritative.
Phase 3H.6 member global and per-Event attendance visibility preference APIs
are implemented; Phase 3H.7 CRM Event-level attendee discovery configuration
is implemented; Phase 3H.8 CRM Admin person-centric attendance restriction
workflows are implemented. Focused Phase 3H.8 tests remain unexecuted under
the pre-Phase-9 testing policy; Community and CRM frontend workflows remain
pending.
