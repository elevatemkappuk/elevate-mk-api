"""Compatibility-safe location vocabulary for the Events foundation.

Persistence for these sources is deferred to the Stage 2 location schema.
Stage 1 uses this module only to keep the server-owned contract explicit and
to prevent clients from treating the legacy free-text field as a structured
location source.
"""


class LocationSource:
    ONLINE = "ONLINE"
    REUSABLE_VENUE = "REUSABLE_VENUE"
    ONE_OFF_STRUCTURED = "ONE_OFF_STRUCTURED"
    LEGACY_UNSTRUCTURED = "LEGACY_UNSTRUCTURED"

    VALUES = frozenset({ONLINE, REUSABLE_VENUE, ONE_OFF_STRUCTURED, LEGACY_UNSTRUCTURED})


SERVER_MANAGED_LOCATION_FIELDS = frozenset({"venue_snapshot"})
LOCATION_AUDIT_REDACTED_FIELDS = frozenset({"venue_snapshot", "directions", "accessibility_information"})
LOCATION_GENERAL_FIELDS = frozenset({"name", "town", "postcode"})
LOCATION_RESTRICTED_FIELDS = frozenset({"address_line_1", "address_line_2", "directions", "accessibility_information"})
