# Events Phase 3F — Community Participation and Native Free Ticketing

Status: **Phase 3F implementation complete / source-inspected; final functional,
automated and security acceptance deferred to Phase 9.** This document records the approved Phase 3F requirements, the
Phase 3F.2/3F.2A architecture corrections, and the implementation sequence.
Automated tests, browser checks, worker execution, and final security acceptance
remain deferred until Phase 9 — Final Hardening.

The API repository is authoritative for Event, participation, ticket,
membership, authorization, notification, audit, and transaction behavior.
Community consumes only the approved personal projections. CRM remains the
staff operational surface. Mobile participation and ticket consumption are
excluded from Phase 3F.

## 1. Scope and exclusions

Phase 3F covers authenticated Community members managing native Event
participation and accessing a current free-admission ticket.

Included: native participation and cancellation; Staff CRM-created native
participation in member history; reconfirmation and rejoin where authorized; My
Events classification; current ticket QR and branded PDF retrieval; existing
ticket resend; membership and eligibility consequences; staff eligibility-impact
preview and confirmation; durable notification and audit integration.

Excluded: QR attendance check-in; ticket transfer, guest tickets, quantities or
seats; Eventbrite/external registration conversion; Mobile participation or
ticket UI/API adoption; payments, refunds, waiting lists or public attendee
lists; notification center, offline synchronization or remote deletion of
downloaded files; and AUTH-001 remediation.

## 2. Status vocabulary

- **Approved** — stakeholder requirement accepted for Phase 3F.
- **Proposed** — technical design recommended for implementation approval.
- **Implemented / source-inspected** — existing repository behavior observed in source.
- **Unverified** — no runtime, test, browser, deployment or provider evidence.
- **Deferred** — intentionally outside the current implementation stage.
- **Blocked** — security, integrity or compatibility evidence must be resolved first.

Current status: **Approved requirements / Phase 3F.4A–3F.16 implemented in the
API, CRM and Community source / selected local runtime checks completed /
automated, concurrency, independent security and full browser acceptance
deferred to Phase 9**.

### Phase 3F.4A implementation checkpoint

**Implemented / source-inspected:** the reusable Event-policy Membership
predicate is now shared by native registration eligibility and effective ticket
validity. Credential retrieval, QR rendering, and owner reconfirmation fail
closed for a missing or inactive Membership only when the Event policy requires
active Membership. Events permitting nonmembers retain ticket validity when all
other lifecycle and security rules pass. Ticket-bearing notification preparation
and final delivery validation reuse effective ticket validity; cancellation
notifications remain governed by their cancellation lifecycle and are not
suppressed solely by ticket invalidity. Owner ticket/reconfirmation denials also
use the existing privacy-safe authorization-denial audit path, and archived
Persons cannot enter owner reconfirmation.

**Still outstanding:** eligibility impact review, Community endpoints, and
Phase 9 validation. The
broader Membership lifecycle security finding is therefore not resolved.

### Phase 3F.4B implementation checkpoint

**Implemented / source-inspected:** lifecycle, credential and notification
transactions follow the documented lock-order matrix. Notification preparation
and final validation no longer acquire NotificationJob before the Event
resource rows. A PostgreSQL-aware concurrent final-validation regression test
was added but not executed.

**Unverified:** runtime deadlock prevention, lock wait behavior, concurrent
ticket replacement/cancellation interactions and provider-boundary acceptance.

### Phase 3F.4C implementation checkpoint

**Implemented / source-inspected:** `memberships.services.end_membership()` and
`end_memberships()` are the shared governed Membership-ending service used by
the Staff CRM API. Django Admin was explicitly excluded from this phase and
remains an existing, ungoverned Membership mutation path; no Admin files or
behaviour were changed.

The service locks `User → Person → Membership → Event →
EventRegistrationConfig → EventParticipation → Ticket → NotificationJob`,
revalidates the Membership policy under lock, and atomically persists the
Membership transition, members-only participation cancellation, ticket
revocation, derived capacity release, cancellation notification and audit
events. Non-member-eligible and external/Eventbrite participation is preserved.
Existing cancellation jobs are locked and checked by current registration
version to prevent duplicate side effects. Reactivation does not restore
cancelled participation or revoked tickets.

**Known limitation / unverified:** Django Admin can bypass the governed service
and its lifecycle side effects until a separately approved Admin-governance
phase. PostgreSQL concurrency and rollback execution, provider delivery
behavior, and final security acceptance remain unverified.

### Phase 3F.4D implementation checkpoint

**Implemented / source-inspected:** significant Event-change reconfirmation
now materializes overdue pending participation expiry while holding the Event,
Participation and current Ticket locks before considering a new deadline. The
existing expiry path revokes the ticket, releases derived capacity, records the
expiry audit, and prevents a new Event-change notification. Expired rows are
excluded from later changes, while non-expired pending rows retain the existing
deadline behavior. No new deadline-extension policy was introduced.

**Unverified:** PostgreSQL lock-wait behavior, concurrent reconfirmation versus
Event-change execution, notification-provider behavior, and runtime duplicate
side-effect prevention. Tests were added but not executed.

## 3. Approved stakeholder decisions

The numbering below is authoritative and must not be renumbered.

1. Membership ending preserves participation and tickets for Events whose policy
   permits nonmembers. For members-only Events, applicable registrations are
   cancelled, tickets revoked, capacity released, cancellation notifications
   queued and audit history preserved. Community access and Event eligibility
   are separate decisions.
2. Members manage their own native registrations, including Staff CRM-created
   registrations. Source and staff attribution are preserved; no staff override.
3. Member projections expose safe status, eligibility and actions only. The API
   is authoritative and exposes no CRM metadata or technical credentials.
4. One My Events workspace contains Upcoming, Past and Cancelled. Ticket detail
   is reached from My Events or Event detail; there is no My Tickets nav.
5. History contains native Community and Staff-created native registrations
   only. Eventbrite/external participation is excluded and not converted.
6. Members may resend an existing valid ticket subject to ownership, validity,
   recipient, rate-limit and audit checks. Replacement remains staff-only.
7. QR and downloadable tickets require authentication and use the existing
   credential. Local copies cannot be remotely removed; authoritative validation
   can invalidate their embedded credential.
8. Availability exposes status only. Exact capacity, remaining spaces and
   attendee counts are not exposed.
9. Reconfirmation is prominent in Event detail and My Events. Only permitted
   actions are shown, temporary invalidity is explained, and existing
   notification infrastructure is reused.
10. Cancelled native participation remains under Cancelled. Its ticket is
    invalid and Rejoin is offered only when backend-authorized.
11. A cancelled Event remains visible in Upcoming until its scheduled date
    passes, then moves to Cancelled. Inapplicable operations are disabled.
12. Unpublishing or changing visibility does not cancel existing participation.
    Existing participants retain limited owner-scoped access; discovery is not
    widened.
13. Join is one click. Going appears only after confirmation and ticket issuance.
    Cancellation requires UI confirmation.
14. External-registration Events are informational only and have no native Join,
    participation or ticket controls.
15. Eligibility changes that invalidate registrations require staff impact review
    and explicit confirmation. Current policy is revalidated before commit;
    cancellation, capacity release, ticket revocation, notification and audit
    reuse the governed lifecycle.
16. Duplicate Join returns a controlled already-registered conflict. Database
    uniqueness and concurrency controls prevent duplicate participation, ticket,
    capacity or notification jobs. Rejoin is a separate command.
17. The branded PDF contains Event/date/time/venue, attendee name, ticket
    reference, free-admission wording, branding and the current QR. It never
    creates a new credential.
18. Past native history is retained, but QR/PDF/resend are disabled after the
    Event ends. Historical information never exposes an expired credential.
19. Account deactivation preserves participation and capacity but suspends
    Community access and effective validity. Reactivation re-evaluates eligibility
    and reuses the same credential only when still valid; no automatic new ticket
    or email is created.
20. Member cancellation is available until Event start, independently of
    registration close. It releases capacity and revokes the ticket but does not
    reopen registration. After start, only permitted staff operations apply.
21. Profile completeness is not an additional Event eligibility rule.
22. Only the current ticket is exposed to members. Ticket history remains
    staff-only.
23. Email failure does not invalidate successful registration or ticket issuance.
    Existing retry behavior remains, and queued is never reported as delivered.
24. When native registration is disabled, Join and Rejoin are hidden and rejected
    server-side. Existing management and valid-ticket access for eligible
    Community users remain available. Notification delivery is independent.
    Neither flag is activated by this documentation stage.

## 4. Authentication and authorization boundary

Phase 3F personal participation, My Events, QR, PDF and resend endpoints are
**Community-session-only**. They do not reuse CRM routes or accept Mobile JWT
credentials in this phase.

This is narrower than existing shared Community member APIs, where the API may
accept a Community Django session or a valid revocation-aware Mobile JWT. The
Community web client uses session cookies and CSRF; CRM remains
Django-session-only. Discovery remains the existing anonymous/Community-session/
Mobile-JWT read boundary.

Personal endpoints derive Person identity from the authenticated session. They
never accept a client-supplied Person ID as authority. Every read and mutation
is scoped to the authenticated Person and an opaque public Event or ticket ID.
Angular guards and signals do not constitute authorization.

## 5. Proposed Community API

The personal participation read, mutation and My Events routes are **Implemented / source-inspected**:

```text
GET  /api/v1/community/events/{event_public_id}/participation/
POST /api/v1/community/events/{event_public_id}/participation/
POST /api/v1/community/events/{event_public_id}/participation/cancel/
POST /api/v1/community/events/{event_public_id}/participation/rejoin/
POST /api/v1/community/events/{event_public_id}/participation/reconfirm/
GET  /api/v1/community/my-events/
```

The current-ticket, QR, PDF and resend routes are **Implemented /
source-inspected**:

```text
GET  /api/v1/community/events/{event_public_id}/ticket/
GET  /api/v1/community/events/{event_public_id}/ticket/qr/
GET  /api/v1/community/events/{event_public_id}/ticket/download/
POST /api/v1/community/events/{event_public_id}/ticket/resend/
```

The participation projection provides explicit no-participation, `can_join`,
safe participation state and source, separate Event lifecycle, reconfirmation
deadline, effective ticket validity, registration availability, backend-
authorized actions and feature-flag behavior.

It must not provide capacity counts, attendee identities, CRM metadata, numeric
internal IDs, credential plaintext, encrypted credential fields, digests, nonces,
key versions, storage keys or ticket history.

Join and Rejoin are separate commands. A retry of an old Join returns the
already-registered conflict and cannot silently become Rejoin after cancellation.
Suggested errors are `401`, generic `403`/`404`, `409 already_registered`,
`409 stale_revision`, `409 reconfirmation_expired`, and a controlled
registration-disabled error.

## 6. Membership, ticket and lifecycle policy

`evaluate_native_registration_eligibility()` is the source for Event-specific
registration eligibility. `require_active_membership` applies only when the
Event policy requires it. Public visibility does not imply nonmember
registration.

Shared ticket validity must combine current ticket/participation state,
reconfirmation and registration deadlines, Event lifecycle, Person archival,
account state and, only where required, current Membership status.

For a policy that does not require active Membership, former or absent
Membership alone must not invalidate an otherwise valid ticket. Community
application access may nevertheless end when Membership ends. Phase 3F provides
no alternative former-member self-service ticket retrieval channel.

## 7. Governed Membership ending

The CRM API delegates to one governed Membership-ending service. It locks
identity and affected Event rows in deterministic order,
re-evaluates the current policy, transactionally cancels applicable native
participations, revokes tickets, releases derived capacity, queues one
cancellation notification and audits the result. Imports, migrations and
historical reconciliation do not acquire these side effects implicitly.
Django Admin integration is explicitly excluded: its existing direct mutation
path remains a known deferred lifecycle-governance limitation.

## 8. Transactions and lock ordering

The canonical order is:

```text
User → Person → Membership → Event → RegistrationConfig
→ Participation → CurrentTicket → NotificationJob
```

**Phase 3F.4B implemented / source-inspected:** Event lifecycle mutations use
the canonical relative order, with genuinely unused identity rows skipped.
Affected rows are acquired in ascending primary-key order for ordered
querysets. Credential retrieval and verification lock identity and Event
context before Participation and Ticket. Ticket resend cooldown checks lock
matching NotificationJob rows after Ticket and before creating a new job.

Notification preparation and final validation both acquire identity/context,
Participation, Ticket, then NotificationJob. Final validation initially reads
the job without a lock only to identify its resource, then re-locks and
revalidates the job after the resource locks; ownership, status and resource
identity are checked again before rendering. Provider calls remain outside the
transaction, and provider uncertainty/retry semantics are unchanged.

This is source evidence only. Runtime deadlock prevention, PostgreSQL lock
behavior and concurrent delivery acceptance remain unverified until Phase 9.

## 9. Reconfirmation correction

`reconfirm_registration()` is the participant-response operation. Staff
`request_reconfirmation()` is not exposed to Community. Repeated Event changes
must never revive an expired reconfirmation requirement: overdue pending rows
are expired before a new Event-change window is issued. Expiry uses the shared
locked path, so ticket invalidation, derived-capacity release, audit, and
duplicate-safe lifecycle state are persisted atomically.

Whether a still-active pending deadline may be extended by a later Event change
remains an explicit product decision; either choice must preserve expiry and be
version/audit protected.

## 10. Staff eligibility impact review

**Implemented / source-inspected:** eligibility-policy changes use the existing
`EVENTS_EDIT` capability and require `EVENTS_PARTICIPATION_READ` for the
privacy-safe affected-participant projection. No new capability or role-default
change was introduced. The preview and confirmation endpoints are:

```text
POST /events/{event_id}/registration/eligibility-impact/preview/
POST /events/{event_id}/registration/eligibility-impact/confirm/
```

The proposed workflow is preview → safe affected-participant projection →
explicit confirmation with expected revision and impact digest → locked
revalidation → atomic cancellation/revocation/capacity/notification/audit.
Changing Event eligibility must not grant unrestricted Person disclosure.
The implemented endpoints issue a server-signed 15-minute token containing no
personal information or ticket credentials. The token is bound to the actor,
Event, configuration revision and proposed policy. Zero-impact changes remain
ordinary updates; impacted changes require explicit confirmation and locked
atomic cancellation, ticket revocation, capacity release, notification and
audit persistence. Replay and stale confirmations are rejected without
mutation.

**Unverified:** PostgreSQL lock-wait behavior, provider delivery, runtime token
expiry/replay behavior and complete concurrency acceptance. Tests were added but
not executed.

## 11. QR and branded PDF

QR uses the existing opaque versioned credential and is rendered in memory.
Personal QR/PDF responses are authenticated, Community-session-only,
owner-scoped, dynamically revalidated and returned with `Cache-Control:
private, no-store` and `Referrer-Policy: no-referrer`.

PDF is implemented as an ephemeral API-generated `application/pdf` response
with a safe `Content-Disposition`. It uses the pinned `reportlab==4.4.4`
dependency and the API-owned `assets/branding/elevate-mk-logo.png` asset.
The single-page A5 document wraps long Event, venue and participant fields,
embeds the existing secure QR image, and is generated entirely in memory.
`pypdf` remains a validation/document-reading dependency, not a layout engine.

Downloaded files cannot be remotely deleted; only backend validation of their
embedded credential can reject later use.

Community self-service resend is implemented at
`POST /api/v1/community/events/<event-public-id>/ticket/resend/`. It derives the
recipient from the authenticated owner's authoritative Person record and calls
the existing locked resend notification service. Existing cooldown,
idempotency, audit, notification-control and provider-uncertainty behavior is
preserved. The response confirms that delivery was queued/requested, never
that it was delivered. Client-supplied recipient addresses are ignored.

## 12. My Events and feature flags

My Events contains native Community and Staff-created native registrations,
classified as Upcoming, Past or Cancelled using existing Event lifecycle rules.
For Events without `end_at`, the existing convention treats the Event as past at
`start_at`. After an Event ends, historical metadata remains but QR/PDF/resend
are disabled. Cancelled Events remain Upcoming until their scheduled date passes.

When native registration is disabled, Join and Rejoin are unavailable and
server-rejected. Existing eligible Community users retain participation
management and valid-ticket access. Notification delivery is independent. No
feature flag is activated by Phase 3F.3.

## 13. Security findings and acceptance

The following remain **Blocked / Unverified** until implementation and Phase 9:

- policy-specific Membership enforcement in future PDF and personal endpoint
  paths, plus runtime verification of the implemented ticket/QR/notification
  and lock-order checks;
- overdue reconfirmation revival;
- horizontal identifier-substitution protection;
- least-privilege impact-review authorization;
- safe binary delivery and cache behavior.

### Phase 3F.7 Community participation read checkpoint

**Implemented / source-inspected:** `GET /api/v1/community/events/{event_public_id}/participation/`
uses an explicit Community Django-session authenticator. CRM sessions and
Mobile JWTs are rejected, the Person is derived only from the authenticated
User, and active Membership, active account, Community Person and archive
eligibility are revalidated before projection. The endpoint allows limited
owner-scoped reads for existing native or Staff-created native participation
when publication or visibility later changes, without widening discovery.

The response contains opaque Event and current-ticket references, essential
Event lifecycle data, explicit `NONE` participation state, native/staff-native
status, reconfirmation state, registration availability, effective ticket
validity and backend-derived action flags. External/Eventbrite participation,
capacity counts, contact details, numeric database IDs, ticket history and all
credential material are excluded. Responses use the existing private
no-store consumer headers. The read path creates no registrations, tickets,
notifications or lifecycle mutations. Join, cancel, rejoin, reconfirm, My
Events, QR, PDF and resend endpoints are implemented in their respective
checkpoints; runtime verification remains deferred.

**Unverified:** automated tests, runtime authentication rejection, owner-scope
checks, feature-flag behavior, PostgreSQL behavior and Phase 9 security
acceptance remain deferred.

### Phase 3F.8 Community participation mutation checkpoint

**Implemented / source-inspected:** Community-session-only Join, Cancel, Rejoin
and Reconfirm commands reuse the Phase 3F.7 projection as their authoritative
response. Join reuses native registration, capacity, credential issuance, audit
and confirmation notification services; duplicate active registration returns
`409 already_registered`, and Join never implicitly revives cancelled or
expired participation.

Cancel revokes the current ticket and releases derived capacity. Community
owners may cancel after registration closing until Event start; cancellation
after start is rejected. Rejoin accepts only cancelled or expired owned native
or Staff-created native participation, reevaluates current requirements and
issues a new current ticket. Reconfirm requires the current
`reconfirmation_version`, uses the existing participant-response service and
does not issue a replacement ticket.

Join, Cancel and Rejoin accept an empty JSON object. Reconfirm requires
`{"reconfirmation_version": <integer>}`. Controlled errors include
`already_registered`, `stale_participation`, `stale_reconfirmation`,
`reconfirmation_expired`, `event_unavailable`,
`community_access_unavailable`, `invalid_participation_command` and
`ticket_infrastructure_unavailable`.

**Unverified:** automated and PostgreSQL concurrency tests, runtime CSRF and
authorization checks, notification delivery behavior and Phase 9 security
acceptance remain deferred. My Events, QR, PDF and resend are implemented but
remain runtime-unverified.

### Phase 3F.15A Reconfirmation version projection contract

The Community participation, My Events and current ticket detail projections
now expose a consistent nullable `reconfirmation_version` integer inside their
participation object. It contains the authoritative
`EventParticipation.reconfirmation_version` only while the current lifecycle
is `PENDING_RECONFIRMATION`; it is `null` for all other lifecycle states and
for ticket projections without an active reconfirmation requirement. Community
reconfirmation continues to require the client to submit this value, and the
existing locked participant-response service remains authoritative for stale
version rejection. No credentials, internal identifiers or staff-only metadata
are exposed by this additive field.

**Unverified:** automated tests and runtime stale-version behavior remain
deferred to Phase 9 — Final Hardening.

### Phase 3F.9 My Events checkpoint

**Implemented / source-inspected:** `GET /api/v1/community/my-events/` accepts
`category=upcoming|past|cancelled`, `page` and bounded `page_size` parameters.
It scopes the queryset to the authenticated Person before category filtering,
counting or pagination, and includes only NATIVE and STAFF native participation.
Results use deterministic Event start ordering and the Phase 3F.7 privacy-safe
Event, participation, ticket-validity and action projection.

Upcoming contains active registrations and Elevate MK-cancelled Events before
their scheduled date. Past contains completed Events, treating an Event with
no `end_at` as past at its start. Cancelled contains member/staff cancellation,
expired reconfirmation and Elevate MK-cancelled Events after their scheduled
date. Classification is read-only and does not materialize expiry or enqueue
side effects. Native registration flags do not remove existing My Events access;
Join/Rejoin actions remain flag-governed.

**Unverified:** automated tests, query-count assertions, runtime owner isolation,
timezone-boundary behavior, PostgreSQL behavior and Phase 9 security acceptance
remain deferred. The secure current-ticket, QR, PDF and resend APIs are
implemented in the Phase 3F.10–3F.12 checkpoints below.

Required acceptance includes positive and negative authorization, membership
revocation, nonmember-eligible tickets, account deactivation, archival,
concurrent Join/cancel/rejoin, stale revisions, notification races, credential
non-disclosure and PDF/QR no-store behavior. Automated tests, browser checks,
UAT, scanners and final security validation are deferred to Phase 9 — Final
Hardening.

## 14. Implementation sequence

1. 3F.4A — Shared policy-specific ticket eligibility.
2. 3F.4B — Transaction lock-order standardisation and notification inversion.
3. 3F.4C — Governed Membership-ending service through the Staff CRM API;
   Django Admin governance is an approved risk acceptance and is not a Phase 9
   remediation item.
4. 3F.4D — Overdue reconfirmation remediation.
5. 3F.5 — Registration eligibility impact-review backend.
6. 3F.6 — CRM eligibility impact-review UI.
7. 3F.7 — Community authorization and read projections.
8. 3F.8 — Community participation mutation endpoints.
9. 3F.9 — My Events backend.
10. 3F.10 — Secure QR and current-ticket API.
11. 3F.11 — Branded PDF generation (implemented; runtime and Phase 9
    verification remain deferred).
12. 3F.12 — Self-service ticket resend (implemented; runtime and Phase 9
    verification remain deferred).
13. 3F.13–3F.16 — Community frontend implementation.
14. Phase 9 — Final Hardening: regression, security review, browser/UAT and
    acceptance.
15. Deployment and feature activation only after explicit approval.

## 10A. Secure current-ticket and QR API

The implemented Community-session-only routes are:

```text
GET /api/v1/community/events/{event_public_id}/ticket/
GET /api/v1/community/events/{event_public_id}/ticket/qr/
```

The ticket route returns only the authenticated owner's current native or
Staff-created ticket metadata, effective validity, and essential Event and
participation fields. Person identity is derived from the authenticated User;
credentials, digests, encrypted material, historical ticket rows, contact
details and internal identifiers are excluded. The QR route revalidates the
same current ticket through the existing locked credential service and renders
the opaque QR payload in memory as `image/png`. Cancelled, revoked, replaced,
expired and pending-reconfirmation tickets are denied. Both responses are
private, no-store and set `Referrer-Policy: no-referrer`; reads do not create
tickets, notifications or lifecycle state.

Automated, runtime lock, cache, credential non-disclosure and concurrency
verification remain outstanding until Phase 9. Regression tests are added but
not executed.

## 15. Evidence and related documentation

Evidence includes `events/registration_services.py`, `memberships/views.py`,
`memberships/admin.py`, `notifications/jobs.py`, `events/consumer_urls.py`,
`docs/AUTHENTICATION.md`, `docs/AUTHORIZATION.md` and
`docs/MEDIA_DELIVERY.md`.

The Community frontend is implemented in the separate
`elevate-mk-community` repository. The API remains authoritative for all
personal projections, lifecycle decisions and authorization. This document
does not remediate AUTH-001 and does not authorize code, migration, dependency,
deployment or feature-flag changes.

## 16. Phase 3F completion and acceptance record

The numbered register in section 3 contains all 24 approved stakeholder
decisions and remains the cross-repository requirements baseline. The
Phase 3F.4A–3F.16 backend, CRM and Community source changes are implemented
and source-inspected. The API remains the authoritative boundary for
eligibility, lifecycle state, effective ticket validity, ownership and
available actions.

Implemented/source-inspected functionality includes policy-specific
Membership eligibility; canonical transaction ordering and notification
validation; governed Staff CRM Membership ending; overdue reconfirmation
expiry; CRM eligibility-impact preview and confirmation; Community-session
participation reads and mutations; My Events; current-ticket metadata and
secure QR; ReportLab PDF generation; and ticket email resend. Staff-created
native registrations retain their STAFF method/source while an eligible
Community owner may rejoin them; the Community actor is audited, historical
tickets remain historical, and only one current ticket/capacity reservation
is maintained.

Manual verification identified and the implementation corrected the CRM
eligibility-review bypass and stale-preview feedback, digest consistency,
CRM status/reason presentation and layout, settings cancel/discard/stale
warning/date-time validation, publication validation feedback, Community
button styling, effective ticket labels, Event-cancellation precedence,
paused wording, Staff-registration rejoin, the PDF `TA_RIGHT` import, and the
My Events Cancelled empty-current-ticket `IndexError`. These are recorded as
corrected source findings; a manual scenario is passed only where a
successful retest was explicitly recorded. No blanket manual acceptance is
claimed.

Automated regression tests were added across the repositories but were not
executed under the pre-Phase-9 testing policy. Source inspection, Django
system checks, TypeScript checks, builds and controlled local requests are
separate evidence classes and must not be represented as automated test or
security acceptance. A controlled local request for the affected Cancelled
My Events path returned HTTP 200 after the empty-ticket correction; this is
path-specific evidence, not full endpoint acceptance.

Operational requirements remain explicit: `EVENTS_NATIVE_REGISTRATION_ENABLED`
controls native Join/Rejoin availability without removing access to existing
eligible participation and valid tickets; `EVENTS_NOTIFICATION_DELIVERY_ENABLED`
controls delivery, and queued/requested notifications are not proof of
delivery. The notification worker, Brevo configuration, templates and
provider responses must be verified before delivery acceptance. ReportLab is
pinned at 4.4.4 and uses the API-owned `assets/branding/elevate-mk-logo.png`;
generated sample PDFs and temporary diagnostics are excluded from release
changes.

Phase 9 — Final Hardening remains required for full API/CRM/Community
regression suites and browser/UAT; PostgreSQL lock, concurrency, rollback,
duplicate-side-effect and stale-confirmation verification; an independent
OWASP security audit and access-control checklist; complete runtime
authentication, CSRF, ownership, feature-flag, worker, provider, credential,
cache and resend verification; and outstanding build/system checks. The
latest CRM production-build attempt remains blocked by environment `spawn
EPERM`; any manual checks without an explicit successful retest remain
unconfirmed. AUTH-001 is an approved Accepted Risk, not a Phase 3F or Phase 9
remediation item. The existing Django superuser bypass and unrestricted
Django Admin functionality are preserved; Admin paths were not changed and
may bypass governed lifecycle, notification and audit workflows. This
document records the consequence without treating it as an implementation
blocker. Deployment and feature activation require explicit approval.
