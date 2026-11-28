from dataclasses import dataclass
from enum import Enum
import re

import phonenumbers
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

from people.models import Person


class CreateNewIdentityCollision(str, Enum):
    NO_BLOCKING_COLLISION = "NO_BLOCKING_COLLISION"
    MOBILE_COLLISION = "MOBILE_COLLISION"
    EMAIL_COLLISION = "EMAIL_COLLISION"
    EMAIL_AND_MOBILE_COLLISION = "EMAIL_AND_MOBILE_COLLISION"


@dataclass(frozen=True)
class CreateNewIdentityPolicy:
    collision: CreateNewIdentityCollision
    matched_person_ids: tuple[int, ...]
    requires_review: bool
    requires_strong_confirmation: bool
    is_safe_to_create: bool

    @property
    def severity(self):
        return "WARNING" if self.collision == CreateNewIdentityCollision.MOBILE_COLLISION else "BLOCKING" if self.collision != CreateNewIdentityCollision.NO_BLOCKING_COLLISION else None

    @property
    def match_reasons(self):
        reasons = []
        if self.collision in (CreateNewIdentityCollision.EMAIL_COLLISION, CreateNewIdentityCollision.EMAIL_AND_MOBILE_COLLISION):
            reasons.append("EMAIL")
        if self.collision in (CreateNewIdentityCollision.MOBILE_COLLISION, CreateNewIdentityCollision.EMAIL_AND_MOBILE_COLLISION):
            reasons.append("MOBILE")
        return tuple(reasons)

    def review_evidence(self) -> dict:
        return {
            "collision": self.collision.value,
            "matched_person_ids": list(self.matched_person_ids),
        }

    def matches_reviewed_evidence(self, evidence) -> bool:
        if not isinstance(evidence, dict):
            return False
        person_ids = evidence.get("matched_person_ids")
        return (
            evidence.get("collision") == self.collision.value
            and isinstance(person_ids, list)
            and tuple(sorted(person_id for person_id in person_ids if isinstance(person_id, int))) == self.matched_person_ids
            and len(person_ids) == len(self.matched_person_ids)
        )


def normalize_email(value):
    return value.strip().lower() if value else ""


def normalize_mobile(value):
    """Conservatively remove common visual separators without assuming a phone plan."""
    if not value:
        return ""
    return "".join(character for character in value.strip() if character not in " -()")


class PhoneNormalizationStatus(str, Enum):
    EMPTY = "EMPTY"
    NORMALIZED = "NORMALIZED"
    AMBIGUOUS = "AMBIGUOUS"
    INVALID = "INVALID"


@dataclass(frozen=True)
class PhoneNormalizationResult:
    status: PhoneNormalizationStatus
    e164: str | None = None
    reason: str | None = None


_PHONE_EXTENSION_PATTERN = re.compile(r"(?:#|;ext=|\b(?:ext|extension|x)\s*\.?\s*\d+)", re.IGNORECASE)
_PHONE_ALLOWED_TYPES = {
    phonenumbers.PhoneNumberType.MOBILE,
    phonenumbers.PhoneNumberType.FIXED_LINE_OR_MOBILE,
}

_CRM_MOBILE_ALLOWED_CHARACTERS = re.compile(r"^[0-9+().\-\s]+$")


def is_plausible_crm_mobile(value):
    """Return whether a staff-entered mobile value is plausibly a phone number.

    CRM entry accepts national numbers without assuming a country. Provider
    normalization remains responsible for producing verified E.164 values.
    """
    raw = "" if value is None else str(value).strip()
    if not raw:
        return True
    if not _CRM_MOBILE_ALLOWED_CHARACTERS.fullmatch(raw):
        return False
    if raw.count("+") > 1 or ("+" in raw and not raw.startswith("+")):
        return False
    if raw.startswith("+") and len(raw) == 1:
        return False
    opening_parenthesis = raw.find("(")
    closing_parenthesis = raw.find(")")
    if raw.count("(") != raw.count(")") or (
        closing_parenthesis != -1 and opening_parenthesis > closing_parenthesis
    ):
        return False
    if "()" in raw.replace(" ", ""):
        return False
    if re.search(r"(?:^|\D)[.-](?:\D|$)", raw) or re.search(r"[.\-]{2,}", raw):
        return False
    if re.search(r"[+().\-]$", raw):
        return False
    digits = re.sub(r"\D", "", raw)
    return 7 <= len(digits) <= 15


def normalize_phone_for_provider(value, *, region=None):
    """Normalize an SMS-capable number without guessing a country.

    ``normalize_mobile`` remains the CRM identity/duplicate matcher. This helper
    is only for provider-boundary normalization.
    """
    raw = "" if value is None else str(value).strip()
    if not raw:
        return PhoneNormalizationResult(PhoneNormalizationStatus.EMPTY)
    if _PHONE_EXTENSION_PATTERN.search(raw):
        return PhoneNormalizationResult(PhoneNormalizationStatus.INVALID, reason="UNSUPPORTED_EXTENSION")
    if re.search(r"[A-Za-z]", raw):
        return PhoneNormalizationResult(PhoneNormalizationStatus.INVALID, reason="ALPHABETIC_INPUT")

    explicit_international = raw.startswith("+") or raw.startswith("00")
    if explicit_international:
        parse_value = "+" + raw[2:].lstrip() if raw.startswith("00") else raw
        parse_region = None
    else:
        if region is None or not isinstance(region, str) or not re.fullmatch(r"[A-Za-z]{2}", region.strip()):
            return PhoneNormalizationResult(PhoneNormalizationStatus.AMBIGUOUS, reason="NO_RELIABLE_REGION")
        parse_value = raw
        parse_region = region.strip().upper()

    try:
        parsed = phonenumbers.parse(parse_value, parse_region)
    except phonenumbers.NumberParseException:
        return PhoneNormalizationResult(PhoneNormalizationStatus.INVALID, reason="PARSE_FAILED")
    if not phonenumbers.is_possible_number(parsed):
        return PhoneNormalizationResult(PhoneNormalizationStatus.INVALID, reason="IMPOSSIBLE_NUMBER")
    if not phonenumbers.is_valid_number(parsed):
        return PhoneNormalizationResult(PhoneNormalizationStatus.INVALID, reason="INVALID_NUMBER")
    if phonenumbers.number_type(parsed) not in _PHONE_ALLOWED_TYPES:
        return PhoneNormalizationResult(PhoneNormalizationStatus.INVALID, reason="UNSUPPORTED_NUMBER_TYPE")

    return PhoneNormalizationResult(
        PhoneNormalizationStatus.NORMALIZED,
        e164=phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164),
    )


def is_supported_phone_region(region):
    return isinstance(region, str) and region.strip().upper() in phonenumbers.SUPPORTED_REGIONS


def normalize_phone_for_community(value, *, region):
    """Canonicalize a Community mobile and require region/number agreement."""
    normalized_region = region.strip().upper() if isinstance(region, str) else ""
    if not is_supported_phone_region(normalized_region):
        return PhoneNormalizationResult(PhoneNormalizationStatus.INVALID, reason="INVALID_REGION")

    result = normalize_phone_for_provider(value, region=normalized_region)
    if result.status != PhoneNormalizationStatus.NORMALIZED:
        return result

    raw = "" if value is None else str(value).strip()
    explicit_international = raw.startswith("+") or raw.startswith("00")
    parse_value = "+" + raw[2:].lstrip() if raw.startswith("00") else raw
    try:
        parsed = phonenumbers.parse(parse_value, None if explicit_international else normalized_region)
    except phonenumbers.NumberParseException:
        return PhoneNormalizationResult(PhoneNormalizationStatus.INVALID, reason="PARSE_FAILED")

    parsed_region = phonenumbers.region_code_for_number(parsed)
    if parsed_region != normalized_region:
        return PhoneNormalizationResult(PhoneNormalizationStatus.INVALID, reason="REGION_MISMATCH")
    return result


def find_business_duplicate_people(*, primary_email="", mobile="", exclude_person_id=None):
    """Return BUSINESS candidates matching the CRM's exact normalized identity signals."""
    normalized_email = normalize_email(primary_email)
    normalized_mobile = normalize_mobile(mobile)
    if not normalized_email and not normalized_mobile:
        return []

    queryset = Person.objects.business()
    if exclude_person_id is not None:
        queryset = queryset.exclude(pk=exclude_person_id)

    email_query = Q()
    if normalized_email:
        email_query = Q(primary_email__iexact=normalized_email)

    # Mobile formatting is not canonical in V1. Compare conservative normalized
    # values in application code so historical formatting remains supported.
    candidates = list(queryset.filter(email_query) if normalized_email else [])
    if normalized_mobile:
        mobile_candidates = queryset.exclude(mobile="").exclude(mobile__isnull=True)
        candidates.extend(
            person for person in mobile_candidates if normalize_mobile(person.mobile) == normalized_mobile
        )

    return list({person.id: person for person in candidates}.values())


def evaluate_create_new_identity(
    *,
    primary_email="",
    mobile="",
    record_type=Person.RecordType.COMMUNITY,
    staff_confirmed_different=False,
    confirm_identity_override=False,
    exclude_person_id=None,
    mobile_only_override=False,
):
    """Apply within-domain identity policy for a proposed Person."""
    normalized_email = normalize_email(primary_email)
    normalized_mobile = normalize_mobile(mobile)
    queryset = Person.objects.filter(record_type=record_type)
    if exclude_person_id is not None:
        queryset = queryset.exclude(pk=exclude_person_id)

    email_matches = list(queryset.filter(primary_email__iexact=normalized_email)) if normalized_email else []
    mobile_matches = []
    if normalized_mobile:
        mobile_matches = [
            person
            for person in queryset.exclude(mobile="").exclude(mobile__isnull=True)
            if normalize_mobile(person.mobile) == normalized_mobile
        ]

    if email_matches and mobile_matches:
        collision = CreateNewIdentityCollision.EMAIL_AND_MOBILE_COLLISION
    elif email_matches:
        collision = CreateNewIdentityCollision.EMAIL_COLLISION
    elif mobile_matches:
        collision = CreateNewIdentityCollision.MOBILE_COLLISION
    else:
        collision = CreateNewIdentityCollision.NO_BLOCKING_COLLISION

    requires_review = collision != CreateNewIdentityCollision.NO_BLOCKING_COLLISION
    requires_strong_confirmation = collision in (
        CreateNewIdentityCollision.EMAIL_COLLISION,
        CreateNewIdentityCollision.EMAIL_AND_MOBILE_COLLISION,
    )
    return CreateNewIdentityPolicy(
        collision=collision,
        matched_person_ids=tuple(sorted({person.id for person in [*email_matches, *mobile_matches]})),
        requires_review=requires_review,
        requires_strong_confirmation=requires_strong_confirmation,
        is_safe_to_create=(not requires_review) or (
            staff_confirmed_different
            and (
                (
                    mobile_only_override
                    and collision == CreateNewIdentityCollision.MOBILE_COLLISION
                    and confirm_identity_override
                )
                or (
                    not mobile_only_override
                    and (not requires_strong_confirmation or confirm_identity_override)
                )
            )
        ),
    )


def reviewed_create_new_identity_evidence(match_candidates) -> dict | None:
    """Derive safe legacy review evidence from analyzer snapshots when needed."""
    email_ids = set()
    mobile_ids = set()
    for candidate in match_candidates or []:
        if not isinstance(candidate, dict) or not isinstance(candidate.get("person_id"), int):
            continue
        if "email" in candidate.get("matched_on", []):
            email_ids.add(candidate["person_id"])
        if "mobile" in candidate.get("matched_on", []):
            mobile_ids.add(candidate["person_id"])
    if email_ids and mobile_ids:
        collision = CreateNewIdentityCollision.EMAIL_AND_MOBILE_COLLISION
    elif email_ids:
        collision = CreateNewIdentityCollision.EMAIL_COLLISION
    elif mobile_ids:
        collision = CreateNewIdentityCollision.MOBILE_COLLISION
    else:
        return None
    return {"collision": collision.value, "matched_person_ids": sorted(email_ids | mobile_ids)}


def validate_person_classification_transition(*, previous_type, target_type):
    """Protect permanent Staff/Community identity boundaries.

    Technical identities remain administratively correctable into a domain
    identity. A classified Community or Staff identity cannot be moved into
    Technical, because that would allow a later conversion into the other
    permanent domain.
    """
    if previous_type == target_type:
        return
    permanent_boundary = {
        Person.RecordType.COMMUNITY.value,
        Person.RecordType.STAFF.value,
    }
    if previous_type in permanent_boundary and target_type in permanent_boundary:
        raise ValidationError(
            "Community and Staff identities cannot be converted into one another. "
            "Create or reactivate the identity in the correct domain instead."
        )
    if previous_type in permanent_boundary and target_type == Person.RecordType.TECHNICAL.value:
        raise ValidationError(
            "Community and Staff identities cannot be converted into Technical. "
            "Create or correct the identity in its permanent domain instead."
        )


def correct_person_classification(*, person_id, target_record_type, actor_user, reason, request=None):
    """Apply the controlled CRM classification correction workflow.

    Classification is deliberately not part of the ordinary Person edit
    serializer.  This service is the single write boundary for the exceptional
    correction operation and keeps related identity/access state explicit.
    """
    from accounts.models import User
    from accounts.revocation import revoke_user_credentials
    from audit.models import AuditEvent
    from audit.services import record_audit_event
    from memberships.models import Membership
    from staff_access.models import StaffRoleAssignment
    from staff_access.permissions import user_has_any_active_staff_role

    allowed_types = {value for value, _label in Person.RecordType.choices}
    if target_record_type not in allowed_types:
        raise ValidationError({"record_type": "Unsupported Person classification."})
    if not isinstance(reason, str) or not reason.strip():
        raise ValidationError({"reason": "A correction reason is required."})
    if not user_has_any_active_staff_role(actor_user, ("CRM_ADMIN",)):
        raise PermissionError("Only an active CRM_ADMIN may correct Person classification.")

    with transaction.atomic():
        person = Person.objects.select_for_update().get(pk=person_id)
        previous_type = person.record_type
        if previous_type == target_record_type:
            return person

        validate_person_classification_transition(
            previous_type=previous_type,
            target_type=target_record_type,
        )

        if target_record_type in {Person.RecordType.STAFF.value, Person.RecordType.TECHNICAL.value}:
            if Membership.objects.filter(person_id=person.pk).exists():
                raise ValidationError({"record_type": "A Person with Membership cannot be classified as Staff or Technical."})

        if target_record_type == Person.RecordType.COMMUNITY.value:
            if StaffRoleAssignment.objects.active().filter(user__person_id=person.pk).exists():
                raise ValidationError({"record_type": "A Person with active CRM roles cannot be classified as Community."})

        person.record_type = target_record_type
        person.save(update_fields=["record_type", "updated_at"])

        user = User.objects.select_for_update().filter(person_id=person.pk).first()
        if user is not None:
            revoke_user_credentials(
                user=user,
                reason="person_classification_changed",
                actor_user=actor_user,
                request=request,
            )

        record_audit_event(
            action=AuditEvent.Action.PERSON_UPDATED,
            actor_user=actor_user,
            entity_type="Person",
            entity_id=person.pk,
            changes={"record_type": {"from": previous_type, "to": target_record_type}},
            metadata={"reason": reason.strip(), "classification_correction": True},
            request_id=(request.headers.get("X-Request-ID") if request is not None else None),
            ip_address=(request.META.get("REMOTE_ADDR") if request is not None else None),
        )
        return person
