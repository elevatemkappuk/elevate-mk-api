# API Testing and Performance

This is the authoritative living guide for Elevate MK API test execution,
fixtures, isolation, performance, troubleshooting, and CI conventions. The
workspace and API `AGENTS.md` files establish policy and authority boundaries;
this guide records the operational details without changing application or
production security settings.

Tests should be created and maintained alongside implementation. Execute only
the tests and checks authorized for the current task. Use disposable isolated
test databases; operational databases and live provider calls are excluded.
Record acceptance evidence with the exact command, database isolation, counts,
duration, failures, skips and limitations. Keep implementation completion,
focused verification, local regression verification and GitHub CI verification
as separate statuses.

## Phase 3G.1 hardening evidence — 2026-12-15

The complete backend suite was run against a fresh disposable PostgreSQL
database, never against the ordinary development database. The final run
discovered and passed all 2,215 tests. The three notification-preview tests
were corrected to use the repository-owned preview workspace with explicit
per-test generated-file cleanup; this avoids a Windows sandbox restriction on
newly created temporary directories without weakening their assertions. The
preview command generated all 16 previews successfully during the focused and
full-suite runs.

Focused authorization, Event lifecycle, eligibility-impact, ticket,
Membership, concurrency, speaker-media and login-throttling groups passed after
fixture and isolation corrections. Runtime PostgreSQL concurrency coverage was
executed within the suite; external S3, Brevo and worker calls remained mocked
or unavailable by design.

The independent OWASP review confirmed the login-throttling wiring and found no
additional code-level blocker. Shared-cache enforcement across the deployed
topology, HSTS headers, provider and worker behavior, and full Phase 9
deployment verification remain outstanding. AUTH-001 remains an approved
Accepted Risk; Django Admin behavior was not changed.

### Phase 3G.1 deployment acceptance requirements

These controls are separate from the application-code acceptance above and
were not changed or exercised against staging or production:

- Configure a shared cache, or an equivalent centrally enforced store, for the
  `crm_login` and `mobile_login` throttle scopes across all workers and
  instances.
- Verify gateway or platform-level request protection, including distributed
  abuse controls and any account-level credential-stuffing protection required
  by the deployment threat model.
- Configure and verify production HSTS at the TLS-terminating deployment
  boundary, including the approved host and preload policy where applicable.
- Verify the notification worker, Brevo credentials/templates, provider
  responses, retry behavior and queue ownership in a non-production
  environment before release. No live provider delivery was performed here.

## Phase 3G.4 cross-application acceptance — 2026-12-15

Cross-application source review confirmed that Community personal Event routes
use Event `public_id` UUIDs, CRM staff routes retain their existing contracts,
and both Angular clients use credentialed session requests with CSRF handling.
The API login throttle scopes are consumed by the existing CRM and Community
authentication services; runtime throttle distribution is still a deployment
requirement because the repository does not configure a shared cache backend.

The Community external-navigation finding was corrected in the frontend by
allowing only HTTPS targets for Event resources, profile LinkedIn links, and
directory LinkedIn links. Community validation after the correction passed 41
files and 267 tests, application/specification TypeScript checks, and the
production build. CRM Phase 3G.2 evidence remains 160 files and 1,206 tests,
with TypeScript and production build passing. API Phase 3G.1 evidence remains
2,215 PostgreSQL-backed tests passed. These are repository-level results;
staging/browser acceptance and provider delivery remain separate.

Dependency evidence: CRM and Community `npm audit` reported zero known
vulnerabilities. An API dependency vulnerability scan was not executed because
no approved scanner (`pip-audit`, `safety`, `osv-scanner`, or `trivy`) is
installed; API dependency status is therefore **Unverified**, not clean.

Release blockers and operational prerequisites remain: shared/distributed
throttle storage, gateway abuse protection, production HSTS at the TLS
boundary, a configured notification worker, Brevo credentials/templates and
provider verification, explicit Event feature-flag approval, ReportLab and
API-owned branding asset verification, and authenticated staging/browser
acceptance across CRM and Community. AUTH-001 remains an approved Accepted
Risk and Django Admin remains unchanged and fully capable.

## Automatic test infrastructure

`config/settings.py` sets `TEST_RUNNER` to
`config.test_runner.ElevateTestRunner`, so the ordinary `manage.py test`
command automatically uses the project runner. It:

- applies the fast password hasher only inside automated test execution,
  including spawned workers, and restores the configured hashers afterward;
- keeps fresh databases migration-authoritative;
- repairs only verified reused serial `--keepdb` databases to the canonical
  roles, privacy capabilities, role defaults, governance baseline, and
  reference taxonomies;
- avoids unnecessary seed writes for database-free suites; and
- rejects `--keepdb` with parallel workers because reused worker clones cannot
  be repaired safely.

Production, development, and deployment password-hashing settings are not
changed. The production-hasher compatibility canary explicitly verifies that
production-equivalent encoding and checking remain usable.

## Test design and fixture standards

Agents modifying tests must:

- reuse canonical fixtures and `config.test_utils.test_actor()` when a role
  mutation requires an attributable authorized actor;
- preserve actor attribution, production authorization boundaries, deterministic
  test isolation, and positive and negative authorization coverage;
- prefer `setUpTestData()` for reusable class-level fixtures;
- use `SimpleTestCase` for database-independent tests, `TestCase` for ordinary
  database-backed tests, and `TransactionTestCase` only for real transaction,
  commit, rollback, locking, concurrency, or migration behavior;
- avoid repeated user, Person, role, capability, schema, and other expensive
  setup; mock external services; and avoid unnecessary sleeps and retries; and
- investigate unusually expensive tests rather than weakening assertions,
  security coverage, migration verification, or isolation.

Tests specifically verifying production password hashing must explicitly use
production-equivalent hashing configuration. Test-only speed settings must not
leak into application or deployment settings.

## General test reliability standards

These requirements apply to every test, in addition to the API-specific fixture
and database rules above:

- Verify meaningful behavior, including negative authorization and security
  outcomes where applicable. Each test must establish and clean up its own
  required state; do not depend on execution order or shared mutable state.
- Substitute external services with controlled test doubles. Prefer explicit
  dependency boundaries over fragile global patches when shared state or import
  caching could make the test and subject use different dependency instances.
  Restore patched globals and mocks in guaranteed cleanup.
- Coordinate asynchronous, concurrent and transactional behavior using
  explicit synchronization and deterministic fixtures. Avoid arbitrary sleeps,
  fixed polling/retry loops and timing assumptions. Assert cancellation,
  rollback and stale-work outcomes when those behaviors are under test.
- Expected failures must be consumed and asserted through the intended error
  path. Unexpected asynchronous errors are test failures. Do not suppress
  genuine errors or weaken, remove or skip meaningful assertions to obtain a
  passing result.
- Use the committed `.python-version` as the Python runtime authority and
  `requirements.txt` as the dependency declaration. There is no Python
  dependency lockfile in this repository; do not describe the requirements
  manifest as a fully locked environment. Use the workflow's reproducible
  install procedure, and record material OS/runtime differences instead of
  claiming equivalence without evidence.
- Preserve meaningful regression coverage for authentication and credential
  separation, session/token revocation, authorization and capabilities,
  privacy/GDPR, staff governance, protected media, database constraints, audit
  integrity and transactional behavior. Use synthetic test credentials and
  controlled external-service substitutes; automated tests must not contact
  live providers, send real email or expose live secrets.

## Database and migration regression standards

- Run automated database tests only against disposable, isolated test
  databases. Never point Django's test runner at staging, production, or a
  persistent manual-UAT database.
- Fresh test schemas are initialized from the committed migrations. Migration
  tests must verify dependency ordering, catalogue evolution, and historical
  behavior using the migration executor's historical app registry where
  relevant; do not query current models to stand in for historical schema state.
- Keep data from later migrations out of historical assertions. Restore the
  schema and required data state during cleanup. Preserve historical migration
  invariants and baseline-policy immutability; never rewrite a previously
  deployed migration to make a test pass or change expected historical counts
  without first establishing the correct migration state.
- Choose `SimpleTestCase`, `TestCase`, and `TransactionTestCase` according to
  actual database, transaction, locking, concurrency and migration needs. Keep
  parallel testing enabled where supported; diagnose serial/parallel failures
  rather than disabling parallelism to hide isolation or traceback problems.

## Canonical local commands

Run commands from the API repository with the project virtual environment:

```powershell
# Individual test, class, application, or affected groups
.\.venv\Scripts\python.exe manage.py test people.tests.PersonOverviewApiTests.test_name
.\.venv\Scripts\python.exe manage.py test people.tests.PersonOverviewApiTests
.\.venv\Scripts\python.exe manage.py test people
.\.venv\Scripts\python.exe manage.py test people staff_access audit

# Complete acceptance: fresh isolated PostgreSQL database, serial
$env:DB_NAME = 'elevate_gdpr_full_<date>'; .\.venv\Scripts\python.exe manage.py test --noinput --timing --durations 25 -v 1

# Explicit serial reuse after migration and canonical-seed verification
$env:DB_NAME = '<dedicated-isolated-regression-db>'; .\.venv\Scripts\python.exe manage.py test --keepdb --noinput -v 1

# Migration drift and migration-plan checks
.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run --noinput
.\.venv\Scripts\python.exe manage.py migrate --plan
```

The fresh-database workflow is the default for complete acceptance. `--keepdb`
is explicitly opt-in and serial-only; verify migration and capability-seed
consistency before reuse. Never target the operational database, the
persistent manual UAT database, or the stale `test_elevate` database.

## CI workflow

The supported Linux full-suite command is:

```bash
python manage.py test --parallel 4 --noinput -v 1
```

The full workflow collects Django static assets before starting the suite and
installs the pinned `tblib` dependency so worker tracebacks remain serializable
when a parallel test fails.

It is implemented by `.github/workflows/full-backend-tests.yml`, which uses
PostgreSQL and the repository's automatic test runner. The faster
[`backend-validation.yml`](../.github/workflows/backend-validation.yml) workflow
performs system, migration, OpenAPI, and selected contract checks; it does not
replace the full backend suite. The full workflow is
[`full-backend-tests.yml`](../.github/workflows/full-backend-tests.yml).

Keep the supported Linux parallel suite enabled. When serial and parallel
results differ, reproduce the affected tests in the relevant mode and inspect
the original worker failure; a secondary worker traceback-serialization error
may obscure it. Do not permanently turn off parallel execution to conceal
isolation or reporting defects. The Windows `WinError 5` limitation recorded
below is environment-specific and does not establish Linux behavior.

For authorized regression verification, proceed from focused tests to related
groups and then the complete relevant API suite. Repeat tests based on risk,
especially for concurrency, migration, isolation or previously nondeterministic
failures; do not repeat the complete suite without a reason. Run applicable
Django checks, migration drift checks and schema validation alongside tests.
These local levels do not substitute for the GitHub Actions checks required for
CI acceptance.

`Backend validation` runs on pull requests and pushes targeting `staging` and
`master`; it checks Django configuration, migration drift, OpenAPI and selected
contract tests. `Full backend tests` runs on pull requests targeting `master`
or by manual dispatch and executes the full suite with four parallel workers on
Linux/PostgreSQL. See [docs/DEPLOYMENT.md](DEPLOYMENT.md) and the linked
workflow files for their exact triggers and commands. For a `master` promotion,
verify both relevant workflows; the faster validation workflow is not full-suite
evidence. Record focused, related, complete-local-suite and GitHub workflow
results separately, against the commit each actually tested. Never claim CI
acceptance from a local pass or from an unrun workflow. Test execution,
migrations, scanners, operational data access and other restricted actions
remain subject to their separate approvals.

## Current hardening evidence

### Final current-source validation reconciliation

The H7 supplied final-hardening evidence records the current API validation as
**1,812 passed, 0 failed, 0 errors, 0 skipped**. This is stakeholder-supplied
acceptance evidence for the current source scope; it was not rerun during the
documentation-only H7 reconciliation. TypeScript,
build, and diff validation also passed for the reviewed changes. This establishes
successful supplied validation for the recorded source scope; it does not verify
operational migration application, live runtime authorization, browser behavior,
or deployment.

The earlier **1,735/1,735** result remains historical evidence for its tested
source scope and is not the current baseline.

The supplied cross-repository total is **2,697 passed** (API 1,812 plus CRM
885), with zero reported failures, errors, or skips. This aggregate is a
reporting summary, not a replacement for repository-specific commands or CI
evidence.

The earlier 1,721-test result with 1 failure and 4 errors is retained in the
Events evidence record as superseded historical evidence.

**Historical CI regression remediation — 2026-12-03:** The migration catalogue assertion
now scopes its seven-row check to the historical GDPR capability subset
(six foundation capabilities plus `LEGAL_HOLD_ADMIN`), rather than counting
the current shared catalogue after Events capability migration `0013`. A fresh
isolated PostgreSQL test database run passed **1,624/1,624 tests** serially on
local Windows/Python 3.14.0/Django 6.1 in **190.822 seconds** (database setup
9.085 seconds, teardown 4.384 seconds, total run 205.211 seconds). The exact
CI command `python manage.py test --parallel 4 --noinput -v 1` was attempted
locally but Windows worker-pipe initialization failed with `WinError 5` before
test execution. This is a host limitation, not CI-equivalent parallel evidence;
the workflow's Linux/Python 3.13.18/ PostgreSQL 16 parallel run remains to be
verified by GitHub Actions. `makemigrations --check --dry-run --noinput`
reported no model drift; a local development database may still show an
unapplied migration in `migrate --plan` and must not be used as CI evidence.
`spectacular --validate` exited successfully but reported the
remaining non-collision schema warnings and graceful-fallback errors. The
reported staticfiles-directory warning was not reproduced: local
`manage.py check` reported no issues and no `STATICFILES_DIRS` setting is
configured. The parallel traceback serialization dependency is now declared
in `requirements.txt`; the full workflow installs it before the four-worker
run.

The **1,624/1,624** result is historical and predates the current API commits
`738c374` and `47eb1ea`; it is not a current H1-H4 acceptance count. The current
taxonomy/parser tests are present in source but have not been executed, and no
post-commit full-suite, Django check, migration-drift check, or OpenAPI validation
result is recorded.

Historical cross-repository acceptance snapshot (the API count is superseded
by the 1,624-test run above): the API discovered 1,560 tests and passed
1,560/1,560, including PostgreSQL concurrency coverage after correcting
test-only role fixture metadata. Community verification passed 208/208 tests,
CRM verification passed 522/522 tests, and Mobile unit verification passed
22/22 tests. The
Mobile end-to-end check remains unexecuted because
the Playwright browser binary is unavailable and dependency installation is
outside the approved scope. API OpenAPI schema generation emits existing
warnings/errors during tests; these do not cause test failures but remain a
release-readiness limitation.

## Performance evidence and troubleshooting

An earlier fresh serial run (superseded by the 1,624-test run above) passed
**1,474/1,474** tests in **151.026 seconds**;
database setup took **5.141 seconds**, teardown took **3.453 seconds**, and
total elapsed time was **160.381 seconds**. Discovery found 1,474 tests in
0.682 seconds. A representative 175-test group improved from 437.304 seconds
to 11.889 seconds after test-only password-hasher optimization. The earlier
unrestricted run that ended after 1,117 tests in 3,050.129 seconds with 82
errors is historical interrupted evidence, not a current result.

Local Windows multiprocessing is unavailable in the current environment
because worker process-pipe creation fails with `WinError 5`; use serial local
execution. Linux CI remains the supported `--parallel 4` configuration.
The 27-test PostgreSQL governance transaction class is an expected hotspot
because it deliberately preserves commit, rollback, locking, and concurrency
behavior. Do not remove assertions, skip security or migration tests, reuse
prohibited databases, or add arbitrary sleeps to reduce runtime.
