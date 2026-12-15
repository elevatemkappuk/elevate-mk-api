# Events Phase 3F — Community Participation and Native Free Ticketing

Status: **Phase 3F.4A implemented / source-inspected; runtime acceptance
unverified.** This document records the approved Phase 3F requirements, the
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

Current status: **Approved requirements / Phase 3F.4A implemented in source /
remaining Phase 3F lifecycle stages not implemented / Unverified at runtime**.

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

**Still outstanding:** Membership-ending mutations, Django Admin governance,
notification lock-order standardisation, overdue reconfirmation remediation,
eligibility impact review, Community endpoints, and Phase 9 validation. The
broader Membership lifecycle security finding is therefore not resolved.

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

These routes are **Proposed**, not implemented:

```text
GET  /api/v1/community/events/{event_id}/participation/
POST /api/v1/community/events/{event_id}/participation/
POST /api/v1/community/events/{event_id}/participation/cancel/
POST /api/v1/community/events/{event_id}/participation/rejoin/
POST /api/v1/community/events/{event_id}/participation/reconfirm/
GET  /api/v1/community/my-events/
GET  /api/v1/community/events/{event_id}/ticket/
GET  /api/v1/community/events/{event_id}/ticket/qr/
GET  /api/v1/community/events/{event_id}/ticket/download/
POST /api/v1/community/events/{event_id}/ticket/resend/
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

The API endpoint and Django Admin must delegate to one governed Membership-ending
service. It locks Person and Membership, identifies applicable native active
participations, locks affected Event/config/participation/ticket rows in
deterministic order, re-evaluates the current policy, and transactionally
cancels, revokes, releases capacity, queues cancellation notifications and
audits the result. Imports, migrations and historical reconciliation must not
acquire these side effects implicitly.

## 8. Transactions and lock ordering

The proposed canonical order is:

```text
User → Person → Membership → Event → RegistrationConfig
→ Participation → CurrentTicket → NotificationJob
```

When multiple Events or participants are affected, acquire rows in ascending
primary-key order. Do not hold locks during PDF rendering, storage access or
provider calls. The notification worker currently has an inversion: preparation
locks Participation/Ticket before Job, while final validation locks Job before
Participation/Ticket. Phase 3F.4B must standardize both paths.

## 9. Reconfirmation correction

`reconfirm_registration()` is the participant-response operation. Staff
`request_reconfirmation()` is not exposed to Community. Repeated Event changes
must never revive an expired reconfirmation requirement: overdue pending rows
must be expired before a new Event-change window is issued.

Whether a still-active pending deadline may be extended by a later Event change
remains an explicit product decision; either choice must preserve expiry and be
version/audit protected.

## 10. Staff eligibility impact review

Current configuration updates require `EVENTS_EDIT` and revision checks but have
no impact preview. Phase 3F.5 must define whether a dedicated
eligibility-impact capability is approved; no check-in capability is introduced.

The proposed workflow is preview → safe affected-participant projection →
explicit confirmation with expected revision and impact digest → locked
revalidation → atomic cancellation/revocation/capacity/notification/audit.
Changing Event eligibility must not grant unrestricted Person disclosure.

## 11. QR and branded PDF

QR uses the existing opaque versioned credential and is rendered in memory.
Personal QR/PDF responses are authenticated, Community-session-only,
owner-scoped, dynamically revalidated and returned with `Cache-Control:
private, no-store` and `Referrer-Policy: no-referrer`.

PDF is proposed as an ephemeral API-generated `application/pdf` response with
safe `Content-Disposition`. ReportLab is the proposed dependency, pending
approval. `pypdf` is not a layout engine. Branding assets, fonts, timezone,
accessibility, localization and filename conventions require approval.

Downloaded files cannot be remotely deleted; only backend validation of their
embedded credential can reject later use.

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
  checks;
- governed Django Admin Membership ending;
- notification lock-order inversion;
- overdue reconfirmation revival;
- horizontal identifier-substitution protection;
- least-privilege impact-review authorization;
- safe binary delivery and cache behavior.

Required acceptance includes positive and negative authorization, membership
revocation, nonmember-eligible tickets, account deactivation, archival,
concurrent Join/cancel/rejoin, stale revisions, notification races, credential
non-disclosure and PDF/QR no-store behavior. Automated tests, browser checks,
UAT, scanners and final security validation are deferred to Phase 9 — Final
Hardening.

## 14. Implementation sequence

1. 3F.4A — Shared policy-specific ticket eligibility.
2. 3F.4B — Transaction lock-order standardisation and notification inversion.
3. 3F.4C — Governed Membership-ending service and Django Admin integration.
4. 3F.4D — Overdue reconfirmation remediation.
5. 3F.5 — Registration eligibility impact-review backend.
6. 3F.6 — CRM eligibility impact-review UI.
7. 3F.7 — Community authorization and read projections.
8. 3F.8 — Community participation mutation endpoints.
9. 3F.9 — My Events backend.
10. 3F.10 — Secure QR and current-ticket API.
11. 3F.11 — Branded PDF generation.
12. 3F.12 — Self-service ticket resend.
13. 3F.13–3F.16 — Community frontend implementation.
14. Phase 9 — Final Hardening: regression, security review, browser/UAT and
    acceptance.
15. Deployment and feature activation only after explicit approval.

## 15. Evidence and related documentation

Evidence includes `events/registration_services.py`, `memberships/views.py`,
`memberships/admin.py`, `notifications/jobs.py`, `events/consumer_urls.py`,
`docs/AUTHENTICATION.md`, `docs/AUTHORIZATION.md` and
`docs/MEDIA_DELIVERY.md`.

Phase 3F behavior is not implemented or runtime-verified. This document does
not remediate AUTH-001 and does not authorize code, migration, dependency,
deployment or feature-flag changes.
