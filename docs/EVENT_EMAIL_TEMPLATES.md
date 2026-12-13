# Repository-owned Event email templates

## Status

The repository-owned Event template foundation, rendering context builder and
direct HTML worker path are implemented. Event delivery remains disabled by
the master operational safeguard.
The existing Brevo-hosted Event template settings and the 31 historical
pending Event jobs are preserved for compatibility and are not processed by
this foundation step.

Django will own Event email rendering in the approved target architecture.
Brevo remains the transactional delivery provider only. Existing non-Event
Brevo integrations are unchanged.

## Structure

Templates are under
`notifications/templates/notifications/events/`:

- `base.html` — shared accessible HTML email layout and Elevate MK text
  wordmark.
- `partials/event_details.html` — Event date, timezone, format and optional
  location information.
- `partials/ticket_summary.html` — opaque public ticket reference and QR
  attachment notice.
- `partials/reconfirmation.html` — deadline and optional change summary.
- `partials/action.html` — optional recipient-authorized action link.
- `registration_confirmation.html`
- `ticket_resend.html`
- `ticket_replacement.html`
- `reconfirmation_required.html`
- `registration_cancelled.html`
- `event_cancelled.html`

The interim design uses the approved navy, slate, neutral, success and amber
palette, a centred text-only ELEVATE MK header, participant-facing wording,
responsive table-based structure, inline CSS, and no external assets. The
internal “Staff CRM Events” label is intentionally not rendered. Official
branding and final email identity work remain deferred.

The templates use Django's existing template engine, inline email-compatible
styles, escaped values, no JavaScript, and no external CSS dependency.

The API repository contains no reusable Event email image asset or
application-owned HTML footer/support address. The foundation therefore uses
the established Elevate MK text wordmark and a neutral automated-notification
footer. Sender and reply-to identity remain environment configuration owned by
the existing Brevo provider.

## Notification mapping

The inactive mapping is defined in `notifications.event_templates`:

| Notification kind | Repository template |
| --- | --- |
| `REGISTRATION_CONFIRMED`, `REGISTRATION_STAFF_CREATED`, `REGISTRATION_REJOINED`, `RECONFIRMED` | `registration_confirmation.html` |
| `TICKET_RESEND` | `ticket_resend.html` |
| `TICKET_REPLACED` | `ticket_replacement.html` |
| `EVENT_CHANGED`, `RECONFIRMATION_REQUESTED`, `EVENT_REINSTATED` | `reconfirmation_required.html` |
| `REGISTRATION_CANCELLED` | `registration_cancelled.html` |
| `EVENT_CANCELLED` | `event_cancelled.html` |

This mapping does not replace `KIND_TO_TEMPLATE_SETTING`, change job creation,
or activate Django rendering. Those changes belong to the subsequent delivery
integration step.

## Proposed rendering context

The context contract is declared in `notifications.event_templates` and is
implemented by `build_event_rendering_context(...)`. The builder accepts an
authoritative `EventParticipation`, notification kind, and optional exact
ticket/version/history inputs, and returns a template name, injection-safe
subject, and explicit allowlisted context. `render_event_notification(...)`
renders that result in memory without queue or domain writes.

Common context:

- `recipient.first_name` — escaped recipient first name.
- `event.name`, `event.start_at`, `event.start_date`, `event.start_time`,
  `event.end_date`, `event.end_time`, `event.timezone`, and
  `event.format_label` — localized, participant-safe Event details.
- `event.venue_name` and `event.venue_space_name` — optional physical
  location values.
- `event.online_platform` and `event.online_join_url` — optional and only
  when the recipient is authorized to receive online joining information.
- `event.url` — optional authorized Event link.
- `ticket.reference` — optional opaque public reference; never a credential.
- `ticket.qr_available` — optional boolean describing a separately attached
  in-memory PNG.
- `action.url` and `action.label` — optional recipient-authorized action.

Reconfirmation templates additionally use `reconfirmation.deadline`, an
optional `reconfirmation.url`, and an optional `changes` list containing
escaped label, previous value, and resulting value fields.

Registration cancellation uses `cancellation.scope=registration`, with an
optional participant-facing reason and occurrence timestamp. Event
cancellation uses `cancellation.scope=event` with the same optional fields.

The context builder must not include raw QR credentials, ciphertext,
credential digests, internal justifications, provider secrets, or restricted
personal information.

Step 27A.3 sources Event and Person values from the supplied participation,
uses the participation registration version as the notification-version
boundary, formats date/time values in the Event IANA timezone, and reads
participant-safe venue snapshots. Ticket attachment eligibility is projected
only after the existing `evaluate_ticket_validity` helper confirms the exact
current issued ticket is valid; no QR bytes are generated. Pending
reconfirmation, cancelled, revoked, replaced, expired, or otherwise invalid
tickets are not attachment-eligible.

Online joining details and action URLs are fail-closed and require explicit
already-authorized inputs. The builder does not infer Community access from a
User or Membership, and it does not invent Phase 3F routes or support
addresses. When no reconfirmation action destination is supplied, the
template provides a generic staff-assistance instruction. Only explicit
participant-facing cancellation reasons are rendered; Event model reasons and
administrative metadata are not automatically disclosed.

Previous Event details and change summaries are rendered only when an
authoritative previous Event object is supplied. The builder never reconstructs
history from current values or audit metadata. The active worker, Brevo
integration, historical jobs, and delivery state remain unchanged; wiring this
context into delivery is a later integration step. Presentation changes in
Step 27A.6 do not change delivery selection or eligibility behavior.

## Step 27A.4 additive delivery capability

The existing `BrevoTransactionalEmailProvider.send(...)` method remains the
template-ID delivery path. Its signature, template IDs, parameters, sender and
reply-to configuration, attachment handling, error classification and callers
are preserved.

The provider now also exposes the separate `send_html(...)` method for direct
repository-rendered HTML. It requires a subject and HTML body, does not require
or send a Brevo template ID, and reuses the same Brevo client, sender,
reply-to, attachment encoding and failure handling. The service-level
`send_transactional_html_email(...)` function is the explicit selection seam.
It calls only `send_html(...)`; there is no implicit cross-method fallback.

The worker now explicitly selects the repository-rendered Event path when the
existing master safeguard `EVENTS_NOTIFICATION_DELIVERY_ENABLED` permits Event
processing. That safeguard defaults to `False`; there is no separate Event
HTML-selection flag. The HTML path reuses the existing locked job
preparation, recipient/version/ticket validation, normalized prepared-recipient
equality revalidation, final in-memory rendering,
QR construction and post-commit provider call; it does not provide a fallback
to template delivery. Existing Brevo template IDs remain preserved for
historical compatibility and the legacy provider method remains available to
non-Event callers. A recipient mismatch cancels the job as obsolete rather
than substituting the new address. Operational Event activation remains
separately controlled by the master safeguard; the final database check still
cannot eliminate the residual race after validation and before provider
submission.

## Subsequent implementation steps

1. Approve operational activation of the direct HTML Event delivery path.
2. Complete any remaining authorized action and online-access integration.
3. Add contract tests for each notification kind, optional sections, action
   authorization, QR attachment rules, and historical job compatibility.
4. Run an isolated delivery rehearsal before enabling any external delivery.

No Brevo template is created or modified by this foundation step, and no
existing notification job is rewritten, sent, or processed by this change.
## Local preview gallery

Run the developer-only preview command from the API repository:

```text
python manage.py preview_event_emails
```

To regenerate into a different local directory, use:

```text
python manage.py preview_event_emails --output-dir PATH
```

It writes synthetic HTML previews and separate non-redeemable QR PNG examples to
`.local/event-email-previews/`, then reports the absolute path to `index.html`.
Open that local file in a browser to inspect the six repository-owned template
families and their representative notification scenarios. A different local
directory may be supplied with `--output-dir PATH`.

The command calls `render_event_notification(...)` directly with fictional,
in-memory Event, participation, recipient and ticket objects. It does not query
the database, create jobs or records, call Brevo, run a worker, or require Event
delivery to be enabled. Online links use the reserved `preview.example.invalid`
domain and are labelled synthetic. QR files contain deliberately non-redeemable
synthetic input, remain separate from the email HTML, and are generated only for
eligible ticket scenarios. Generated output is excluded from Git; rerunning the
command safely regenerates the known files after template changes.

## Delivery safeguards

The renderer is selected only for explicitly prepared Event jobs. The existing
Brevo template delivery contract remains available for other notification
families and historical jobs. Event delivery is disabled by default through
`EVENTS_NOTIFICATION_DELIVERY_ENABLED`; disabling it suspends Event processing
without claiming or cancelling pending Event jobs. The targeted command refuses
while disabled and never falls back to another delivery method.

Immediately before submission, the worker revalidates lifecycle, resource
version, ticket eligibility and the normalized authoritative recipient against
the address captured during preparation. A changed address obsoletes the job;
it is not substituted into an already-rendered message. This check reduces but
cannot eliminate the race between database validation and the external request.

