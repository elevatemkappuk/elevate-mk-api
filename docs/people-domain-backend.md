# People Domain: Backend Guide

Last updated: 2026-09-02

## Purpose and Boundaries

`people.Person` is the canonical person record for Elevate MK CRM. The CRM People API exposes only `BUSINESS` Persons. `TECHNICAL` Persons are outside this domain and resolve as `404`, including when the caller has a CRM role.

This guide describes implemented backend behavior. Endpoint-level request and response detail remains in [API.md](API.md); staff authorization rules remain in [AUTHORIZATION.md](AUTHORIZATION.md).

Related guides:

- [CRM implementation guide](../../elevate-mk-crm/docs/people-domain-frontend.md)
- [staff business guide](../../elevate-mk-crm/docs/people-domain-business-guide.md)
- [Historical Imports backend guide](historical-imports-backend.md)

Current cardinality:

```text
Person
|- 0..1 User
|- 0..1 Membership
|- 0..1 ProfessionalProfile
|- 0..* PersonSkill -> Skill
|- 0..* PersonInterest -> Interest
|- 0..* PersonTag -> Tag
|- 0..* InternalNote
|- 0..* AuditEvent
`- 0..* EventParticipation -> Event
```

## Authoritative Model

`Person` uses Django's primary key and owns the following person data:

- Required: `first_name`, `last_name`.
- Optional: `primary_email`, `mobile`, `location`, `age_range`, `gender`, and `archived_at`.
- Managed timestamps: `created_at` and `updated_at`.
- Classification: `record_type`, either `BUSINESS` (the default CRM domain) or `TECHNICAL`.

`primary_email` is intentionally not unique on `Person`. It is a CRM contact value, not an authentication identifier. `age_range` and `gender` use the canonical model vocabularies; import adapters may normalize supported source spellings before writing the canonical value.

Maintainership-relevant constraints include the Person ordering by last name, first name, and id; the User/Person and Membership/Person one-to-one constraints; and the database uniqueness constraints on taxonomy names/slugs and their Person assignment join models. `PersonTag` uses one assignment row per Person/Tag and retains lifecycle data instead of creating a replacement record on reactivation.

The canonical demographic values are `UNDER_25`, `25_29`, `30_34`, `35_39`, `40_45`, and `OVER_45` for age range; and `MALE`, `FEMALE`, `NON_BINARY`, `TRANSGENDER`, and `OTHER` for gender. Frontend labels and supported source normalization must continue to map to these values, not create competing vocabularies.

Person is not hard-deleted through the CRM API. Archive and restore are lifecycle operations on `archived_at`; archive does not change the Person's membership, profile, classifications, User, notes, or other relationships.

## Related Domains

The Person record is the root for several domains. They have distinct ownership and lifecycle rules:

| Domain | Relationship to Person | Current meaning |
| --- | --- | --- |
| Custom User | zero or one User per Person; every human User has exactly one Person | Authentication identity. User email is unique and case-normalized; names remain on Person. |
| Membership | zero or one | A Person is a Contact without membership, an Active Member with `ACTIVE`, or a Former Member with `FORMER`. The relationship label is derived, not stored on Person. |
| Professional Profile | zero or one | Optional job, company, industry, career-stage, and LinkedIn information. Person `location` remains Person-owned. |
| Skills / Interests | zero or many | Taxonomy assignments. The taxonomy entries are independent, reusable records. |
| Tags | zero or many active assignments | `PersonTag` retains assignment/removal audit lifecycle and can be reactivated rather than duplicated. |
| Internal Notes | zero or many | Append-only business notes with archive/restore lifecycle; no hard-delete application workflow. |
| Audit Events | zero or many | Immutable, append-only history. |
| Event Participation | zero or many | Separate Event domain relationship, unique per Event/Person. It is not a Membership substitute. |

Person-to-User is protected from deletion. Membership and ProfessionalProfile are also protected relations. Django `is_staff` and `is_superuser` provide framework administration access only; Elevate CRM authorization comes from active `StaffRoleAssignment` records.

Membership records `joined_at`, status, optional `ended_at`, and source. The supported source values are `WEBSITE_FORM`, `MEMBERSHIP_FORM`, `STAFF`, `COMMUNITY_PLATFORM`, and `OTHER`. An active membership cannot have an end date; a former membership requires one. A former record blocks the current normal Make Member workflow rather than being silently reactivated.

## API and Visibility

Implemented People routes are mounted under `/api/v1/`:

- `GET, POST /people/`: directory list and Contact creation.
- `POST /people/members/`: create a Person with an active Membership.
- `GET, PATCH /people/{person_id}/`: basic Person read/update.
- `POST /people/{person_id}/archive/` and `/restore/`: lifecycle operations.
- `GET /people/{person_id}/overview/`: aggregate projection for the CRM detail screen.
- `GET /people/{person_id}/audit-history/`: paginated Person audit history.
- `GET, POST /people/{person_id}/membership/` and `POST /people/{person_id}/membership/end/`: Membership read/create/end.
- `GET, POST, PATCH /people/{person_id}/professional-profile/`: Professional Profile read/create/update; `GET /industries/` lists active Industry choices.
- `GET /skills/`, `GET, POST /people/{person_id}/skills/`, and `DELETE /people/{person_id}/skills/{skill_id}/`.
- `GET /interests/`, `GET, POST /people/{person_id}/interests/`, and `DELETE /people/{person_id}/interests/{interest_id}/`.
- `GET /tags/`, `GET, POST /people/{person_id}/tags/`, and `POST /people/{person_id}/tags/{tag_id}/remove/`.
- `GET, POST /people/{person_id}/notes/`, `PATCH /people/{person_id}/notes/{note_id}/`, and note archive/restore actions.

Standard CRM Contact creation requires a first name, last name, and valid email
address. The requirement is enforced by the Contact serializer and does not add
a database-wide non-null constraint: existing Contacts, historical imports, and
older Person records without email remain valid. Contact creation creates only a
BUSINESS Person; it does not create Membership, User, Community access, or
marketing consent. Member creation continues through its separate endpoint and
requires its Membership-specific `joined_at` and source fields.

See [API.md](API.md) for endpoint-level request and response schemas.

The directory list adds two read-only projection fields to each result:
`job_title` is the current `ProfessionalProfile.job_title` (null when the profile
or title is absent), and `relationship` is `ACTIVE_MEMBER`, `FORMER_MEMBER`, or
`CONTACT` from the one-to-one Membership's status or absence. Archive state does
not change relationship type. The list eagerly loads both related records to
avoid per-Person queries. These fields are not Person model/write fields; the
basic detail, create/update, lifecycle, and Overview response shapes are unchanged.

All People reads require an authenticated CRM staff role: `CRM_ADMIN`, `CRM_MANAGER`, or `CRM_VIEWER`. `CRM_ADMIN` and `CRM_MANAGER` perform Person, membership, profile, skill, interest, and tag writes. Internal Notes are restricted to Admin/Manager; a Viewer neither reads nor writes notes. Viewers can read the audit history, except Internal Note audit events are excluded. The backend is authoritative; UI gating is not a permission boundary.

Archived BUSINESS Persons remain directly retrievable and may appear in the directory according to `record_state`; they are not eligible for normal mutation. Missing and TECHNICAL Persons both return `404` from CRM People routes.

## Directory Query Contract

The directory is server-side, paginated, and BUSINESS-only. Current query dimensions include free-text `q`, repeated `relationship`, `location`, `industry`, `career_stage`, `interest`, `skill`, and `tag`, plus `record_state`, `ordering`, `page`, and `page_size`.

Repeated values within one filter category are alternatives; filter categories combine together. `record_state` supports `active`, `archived`, and `all`. The default is active records, last-name ordering, page 1, and page size 25. The current allowed page sizes are 25, 50, and 100.

The `relationship` filter is a derived view of membership state:

- `CONTACT`: no Membership.
- `ACTIVE_MEMBER`: Membership status `ACTIVE`.
- `FORMER_MEMBER`: Membership status `FORMER`.

The API intentionally does not expose `record_type`, User internals, Django admin flags, StaffRoleAssignment internals, or unrelated future domains in normal Person DTOs.

## Identity and Creation Safety

Contact and Member creation use the centralized People identity policy. It normalizes email by trimming/lowercasing and mobile by removing presentation punctuation. Candidate matching considers BUSINESS Persons, including archived records, and never treats a name alone as sufficient identity evidence.

When email and/or mobile collide with an existing Business Person, the initial write response requires staff review instead of silently creating or merging. A mobile-only collision is a `WARNING`: shared family, household, work, or business numbers are allowed, but staff must explicitly acknowledge the narrow duplicate-mobile warning. Email-only and email-plus-mobile collisions remain `BLOCKING` and cannot be bypassed by that acknowledgement. A reviewed retry recomputes evidence; stale evidence returns a controlled conflict rather than trusting the client. Override audit metadata records the warning and matched Person IDs without adding raw mobile values.

Create responses use structured `IDENTITY_COLLISION` `409` payloads with `severity` and `match_reasons`. The explicit create retry uses `confirm_identity_override` with reviewed candidate IDs and collision type, and only a current `MOBILE_COLLISION` can be overridden. Person PATCH mobile warnings use `duplicate_person` with `severity: WARNING`, `match_reasons: ["MOBILE"]`, safe matched-Person summaries, and the narrow `allow_duplicate_mobile: true` retry field. If the facts change, `IDENTITY_COLLISION_STALE` prevents a decision based on outdated evidence. Duplicate responses intentionally omit matched email and mobile values; staff can review the linked Person through the normal People UI.

The CRM's conservative `normalize_mobile()` remains the duplicate-comparison boundary. It is separate from the provider-only E.164 normalizer used by Brevo synchronization. Shared mobile equality never merges Brevo contacts, changes consent, or alters Campaign eligibility.

Manual Person create and update also apply a provider-neutral CRM plausibility
check when `mobile` is supplied. Blank values remain valid; reasonable
international and national/local formats are accepted without inferring a
country or requiring E.164. Clearly malformed values return a field-level
`mobile` error (`Enter a valid mobile number.`) before duplicate detection or
profile-sync enqueueing. PATCH requests that omit `mobile` do not revalidate a
legacy stored value. The submitted CRM representation is preserved rather than
rewritten.

This plausibility check is not provider eligibility or normalization. Brevo
continues to use its separate E.164 normalizer and defensive
`EMPTY`/`NORMALIZED`/`AMBIGUOUS`/`INVALID` handling. Mobile remains non-unique:
valid shared values still use the existing warning and narrow
`allow_duplicate_mobile` override, which cannot bypass malformed-mobile
validation. Explicit country/region capture remains a future enhancement.

The matching/classification signals are shared with historical-import reconciliation, but imports retain their separate review workflow and are not given the interactive PATCH acknowledgement contract. See [Historical Imports backend guide](historical-imports-backend.md) for import-specific resolution and provenance.

## Lifecycle, Audit, and Imports

Person writes, membership transitions, profiles, classifications, notes, taxonomy assignments, and archive/restore operations record `AuditEvent` entries through the established mutation services. Audit events are immutable; metadata is deliberately safe and excludes raw PII, note body content, and note archive reasons.

Historical Imports can create or reuse Persons through their own authoritative import services. Membership Form imports may establish Memberships; Eventbrite imports create/reuse Persons and Event Participation, not Memberships. Import provenance remains in `ImportBatch` and `ImportRecord`; normal People API writes do not emulate import workflow behavior.

Membership Form import only fills missing supported Person/Profile values when its service rules allow it; it does not overwrite populated CRM values. That source-specific enrichment decision belongs to the import service rather than normal Person PATCH behavior.

The native Community join flow is implemented separately under
`/api/v1/community/join/`. It creates or safely reuses a BUSINESS Person, fills
only missing Person and ProfessionalProfile fields, and establishes an ACTIVE
Membership with source `COMMUNITY_PLATFORM`. Exact normalized email matching is
allowed only for one non-archived BUSINESS Person without contradictory mobile
evidence; names and mobile alone never establish identity. Former and archived
Persons are never silently reactivated, restored, or mutated. The public response
is purpose-built and does not expose CRM identity or relationship details.

## Django Admin

Django Admin is a technical management interface, not the Staff CRM. It exposes Person classification and lifecycle administration where configured, while operational CRM authorization remains role-assignment based. Do not infer CRM access from Django `is_staff` or `is_superuser`, or from a Person's linked User.

## Extension Guidance

Keep Person as the core identity record. Add new business concepts through their own models and Person relationships rather than widening Person with unrelated fields. Preserve the BUSINESS visibility boundary, centralized identity policy, append-only audit approach, and role-based API permissions when extending this domain.

## Regression Coverage

Focused backend tests cover model/manager invariants, API authorization and BUSINESS visibility, directory filters and pagination, identity-collision and stale-evidence handling, lifecycle and audit behavior, membership/profile/taxonomy/notes workflows, and import integration where Person creation or enrichment is involved. Run only the focused module affected by a change unless a task explicitly requires broader coverage.

## Professional profile privacy boundary

People response serializers apply the approved contact and demographic
capabilities at the final representation boundary. Directory email/mobile
search is omitted without `PERSON_CONTACT_READ`, while name and professional
search retain existing record-scope enforcement. Protected write fields are
rejected server-side without their capability, including unchanged submitted
values; unrelated permitted writes remain available. See `AUTHORIZATION.md`,
`API.md`, and `GDPR.md` for the authoritative policy and response contract.
