# Deployment

Brevo-specific architecture and integration behavior are documented in
[Brevo CRM integration](brevo-crm-integration.md). This document retains only
the deployment and worker-operations guidance needed to run it.

The authoritative backend runtime is Python 3.13, declared in `.python-version`.
Railway staging and production were confirmed on Python 3.13.15 when this pin
was established. GitHub Actions should use Python 3.13 as well, and local
development should preferably use Python 3.13 for parity. Existing Python 3.14
virtual environments do not need to be rebuilt immediately.

## CI validation

The `Backend validation` workflow runs on pull requests targeting `staging` or
`master`, and on pushes to `staging` or `master`. It is intentionally fast and
uses PostgreSQL-backed Django system, migration, OpenAPI schema, and core
contract validation. Its selected contract tests cover authentication/CSRF,
session-protected `/auth/me/`, OpenAPI endpoints, and staff authorization; it
does not replace the full backend test suite. Railway Wait for CI should remain
gated by this `Backend validation` push check rather than the full suite.

## Full backend tests

The `Full backend tests` workflow runs automatically for pull requests
targeting `master` and can also be started manually with `workflow_dispatch`.
It runs the complete Django test suite against PostgreSQL with
`--parallel 4`. It intentionally does not run on staging pushes, so normal
staging deployment validation remains fast. Production promotion on the
`staging` to `master` pull request should require both `Backend validation` and
`Full backend tests`.

## Staging API smoke

The `Staging API smoke` workflow runs after a successful Railway
`deployment_status` event whose exact environment is `positive-embrace / staging`.
It checks out `deployment.sha` and targets the explicit staging API URL
`https://elevate-mk-api-staging.up.railway.app`. The smoke is anonymous and
read-only: it verifies CSRF bootstrap and security headers, protected OpenAPI
access, unauthenticated authentication protection, representative Staff
Management and GDPR governance denial boundaries, and safe rejection of a
synthetic invalid invitation token. It never uses a real session, invitation
credential, personal-data fixture, or provider call. It does not replace
`Backend validation` or `Full backend tests`. These are post-deployment
verification checks and do not gate the Railway deployment itself.

## Production API smoke

The `Production API smoke` workflow runs after a successful Railway
`deployment_status` event whose exact environment is
`positive-embrace / production`. It checks out `deployment.sha` and targets
`https://elevate-mk-api-production.up.railway.app`. Like staging, it performs
only anonymous, read-only CSRF bootstrap, OpenAPI, and unauthenticated
authentication-protection checks. The empirically confirmed Railway environment
identifiers are `positive-embrace / staging` and `positive-embrace / production`;
the temporary deployment-status inspector has been removed.

Railway should run the Django migrations before starting the web process. The
versioned Railway configuration sets this Start Command:

```text
python manage.py collectstatic --noinput && python manage.py migrate && gunicorn config.wsgi:application --bind 0.0.0.0:$PORT --capture-output --error-logfile - --access-logfile -
```

The service root must be the `elevate-mk-api` directory, where `manage.py`,
`requirements.txt`, and `railway.json` are located. Railway installs the
runtime dependencies from `requirements.txt` before running the command. Railway
provides `PORT` dynamically for each deployment, so Gunicorn binds to
`0.0.0.0:$PORT`; do not replace it with a hardcoded port.

## API documentation exposure

Set `ELEVATE_ENVIRONMENT` explicitly to `local`, `staging`, or `production` in
every environment. Missing or invalid values fail closed at application
startup. Local keeps Swagger, ReDoc, and raw schema access convenient. Staging
protects all three routes with the Django `accounts.access_api_documentation`
permission or active superuser authority; `is_staff` and CRM roles are
insufficient. Production disables all three routes unless
`API_DOCUMENTATION_PRODUCTION_ENABLED=True` is explicitly configured and the
caller satisfies the same technical authorization. The raw schema route is
protected independently of the HTML interfaces. Do not put credentials,
provider secrets, or real personal information in schema examples.

Each deployment runs `collectstatic --noinput` before migrations and Gunicorn.
WhiteNoise serves the collected files from `STATIC_ROOT`, including Django
Admin CSS, JavaScript, and theme icons.

## Application object storage

The API supports an explicit AWS S3-backed default storage for durable
application objects. Individual features choose their own object prefixes;
Community profile-owned assets use the convention
`community/profiles/<profile-uuid>/<asset-type>/<asset>`. Profile Photo V1
uses `community/profiles/<profile-uuid>/profile-photos/<photo-uuid>.<ext>` for
normalized private photo objects; the profile UUID is a stable random,
non-PII storage namespace and the final asset name is independently random.

Local development remains filesystem-backed and does not require AWS
credentials. Deployed S3 mode is enabled only when `USE_S3_STORAGE=True`.
When enabled, the application fails during startup if the bucket, region,
access key or secret key is missing. It does not silently fall back to local
storage.

The default S3 objects are private, public-read ACLs are not configured, and
generated read URLs use query-string authentication. The default signed URL
expiry is 900 seconds (15 minutes), configurable with
`AWS_QUERYSTRING_EXPIRE`. Events `/access/` and existing `/preview/` signing
share a stricter cap of 300 seconds or the shorter configured lifetime, with
`ResponseCacheControl=private, no-store`; see [Events](EVENTS.md#protected-staff-media-access-2026-12-02).
Static files remain separate and continue using
WhiteNoise; `collectstatic` does not place them in the application-assets
bucket. S3 addressing is explicitly configured as regional virtual-hosted
(`AWS_S3_ADDRESSING_STYLE=virtual`) so private presigned URLs use the
regional endpoint and avoid signature mismatches from global-host selection.
The setting also accepts `path` when required by an environment.

The backend-only configuration contract is:

| Variable | Purpose | Secret? |
| --- | --- | --- |
| `USE_S3_STORAGE` | Explicitly select S3 application storage | No |
| `AWS_STORAGE_BUCKET_NAME` | Environment-specific S3 bucket | No |
| `AWS_S3_REGION_NAME` | S3 region | No |
| `AWS_ACCESS_KEY_ID` | S3 access identity | Yes |
| `AWS_SECRET_ACCESS_KEY` | S3 access secret | Yes |
| `AWS_QUERYSTRING_EXPIRE` | Signed URL lifetime in seconds; default `900` | No |
| `AWS_S3_ADDRESSING_STYLE` | S3 URL addressing style; default `virtual` (`virtual` or `path`) | No |

The current environment buckets are:

| Environment | Bucket | Region |
| --- | --- | --- |
| Development | `elevate-mk-assets-dev` | `eu-west-2` |
| Staging | `elevate-mk-assets-staging` | `eu-west-2` |
| Production | `elevate-mk-assets-production` | `eu-west-2` |

The staging Railway API should use `elevate-mk-assets-staging` with the
dedicated `elevate-mk-api-staging` IAM identity. Credentials belong only in
Railway secret configuration and must never be committed or exposed to the
Angular frontend. Server-side Django-to-S3 access does not require bucket CORS.
The Events browser binary loader fetches signed S3 URLs directly and requires
the separately reviewed bucket CORS configuration below. Venue and Space
photograph previews use native `<img crossorigin="use-credentials">` requests
to authenticated API `/preview/` endpoints. Those endpoints stream the object
through Django with `FileResponse`, set `Cache-Control: private, no-store` and
`Referrer-Policy: no-referrer`, and do not send the browser directly to S3.
Image display requires the exact CRM origin to be allowed by the API's existing
credentialed CORS configuration. This is not a new API contract and does not
change S3 bucket CORS. The existing bucket CORS rule remains relevant to
JavaScript binary retrieval such as Event/Event Series PDF.js preview.

### Venue/Space credentialed image CORS

The CRM image request includes the API session cookie. The API must return
`Access-Control-Allow-Origin` for the exact requesting CRM origin and
`Access-Control-Allow-Credentials: true` for the browser to expose and render
the image. The existing `CORS_ALLOWED_ORIGINS` setting is the exact-origin
allowlist, and `CORS_ALLOW_CREDENTIALS` is already enabled in API settings;
these settings are not a new API contract. Keep the API CORS allowlist distinct
from S3 bucket CORS and the CRM `MEDIA_STORAGE_ORIGINS` allowlist. No S3 CORS
change is required for the API-streamed image path.

**Synthetic Chrome evidence supplied for this stage — Verified:** from the
exact allowlisted localhost CRM origin, the cross-port `<img
crossorigin="use-credentials">` request carried the HttpOnly API session
cookie and rendered. From an unlisted synthetic origin, the request may still
be sent, but Chrome blocked rendering and reported `naturalWidth` 0. This does
not verify deployment cookie behavior.

**Staging acceptance gate — Unverified:** the CRM is served from
`https://elevate-mk-crm-staging.up.railway.app` and the API origin is
`https://crm-api.staging.elevatemk.org`. These are cross-site origins. Verify
that the exact CRM origin is present in the staging API CORS allowlist, that
credentialed CORS succeeds, and that the browser sends the API's session cookie
under current third-party-cookie policies. Until an authenticated staging
browser run confirms the image renders, this remains an acceptance gate.

### Events protected media browser CORS

Status: **User-reported UAT works; final applied bucket CORS configuration
Unverified by Main.** The additive protected media contract and expiry/audit
limitations are authoritative in [Events](EVENTS.md#protected-staff-media-access-2026-12-02).

The exact local-development rule is in
[`events-media-cors.dev.json`](events-media-cors.dev.json), an S3 console-style
JSON array containing only `AllowedOrigins: ["http://localhost:4200"]` and
`AllowedMethods: ["GET"]`. This captures the durable requirement: allow the
exact browser origin serving the CRM, and `GET` only for the current full-binary
retrieval. The browser sends no credentials, custom headers, or `Range` header;
no `AllowedHeaders` or `ExposeHeaders` are required. Do not add range support
unless the viewer contract changes and that requirement is reviewed. This
bucket CORS origin is distinct from the CRM build-time `MEDIA_STORAGE_ORIGINS`
allowlist, which identifies storage destinations the CRM may fetch; see
[CRM deployment](../../elevate-mk-crm/docs/DEPLOYMENT.md#protected-media-storage-origins).

The JSON is a minimal rule example, **not** a complete replacement for an
existing bucket CORS configuration, an IAM policy, or proof of an applied
change. Preserve every existing bucket CORS rule when adding or updating this
allowance. Before a future change, retrieve and retain the complete current
configuration, review the merged result, and retain the original for rollback.
Rollback restores that reviewed original configuration under the same
operational controls. Do not overwrite rules that cannot be inspected.

No wildcard or `null` origin is allowed. The current viewer fetches the full
binary and sends no `Range`, `Authorization`, CSRF or custom storage headers.
`Content-Type` is a CORS-safelisted response header. `AllowedHeaders` and
`ExposeHeaders` are therefore omitted. `Range` support and exposure of
`Content-Range`/`Accept-Ranges` require future review only if a range viewer is
introduced; the observed `Accept-Ranges: bytes` does not require them today.
S3 requests omit browser credentials; signed query parameters authorize delivery.
Django credentialed CORS/CSRF configuration remains a separate API boundary.

**Verified header evidence supplied by Main (2026-12-02):** a signed GET of the
user-identified resource returned `200 application/pdf` and `Accept-Ranges:
bytes`, with no `Access-Control-Allow-Origin` for `Origin: http://localhost:4200`
or `Origin: null`. Historical pre-change signing returned no `Cache-Control`. Repeating with
`ResponseCacheControl=private, no-store` returned `Cache-Control: private,
no-store`, still without ACAO. No document bodies were read and no secret URL
was retained. `GetBucketCors` returned `AccessDenied`, so the existing rules
are **Unverified**, not proven absent. Main's repeatable
[`inspect_media_cors.py`](../scripts/inspect_media_cors.py) reports only safe
response metadata without URLs; it was not executed for this documentation task.

The prior `GetBucketCors` denial means Main could not inspect the final applied
configuration or confirm its exact origin, methods, or preservation of other
rules. The earlier access denial blocked verification of the pre-change bucket
state; it does not contradict the user's report that UAT now works. Treat the
UAT outcome as **user-reported**, and the exact applied rule and current bucket
configuration as **Unverified** until authorized read access provides evidence.

For staging/production, substitute the **confirmed exact CRM browser origin**
for localhost in an environment-specific reviewed rule and preserve other rules;
`https://<confirmed-crm-origin>` is an unresolved placeholder, never an applyable
value. The production CRM origin is **Unverified**. The
[authentication topology](AUTHENTICATION.md#illustrative-staging-topology) is
explicitly illustrative; the historical Railway staging URL in
[CRM deployment](../../elevate-mk-crm/docs/DEPLOYMENT.md) does not establish the
current production browser origin. Do not infer a CRM origin from an API URL.

Main's final full Chromium browser run (`channel: 'chromium'`) **Verified** local
API streaming and mocked signed-storage flows for Event and Event Series,
including PDF page rendering, text selection, page navigation, zoom-in from fit,
resize/fullscreen alignment, retry with a fresh grant, byte-identical download,
open-in-new-tab Blob navigation, and abort on close. Zoom source/spec correction
is complete. Parent capability-loss abort specs have been added; only spec
type-check evidence is available and they remain unexecuted. Earlier S3
response evidence showed missing `Access-Control-Allow-Origin`; subsequent
successful retrieval is **reported by the user from UAT**, not independently
verified by Main. `GetBucketCors` returned `AccessDenied`, so the final applied
rule and current bucket rules remain **Unknown / Unverified**. The production
CRM origin remains **Unverified**. Source security review is complete; automated authorization
tests remain unexecuted. See the
[frontend evidence](../../elevate-mk-crm/docs/events-frontend.md#pdf-preview-runtime-investigation-2026-12-02).
The [Events evidence record](EVENTS.md#protected-staff-media-access-2026-12-02)
distinguishes 31 unexecuted backend specs, a Django check with 0 issues, clean
focused access-route schema validation, and a repository-wide schema command
that exited 0 despite reporting warnings/errors. Coordinate
the API addition before its CRM consumer, plus the CRM's exact storage-origin
allowlist described in [CRM deployment](../../elevate-mk-crm/docs/DEPLOYMENT.md#protected-media-storage-origins).

## API host and frontend origins

Set the Railway variable `ALLOWED_HOSTS` to the hostnames Django should accept.
For the production API, use:

```text
ALLOWED_HOSTS=elevate-mk-api-production.up.railway.app
```

The setting accepts a comma-separated list, for example
`ALLOWED_HOSTS=elevate-mk-api-production.up.railway.app,api.example.com`.

Railway terminates HTTPS at its reverse proxy and forwards the original scheme
in `X-Forwarded-Proto`. Django is configured to trust that header, so the API
origin does not need to be added to `CSRF_TRUSTED_ORIGINS` as a workaround for
proxy scheme detection. Keep the CRM and Community frontend origins in
`CSRF_TRUSTED_ORIGINS`.

Set these Railway variables for production:

```text
DJANGO_DEBUG=False
SECURE_SSL_REDIRECT=True
```

`DJANGO_DEBUG` controls Django's `DEBUG` setting. Secure session and CSRF
cookies are enabled automatically when `DEBUG=False`.

Configure the CRM and Community frontend origins with full schemes for both CORS and CSRF:

```text
CORS_ALLOWED_ORIGINS=https://<crm-frontend-domain>,https://community.elevatemk.org
CSRF_TRUSTED_ORIGINS=https://<crm-frontend-domain>,https://community.elevatemk.org
```

Both settings accept comma-separated origins when more than one frontend is
allowed. Credentialed CORS is enabled because the API uses Django session and
cookie authentication. Cookies remain host-scoped: no `SESSION_COOKIE_DOMAIN`
is configured, so the API session cookie is sent only to the API host.

## Railway environments

Production and staging should use separate Railway environments, databases,
frontend origins, and Brevo credentials. The application settings already
read these values from environment variables; configure each environment as
follows:

| Setting / Railway variable | Production | Staging |
| --- | --- | --- |
| `ALLOWED_HOSTS` | `elevate-mk-api-production.up.railway.app,crm-api.elevatemk.org,community-api.elevatemk.org` | `elevate-mk-api-staging.up.railway.app,crm-api.staging.elevatemk.org,community-api.staging.elevatemk.org` |
| `CORS_ALLOWED_ORIGINS` | `https://<crm-production-domain>,https://<community-production-domain>` | `https://<crm-staging-domain>,https://<community-staging-domain>` |
| `CSRF_TRUSTED_ORIGINS` | `https://<crm-production-domain>,https://<community-production-domain>` | `https://<crm-staging-domain>,https://<community-staging-domain>` |
| `CRM_FRONTEND_URL` | `https://<crm-production-domain>` | `https://<crm-staging-domain>` |
| `COMMUNITY_FRONTEND_URL` | `https://<community-production-domain>` | `https://<community-staging-domain>` |
| `COMMUNITY_PASSWORD_RESET_THROTTLE_RATE` | `5/hour` | `5/hour` |
| `COMMUNITY_DIRECTORY_THROTTLE_RATE` | `60/hour` | `60/hour` |
| `COMMUNITY_CONNECTIONS_THROTTLE_RATE` | `60/hour` | `60/hour` |
| `COMMUNITY_CONNECTION_REQUESTS_THROTTLE_RATE` | `60/hour` | `60/hour` |
| `COMMUNITY_CONNECTION_CREATE_THROTTLE_RATE` | `10/hour` | `10/hour` |
| `COMMUNITY_CONNECTION_MUTATIONS_THROTTLE_RATE` | `30/hour` | `30/hour` |
| `COMMUNITY_POST_CREATE_THROTTLE_RATE` | `10/hour` | `10/hour` |
| `COMMUNITY_POST_IDEMPOTENCY_RETENTION_HOURS` | `24` | `24` |
| `COMMUNITY_REPLY_CREATE_THROTTLE_RATE` | `30/hour` | `30/hour` |
| `COMMUNITY_CONTENT_REPORT_THROTTLE_RATE` | `10/hour` | `10/hour` |
| `COMMUNITY_ACTIVATION_EXPIRY_HOURS` | `72` | `72` |
| `COMMUNITY_ACTIVATION_THROTTLE_RATE` | `10/hour` | `10/hour` |
| `COMMUNITY_LOGIN_THROTTLE_RATE` | `10/hour` | `10/hour` |
| `BREVO_COMMUNITY_ACTIVATION_TEMPLATE_ID` | Approved transactional activation template ID | Approved staging transactional activation template ID |
| `BREVO_EMAIL_CHANGE_TEMPLATE_ID` | Shared approved “Verify your new email address” transactional template | `29` effective default unless staging uses an approved alternate template |
| `COMMUNITY_EMAIL_CHANGE_EXPIRY_MINUTES` | Verified email-change link lifetime | `60` |
| `COMMUNITY_ACCOUNT_EMAIL_CHANGE_THROTTLE_RATE` | Authenticated email-change request throttle | `5/hour` |
| `COMMUNITY_ACCOUNT_EMAIL_CHANGE_VERIFY_THROTTLE_RATE` | Anonymous-capable email-change verification throttle | `10/hour` |
| `BREVO_EMAIL_CHANGE_SECURITY_TEMPLATE_ID` | Shared approved old-email security notification template | `30` effective default; approved template override only |
| `EVENTS_NOTIFICATION_DELIVERY_ENABLED` | `False`; enable only through an explicitly approved Event delivery change | `False`; keep disabled until Event acceptance and release gates are complete |
| `EVENTS_TICKET_CONFIRMATION_TEMPLATE_ID`, `EVENTS_TICKET_CANCELLATION_TEMPLATE_ID`, `EVENTS_TICKET_RECONFIRMATION_TEMPLATE_ID`, `EVENTS_TICKET_REPLACEMENT_TEMPLATE_ID` | Preserved legacy Brevo Event template IDs for historical compatibility | Preserved staging legacy Event template IDs; direct Django HTML rendering does not remove these settings |
| `TRANSACTIONAL_EMAIL_WORKER_POLL_SECONDS` | `3` | `3` |
| `TRANSACTIONAL_EMAIL_WORKER_BATCH_SIZE` | `20` | `20` |
| `TRANSACTIONAL_EMAIL_JOB_LEASE_SECONDS` | `900` | `900` |
| `DJANGO_DEBUG` (`DEBUG`) | `False` | `False` |
| `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` | Production database credentials and host | Staging database credentials and host |
| `BREVO_API_KEY`, `BREVO_SENDER_EMAIL`, `BREVO_SENDER_NAME`, `BREVO_REPLY_TO_EMAIL`, `BREVO_REPLY_TO_NAME`, `BREVO_PASSWORD_RESET_TEMPLATE_ID`, `BREVO_COMMUNITY_PASSWORD_RESET_TEMPLATE_ID`, `BREVO_MARKETING_LIST_ID`, `MARKETING_SYNC_PROVIDER`, `BREVO_MARKETING_WEBHOOK_USERNAME`, `BREVO_MARKETING_WEBHOOK_PASSWORD` | Production Brevo credentials, CRM/general and Community password-reset template IDs, approved marketing list ID, `BREVO` provider selection, and webhook Basic credentials | Staging Brevo credentials, template IDs, approved marketing list ID, `BREVO` provider selection, and webhook Basic credentials |
| `SECURE_SSL_REDIRECT` | `True` | `True` |
| `CSRF_COOKIE_SAMESITE` | `None` | `None` |
| `SESSION_COOKIE_SAMESITE` | `None` | `None` |

`ALLOWED_HOSTS` contains hostnames without schemes. CORS and CSRF variables
contain full origins including `https://`. Keep the production and staging
database and Brevo values separate; do not copy production secrets into
staging. `SECURE_PROXY_SSL_HEADER` is fixed in settings for Railway's
`X-Forwarded-Proto` header in both environments, and secure session/CSRF
cookies are enabled automatically while `DJANGO_DEBUG=False`. Railway's
`PORT` remains dynamic in both environments.

`GET /api/v1/auth/csrf/` sets the API's `csrftoken` cookie and returns the
corresponding token as `csrf_token` for cross-origin clients that cannot read
an API-origin cookie through `document.cookie`. The Angular CRM keeps that
token in memory and sends it as `X-CSRFToken`; credentialed requests still send
the API cookie. The endpoint remains safe and unauthenticated, while unsafe
endpoints retain normal Django CSRF enforcement.

For the current staging deployment, set these values on the backend Railway
service. The CRM and Community API aliases route to this Django service and
must remain host-only cookie origins; do not set either cookie Domain value.

```text
ALLOWED_HOSTS=elevate-mk-api-staging.up.railway.app,crm-api.staging.elevatemk.org,community-api.staging.elevatemk.org
# Include the exact CRM and Community frontend origins configured for staging.
CORS_ALLOWED_ORIGINS=https://<crm-staging-frontend>,https://<community-staging-frontend>
CSRF_TRUSTED_ORIGINS=https://<crm-staging-frontend>,https://<community-staging-frontend>
CRM_FRONTEND_URL=https://<crm-staging-frontend>
COMMUNITY_FRONTEND_URL=https://<community-staging-frontend>
DJANGO_DEBUG=False
SECURE_SSL_REDIRECT=True
CSRF_COOKIE_SAMESITE=None
SESSION_COOKIE_SAMESITE=None
```

`CSRF_COOKIE_SECURE` and `SESSION_COOKIE_SECURE` are derived from
`DJANGO_DEBUG` and therefore become `True` when `DJANGO_DEBUG=False`; they are
not separate variables to configure.

The Community development frontend runs at `http://localhost:4201`. For local
development, include both `http://localhost:4200` and
`http://localhost:4201` in `CORS_ALLOWED_ORIGINS` and
`CSRF_TRUSTED_ORIGINS`. The production Community frontend is
`https://community.elevatemk.org` and must be included in both Railway
variables alongside the existing CRM origin.

`No migrations to apply` is normal: it means the database already has every
migration included in the deployed code. The command still proceeds to start
Gunicorn.

Before a deployment that uses the latest notification worker code, apply
`notifications.0010_processing_started_at` after its dependency
`notifications.0009_allow_event_ticket_resource_pair` and before starting web
or worker processes. The migration is additive and nullable, so existing
notification rows remain valid. Do not enable Event delivery until the
migration has been applied and the Event acceptance/release gates are complete.

Running migrations as part of the web process is suitable while the service
has a single replica. If the service is later scaled to multiple replicas,
consider moving migrations to a dedicated pre-deploy migration step so only
one process applies schema changes before the replicas start.

## Brevo worker service

For Elevate V1, configure one Railway background-worker service, separate from
the API/web service. It should run:

```text
python manage.py process_background_jobs --watch
```

This one process services both durable queues while keeping their models,
processors, retry semantics, and lifecycle independent:

- `TransactionalEmailJob` for Community activation and verified email-change email;
- `ExternalPersonSyncJob` for Brevo marketing synchronization.

Event-owned `TransactionalEmailJob` rows remain in the same durable queue but
are excluded from ordinary and combined worker claims while
`EVENTS_NOTIFICATION_DELIVERY_ENABLED=False`. This preserves pending Event
jobs while allowing non-Event transactional and marketing work to continue.
Targeted Event processing is an explicit `--job-id` operation and is not a
worker fallback.

The existing domain-specific commands remain available for diagnostics and
manual recovery:

```text
python manage.py process_transactional_email_jobs --watch
python manage.py process_brevo_sync_jobs --watch
```

The worker shares the application code and database with the web service and
requires the active Brevo marketing settings, including `BREVO_API_KEY`,
`BREVO_MARKETING_LIST_ID`, and `MARKETING_SYNC_PROVIDER=BREVO`. Configure
`BREVO_SYNC_WORKER_POLL_SECONDS` (default `3`) and
`BREVO_SYNC_WORKER_BATCH_SIZE` (default `20`, maximum `100`) when tuning is
needed. Configure `BACKGROUND_WORKER_POLL_SECONDS` (default `3`) for the
combined worker. Configure `TRANSACTIONAL_EMAIL_WORKER_BATCH_SIZE` and
`BREVO_SYNC_WORKER_BATCH_SIZE` independently. The combined worker handles
SIGINT/SIGTERM, processes transactional jobs first in each bounded iteration,
and preserves durable job state. Mailchimp jobs are not automatically
processed.

The repository does not provision or modify Railway services automatically;
the production Railway worker service must be configured to use the combined
command above.

### Railway shared-variable guidance

For Railway environments, keep genuinely common, non-service-specific
configuration at environment scope using Railway shared variables. The API and
combined worker should reference the same shared values for database
connection references, Django environment/identity settings, common Brevo
sender and provider settings, and worker-safe queue tuning where both
processes consume the setting. Keep API-only storage, browser security,
Event-domain and web-serving settings on the API, and keep worker-only
marketing synchronization settings on the worker unless application code
requires them elsewhere. In particular, `BREVO_MARKETING_CAMPAIGNS_URL` is
used by the API Campaign Detail response and is not worker-only; retain any
existing worker copy until its effective value has been compared safely, then
remove only a verified redundant copy.

Use Railway service references for PostgreSQL values rather than copying
credentials. Do not recreate sealed variables or rotate credentials as part of
consolidation. Verify effective rendered configuration after each migration
before removing a service-scoped duplicate.

`EVENTS_NOTIFICATION_DELIVERY_ENABLED` must remain `False` until the staging
Event queue has been inspected and historical Event jobs have been cancelled
or otherwise suppressed using a history-preserving mechanism. Only then may it
be enabled for both the API and combined worker in an explicitly approved
staging change. Enabling it causes the combined worker to claim eligible Event
jobs; it is not a historical-job cleanup mechanism.
