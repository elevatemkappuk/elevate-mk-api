# Events Phase 3H - Community Attendee Discovery

Status: **Phase 3H development and technical hardening complete.** The API remains authoritative for attendee eligibility,
privacy, authorization, counts, projections, auditing and transaction
behavior. Phase 3F behavior remains unchanged.

The Community attendee preview/list APIs, search and pagination, global and
per-Event attendance preferences, CRM discovery configuration and CRM Admin
restriction workflows are implemented. Manual functional acceptance and the
final local regression/hardening evidence are recorded below. This is not
production deployment acceptance.

## 1. Scope

Phase 3H adds privacy-aware attendee discovery for eligible authenticated
Community members. It covers confirmed native attendee counts, visible
attendee previews, a dedicated attendee-list page, global and per-Event
visibility preferences, CRM-controlled Event restrictions and CRM Admin
individual restrictions.

It does not change registration, ticket validity, capacity reservation,
reconfirmation, cancellation, Membership-ending, notification, QR, PDF or
resend behavior delivered by Phase 3F.

## 2. Exclusions

- Django Admin changes or governance changes.
- AUTH-001 remediation; it remains an accepted risk.
- Mobile participation or attendee discovery.
- Check-in, verified physical attendance or no-show classification.
- Public or anonymous attendee discovery.
- Exposure of contact details, internal identifiers or ticket credentials.
- Eventbrite or other external registrations in attendee lists or counts.
- A separate attendee-discovery feature flag.

## 3. Approved stakeholder decisions

The following numbering is authoritative and must not be renumbered.

1. **Community access:** all active Community members may view attendee lists
   without registering for the Event.
2. **Default privacy (superseded by Decision 51):** attendance visibility was
   originally approved as opt-in and hidden by default. Decision 51 changes
   the default for new Community profiles to visible while preserving explicit
   member opt-outs and all other privacy intersections.
3. **Preference model:** support a global attendance-visibility preference with
   per-Event overrides.
4. **Visible profile fields:** display name, profile photo, job title, company
   and Community profile link, subject to existing privacy rules.
5. **Privacy intersection:** both directory visibility and attendance
   visibility must be enabled before an attendee identity is shown.
6. **Counts:** count all confirmed native attendees, including attendees whose
   identities are hidden.
7. **Staff registrations:** Staff-created native registrations follow the same
   privacy rules. Non-members count toward the total but remain anonymous.
8. **Pending reconfirmation:** pending reconfirmations are excluded from lists
   and confirmed counts until reconfirmed; reserved-capacity behavior is
   unchanged.
9. **Past Events:** discovery remains available for past Events and must not
   imply verified physical attendance.
10. **Cancelled Events:** cancelled Events hide both attendee lists and counts.
11. **Registration source:** include native registrations, including
   Staff-created native registrations; exclude Eventbrite and other external
   registrations from lists and counts.
12. **Member changes:** members may change individual Event attendance
   visibility before or after the Event, effective immediately.
13. **Global changes:** global preference changes apply to existing and future
   registrations unless an explicit per-Event override exists; explicit
   overrides remain unchanged.
14. **Rejoin:** previous per-Event visibility preferences survive cancellation
   followed by rejoining.
15. **Event UI:** Event detail shows the confirmed attendee count and a preview
   of visible attendee avatars; a dedicated full attendee-list page is
   provided.
16. **Search:** search by name, job title and company, with alphabetical
   ordering and pagination; search only information permitted to the viewer.
17. **Event default:** Event-level attendee discovery is enabled by default.
   Authorized CRM staff may disable both list and count without affecting
   registration or ticket validity.
18. **Existing Events:** discovery applies to existing and future eligible
   Events; existing attendee identities remain private unless members opt in.
19. **Publication:** discovery is available only for published Events. Existing
   personal participation and ticket-access exceptions remain unchanged.
20. **Individual restrictions:** authorized CRM staff may suppress an
   individual's attendance visibility for privacy or safeguarding reasons,
   with an audit record; staff cannot opt members in.
21. **Restriction removal:** only authorized CRM staff may remove staff-imposed
   restrictions, with a recorded reason. Members cannot override them.
   Removing a restriction restores the member's own visibility preferences.
22. **Restriction levels:** support global and per-Event staff-imposed
   restrictions; both require authorization, a reason and audit history.
23. **CRM Admin boundary:** individual attendance-visibility restriction
   management is limited to CRM Admins with the required permissions.
24. **Registration flag independence:** discovery remains available when native
   registration is disabled, subject to privacy and Event visibility rules.
25. **Event authorization:** reuse `EVENTS_EDIT` for Event-level attendee
   discovery configuration. Individual restrictions remain CRM Admin only.
26. **Auditing:** audit visibility preference changes, staff restrictions,
   restriction removals, Event configuration changes and authorization denials.
   Do not audit routine successful attendee browsing or searches.
27. **Feature flags:** do not introduce an independent attendee-discovery
   feature flag. Functionality becomes available upon deployment, subject to
   approved Event and member privacy settings.
28. **Preview limit:** the backend returns at most five visible attendees in
   the preview. Confirmed counts remain independent of visibility consent.
29. **Preview response:** preview returns `discovery_enabled`, nullable
   `confirmed_count`, safe `attendees` and privacy-filtered `has_more`.
30. **Dedicated list response:** the list returns `discovery_enabled`, nullable
   `confirmed_count`, filtered `count`, `next`, `previous` and safe `results`.
   Search and pagination never alter `confirmed_count`.
31. **HTTP semantics:** eligible available and disabled Events return 200;
   unavailable Events return generic 404; ineligible authenticated viewers
   return 403; invalid queries return 400; unsupported methods remain 405;
   nonexistent pages return 404. Disabled responses contain no count or
   identity information.
32. **Search:** optional trimmed case-insensitive `q` is limited to 100
   characters and searches only permitted name, job-title and company fields.
33. **Pagination:** `page` defaults to 1 and `page_size` to 20; both are
   positive, page size is limited to 1–100, and pagination is applied only
   after privacy filtering.
34. **Dedicated endpoints:** the preview and list routes below are formally
   approved and use public Event UUIDs, Community sessions and identical
   privacy boundaries.
35. **Global preference route:** use `GET` and `PATCH`
   `/api/v1/community/profile/attendance-visibility/`.
36. **Global preference contract:** request and response contain exactly
   `{"attendance_visible": true|false}`. Values must be strict JSON booleans.
37. **Per-Event preference route:** use `GET` and `PATCH`
   `/api/v1/community/events/{public_id}/attendance-visibility/`.
38. **Per-Event contract:** `attendance_visible` accepts only `true`, `false`
   or `null`; null inherits the global preference. Responses also contain
   `global_attendance_visible` and `effective_attendance_visible`, calculated
   by the shared policy without disclosing administrative restrictions.
39. **Owned participation:** eligible Community members may manage preferences
   for any existing owned native or Staff-created native participation,
   regardless of lifecycle or publication status. Preference updates never
   create participation rows.
40. **Strict validation and errors:** missing or unsupported fields, strings
   and numeric substitutes return 400. Successful GET/PATCH returns 200;
   unknown Events, missing owned participation and external registrations
   return generic 404. Existing Community authentication, authorization,
   CSRF and throttling conventions apply.
41. **CRM discovery configuration:** `GET` and `PATCH`
   `/api/v1/events/{event_id}/attendee-discovery/` use the existing CRM
   session boundary, require `EVENTS_EDIT`, and use the existing integer Event
   identifier. PATCH accepts exactly `{"is_enabled": true|false,
   "revision": <positive integer>}`. Successful responses contain
   `event_id`, `is_enabled`, `revision` and `updated_at`; invalid requests
   return 400, authorization denials return 403, unknown Events return 404,
   and stale revisions return 409 without mutation. Changes are atomic,
   revision-aware and audited. Disabling discovery changes only Community
   attendee projections: participation, capacity, tickets, member preferences
   and administrative restrictions remain unchanged.
42. **Restriction authorization:** attendance visibility restrictions are
   limited to active CRM Admin role holders; no dedicated capability is
   introduced.
43. **Restriction resource:** restriction management uses person-centric
   endpoints and existing CRM integer identifiers.
44. **Restriction scope:** a nullable `event_id` determines scope; `null` is
   global and an integer identifies an Event-specific restriction.
45. **Restriction history:** CRM Admin reads support active, removed and all
   historical restriction records.
46. **Duplicate restrictions:** a duplicate active global or Event-specific
   restriction returns HTTP 409 and does not create a second record.
47. **Repeated removal:** removing an already removed restriction returns HTTP
   409; the historical record is never deleted.
48. **Preventive Event restrictions:** authorized CRM Admins may impose an
   Event-specific restriction before participation exists.
49. **Existing Community profiles:** restriction targets include existing
   Community profiles, including profiles for former Members.
50. **Restriction responses:** reads are paginated newest-first with
   deterministic ordering, and creation/removal return complete restriction
   records including scope, reasons, administrators, timestamps and active
   state.
51. **Attendance visibility default:** new Community profiles have
   `attendance_visible=True` by default. Existing explicit opt-outs remain
   hidden; directory visibility, per-Event overrides and administrative
   restrictions continue to take precedence. This decision supersedes the
   default-hidden portion of Decision 2 without changing any other decision.
52. **Community attendee count:** attendee preview and list responses expose
   `community_confirmed_count`, counting confirmed native and Staff-created
   participation belonging to currently eligible Community members. The count
   excludes non-Community Contacts, ineligible members, external registrations
   and non-confirmed participation, and is independent of attendance consent,
   directory visibility and administrative restrictions. Existing
   `confirmed_count` retains its operational/native meaning for compatibility;
   disabled discovery returns both counts as `null` and no identities.

53. **Attendance preference throttling:** global and per-Event attendance
   visibility reads share a dedicated `community_attendance_read` scope at
   `60/minute`; writes share a dedicated `community_attendance_write` scope at
   `30/hour`. Read and write budgets are independent, both endpoints share
   each corresponding budget, and authenticated requests are keyed per member
   by the installed DRF `ScopedRateThrottle` implementation. Existing
   `community_account_marketing` throttling remains `10/hour` for its existing
   endpoint, and attendee preview/list throttles are unchanged. HTTP 429 and
   `Retry-After` behavior remain authoritative. Clients must show a localized
   retry message, avoid automatic retry loops, and recover locally by waiting
   for `Retry-After` or evicting only the matching development throttle key;
   shared cache flushes and production limit changes are not permitted.

Additional approved constraints:

- Preserve `directory_id` and its existing UUID values. Do not rename it to
  `profile_id`, add aliases or create identifier migrations.
- Preserve backend-authoritative business logic and Phase 3F behavior.
- Community attendee discovery is Community-session-only.
- Django Admin remains completely unchanged.

## 4. Approved API boundaries

Community endpoints use the existing Event `public_id` UUID and session-only
Community authentication:

```text
GET  /api/v1/community/events/{public_id}/attendees/preview/
GET  /api/v1/community/events/{public_id}/attendees/
GET  /api/v1/community/profile/attendance-visibility/
PATCH /api/v1/community/profile/attendance-visibility/
GET  /api/v1/community/events/{public_id}/attendance-visibility/
PATCH /api/v1/community/events/{public_id}/attendance-visibility/

CRM Admin-only person-centric restriction routes use integer Person and Event
identifiers:

GET  /api/v1/people/{person_id}/attendance-restrictions/
POST /api/v1/people/{person_id}/attendance-restrictions/
POST /api/v1/people/{person_id}/attendance-restrictions/{restriction_id}/remove/

Restriction creation accepts exactly `{"event_id": null|<integer>,
"reason": "<non-empty reason>"}`. Removal accepts exactly
`{"reason": "<non-empty reason>"}`. List filtering supports `status=active`,
`status=removed` or `status=all`, with the existing CRM `page` and `page_size`
pagination conventions. Successful creation returns 201; reads and removals
return 200; invalid requests return 400; non-Admin callers return 403;
unknown/unavailable targets return 404; duplicate active restrictions and
repeated removals return 409. Restriction mutations lock the Person and any
referenced Event in canonical order, persist the restriction and audit event
atomically, and never modify participation, capacity, tickets or member
preferences. Community projections consume the shared policy and never expose
restriction metadata.
```

The preview response contains `discovery_enabled`, nullable `confirmed_count`,
nullable `community_confirmed_count`, at most five safe `attendees` and
privacy-filtered `has_more`. The dedicated list supports:

```text
q=<name-or-professional-search>&page=1&page_size=20
```

The list response contains `discovery_enabled`, nullable `confirmed_count`,
nullable `community_confirmed_count`, privacy-filtered `count`, `next`,
`previous` and `results`. Response fields
are limited to `directory_id`, `profile_url`, display name, permitted photo,
job title and company. No contact information, internal numeric identifiers,
ticket data or credentials may be returned.

For disabled discovery, preview returns `discovery_enabled=false`,
`confirmed_count=null`, `community_confirmed_count=null`, an empty `attendees`
array and `has_more=false`. The list returns `discovery_enabled=false`,
`confirmed_count=null`, `community_confirmed_count=null`, `count=0`, null
pagination links and an empty `results` array.

These contracts are implemented by the UUID-routed preview and list views;
malformed or unknown UUIDs and unavailable Events receive a generic 404.

The API must return controlled authorization/not-found responses that do not
reveal whether a restricted Event or person exists.

The member preference routes are implemented by Phase 3H.6. CRM management
routes remain later milestones.

## 5. Attendee and count rules

The compatibility `confirmed_count` is independent of individual consent. It
retains the established operational/native meaning and counts current
confirmed native or STAFF participations, including anonymous non-members,
while excluding pending reconfirmation, expired, cancelled,
external/Eventbrite, archived or otherwise ineligible records.

The Community-facing `community_confirmed_count` is also independent of
individual consent, directory visibility and administrative restrictions, but
is narrower: it counts only confirmed native or STAFF participations belonging
to currently eligible Community members. Non-Community Contacts, ineligible
members, external registrations and non-confirmed participation are excluded.
Search and pagination never alter either count.

The visible list applies the additional intersection of:

```text
directory_visible
AND global attendance visibility
AND per-Event member preference
AND absence of staff restriction
AND Event discovery enabled
```

Event cancellation suppresses both count and list. Past Events remain eligible
for discovery but must be labeled as historical participation, never attendance
verification.

Native registration being disabled must not remove discovery for otherwise
eligible existing records.

## 6. Approved schema and Phase 3H.4 implementation

The following additive schema is approved and implemented for the Phase 3H.4
foundation:

- `CommunityProfile.attendance_visible` is a BooleanField with default `True`
  for new profiles following Decision 51. The additive migration does not
  bulk-update existing `False` rows: the available audit history records only
  that the field changed and does not reliably distinguish an explicit opt-out
  from the original system default. Preserving those ambiguous values is the
  safe outcome until provenance is available.
- `EventParticipation.attendance_visible` is a nullable BooleanField with
  default `None`; null inherits the global preference.
- `EventAttendeeDiscoveryConfig` is a one-to-one Event configuration with
  `is_enabled=True`, `revision=1`, nullable `updated_by`, and timestamps.
- `CommunityAttendanceVisibilityRestriction` stores global or per-Event
  suppression, mandatory non-blank reason, nullable actor references, and
  removal metadata. Active state is derived only from `removed_at`.
- Existing `directory_id` fields and values are unchanged.
- Existing Event/participation indexes were reviewed. No redundant wide
  composite index was added; the current Event/Status participation index and
  restriction indexes provide the required leading predicates for this shared
  policy layer.

The review migrations are `events.0023_event_attendee_discovery`,
`community.0014_attendance_visibility` and `community.0015_attendance_visible_default`.
They are additive, preserve all
existing UUIDs and participation history, do not change ticket or capacity
records, and backfill one enabled discovery configuration per existing Event.
The CommunityProfile BooleanField migration supplies the approved hidden
default directly; it does not perform a redundant bulk update.

Supported Event creation paths in `events.services` create discovery
configuration in the same write transaction. The external-reference import
path is covered as well. The shared read service never creates missing rows,
so reads do not mutate state. Event configuration and restrictions use
`CASCADE` for Event-owned records, preserving existing supported Event
deletion behavior and avoiding a new deletion blocker. Event creation,
deletion and Django Admin behavior are otherwise unchanged.

`events.attendee_services` provides the shared policy/query layer. The
compatibility operational count includes confirmed native and Staff
participation regardless of individual consent; `community_confirmed_count`
additionally scopes those rows to currently eligible Community members while
remaining independent of consent, directory visibility and administrative
restrictions. Visible identities additionally require directory visibility,
effective attendance consent, no active global/per-Event restriction, and
non-archived/non-deactivated identity state. Pending, expired, cancelled and
external participation is excluded. Event discovery remains enabled when a
legacy row has no config, without read-side backfill.

## 7. Authorization, auditing and cache controls

Community reads require a Community session, active User and Membership, an
eligible non-archived Person, and Event visibility authorization. Identity is
always derived from the authenticated User. CRM Event configuration requires
`EVENTS_EDIT`; individual restrictions require the CRM Admin authorization
boundary and existing privacy capabilities.

The backend must enforce least privilege, deny-by-default behavior for
identities, owner/resource scope, revocation, horizontal-isolation protection,
privacy-aware projection and authorization-denial auditing. Successful routine
Community browsing/search is not audited under Decision 26.

Responses must use private, non-storable caching controls and existing
Community throttling, including `Cache-Control: private, no-store`,
`Referrer-Policy: no-referrer` and appropriate cookie variation. Search,
pagination and counts must be calculated after authorization and privacy
filtering where applicable.

## 8. Transaction boundaries

Read projections must not mutate participation, tickets, expiry, capacity or
notifications. Event-level setting changes must be atomic, revision-aware and
audited. They must lock Event configuration using the established Phase 3F
ordering and must not hold database locks during rendering or external calls.

Member preference changes, staff restriction changes and Event configuration
changes must each revalidate authorization and current revision under lock.
Restriction removal must preserve the member's current preference rather than
opting the member in.

## 9. Acceptance criteria

- All 27 decisions are represented without renumbering.
- Confirmed counts include hidden identities but exclude pending, cancelled,
  expired and external registrations.
- Visible identities require the full privacy intersection.
- Event discovery is enabled by default and can be disabled by authorized CRM
  staff without changing registration or tickets.
- CRM Admin restrictions are reasoned, audited and reversible only by
  authorized staff.
- Community endpoints are session-only, UUID-based and privacy-safe.
- Search and pagination cannot enumerate restricted people or Events.
- Past Event discovery does not claim physical attendance.
- Cancelled Events expose neither lists nor counts.
- Existing Phase 3F participation, ticket, capacity and notification behavior
  remains unchanged.
- `directory_id` values remain unchanged.
- No independent feature flag is introduced.
- Django Admin and AUTH-001 remain unchanged.
- Automated regression, PostgreSQL concurrency/rollback verification and
  independent security review are complete for local development evidence;
  production deployment acceptance remains a separate gate.

## 10. Incremental implementation sequence

1. Schema and migration design, including defaults and historical data safety.
2. Shared privacy/eligibility query and confirmed-count service.
3. Community preview and attendee-list API with UUID routing.
4. Member global and per-Event visibility controls.
5. CRM Event-level configuration using `EVENTS_EDIT` (Phase 3H.7).
6. CRM Admin individual restriction workflows (Phase 3H.8).
7. Community Event-detail preview and dedicated attendee page.
8. Search, pagination, cache, throttle and audit integration.
9. Authorization, privacy, PostgreSQL concurrency and rollback verification.
10. Browser/UAT, independent security review and deployment acceptance.

No independent feature flag or Django Admin integration is planned.

## 11. Status and evidence

Phase 3H.2 was a read-only architecture assessment and Phase 3H.3 recorded
approved requirements. Phase 3H.4 implements the additive schema and shared
attendee policy/query foundation. Phase 3H.5 implements the read-only
Community preview and attendee-list API with public UUID routing, Phase 3H.6
implements the member preference routes, and Phase 3H.7 implements the CRM
Event-level discovery configuration endpoint. The focused Phase 3H.5 suite
was previously executed against an isolated PostgreSQL test database and
passed (13 tests). Phase 3H.8 restriction endpoints and transactional
services are implemented. Phase 3H.9 CRM integration and the Community
attendee preview/page, search, pagination, privacy controls and dedicated
throttling are implemented in their respective repositories. Manual
functional acceptance for this checkpoint was reported successful. The local
development database has `events.0023`, `community.0014` and `community.0015`
applied; no new Phase 3H migration is outstanding for this checkpoint.
All 53 approved decisions remain documented above. Final local hardening
evidence (2026-12-18) is as follows:

- API: `manage.py test --noinput --timing --durations 25 -v 1` against an
  isolated PostgreSQL test database: 2,261 discovered/executed/passed, 0
  failed and 0 skipped; test phase 365.426 seconds and total run 405.302
  seconds.
- CRM: `npx ng test --no-watch --no-progress`: 161 spec files and 1,235
  tests passed, 0 failed and 0 skipped in 20.29 seconds. Application/spec
  TypeScript checks and the production build passed.
- Community: `npx ng test --no-watch --no-progress`: 43 spec files and 300
  tests passed, 0 failed and 0 skipped in 8.40 seconds. Application/spec
  TypeScript checks and the production build passed.
- Combined local regression evidence: 3,796 passed, 0 failed and 0 skipped.
  Test-only corrections covered stale People capability expectations and
  overview-field assertions in API, and lazy-route/profile-dirty fixtures in
  Community; no production behavior was weakened.
- PostgreSQL concurrency and rollback scenarios used independent connections
  and deterministic synchronization. Revision conflicts, duplicate
  restriction protection, removal ordering, preference/lifecycle overlap and
  forced audit-persistence rollback were exercised successfully. Exhaustive
  load and concurrency testing was not performed.
- The independent security assessment and remediation re-review completed
  without an unresolved Phase 3H blocker. Stale preference-state and
  restriction-removal lock-order findings were remediated; CRM stale-search
  protection and the intentional generic-404 audit distinction were reviewed.

### Linux CI attendee-concurrency regression correction (2026-12-18)

The Linux CI rejoin-overlap failure had two independent test-harness causes.
First, the workflow intentionally omits `EVENTS_NATIVE_REGISTRATION_ENABLED`,
whose fail-closed default is false. The concurrency test called the production
`register_native()` service without enabling the approved test scenario. The
test now uses a local `override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)`;
production feature-flag enforcement remains unchanged.

Second, the concurrency test class set `reset_sequences = True`. On a fresh
PostgreSQL test database this reset the `AuditEvent` sequence while concurrent
audit writes still relied on the migration-established sequence state, producing
an observed duplicate-primary-key failure. Removing the class-level reset keeps
`TransactionTestCase` database flushing and disposable-database isolation
unchanged while preserving sequence integrity.

Focused evidence after both corrections: the failing test passed 5/5 repeated
runs with the feature flag absent from the environment; the complete attendee
concurrency module passed 10/10; and the directly affected registration,
ticket, preference, notification and rollback tests passed 98/98. Django
system checks, migration-drift checks, Python compilation and `git diff --check`
also passed. This is local PostgreSQL evidence; the GitHub Actions full
workflow remains the final CI gate and is not considered complete until it
reports success.

The local development database has `events.0023`, `community.0014` and
`community.0015` applied; no new Phase 3H migration is outstanding.

Remaining release acceptance gates are environment-specific deployment
acceptance; formal browser/E2E and UAT; production shared cache, throttling,
CSRF, HSTS, gateway and notification-worker/provider verification; existing
OpenAPI schema-generation warnings; existing Angular bundle and stylesheet
warnings; Windows-specific test execution limitations; and exhaustive load
testing. These limitations are not production acceptance. AUTH-001 remains
an accepted risk, and Django Admin remains unchanged.

Phase 3F remains the authoritative implemented personal participation and
ticketing baseline. AUTH-001 is an accepted risk; the existing Django
superuser bypass and unrestricted Django Admin behavior remain unchanged.
