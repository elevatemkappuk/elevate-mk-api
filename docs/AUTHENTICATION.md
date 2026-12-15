# Elevate MK Authentication
Status: Living Documentation
Last Updated: 2026-08-31

## API documentation authentication boundary

Swagger, ReDoc, and raw OpenAPI schema requests accept Django session
authentication only when protected. Mobile JWT credentials and Community
authentication are intentionally rejected for technical documentation access.
Local development is explicitly configured as open; staging requires the
dedicated technical documentation permission or active Django superuser
authority; production is disabled by default and requires an explicit secure
configuration exception. This boundary does not change CRM session, mobile
JWT, or Community authentication contracts.

## Current Authentication Architecture

### Password-login throttling (Phase 3G.1)

The CRM session login (`POST /api/v1/auth/login/`) and Mobile JWT login
(`POST /api/v1/auth/token/`) use separate, configurable DRF throttle scopes:
`crm_login` and `mobile_login`. The default application rate is 100 attempts per
hour per source address and normalized login identity; deployments may override
`CRM_LOGIN_THROTTLE_RATE` and `MOBILE_LOGIN_THROTTLE_RATE`. Generic invalid-
credential responses and existing authentication auditing are preserved.

Application throttling still requires a shared production cache or equivalent
gateway control across workers and instances. That deployment verification is a
Phase 9 release requirement.
Elevate currently separates human identity from authentication account data:

- `people.Person` is the human/person record.
- `accounts.User` is the Django authentication account.

Current identity rules:

- A `Person` may exist without a `User`.
- A `User` must have exactly one linked `Person`.
- `Person` is authoritative for the person's name.
- `User` does not store `username`, `first_name`, or `last_name`.
- `Person.record_type=COMMUNITY` and `Person.record_type=STAFF` are permanent
  identity boundaries. A Community identity is not converted into Staff and a
  Staff identity is not converted into Community.
- The same physical individual may have separate Community and Staff
  `Person`/`User` identities; the application does not automatically link or
  merge those identities.

### Phase 2.1 consumer Event authentication

The read-only `/api/v1/community/events/` boundary uses a local composition of
the existing Community session and Mobile JWT authenticators. No credential is
required for public Event access. A malformed or invalid presented bearer
credential returns an authentication failure and cannot silently become an
anonymous request. A recognized Community or CRM session combined with a
bearer credential is rejected as a conflicting identity; unrelated cookies do
not create a recognized session. CRM authentication is never treated as
consumer membership authorization.

The Community web client remains session-cookie based and does not store or use
JWTs. This client statement must not be read as a restriction on shared
Community member APIs: those APIs may accept either a Community Django session
or a valid revocation-aware Mobile JWT. CRM endpoints remain Django-session-only.

Phase 3F personal participation, My Events, QR, PDF and ticket-resend endpoints
are a narrower Community-session-only contract. They do not accept Mobile JWT
credentials in Phase 3F, do not reuse CRM routes, and derive Person ownership
from the authenticated session.

## Authentication Identifier
Current behavior:

- Email is the authentication identifier.
- `User.USERNAME_FIELD` is `email`.
- `email` is unique on the custom user model.

## Email Normalization
The repository currently normalizes auth email with `accounts.models.normalize_email_address()`:

1. Trim surrounding whitespace.
2. Apply Django's `normalize_email()` behavior.
3. Lowercase the full address.

Current implications:

- Stored user email is lowercase.
- Authentication natural-key lookup is lowercase-normalized.
- Login input is normalized before calling Django `authenticate()`.
- Superuser creation also normalizes the email used for both `User.email` and the auto-created `Person.primary_email`.

## Password Handling

Staff invitations do not store recipient passwords. New pending staff accounts
have an unusable password until the recipient accepts a valid single-use
invitation and supplies a password that passes Django validation. Existing
active accounts retain their credentials and must authenticate as the exact
invitation target before staff authority is activated.
Current behavior:

- Passwords are handled by Django's standard password system.
- `UserManager` uses `set_password()`, so raw passwords are not stored.
- The `createsuperuser` workflow uses Django's secure password prompt and password validation flow.
- The auth API never returns password fields.

## Password Recovery

Password recovery uses Django's standard stateless password-reset token generator and the Brevo transactional-email service.

- `POST /api/v1/auth/password-reset/` accepts an email address and always returns the same generic response for well-formed input
- `POST /api/v1/community/password-reset/` provides the same enumeration-resistant recovery request for eligible Community members and builds its link from backend-only `COMMUNITY_FRONTEND_URL`
- reset delivery is limited to active accounts with usable passwords; inactive and unknown accounts are not disclosed
- the reset URL is generated from backend-only `CRM_FRONTEND_URL` and has the form `/reset-password/<uid>/<token>`
- Community reset requests use `/reset-password/<uid>/<token>` on `COMMUNITY_FRONTEND_URL`; both applications reuse the shared confirmation endpoint
- `POST /api/v1/auth/password-reset/confirm/` validates the token, account status, and Django password validators before changing the password
- invalid, expired, consumed, malformed, and inactive-account links return the same controlled response
- a successful recovery writes `PASSWORD_RESET` audit history without passwords, tokens, URLs, email payloads, or provider responses
- recovery does not log the user in; existing sessions naturally fail Django's password session-hash validation after the password changes
- token expiry uses Django's `PASSWORD_RESET_TIMEOUT` setting and its framework default when not configured here
- Staff Management administrative reset requests use the same token and confirmation flow, queue a durable `ADMIN_PASSWORD_RESET` job, and bind delivery to the current registered `User.email`; the endpoint never returns a token or URL

## Transactional Email Infrastructure

The backend uses the Brevo Transactional Email API for server-to-server transactional delivery. It does not use SMTP.

- `BREVO_API_KEY`, `BREVO_SENDER_EMAIL`, and `BREVO_SENDER_NAME` are required only when an application feature sends email

Phase 3D ticket credentials use deployment-only `EVENTS_TICKET_ACTIVE_KEY_VERSION`
and base64-encoded 256-bit `EVENTS_TICKET_ACTIVE_KEY` settings, with optional
JSON `EVENTS_TICKET_PREVIOUS_KEYS` for read-old/write-new rotation. These values
must never be committed, logged, returned by diagnostics, or generated from
application runtime code. `EVENTS_NATIVE_REGISTRATION_ENABLED` and
Event notification delivery remains guarded by `EVENTS_NOTIFICATION_DELIVERY_ENABLED`,
which defaults to false.
- `BREVO_REPLY_TO_EMAIL` and `BREVO_REPLY_TO_NAME` are optional sender-reply settings
- `BREVO_PASSWORD_RESET_TEMPLATE_ID` selects the existing CRM/general password-reset template
- `BREVO_COMMUNITY_PASSWORD_RESET_TEMPLATE_ID` selects the dedicated Community password-reset template; it expects only the `reset_url` parameter
- `BREVO_MARKETING_LIST_ID` selects the explicitly approved Brevo marketing list for the manual one-Person sync command
- `MARKETING_SYNC_PROVIDER` selects the active automatic marketing provider and currently must be `BREVO`
- `BREVO_MARKETING_WEBHOOK_USERNAME` and `BREVO_MARKETING_WEBHOOK_PASSWORD` authenticate inbound Brevo marketing webhooks; they are separate from `BREVO_API_KEY` and must remain backend-only
- feature code supplies the Brevo template ID and safe parameter names; template parameters may contain sensitive values and are not logged
- verified email changes use shared `BREVO_EMAIL_CHANGE_TEMPLATE_ID` and `BREVO_EMAIL_CHANGE_SECURITY_TEMPLATE_ID` settings, effectively defaulting to templates `29` and `30`; domain-specific Staff and Community settings are temporary fallbacks when the corresponding shared setting is empty
- Brevo credentials are backend-only environment configuration and must never be committed, returned by APIs, sent to the frontend, or stored in audit metadata
- administrative Staff password-reset jobs use the configured template with only the existing `params.reset_url` field; raw tokens are generated in memory by the worker and are never persisted

The shared email-change verification template receives `first_name`,
`verification_url`, `expiry_label`, and `expires_in_minutes`; Staff additionally
receives temporary `expires_in_hours` compatibility data. The shared security
template receives `first_name`, `change_completed`, and temporary `requested_at`
compatibility data. Staff sends `change_completed=false` when the request is
initiated, while Community sends `true` after completion.

The Brevo marketing integration reuses `BREVO_API_KEY` and `BREVO_MARKETING_LIST_ID`, but is intentionally separate from `notifications.providers.brevo.BrevoTransactionalEmailProvider`. The inspection command remains read-only; the manual one-Person sync command is the only current marketing mutation path and does not print credentials or raw provider responses.

## Account Activation
Current behavior:

- `User.is_active` defaults to `True`.
- Login rejects inactive users.
- Inactive login failures use the same generic error as other credential failures.

Community Join creates a durable invitation and transactional-email job for an
eligible Person without a User. Delivery is performed by the transactional
worker, which issues and hashes a token only immediately before sending. Raw
activation tokens, full activation URLs, passwords, and marketing consent data
are not stored in invitation/job records. The activation email is transactional
and independent of EMAIL marketing opt-in state. Provider-accepted or
process-crash delivery outcomes are represented as delivery-uncertain rather
than blindly token-rotated.

Community activation redemption is implemented at
`POST /api/v1/community/activate/<invitation_uuid>/<token>/`. It uses the
existing CSRF-protected, credentialed Django session architecture and creates
the User only after atomically revalidating the invitation, Person, Membership,
email consistency, and account state. Successful redemption logs the new
member into a normal HttpOnly session. `GET /api/v1/community/me/` exposes only
the minimal Community-safe current-user representation and requires an ACTIVE
Membership. Community member endpoints accept either a versioned Django session
or a mobile JWT whose account generation and device session remain valid. Django
session requests continue to receive DRF CSRF enforcement for unsafe methods;
JWT requests use bearer-token authentication instead. Community Users are not
assigned staff roles and do not gain CRM authorization. Community
authorization also rejects protected Django technical-account flags and
conflicting active CRM Staff roles. Activation attempts use the dedicated
`COMMUNITY_ACTIVATION_THROTTLE_RATE` setting, defaulting to `10/hour`.

The combined `process_background_jobs --watch` worker claims pending
activation jobs using database locks and a configurable lease. It issues the
activation token only at delivery time, refreshes the configured usable expiry
from that issuance, and never logs or persists the raw token or URL. Stale
processing and generic provider failures become terminal
`DELIVERY_UNCERTAIN`; only definitive pre-acceptance failures are retried. The
same worker also processes durable Brevo marketing synchronization jobs.

## Session Authentication
Elevate's current first-party web authentication strategy is Django server-side sessions/cookies rather than JWT.

Why this is the current choice:

- it fits first-party applications
- the server controls revocation
- the browser credential is an HttpOnly session cookie managed by Django
- it uses native Django authentication/session integration
- it avoids unnecessary access/refresh token lifecycle complexity in the current implementation

This does not prevent additional authentication mechanisms later if future clients justify them. Any future mechanism can still keep the same `Person` versus `User` domain distinction.

Current product direction recorded in the codebase:

- Elevate applications are intended to maintain independent login sessions in the current implementation
- shared-login SSO is not currently implemented
- some bootstrap or technical human accounts may still require a linked `Person`, and those can use `record_type=TECHNICAL`
- `Person.record_type` does not replace authentication, but it is an
  authoritative domain boundary for Community and Staff authorization.

## Session Isolation Strategy
Architectural decision:

- Elevate applications are intended to maintain independent login sessions
- logging into one Elevate application should not intentionally create a shared-login or SSO session for another application
- Django Admin is a technical administration interface, not part of the Elevate Staff CRM authentication experience
- the authentication architecture should not rely on a shared parent-domain session cookie

Current implication:

- Staff CRM authentication and Django Admin authentication should be treated as separate browser-session concerns unless a future explicit SSO design changes that decision

## Cookie Domain Strategy
Architectural decision:

- Django session cookies should remain host-scoped
- do not broaden cookie scope to a parent domain merely to share login state across Elevate subdomains

Examples of what this architecture intentionally avoids:

- `SESSION_COOKIE_DOMAIN = ".elevatemk.org"`
- `SESSION_COOKIE_DOMAIN = ".staging.elevatemk.org"`

Why this matters:

- a parent-domain cookie can make the same session credential available to multiple Elevate subdomains
- that would undermine the intended independent-session behavior between separate applications and technical interfaces
- this repository does not currently document any explicit SSO requirement that would justify that tradeoff

## CSRF Bootstrap Endpoint
Current bootstrap endpoint:

- `GET /api/v1/auth/csrf/`

Current bootstrap flow:

1. The client calls `GET /api/v1/auth/csrf/`.
2. Django issues the `csrftoken` cookie.
3. The client reads the cookie value.
4. The client sends that value back in the `X-CSRFToken` header on unsafe requests such as login and logout.
5. Login can then succeed and establish the normal Django `sessionid` cookie.

This endpoint is public, does not create a login session, and does not authenticate the caller.

## How Login Works
Current login endpoint:

- `POST /api/v1/auth/login/`

Current login flow:

1. The client first obtains a `csrftoken` cookie from `GET /api/v1/auth/csrf/`.
2. The request sends `email` and `password` plus `X-CSRFToken`.
3. `LoginSerializer` normalizes the email.
4. Django `authenticate()` checks the credentials against the custom `User`.
5. Invalid credentials and inactive accounts are rejected with the same generic error.
6. On success, `LoginView` calls Django `login(request, user)`.
7. Django persists the authenticated user ID in the server-side session and returns a session cookie to the client.
8. A successful login writes an append-only `AuditEvent` with action `LOGIN_SUCCEEDED`.

Failed-authentication audit behavior:

- rejected credential attempts that actually reach `authenticate()` write `LOGIN_FAILED`
- malformed login requests that fail serializer or parsing validation before an authentication attempt are not treated as `LOGIN_FAILED`
- failed-login audit stores no password, no attempted email, no session identifier, and no CSRF/token data

Request-flow diagram:
```text
Client
  -> GET /api/v1/auth/csrf/
Server
  -> set csrftoken cookie
Client
  -> POST /api/v1/auth/login/ {email, password}
Server
  -> validate X-CSRFToken against csrftoken cookie
  -> normalize email
  -> authenticate against accounts.User
  -> login(request, user)
  -> create/update server-side session
  -> send authenticated session cookie
Client
  -> stores session cookie for later requests
```

## Session Cookie Behavior
Current implementation relies on Django's normal session framework:

- authenticated state is represented server-side
- the client sends the session cookie on later requests
- Django loads the session before view code runs
- `sessionid` remains HttpOnly and browser-managed
- the frontend must not read or manually manage `sessionid`

The anonymous Community join POST is also CSRF-protected. A Community client must
call `GET /api/v1/auth/csrf/` and send the returned Django CSRF token in the
`X-CSRFToken` header when posting to `/api/v1/community/join/`. The endpoint does
not create or establish a login session.
- the CSRF bootstrap flow relies on `csrftoken` remaining JavaScript-readable so the frontend can send `X-CSRFToken`
- Django session cookies are intended to remain host-scoped unless a future explicit SSO requirement changes that direction

This repository does not currently introduce a custom cookie format or token layer on top of Django sessions.

## Local Browser Development
Current local development assumption:

- Angular Staff CRM origin: `http://localhost:4200`
- Django API origin: `http://localhost:8000`

Current local browser configuration:

- CORS allows exactly `http://localhost:4200`
- credentialed cross-origin requests are enabled
- `CSRF_TRUSTED_ORIGINS` includes `http://localhost:4200`
- the frontend should call `GET /api/v1/auth/csrf/` first, then send the `csrftoken` value back in `X-CSRFToken`
- `sessionid` remains HttpOnly/browser-managed and is not exposed to JavaScript

Current local-development artifact:

- because Django Admin and the API may be served from the same Django host during development, logging into Django Admin on `localhost` can result in the browser reusing the same Django session for API requests on `localhost`

Important clarification:

- this is a local host-sharing artifact
- it is not, by itself, evidence of a Django security failure
- it does not match Elevate MK's intended independent-session application architecture

Practical isolated local testing convention:

- CRM/API flow: `localhost`
- Django technical admin: `http://127.0.0.1:8000/admin/`

Why that convention works:

- browsers treat `localhost` and `127.0.0.1` as different cookie hosts
- a session created for `127.0.0.1` is not automatically reused for `localhost`

Important development rule:

- do not mix `localhost` and `127.0.0.1` across frontend and backend URLs during a session-authenticated browser flow

Why that matters:

- CORS origin matching is exact
- CSRF trusted-origin matching is exact
- cookies and browser-origin behavior become harder to reason about if one side uses `localhost` and the other uses `127.0.0.1`

## Cross-Origin CRM/API Browser Flow
Architectural decision:

- separate CRM and API hostnames are compatible with Django session authentication
- cross-origin does not imply a shared cookie across all subdomains

Expected browser configuration for a CRM frontend talking to a separate API host:

- the exact CRM origin must be allowed by CORS
- credentialed CORS must be enabled
- the CRM origin must be included in `CSRF_TRUSTED_ORIGINS`
- the browser sends the API host's session cookie back to that API host
- the `csrftoken` and `X-CSRFToken` flow remains required for unsafe requests

This is different from parent-domain cookie sharing:

- the session cookie remains scoped to the API host
- the frontend can make credentialed requests to that API host
- the browser does not thereby expose the same session cookie to every Elevate subdomain

## Illustrative Staging Topology
Illustrative, not contractual:

- CRM frontend: `https://crm.staging.elevatemk.org`
- API: `https://api.staging.elevatemk.org`
- Django technical admin: `https://django-admin.staging.elevatemk.org`

Architecture principle for that topology:

- these are separate hostnames
- with host-scoped cookies, a session created for the Django Admin host is not automatically shared with the API host
- the CRM frontend would still need the expected CORS and CSRF configuration to talk to the API host

Status note:

- the exact final staging DNS, proxy, and TLS details are not yet documented here as contractual deployment configuration

## Production Principle
Architectural decision:

- the Staff CRM frontend and Django technical admin should remain independently addressable
- API authentication cookies should be scoped to the API host
- technical Django Admin authentication should not intentionally grant Staff CRM access
- Staff CRM operational authorization remains based on `StaffRole` and `StaffRoleAssignment`, not Django `is_staff` or `is_superuser`

Operational implication:

- staging and production isolation should be achieved through hostname and cookie-scope configuration
- do not introduce custom session middleware solely to solve the localhost same-host development artifact

## How Authenticated Requests Become `request.user`
Current request path:

1. The client sends the session cookie.
2. `SessionMiddleware` loads the session.
3. `AuthenticationMiddleware` resolves the logged-in user.
4. DRF session authentication uses that session-backed identity.
5. Protected API views receive an authenticated `request.user`.

Request-flow diagram:
```text
Client
  -> GET /api/v1/auth/me/ with session cookie
Django middleware
  -> load session
  -> resolve authenticated user
DRF session authentication
  -> attach authenticated request.user
View
  -> return current user/person summary plus active staff role codes
```

## Logout and Session Invalidation
Current logout endpoint:

- `POST /api/v1/auth/logout/`

Current logout flow:

1. An authenticated client sends the logout request.
2. `LogoutView` accepts only the Django CRM session authentication class; mobile JWT logout remains exclusively on `TokenLogoutView`.
3. While the authenticated actor is still available, `LogoutView` writes an append-only `AuditEvent` with action `LOGOUT`.
4. `LogoutView` then calls Django `logout(request)`.
5. Django clears the authenticated session state.
6. Subsequent protected requests from that client are anonymous unless a new login occurs.

Request-flow diagram:
```text
Client
  -> POST /api/v1/auth/logout/ with session cookie
Server
  -> write LOGOUT audit event
  -> logout(request)
  -> clear authenticated session state
Client
  -> later protected request is anonymous
```

## Authentication Audit Capture
Current auth audit scope:

- `LOGIN_SUCCEEDED`
- `LOGIN_FAILED`
- `LOGOUT`

Current design rules:

- audit capture is append-only and stored in `audit.AuditEvent`
- `LOGIN_SUCCEEDED` and `LOGOUT` use the authenticated `User` as `actor_user`
- `LOGIN_FAILED` keeps `actor_user = null`, `entity_type = Authentication`, and `entity_id = null`
- no password, password hash, session key, session cookie, CSRF token, or authorization header is stored
- initial failed-login capture also does not retain the attempted email
- the schema supports optional `request_id` and `ip_address`, but current auth integration leaves them null until explicit trusted infrastructure and retention policy are defined

Operational note:

- this audit capture begins when the feature is deployed
- no historical login or logout events are reconstructed retroactively

## CSRF Protection
Current behavior:

- `CsrfViewMiddleware` is enabled globally.
- `GET /api/v1/auth/csrf/` uses Django's normal CSRF cookie issuance behavior.
- `LoginView` and `LogoutView` are explicitly decorated with `csrf_protect`.
- The API uses cookie/session authentication, so CSRF protection is required for state-changing requests.
- The OpenAPI/Swagger documentation does not bypass CSRF or change runtime authentication behavior.
- Swagger UI documents the session-authenticated endpoints, but browser-based testing against login/logout still needs a valid CSRF bootstrap request and matching `X-CSRFToken` header.

Why CSRF matters here:

- browsers automatically attach cookies
- without CSRF protection, a third-party site could potentially trigger unintended authenticated POST requests from a victim browser

Current implementation does not disable CSRF globally. Staff CRM resources remain
session-authenticated; mobile JWT authentication is limited to the documented
mobile and Community member endpoints.

## Anonymous 401 Behavior
Current protected API behavior:

- unauthenticated access to protected endpoints returns `401 Unauthorized`

Implementation note:

- the project uses a small DRF `SessionAuthentication` subclass that returns an authentication header so DRF responds with `401` instead of its default session-auth `403` for anonymous protected requests

## Superuser Creation Workflow
Current command behavior:

- `python manage.py createsuperuser` is overridden by the `accounts` app
- It asks for:
  - email
  - person first name
  - person last name
  - password and password confirmation

Current creation flow:

1. Collect email and person name fields.
2. Validate the password using Django's normal password validation flow.
3. Pass the data into `UserManager.create_superuser()`.
4. The manager auto-creates a linked `Person`.
5. `Person.primary_email` is set from the normalized auth email.
6. The `User` is created with `is_staff=True` and `is_superuser=True`.

This preserves the invariant that a human `User` always has a linked `Person`.

## Authentication vs Authorization
Current meaning of Django flags:

- `is_staff`: Django admin/framework access concept
- `is_superuser`: Django global framework permission bypass concept

These are not yet Elevate operational authorization rules.

Why the distinction matters:

- authentication answers who the user is
- authorization answers what the user is allowed to do in the application

Current `/api/v1/auth/me/` behavior:

- remains an identity/authentication endpoint for any authenticated user
- includes `staff_roles` so the client can see the authenticated user's active operational staff role codes
- does not become a staff-only endpoint
- does not use Django `is_staff` or `is_superuser` as Elevate operational authorization

## Implemented Authorization Boundary

Staff CRM authorization is implemented separately from authentication.

- Elevate operational authorization is based on active `StaffRoleAssignment`
  rows linked to active canonical `StaffRole` definitions.
- The current operational CRM roles are `CRM_ADMIN`, `CRM_MANAGER`, and
  `CRM_VIEWER`.
- `GET /api/v1/staff/access/me/` is admitted only through a Django CRM session
  and an active operational CRM role; mobile JWT authentication is not accepted
  for that endpoint.
- The effective-access response is intentionally limited to the
  exact `capability_codes` and `policy_version` fields. Its CRM capability
  disclosure allowlist is currently empty.

Evidence status: the authorization boundary and effective-access route contract are
source-inspected. The focused API suite passed 34/34 against isolated
PostgreSQL database `test_elevate_gdpr_phase1a4a_20261124`; `manage.py check`
passed; `makemigrations --check --dry-run` reported `No changes detected`;
`migrate --plan` reported no planned migration operations; and `git diff --check`
was clean. No schema or migration files changed or were applied. Broader
runtime, deployment, CRM, and cross-repository behavior remain unverified.

## Audit provenance

Implemented and locally verified in the isolated audit-provenance tests. HTTP audit
provenance is generated server-side by the audit
middleware; caller-supplied request identifiers and IP values cannot replace
the trusted request context. Background, system, migration, and legacy events
retain explicit provenance classifications. This does not change login,
session, JWT, credential, or authentication-revocation contracts.

## Staff Management V1 — Authentication boundary

See [STAFF_MANAGEMENT.md](STAFF_MANAGEMENT.md) for the full Staff Management
contract. The authorization foundation does not change Django session creation, mobile JWT
handling, password recovery, credential invalidation, or the authentication
API. It establishes the backend Staff Management authorization boundary and
reuses current authenticated User state at the authorization point.

Eligible active Django Superusers with a non-archived linked Person may pass
the Staff Management boundary without receiving a CRM role. `is_staff` alone,
inactive accounts, revoked roles and missing Person linkage do not qualify.
This exception does not create general CRM access or alter existing session
semantics. Later account lifecycle work must integrate session invalidation
and account-state transitions explicitly.

Role replacement and revocation increment the affected User's
`crm_session_version` within the role mutation transaction. This invalidates
obsolete CRM sessions without revoking unrelated global account, Community or
Mobile authentication. The new role is evaluated only after the transaction
commits.

The feature reuses Django CRM sessions, `auth_version`,
`crm_session_version`, Django password validation, existing password-reset
tokens and transactional email jobs. Existing active Users retain their
credentials when accepting staff access. Login-email changes require
authentication with the existing account and verification at the new address;
`User.email` remains independent from `Person.primary_email`.

The shared account-security boundary centralizes normalized login-email
comparison, cryptographically random in-memory verification tokens, constant-
time digest comparison, and cross-domain invalidation of incompatible pending
email-change requests. It does not expose Community or Mobile self-service
email-change initiation in the current contract.

Account disablement, password reset, email change and exceptional recovery must
invalidate the appropriate sessions and outstanding tokens. The lifecycle foundation now
provides internal account disablement/enablement foundations: disablement
retains role history while revoking global and CRM credentials, and enablement
requires a disabled lifecycle state plus fresh authentication. Enablement does
not resurrect invalidated sessions, revoked staff assignments or suspended
privacy grants. Runtime verification remains deferred.

Privacy capability evaluation also requires an active `User` in the `ACTIVE`
account lifecycle state. Disabled and pending-activation accounts, archived
Persons, and ordinary identities without an active CRM Staff role receive no
ordinary privacy permissions. The audited superuser privacy bypass requires an
active, non-archived linked Person and an active account; it does not change
session or credential semantics.

Former Staff reactivation does not reset passwords or change login emails. It
requires an already activated eligible account and invalidates the CRM session
version so fresh authentication is required. Pending-activation and globally
disabled accounts cannot use immediate reactivation.

### Phase 3F.7 implementation checkpoint

The Community participation read route explicitly configures
`CommunitySessionAuthentication`; it accepts the Community session boundary
only and rejects CRM sessions and Mobile JWTs. It derives the eligible Person
from that authenticated session and applies the existing authentication version
and account-state checks. Consumer Event discovery retains its existing
authentication contract and is not broadened by the personal route.

### Phase 3F.8 mutation checkpoint

Community participation POST commands use the same Community Django-session
authentication class and therefore retain session authentication-version
validation and Django CSRF enforcement. Mobile JWT and CRM-session requests are
not accepted by the mutation boundary.

### Phase 3F.9 My Events checkpoint

The My Events GET route uses the same explicit Community Django-session
authentication boundary as personal participation reads and mutations. Its
pagination and category query parameters do not alter authentication or owner
resolution, and response caching remains private and no-store.
