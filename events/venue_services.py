import re
from decimal import Decimal, InvalidOperation

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from audit.models import AuditEvent
from audit.services import record_audit_event
from events.models import (
    Event, EventSeries, FacilityDefinition, LayoutType, Venue, VenueContact, VenueFacility,
    VenueHireRate, VenueLayoutCapacity, VenueSpace, VenueSpaceFacility,
    VenueSpaceHireRate, VenueSpaceLayoutCapacity, VenueLifecycleState,
)
from events.currency import ISO_4217_CURRENCY_CODES
from staff_access.models import CapabilityDefinition
from staff_access.permissions import user_has_capability


GENERAL_FIELDS = {
    "name", "address_line_1", "address_line_2", "town", "postcode", "country_code",
    "latitude", "longitude", "official_website", "directions", "parking",
    "accessibility_information", "maximum_capacity",
}
SPACE_GENERAL_FIELDS = {"name", "code", "floor", "room_number", "description", "maximum_capacity"}
VENUE_OPERATIONAL_FIELDS = {"parking", "accessibility_information", "internal_notes"}
SPACE_OPERATIONAL_FIELDS = {"arrival_instructions", "accessibility_information", "internal_notes"}
VENUE_RESTRICTED_FIELDS = {"restricted_arrival_instructions"}
SPACE_RESTRICTED_FIELDS = {"restricted_arrival_instructions"}


class VenueDependencyValidationError(ValidationError):
    """Lifecycle conflict carrying the safe dependency projection for API views."""

    def __init__(self, message, dependencies):
        self.dependencies = dependencies
        super().__init__({"action": message})


def _trusted_admin_request(request):
    return bool(request and (getattr(request, "current_app", "") == "admin" or getattr(request, "path_info", "").startswith("/admin/")))


def _require(actor, capability, request=None):
    if _trusted_admin_request(request):
        return
    if not user_has_capability(actor, capability, request=request):
        raise PermissionDenied("You do not have the required capability.")


def _audit(*, actor, entity_type, entity_id, operation, outcome="SUCCEEDED", fields=None, reason=None):
    metadata = {"operation": operation, "outcome": outcome}
    if fields:
        metadata["fields"] = sorted(fields)
    if reason:
        metadata["reason_provided"] = True
    record_audit_event(
        action=AuditEvent.Action.EVENT_UPDATED,
        actor_user=actor if getattr(actor, "is_authenticated", False) else None,
        entity_type=entity_type,
        entity_id=entity_id,
        metadata=metadata,
    )


def _require_reason(reason, confirm=False):
    if not isinstance(reason, str) or not reason.strip():
        raise ValidationError({"reason": "A reason is required."})
    if confirm is not True:
        raise ValidationError({"confirm": "Confirmation is required."})


def _validate_parent_capacity(venue, capacity):
    if capacity is not None and venue.maximum_capacity is not None and capacity > venue.maximum_capacity:
        raise ValidationError({"maximum_capacity": "Space capacity cannot exceed the parent Venue capacity."})


def _validate_coordinates(values):
    latitude, longitude = values.get("latitude"), values.get("longitude")
    if (latitude is None) != (longitude is None):
        raise ValidationError({"latitude": "Latitude and longitude must be supplied together."})
    if latitude is not None and not Decimal("-90") <= latitude <= Decimal("90"):
        raise ValidationError({"latitude": "Latitude must be between -90 and 90."})
    if longitude is not None and not Decimal("-180") <= longitude <= Decimal("180"):
        raise ValidationError({"longitude": "Longitude must be between -180 and 180."})


def _validate_address(values):
    country = values.get("country_code")
    if country is not None:
        country = str(country).upper()
        if country and not re.fullmatch(r"[A-Z]{2}", country):
            raise ValidationError({"country_code": "Country code must be a two-letter ISO code."})
        values["country_code"] = country
    postcode = values.get("postcode")
    if postcode is not None and any(ord(char) < 32 for char in str(postcode)):
        raise ValidationError({"postcode": "Postcode contains invalid control characters."})


def _validate_capacity_reduction(venue, capacity):
    if capacity is None:
        return
    if venue.layout_capacities.filter(capacity__gt=capacity).exists():
        raise ValidationError({"maximum_capacity": "The Venue capacity cannot be reduced below an existing layout capacity."})
    if venue.spaces.filter(maximum_capacity__gt=capacity).exists():
        raise ValidationError({"maximum_capacity": "The Venue capacity cannot be reduced below an existing Space capacity."})
    if venue.spaces.filter(maximum_capacity__isnull=True, layout_capacities__capacity__gt=capacity).exists():
        raise ValidationError({"maximum_capacity": "The Venue capacity cannot be reduced below an existing Space layout capacity."})


def _validate_space_capacity_reduction(space, capacity):
    if capacity is not None and space.layout_capacities.filter(capacity__gt=capacity).exists():
        raise ValidationError({"maximum_capacity": "The Space capacity cannot be reduced below an existing layout capacity."})


def _require_nonarchived_venue_for_write(venue):
    locked = Venue.objects.select_for_update().get(pk=venue.pk)
    if locked.lifecycle_state == VenueLifecycleState.ARCHIVED:
        raise ValidationError({"venue": "Archived Venues are read-only."})
    return locked


def _lock_nonarchived_space_for_write(space):
    parent = Venue.objects.select_for_update().get(pk=space.venue_id)
    if parent.lifecycle_state == VenueLifecycleState.ARCHIVED:
        raise ValidationError({"venue": "Archived parent Venues are read-only."})
    locked = VenueSpace.objects.select_for_update().get(pk=space.pk)
    if locked.lifecycle_state == VenueLifecycleState.ARCHIVED:
        raise ValidationError({"venue_space": "Archived Spaces are read-only."})
    return parent, locked


def _check_field_permissions(actor, fields, *, request=None, general_fields=None, operational_fields=None, restricted_fields=None):
    general_fields = general_fields or set()
    operational_fields = operational_fields or set()
    restricted_fields = restricted_fields or set()
    if fields & general_fields:
        _require(actor, CapabilityDefinition.EVENTS_VENUE_MANAGE, request)
    if fields & operational_fields:
        _require(actor, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_MANAGE, request)
    if fields & restricted_fields:
        _require(actor, CapabilityDefinition.EVENTS_LOCATION_RESTRICTED_MANAGE, request)


@transaction.atomic
def create_venue(*, actor, request=None, **values):
    fields = set(values)
    _check_field_permissions(actor, fields, request=request, general_fields=GENERAL_FIELDS, operational_fields=VENUE_OPERATIONAL_FIELDS, restricted_fields=VENUE_RESTRICTED_FIELDS)
    values.setdefault("country_code", "GB")
    _validate_address(values)
    _validate_coordinates(values)
    venue = Venue(**values, created_by=actor, updated_by=actor)
    venue.full_clean()
    venue.save()
    _audit(actor=actor, entity_type="Venue", entity_id=venue.pk, operation="VENUE_CREATED", fields=fields)
    return venue


@transaction.atomic
def update_venue(*, venue, actor, request=None, **values):
    locked = Venue.objects.select_for_update().get(pk=venue.pk)
    if locked.lifecycle_state == VenueLifecycleState.ARCHIVED:
        raise ValidationError({"venue": "Archived Venues are read-only; use the lifecycle endpoint."})
    fields = set(values)
    if not fields:
        raise ValidationError({"detail": "At least one field is required."})
    unknown = fields - (GENERAL_FIELDS | VENUE_OPERATIONAL_FIELDS | VENUE_RESTRICTED_FIELDS | {"lifecycle_state", "is_active"})
    if unknown:
        raise ValidationError({field: "This field cannot be updated here." for field in sorted(unknown)})
    if "lifecycle_state" in fields or "is_active" in fields:
        raise ValidationError({"lifecycle_state": "Use the lifecycle endpoint."})
    _check_field_permissions(actor, fields, request=request, general_fields=GENERAL_FIELDS, operational_fields=VENUE_OPERATIONAL_FIELDS, restricted_fields=VENUE_RESTRICTED_FIELDS)
    if "maximum_capacity" in values:
        _validate_capacity_reduction(locked, values["maximum_capacity"])
    _validate_address(values)
    candidate = {field: values.get(field, getattr(locked, field)) for field in ("latitude", "longitude")}
    _validate_coordinates(candidate)
    for field, value in values.items():
        setattr(locked, field, value)
    locked.updated_by = actor
    locked.full_clean()
    locked.save()
    _audit(actor=actor, entity_type="Venue", entity_id=locked.pk, operation="VENUE_UPDATED", fields=fields)
    return locked


@transaction.atomic
def create_space(*, venue, actor, request=None, **values):
    parent = _require_nonarchived_venue_for_write(venue)
    _require(actor, CapabilityDefinition.EVENTS_VENUE_MANAGE, request)
    fields = set(values)
    if not fields:
        raise ValidationError({"detail": "At least one field is required."})
    protected = set(values) & (SPACE_OPERATIONAL_FIELDS | SPACE_RESTRICTED_FIELDS)
    if protected & SPACE_OPERATIONAL_FIELDS:
        _require(actor, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_MANAGE, request)
    if protected & SPACE_RESTRICTED_FIELDS:
        _require(actor, CapabilityDefinition.EVENTS_LOCATION_RESTRICTED_MANAGE, request)
    _validate_parent_capacity(parent, values.get("maximum_capacity"))
    space = VenueSpace(venue=parent, created_by=actor, updated_by=actor, **values)
    space.full_clean()
    space.save()
    _audit(actor=actor, entity_type="VenueSpace", entity_id=space.pk, operation="VENUE_SPACE_CREATED", fields=set(values))
    return space


@transaction.atomic
def update_space(*, space, actor, request=None, **values):
    parent = Venue.objects.select_for_update().get(pk=space.venue_id)
    locked = VenueSpace.objects.select_for_update().get(pk=space.pk)
    if locked.lifecycle_state == VenueLifecycleState.ARCHIVED or parent.lifecycle_state == VenueLifecycleState.ARCHIVED:
        raise ValidationError({"venue_space": "Archived Venues and Spaces are read-only; use the lifecycle endpoint."})
    fields = set(values)
    if not fields:
        raise ValidationError({"detail": "At least one field is required."})
    unknown = fields - (SPACE_GENERAL_FIELDS | SPACE_OPERATIONAL_FIELDS | SPACE_RESTRICTED_FIELDS)
    if unknown:
        raise ValidationError({field: "This field cannot be updated here." for field in sorted(unknown)})
    _check_field_permissions(actor, fields, request=request, general_fields=SPACE_GENERAL_FIELDS, operational_fields=SPACE_OPERATIONAL_FIELDS, restricted_fields=SPACE_RESTRICTED_FIELDS)
    if "maximum_capacity" in values:
        _validate_parent_capacity(locked.venue, values["maximum_capacity"])
        _validate_space_capacity_reduction(locked, values["maximum_capacity"])
    for field, value in values.items():
        setattr(locked, field, value)
    locked.updated_by = actor
    locked.full_clean()
    locked.save()
    _audit(actor=actor, entity_type="VenueSpace", entity_id=locked.pk, operation="VENUE_SPACE_UPDATED", fields=fields)
    return locked


def _dependency_queryset(*, venue=None, space=None):
    now = timezone.now()
    event_filter = Q(start_at__gte=now)
    series_filter = Q(is_active=True)
    if space is not None:
        event_filter &= Q(venue_space=space)
        series_filter &= Q(venue_space=space)
    else:
        event_filter &= (Q(venue=venue) | Q(venue_space__venue=venue))
        series_filter &= (Q(venue=venue) | Q(venue_space__venue=venue))
    events = Event.objects.filter(event_filter).order_by("start_at", "id")
    series = EventSeries.objects.filter(series_filter).order_by("first_start_at", "id")
    schedules = Event.objects.filter(event_filter, publication_schedules__status="PENDING").distinct()
    return events, series, schedules


def location_dependencies(*, venue=None, space=None):
    events, series, schedules = _dependency_queryset(venue=venue, space=space)
    return {
        "upcoming_event_ids": list(events.values_list("id", flat=True)[:100]),
        "upcoming_event_count": events.count(),
        "active_series_ids": list(series.values_list("id", flat=True)[:100]),
        "active_series_count": series.count(),
        "scheduled_publication_event_count": schedules.count(),
    }


@transaction.atomic
def transition_venue(*, venue, actor, action, reason, confirm, request=None):
    locked = Venue.objects.select_for_update().get(pk=venue.pk)
    _require_reason(reason, confirm)
    if action in {"archive", "restore"}:
        _require(actor, CapabilityDefinition.EVENTS_VENUE_ARCHIVE if action == "archive" else CapabilityDefinition.EVENTS_VENUE_RESTORE, request)
    else:
        _require(actor, CapabilityDefinition.EVENTS_VENUE_MANAGE, request)
    if action == "deactivate":
        if locked.lifecycle_state == VenueLifecycleState.ARCHIVED:
            raise ValidationError({"action": "Archived Venues must be restored before deactivation."})
        locked.lifecycle_state = VenueLifecycleState.INACTIVE
    elif action == "reactivate":
        if locked.lifecycle_state != VenueLifecycleState.INACTIVE:
            raise ValidationError({"action": "Only inactive Venues can be reactivated."})
        locked.lifecycle_state = VenueLifecycleState.ACTIVE
    elif action == "archive":
        deps = location_dependencies(venue=locked)
        if deps["upcoming_event_count"] or deps["active_series_count"]:
            raise VenueDependencyValidationError("Venue has unresolved upcoming dependencies.", deps)
        locked.lifecycle_state = VenueLifecycleState.ARCHIVED
    elif action == "restore":
        if locked.lifecycle_state != VenueLifecycleState.ARCHIVED:
            raise ValidationError({"action": "Only archived Venues can be restored."})
        locked.lifecycle_state = VenueLifecycleState.INACTIVE
    else:
        raise ValidationError({"action": "Unsupported lifecycle action."})
    locked.is_active = locked.lifecycle_state == VenueLifecycleState.ACTIVE
    locked.updated_by = actor
    locked.save(update_fields=["lifecycle_state", "is_active", "updated_by", "updated_at"])
    _audit(actor=actor, entity_type="Venue", entity_id=locked.pk, operation=f"VENUE_{action.upper()}", reason=reason)
    return locked


@transaction.atomic
def transition_space(*, space, actor, action, reason, confirm, request=None):
    parent = Venue.objects.select_for_update().get(pk=space.venue_id)
    locked = VenueSpace.objects.select_for_update().get(pk=space.pk)
    _require_reason(reason, confirm)
    if action in {"archive", "restore"}:
        _require(actor, CapabilityDefinition.EVENTS_VENUE_ARCHIVE if action == "archive" else CapabilityDefinition.EVENTS_VENUE_RESTORE, request)
    else:
        _require(actor, CapabilityDefinition.EVENTS_VENUE_MANAGE, request)
    if action == "deactivate":
        if locked.lifecycle_state == VenueLifecycleState.ARCHIVED:
            raise ValidationError({"action": "Archived Spaces must be restored before deactivation."})
        locked.lifecycle_state = VenueLifecycleState.INACTIVE
    elif action == "reactivate":
        if locked.lifecycle_state != VenueLifecycleState.INACTIVE or parent.lifecycle_state != VenueLifecycleState.ACTIVE:
            raise ValidationError({"action": "A Space requires an active parent Venue before reactivation."})
        locked.lifecycle_state = VenueLifecycleState.ACTIVE
    elif action == "archive":
        deps = location_dependencies(space=locked)
        if deps["upcoming_event_count"] or deps["active_series_count"]:
            raise VenueDependencyValidationError("Space has unresolved upcoming dependencies.", deps)
        locked.lifecycle_state = VenueLifecycleState.ARCHIVED
    elif action == "restore":
        if locked.lifecycle_state != VenueLifecycleState.ARCHIVED:
            raise ValidationError({"action": "Only archived Spaces can be restored."})
        locked.lifecycle_state = VenueLifecycleState.INACTIVE
    else:
        raise ValidationError({"action": "Unsupported lifecycle action."})
    locked.is_active = locked.lifecycle_state == VenueLifecycleState.ACTIVE
    locked.updated_by = actor
    locked.save(update_fields=["lifecycle_state", "is_active", "updated_by", "updated_at"])
    _audit(actor=actor, entity_type="VenueSpace", entity_id=locked.pk, operation=f"VENUE_SPACE_{action.upper()}", reason=reason)
    return locked


def normalized_duplicate_candidates(*, name, address_line_1="", address_line_2="", town="", postcode="", exclude_id=None):
    def norm(value):
        return re.sub(r"[^a-z0-9]", "", str(value or "").casefold())
    wanted = {"name": norm(name), "address": norm(f"{address_line_1} {address_line_2} {town}"), "postcode": norm(postcode)}
    queryset = Venue.objects.all().order_by("name", "id")
    if exclude_id:
        queryset = queryset.exclude(pk=exclude_id)
    matches = []
    for venue in queryset.iterator():
        score = sum((int(bool(wanted["name"])) and int(wanted["name"] == norm(venue.name)), int(bool(wanted["address"])) and int(wanted["address"] == norm(f"{venue.address_line_1} {venue.address_line_2} {venue.town}")), int(bool(wanted["postcode"])) and int(wanted["postcode"] == norm(venue.postcode))))
        if score:
            matches.append({"id": venue.pk, "name": venue.name, "town": venue.town, "postcode": venue.postcode, "match_score": score})
    return matches


def _resolve_layout_type(*, layout_type=None, layout_code=None, allow_inactive=False):
    if layout_type is not None:
        if not layout_type.is_active and not allow_inactive:
            raise ValidationError({"layout_code": "The selected layout type is inactive."})
        return layout_type
    if not layout_code:
        raise ValidationError({"layout_code": "A layout type is required."})
    try:
        return LayoutType.objects.get(slug=layout_code)
    except LayoutType.DoesNotExist:
        raise ValidationError({"layout_code": "The selected layout type does not exist."})


@transaction.atomic
def upsert_venue_layout(*, venue, actor, request=None, layout_type=None, layout_code=None, capacity=None, is_active=True, reactivate=False, assignment=None):
    _require(actor, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_MANAGE, request)
    locked = _require_nonarchived_venue_for_write(venue)
    if locked.maximum_capacity is not None and capacity > locked.maximum_capacity:
        raise ValidationError({"capacity": "Layout capacity cannot exceed the Venue maximum capacity."})
    layout_type = _resolve_layout_type(layout_type=layout_type, layout_code=layout_code, allow_inactive=True)
    existing = VenueLayoutCapacity.all_objects.select_for_update().filter(venue=locked, layout_type=layout_type).first() if assignment is None else VenueLayoutCapacity.all_objects.select_for_update().get(pk=assignment.pk, venue=locked)
    if not layout_type.is_active and (existing is None or existing.layout_type_id != layout_type.pk):
        raise ValidationError({"layout_code": "Inactive layout types cannot be newly assigned."})
    if assignment is not None and existing.layout_type_id != layout_type.pk and VenueLayoutCapacity.all_objects.filter(venue=locked, layout_type=layout_type).exclude(pk=existing.pk).exists():
        raise ValidationError({"layout_code": "The Venue already has this layout type assigned."})
    if existing is not None and not existing.is_active and is_active and not reactivate and not _trusted_admin_request(request):
        raise ValidationError({"reactivate": "Explicit reactivation is required for a removed assignment."})
    if existing is None:
        layout = VenueLayoutCapacity.objects.create(venue=locked, layout_type=layout_type, capacity=capacity, is_active=is_active)
    else:
        existing.capacity = capacity
        existing.is_active = is_active
        existing.save(update_fields=["capacity", "is_active", "updated_at"])
        layout = existing
    _audit(actor=actor, entity_type="Venue", entity_id=locked.pk, operation="VENUE_LAYOUT_UPDATED", fields={"layout_type", "capacity", "is_active"})
    return layout


@transaction.atomic
def upsert_space_layout(*, space, actor, request=None, layout_type=None, layout_code=None, capacity=None, is_active=True, reactivate=False, assignment=None):
    _require(actor, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_MANAGE, request)
    parent, locked = _lock_nonarchived_space_for_write(space)
    if locked.maximum_capacity is not None and capacity > locked.maximum_capacity:
        raise ValidationError({"capacity": "Layout capacity cannot exceed the Space maximum capacity."})
    if locked.maximum_capacity is None and parent.maximum_capacity is not None and capacity > parent.maximum_capacity:
        raise ValidationError({"capacity": "Layout capacity cannot exceed the parent Venue maximum capacity."})
    layout_type = _resolve_layout_type(layout_type=layout_type, layout_code=layout_code, allow_inactive=True)
    existing = VenueSpaceLayoutCapacity.all_objects.select_for_update().filter(space=locked, layout_type=layout_type).first() if assignment is None else VenueSpaceLayoutCapacity.all_objects.select_for_update().get(pk=assignment.pk, space=locked)
    if not layout_type.is_active and (existing is None or existing.layout_type_id != layout_type.pk):
        raise ValidationError({"layout_code": "Inactive layout types cannot be newly assigned."})
    if assignment is not None and existing.layout_type_id != layout_type.pk and VenueSpaceLayoutCapacity.all_objects.filter(space=locked, layout_type=layout_type).exclude(pk=existing.pk).exists():
        raise ValidationError({"layout_code": "The Space already has this layout type assigned."})
    if existing is not None and not existing.is_active and is_active and not reactivate and not _trusted_admin_request(request):
        raise ValidationError({"reactivate": "Explicit reactivation is required for a removed assignment."})
    if existing is None:
        layout = VenueSpaceLayoutCapacity.objects.create(space=locked, layout_type=layout_type, capacity=capacity, is_active=is_active)
    else:
        existing.capacity = capacity
        existing.is_active = is_active
        existing.save(update_fields=["capacity", "is_active", "updated_at"])
        layout = existing
    _audit(actor=actor, entity_type="VenueSpace", entity_id=locked.pk, operation="VENUE_SPACE_LAYOUT_UPDATED", fields={"layout_type", "capacity", "is_active"})
    return layout


@transaction.atomic
def remove_venue_layout(*, layout, actor, request=None):
    _require(actor, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_MANAGE, request)
    locked = _require_nonarchived_venue_for_write(layout.venue)
    layout = VenueLayoutCapacity.all_objects.select_for_update().get(pk=layout.pk, venue_id=locked.pk)
    layout.delete()
    _audit(actor=actor, entity_type="Venue", entity_id=locked.pk, operation="VENUE_LAYOUT_REMOVED", fields={"layout_type"})


@transaction.atomic
def remove_space_layout(*, layout, actor, request=None):
    _require(actor, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_MANAGE, request)
    _, locked = _lock_nonarchived_space_for_write(layout.space)
    layout = VenueSpaceLayoutCapacity.all_objects.select_for_update().get(pk=layout.pk, space_id=locked.pk)
    layout.delete()
    _audit(actor=actor, entity_type="VenueSpace", entity_id=locked.pk, operation="VENUE_SPACE_LAYOUT_REMOVED", fields={"layout_type"})


def _validate_rate(values):
    currency = str(values.get("currency_code", "GBP")).upper()
    if currency not in ISO_4217_CURRENCY_CODES:
        raise ValidationError({"currency_code": "Currency code must be an ISO 4217 alphabetic code."})
    basis = values.get("charging_basis", VenueHireRate.ChargingBasis.FIXED)
    amount = values.get("amount")
    if amount is not None:
        try:
            amount = Decimal(str(amount))
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise ValidationError({"amount": "Amount must be a valid decimal."}) from exc
    if basis == VenueHireRate.ChargingBasis.QUOTE_REQUIRED and amount is not None:
        raise ValidationError({"amount": "Quotation-required rates must not have an amount."})
    if basis == VenueHireRate.ChargingBasis.FREE and amount != Decimal("0"):
        raise ValidationError({"amount": "Free rates must use zero amount."})
    if basis in {VenueHireRate.ChargingBasis.FIXED, VenueHireRate.ChargingBasis.STARTING_FROM} and amount is None:
        raise ValidationError({"amount": "This charging basis requires an amount."})
    if amount is not None and amount < 0:
        raise ValidationError({"amount": "Amount cannot be negative."})


@transaction.atomic
def save_venue_rate(*, venue, actor, request=None, rate=None, **values):
    _require(actor, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_MANAGE, request)
    venue = _require_nonarchived_venue_for_write(venue)
    if "currency_code" in values:
        values["currency_code"] = str(values["currency_code"]).upper()
    _validate_rate(values if rate is None else {**{field: getattr(rate, field) for field in ("charging_basis", "amount")}, **values})
    if rate is None:
        rate = VenueHireRate(venue=venue, **values)
    else:
        rate = VenueHireRate.objects.select_for_update().get(pk=rate.pk)
        for field, value in values.items():
            setattr(rate, field, value)
    rate.full_clean()
    rate.save()
    _audit(actor=actor, entity_type="Venue", entity_id=venue.pk, operation="VENUE_RATE_UPDATED", fields=set(values))
    return rate


@transaction.atomic
def save_space_rate(*, space, actor, request=None, rate=None, **values):
    _require(actor, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_MANAGE, request)
    _, space = _lock_nonarchived_space_for_write(space)
    if "currency_code" in values:
        values["currency_code"] = str(values["currency_code"]).upper()
    _validate_rate(values if rate is None else {**{field: getattr(rate, field) for field in ("charging_basis", "amount")}, **values})
    if rate is None:
        rate = VenueSpaceHireRate(space=space, **values)
    else:
        rate = VenueSpaceHireRate.objects.select_for_update().get(pk=rate.pk)
        for field, value in values.items():
            setattr(rate, field, value)
    rate.full_clean()
    rate.save()
    _audit(actor=actor, entity_type="VenueSpace", entity_id=space.pk, operation="VENUE_SPACE_RATE_UPDATED", fields=set(values))
    return rate


@transaction.atomic
def save_facility_definition(*, actor, request=None, definition=None, **values):
    _require(actor, CapabilityDefinition.EVENTS_FACILITY_CATALOGUE_MANAGE, request)
    if definition is None:
        definition = FacilityDefinition(**values)
    else:
        definition = FacilityDefinition.objects.select_for_update().get(pk=definition.pk)
        for field, value in values.items():
            setattr(definition, field, value)
    definition.full_clean()
    definition.save()
    _audit(actor=actor, entity_type="FacilityDefinition", entity_id=definition.pk, operation="FACILITY_DEFINITION_UPDATED", fields=set(values))
    return definition


@transaction.atomic
def assign_facility(*, owner, facility, actor, request=None, space=False, notes="", is_active=True, reactivate=False):
    _require(actor, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_MANAGE, request)
    if space:
        _, owner = _lock_nonarchived_space_for_write(owner)
    else:
        owner = _require_nonarchived_venue_for_write(owner)
    facility = FacilityDefinition.objects.select_for_update().get(pk=facility.pk)
    model = VenueSpaceFacility if space else VenueFacility
    field = "space" if space else "venue"
    existing = model.objects.filter(**{field: owner, "facility": facility}).first()
    if not facility.is_active and existing is None:
        raise ValidationError({"facility": "Inactive facility definitions cannot be newly assigned."})
    assignment, created = model.objects.get_or_create(**{field: owner, "facility": facility}, defaults={"notes": notes, "is_active": is_active})
    if not created and not assignment.is_active and is_active and not reactivate and not _trusted_admin_request(request):
        raise ValidationError({"reactivate": "Explicit reactivation is required for a removed assignment."})
    if not created:
        assignment.notes = notes
        assignment.is_active = is_active
        assignment.save(update_fields=["notes", "is_active", "updated_at"])
    _audit(actor=actor, entity_type=owner.__class__.__name__, entity_id=owner.pk, operation="FACILITY_REACTIVATED" if not created and is_active and reactivate else "FACILITY_ASSIGNED", fields={"facility", "notes", "is_active"})
    return assignment


@transaction.atomic
def save_contact(*, venue, actor, request=None, contact=None, **values):
    _require(actor, CapabilityDefinition.EVENTS_VENUE_CONTACT_MANAGE, request)
    venue = _require_nonarchived_venue_for_write(venue)
    if contact is None:
        contact = VenueContact(venue=venue, **values)
    else:
        contact = VenueContact.objects.select_for_update().get(pk=contact.pk)
        for field, value in values.items():
            setattr(contact, field, value)
    contact.full_clean()
    contact.save()
    _audit(actor=actor, entity_type="VenueContact", entity_id=contact.pk, operation="VENUE_CONTACT_UPDATED", fields={"name", "role", "is_primary", "is_active", "email", "phone", "notes"})
    return contact
