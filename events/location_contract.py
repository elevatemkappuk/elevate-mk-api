"""Compatibility-safe location vocabulary for the Events location contract.

The source and controlled details are persisted on Event and EventSeries by
the existing nullable JSON fields. Venue snapshots remain server-owned
historical projections; this module keeps their input and output boundaries
explicit while preserving legacy free-text compatibility.
"""


class LocationSource:
    ONLINE = "ONLINE"
    REUSABLE_VENUE = "REUSABLE_VENUE"
    ONE_OFF_STRUCTURED = "ONE_OFF_STRUCTURED"
    LEGACY_UNSTRUCTURED = "LEGACY_UNSTRUCTURED"

    VALUES = frozenset({ONLINE, REUSABLE_VENUE, ONE_OFF_STRUCTURED, LEGACY_UNSTRUCTURED})


SNAPSHOT_SCHEMA_VERSION = 1
STRUCTURED_LOCATION_FIELDS = frozenset({
    "display_name", "address_line_1", "address_line_2", "town", "region",
    "postcode", "country_code", "latitude", "longitude", "directions",
    "parking", "accessibility_information", "arrival_instructions",
    "restricted_arrival_instructions",
})
RESTRICTED_LOCATION_FIELDS = frozenset({"restricted_arrival_instructions"})


SERVER_MANAGED_LOCATION_FIELDS = frozenset({"venue_snapshot"})
LOCATION_AUDIT_REDACTED_FIELDS = frozenset({
    "venue_snapshot",
    "address_line_1",
    "address_line_2",
    "directions",
    "accessibility_information",
    "arrival_instructions",
    "access_code",
    "contact",
    "contact_name",
    "contact_email",
    "contact_phone",
    "internal_notes",
    "restricted_arrival_instructions",
})
# These fields are approved general information in the existing Stage 1
# contract, including the current structured address and accessibility text.
LOCATION_GENERAL_FIELDS = frozenset({
    "name", "address_line_1", "address_line_2", "town", "postcode",
    "country_code", "directions", "accessibility_information",
})
# Future protected operational/contact/restricted fields are not persisted by
# Stage 1 and therefore have no current field names to classify here.
LOCATION_RESTRICTED_FIELDS = RESTRICTED_LOCATION_FIELDS

# `location_details` is a controlled structured editor payload, not an
# arbitrary JSON extension point. Keep the response allowlist explicit and
# capability-gate only the restricted operational field.
LOCATION_DETAILS_GENERAL_FIELDS = (
    "display_name", "address_line_1", "address_line_2", "town", "region",
    "postcode", "country_code", "latitude", "longitude", "directions",
    "parking", "accessibility_information", "arrival_instructions",
)

# This is the complete Stage 1 Venue/snapshot response contract. Keeping the
# projection explicit prevents future model fields or arbitrary legacy JSON
# keys from being exposed through ordinary Events responses.
VENUE_GENERAL_RESPONSE_FIELDS = (
    "name", "address_line_1", "address_line_2", "town", "postcode",
    "country_code", "directions", "accessibility_information", "latitude", "longitude",
    "official_website", "parking", "lifecycle_state", "is_active",
)
LEGACY_SNAPSHOT_RESPONSE_FIELDS = (
    "name", "address_line_1", "address_line_2", "town", "postcode",
    "country_code", "directions", "accessibility_information",
)


def project_legacy_snapshot(value):
    """Return only the approved, known Stage 1 snapshot keys.

    Stored snapshots are historical server-owned data and are not rewritten by
    this projection. Unknown keys are omitted from ordinary API responses.
    """
    if not isinstance(value, dict):
        return {}
    return {
        key: value[key]
        for key in LEGACY_SNAPSHOT_RESPONSE_FIELDS
        if key in value
    }


def project_location_details(value, *, restricted_allowed=False):
    """Project controlled location details without exposing arbitrary JSON."""
    if not isinstance(value, dict):
        return {}
    fields = LOCATION_DETAILS_GENERAL_FIELDS
    if restricted_allowed:
        fields += tuple(sorted(LOCATION_RESTRICTED_FIELDS))
    return {key: value[key] for key in fields if key in value}


def project_location_snapshot(value, *, restricted_allowed=False):
    if not isinstance(value, dict) or "schema_version" not in value:
        return project_legacy_snapshot(value)
    allowed = {
        "schema_version", "captured_at", "revision", "location_source", "venue", "space",
        "display_name", "address_line_1", "address_line_2", "town", "region", "postcode",
        "country_code", "latitude", "longitude", "directions", "parking",
        "accessibility_information", "arrival_instructions", "overrides",
    }
    projected = {key: value[key] for key in allowed if key in value}
    if isinstance(projected.get("overrides"), dict):
        projected["overrides"] = {
            key: child for key, child in projected["overrides"].items()
            if key not in RESTRICTED_LOCATION_FIELDS or restricted_allowed
        }
    if restricted_allowed and "restricted_arrival_instructions" in value:
        projected["restricted_arrival_instructions"] = value["restricted_arrival_instructions"]
    return projected


def redact_location_audit_payload(value):
    """Replace location values in nested audit payloads with change markers."""
    if isinstance(value, dict):
        redacted = {}
        for key, child in value.items():
            normalized = str(key).strip().lower()
            if normalized in LOCATION_AUDIT_REDACTED_FIELDS:
                redacted[key] = {"updated": True}
            else:
                redacted[key] = redact_location_audit_payload(child)
        return redacted
    if isinstance(value, list):
        return [redact_location_audit_payload(child) for child in value]
    if isinstance(value, tuple):
        return tuple(redact_location_audit_payload(child) for child in value)
    return value
