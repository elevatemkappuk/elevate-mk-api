# Events Phase 3H - Community Attendee Discovery

Status: **Approved requirements and architecture documentation; implementation
not started.** The API remains authoritative for attendee eligibility,
privacy, authorization, counts, projections, auditing and transaction
behavior. Phase 3F behavior remains unchanged.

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
2. **Default privacy:** attendance visibility is opt-in and hidden by default.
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

Additional approved constraints:

- Preserve `directory_id` and its existing UUID values. Do not rename it to
  `profile_id`, add aliases or create identifier migrations.
- Preserve backend-authoritative business logic and Phase 3F behavior.
- Community attendee discovery is Community-session-only.
- Django Admin remains completely unchanged.

## 4. Proposed API boundaries

Community endpoints use the existing Event `public_id` UUID and session-only
Community authentication:

```text
GET  /api/v1/community/events/{public_id}/attendees/preview/
GET  /api/v1/community/events/{public_id}/attendees/
GET  /api/v1/community/events/{public_id}/attendance-visibility/
PATCH /api/v1/community/events/{public_id}/attendance-visibility/
```

The exact route split remains a proposed implementation detail. The preview
response should contain the confirmed count and a bounded set of visible
avatar/profile projections. The dedicated list should support:

```text
q=<name-or-professional-search>&page=1&page_size=20
```

Response fields are limited to `directory_id`, display name, permitted photo,
job title, company and a Community profile link. No contact information,
internal numeric identifiers, ticket data or credentials may be returned.

The API must return controlled authorization/not-found responses that do not
reveal whether a restricted Event or person exists.

## 5. Attendee and count rules

The confirmed attendee count is independent of individual consent. It counts
current confirmed native or STAFF participations, including anonymous
non-members, while excluding pending reconfirmation, expired, cancelled,
external/Eventbrite, archived or otherwise ineligible records.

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

- `CommunityProfile.attendance_visible` is a BooleanField with default `False`.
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

The review migrations are `events.0023_event_attendee_discovery` and
`community.0014_attendance_visibility`. They are additive, preserve all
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

`events.attendee_services` provides the shared policy/query layer. Counts
include confirmed native and Staff participation regardless of individual
consent; visible identities additionally require directory visibility,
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
- Automated, concurrency and independent security acceptance remain Phase 9
  gates until executed and evidenced.

## 10. Incremental implementation sequence

1. Schema and migration design, including defaults and historical data safety.
2. Shared privacy/eligibility query and confirmed-count service.
3. Community preview and attendee-list API with UUID routing.
4. Member global and per-Event visibility controls.
5. CRM Event-level configuration using `EVENTS_EDIT`.
6. CRM Admin individual restriction workflows.
7. Community Event-detail preview and dedicated attendee page.
8. Search, pagination, cache, throttle and audit integration.
9. Authorization, privacy, PostgreSQL concurrency and rollback verification.
10. Browser/UAT, independent security review and deployment acceptance.

No independent feature flag or Django Admin integration is planned.

## 11. Status and evidence

Phase 3H.2 was a read-only architecture assessment and Phase 3H.3 recorded
approved requirements. Phase 3H.4 now implements the additive schema and
shared attendee policy/query foundation. Focused regression tests were added
but not executed under the repository's deferred-test policy; migrations were
generated for review but not applied.

Phase 3F remains the authoritative implemented personal participation and
ticketing baseline. AUTH-001 is an accepted risk; the existing Django
superuser bypass and unrestricted Django Admin behavior remain unchanged.
