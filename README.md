# Elevate MK API

## Local Event email previews

From this repository, generate the developer-only Event email preview gallery:

```text
python manage.py preview_event_emails
```

The command writes the gallery and individual HTML previews to:

```text
.local/event-email-previews/
```

Open `.local/event-email-previews/index.html` in a browser. To use another
local output directory:

```text
python manage.py preview_event_emails --output-dir PATH
```

Preview generation uses fictional in-memory Event, recipient, participation and
ticket data with the production Event renderer. It does not access participant
records, write database records, create notification jobs, run a worker, call
Brevo, or require Event delivery to be enabled. Synthetic QR PNG files are
written separately from the email HTML where ticket scenarios are eligible.

Generated previews are excluded from Git. See
[`docs/EVENT_EMAIL_TEMPLATES.md`](docs/EVENT_EMAIL_TEMPLATES.md) for the
scenario coverage and rendering boundaries.

## Background workers

The normal combined background worker processes transactional-email and Brevo
marketing queues continuously:

```text
python manage.py process_background_jobs --watch
```

For transactional email processing only, use:

```text
python manage.py process_transactional_email_jobs --watch
```

Both commands process durable queues and can make external provider calls. Do
not run them as part of local email preview generation. Event delivery remains
protected by `EVENTS_NOTIFICATION_DELIVERY_ENABLED`, which defaults to `False`.
