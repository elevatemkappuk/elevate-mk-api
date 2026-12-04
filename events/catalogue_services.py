from datetime import datetime
import hashlib
import json
from uuid import UUID

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from audit.models import AuditEvent
from audit.services import record_audit_event
from events.models import (
    FacilityCategory,
    FacilityDefinition,
    LayoutType,
    Venue,
    VenueFacility,
    VenueLayoutCapacity,
    VenueSpace,
    VenueSpaceFacility,
    VenueSpaceLayoutCapacity,
)
from events.venue_services import _lock_nonarchived_space_for_write, _require_nonarchived_venue_for_write
from staff_access.models import CapabilityDefinition
from staff_access.permissions import user_has_capability


CATALOGUE_MUTATION_CAPABILITY = CapabilityDefinition.EVENTS_FACILITY_CATALOGUE_MANAGE
LAYOUT_MUTATION_CAPABILITY = CapabilityDefinition.EVENTS_LAYOUT_CATALOGUE_MANAGE
ASSIGNMENT_CAPABILITY = CapabilityDefinition.EVENTS_VENUE_OPERATIONS_MANAGE
BATCH_LIMIT = 100


def _trusted_admin(request):
    return bool(request and (getattr(request, "current_app", "") == "admin" or getattr(request, "path_info", "").startswith("/admin/")))


def require_capability(actor, capability, request=None):
    if _trusted_admin(request):
        return
    if not user_has_capability(actor, capability, request=request):
        raise PermissionDenied("You do not have the required capability.")


def require_reason(reason, confirm=False):
    if not isinstance(reason, str) or not reason.strip():
        raise ValidationError({"reason": "A reason is required."})
    if confirm is not True:
        raise ValidationError({"confirm": "Confirmation is required."})


def _audit(*, actor, action, entity_type, entity_id, changes=None, reason=None, metadata=None):
    payload = dict(metadata or {})
    payload["outcome"] = "SUCCEEDED"
    if reason:
        payload["reason_provided"] = True
    record_audit_event(
        action=action,
        actor_user=actor if getattr(actor, "is_authenticated", False) else None,
        entity_type=entity_type,
        entity_id=entity_id,
        changes=changes or {},
        metadata=payload,
    )


def _version_matches(instance, expected_updated_at):
    if expected_updated_at in (None, ""):
        return
    if isinstance(expected_updated_at, str):
        try:
            expected_updated_at = datetime.fromisoformat(expected_updated_at.replace("Z", "+00:00"))
        except ValueError:
            raise ValidationError({"expected_updated_at": "Use an ISO-8601 timestamp."})
    if timezone.is_naive(expected_updated_at):
        expected_updated_at = timezone.make_aware(expected_updated_at)
    if instance.updated_at != expected_updated_at:
        raise ValidationError({"expected_updated_at": "The catalogue record changed; refresh and retry."})


def _impact_for_category(category):
    facilities = FacilityDefinition.objects.filter(category=category)
    return {
        "facility_count": facilities.count(),
        "active_facility_count": facilities.filter(is_active=True).count(),
        "active_assignment_count": VenueFacility.objects.filter(facility__in=facilities, is_active=True).count()
        + VenueSpaceFacility.objects.filter(facility__in=facilities, is_active=True).count(),
        "retained_assignment_count": VenueFacility.objects.filter(facility__in=facilities, is_active=False).count()
        + VenueSpaceFacility.objects.filter(facility__in=facilities, is_active=False).count(),
    }


def _impact_for_facility(facility):
    return {
        "active_assignment_count": VenueFacility.objects.filter(facility=facility, is_active=True).count()
        + VenueSpaceFacility.objects.filter(facility=facility, is_active=True).count(),
        "retained_assignment_count": VenueFacility.objects.filter(facility=facility, is_active=False).count()
        + VenueSpaceFacility.objects.filter(facility=facility, is_active=False).count(),
    }


def _impact_for_layout(layout):
    return {
        "active_assignment_count": VenueLayoutCapacity.objects.filter(layout_type=layout, is_active=True).count()
        + VenueSpaceLayoutCapacity.objects.filter(layout_type=layout, is_active=True).count(),
        "retained_assignment_count": VenueLayoutCapacity.all_objects.filter(layout_type=layout, is_active=False).count()
        + VenueSpaceLayoutCapacity.all_objects.filter(layout_type=layout, is_active=False).count(),
    }


def _impact_token(*, entity_type, entity_id, rows, operation):
    stable_rows = sorted([
        [kind, identifier, active, updated.isoformat() if updated else None]
        for kind, identifier, active, updated in rows
    ])
    return hashlib.sha256(json.dumps([entity_type, str(entity_id), operation, stable_rows], sort_keys=True).encode()).hexdigest()


def category_impact(category, *, lock_assignments=False):
    facilities = list(FacilityDefinition.objects.filter(category=category).values_list("pk", "is_active", "updated_at"))
    venue_assignments = VenueFacility.objects.filter(facility__category=category)
    space_assignments = VenueSpaceFacility.objects.filter(facility__category=category)
    if lock_assignments:
        venue_assignments = venue_assignments.select_for_update()
        space_assignments = space_assignments.select_for_update()
    assignments = list(venue_assignments.values_list("pk", "is_active", "updated_at"))
    assignments += list(space_assignments.values_list("pk", "is_active", "updated_at"))
    payload = _impact_for_category(category)
    payload["impact_token"] = _impact_token(entity_type="FacilityCategory", entity_id=category.pk, operation="catalogue_category_mutation", rows=[*[('facility', pk, active, updated) for pk, active, updated in facilities], *[('assignment', pk, active, updated) for pk, active, updated in assignments]])
    return payload


def facility_impact(facility, *, lock_assignments=False):
    venue_assignments = VenueFacility.objects.filter(facility=facility)
    space_assignments = VenueSpaceFacility.objects.filter(facility=facility)
    if lock_assignments:
        venue_assignments = venue_assignments.select_for_update()
        space_assignments = space_assignments.select_for_update()
    assignments = list(venue_assignments.values_list("pk", "is_active", "updated_at"))
    assignments += list(space_assignments.values_list("pk", "is_active", "updated_at"))
    payload = _impact_for_facility(facility)
    payload["impact_token"] = _impact_token(entity_type="FacilityDefinition", entity_id=facility.pk, operation="catalogue_facility_mutation", rows=[('assignment', pk, active, updated) for pk, active, updated in assignments])
    return payload


def layout_impact(layout, *, lock_assignments=False):
    venue_assignments = VenueLayoutCapacity.all_objects.filter(layout_type=layout)
    space_assignments = VenueSpaceLayoutCapacity.all_objects.filter(layout_type=layout)
    if lock_assignments:
        venue_assignments = venue_assignments.select_for_update()
        space_assignments = space_assignments.select_for_update()
    assignments = list(venue_assignments.values_list("pk", "is_active", "updated_at"))
    assignments += list(space_assignments.values_list("pk", "is_active", "updated_at"))
    payload = _impact_for_layout(layout)
    payload["impact_token"] = _impact_token(entity_type="LayoutType", entity_id=layout.pk, operation="catalogue_layout_mutation", rows=[('assignment', pk, active, updated) for pk, active, updated in assignments])
    return payload


@transaction.atomic
def save_category(*, actor, request=None, category=None, reason=None, confirm=False, expected_updated_at=None, impact_token=None, **values):
    require_capability(actor, CATALOGUE_MUTATION_CAPABILITY, request)
    if category is None:
        category = FacilityCategory(**values)
        category.save()
        _audit(actor=actor, action=AuditEvent.Action.CATALOGUE_CREATED, entity_type="FacilityCategory", entity_id=category.public_id, changes={"name": category.name})
        return category
    category = FacilityCategory.objects.select_for_update().get(pk=category.pk)
    _version_matches(category, expected_updated_at)
    impact = category_impact(category, lock_assignments=True)
    changes = {field: value for field, value in values.items() if getattr(category, field) != value}
    lifecycle_change = "is_active" in changes and changes["is_active"] != category.is_active
    if (lifecycle_change or ("name" in changes and impact["facility_count"])) and not _trusted_admin(request):
        require_reason(reason, confirm)
        if impact_token != impact["impact_token"]:
            raise ValidationError({"impact_token": "The impact changed; refresh the impact preview and retry."})
    for field, value in values.items():
        setattr(category, field, value)
    category.save()
    action = AuditEvent.Action.CATALOGUE_REACTIVATED if lifecycle_change and category.is_active else AuditEvent.Action.CATALOGUE_DEACTIVATED if lifecycle_change else AuditEvent.Action.CATALOGUE_UPDATED
    _audit(actor=actor, action=action, entity_type="FacilityCategory", entity_id=category.public_id, changes={field: {"changed": True} for field in changes}, reason=reason, metadata={"impact": impact})
    return category


@transaction.atomic
def save_facility(*, actor, request=None, facility=None, reason=None, confirm=False, expected_updated_at=None, impact_token=None, **values):
    require_capability(actor, CATALOGUE_MUTATION_CAPABILITY, request)
    category = values.get("category")
    if category is not None and not category.is_active:
        raise ValidationError({"category": "Inactive categories cannot be newly associated."})
    if facility is None:
        facility = FacilityDefinition(**values)
        facility.save()
        _audit(actor=actor, action=AuditEvent.Action.CATALOGUE_CREATED, entity_type="FacilityDefinition", entity_id=facility.pk, changes={"name": facility.name})
        return facility
    facility = FacilityDefinition.objects.select_for_update().get(pk=facility.pk)
    _version_matches(facility, expected_updated_at)
    impact = facility_impact(facility, lock_assignments=True)
    changes = {field: value for field, value in values.items() if getattr(facility, f"{field}_id", getattr(facility, field, None)) != getattr(value, "pk", value)}
    lifecycle_change = "is_active" in changes and changes["is_active"] != facility.is_active
    if (lifecycle_change or ("name" in changes and impact["active_assignment_count"])) and not _trusted_admin(request):
        require_reason(reason, confirm)
        if impact_token != impact["impact_token"]:
            raise ValidationError({"impact_token": "The impact changed; refresh the impact preview and retry."})
    for field, value in values.items():
        setattr(facility, field, value)
    facility.save()
    action = AuditEvent.Action.CATALOGUE_REACTIVATED if lifecycle_change and facility.is_active else AuditEvent.Action.CATALOGUE_DEACTIVATED if lifecycle_change else AuditEvent.Action.CATALOGUE_UPDATED
    _audit(actor=actor, action=action, entity_type="FacilityDefinition", entity_id=facility.pk, changes={field: {"changed": True} for field in changes}, reason=reason, metadata={"impact": impact})
    return facility


@transaction.atomic
def save_layout_type(*, actor, request=None, layout_type=None, reason=None, confirm=False, expected_updated_at=None, impact_token=None, **values):
    require_capability(actor, LAYOUT_MUTATION_CAPABILITY, request)
    if layout_type is None:
        layout_type = LayoutType(**values)
        layout_type.save()
        _audit(actor=actor, action=AuditEvent.Action.CATALOGUE_CREATED, entity_type="LayoutType", entity_id=layout_type.public_id, changes={"name": layout_type.name})
        return layout_type
    layout_type = LayoutType.objects.select_for_update().get(pk=layout_type.pk)
    _version_matches(layout_type, expected_updated_at)
    impact = layout_impact(layout_type, lock_assignments=True)
    changes = {field: value for field, value in values.items() if getattr(layout_type, field) != value}
    lifecycle_change = "is_active" in changes and changes["is_active"] != layout_type.is_active
    if (lifecycle_change or ("name" in changes and impact["active_assignment_count"])) and not _trusted_admin(request):
        require_reason(reason, confirm)
        if impact_token != impact["impact_token"]:
            raise ValidationError({"impact_token": "The impact changed; refresh the impact preview and retry."})
    for field, value in values.items():
        setattr(layout_type, field, value)
    layout_type.save()
    action = AuditEvent.Action.CATALOGUE_REACTIVATED if lifecycle_change and layout_type.is_active else AuditEvent.Action.CATALOGUE_DEACTIVATED if lifecycle_change else AuditEvent.Action.CATALOGUE_UPDATED
    _audit(actor=actor, action=action, entity_type="LayoutType", entity_id=layout_type.public_id, changes={field: {"changed": True} for field in changes}, reason=reason, metadata={"impact": impact})
    return layout_type


@transaction.atomic
def reorder_catalogue(*, actor, request=None, model, identifiers, field="public_id", capability=CATALOGUE_MUTATION_CAPABILITY):
    require_capability(actor, capability, request)
    if not identifiers or len(identifiers) > BATCH_LIMIT or len(set(identifiers)) != len(identifiers):
        raise ValidationError({"identifiers": "Provide a unique non-empty list within the batch limit."})
    if len(identifiers) != model.objects.count():
        raise ValidationError({"identifiers": "The complete catalogue ordering is required."})
    rows = list(model.objects.select_for_update().filter(**{f"{field}__in": identifiers}))
    if len(rows) != len(identifiers):
        raise ValidationError({"identifiers": "All identifiers must reference existing catalogue records."})
    by_identifier = {str(getattr(row, field)): row for row in rows}
    now = timezone.now()
    for index, identifier in enumerate(identifiers, start=1):
        by_identifier[str(identifier)].display_order = index
        by_identifier[str(identifier)].updated_at = now
    model.objects.bulk_update(rows, ["display_order", "updated_at"])
    _audit(actor=actor, action=AuditEvent.Action.CATALOGUE_ORDERED, entity_type=model.__name__, entity_id=None, metadata={"count": len(rows)})
    return rows


def _resolve_facility_ids(ids):
    if len(ids) > BATCH_LIMIT or len(set(ids)) != len(ids):
        raise ValidationError({"facility_ids": "Facility identifiers must be unique and within the batch limit."})
    facilities = list(FacilityDefinition.objects.select_for_update().filter(id__in=ids))
    if len(facilities) != len(ids):
        raise ValidationError({"facility_ids": "All facility identifiers must reference existing active facilities."})
    if any(not facility.is_active for facility in facilities):
        raise ValidationError({"facility_ids": "Inactive facilities cannot be newly assigned."})
    return {facility.pk: facility for facility in facilities}


@transaction.atomic
def bulk_facility_impact(*, owner, facility_ids, space=False, lock_assignments=False):
    model = VenueSpaceFacility if space else VenueFacility
    owner_field = "space" if space else "venue"
    assignments_query = model.objects.filter(**{owner_field: owner, "facility_id__in": facility_ids})
    if lock_assignments:
        assignments_query = assignments_query.select_for_update()
    assignments = {row.facility_id: row for row in assignments_query}
    impact = {
        "requested_count": len(facility_ids),
        "existing_active_count": sum(1 for row in assignments.values() if row.is_active),
        "removed_assignment_count": sum(1 for row in assignments.values() if not row.is_active),
        "new_assignment_count": len(facility_ids) - len(assignments),
    }
    rows = [("assignment", row.pk, row.is_active, row.updated_at) for row in assignments.values()]
    impact["impact_token"] = _impact_token(entity_type=owner_field, entity_id=owner.pk, operation="bulk_facility_assignment", rows=rows)
    return impact


@transaction.atomic
def bulk_assign_facilities(*, owner, facility_ids, actor, request=None, space=False, notes_by_id=None, reactivate=False, reason=None, confirm=False, impact_token=None):
    require_capability(actor, ASSIGNMENT_CAPABILITY, request)
    if space:
        _, owner = _lock_nonarchived_space_for_write(owner)
        model, owner_field, entity_type = VenueSpaceFacility, "space", "VenueSpace"
    else:
        owner = _require_nonarchived_venue_for_write(owner)
        model, owner_field, entity_type = VenueFacility, "venue", "Venue"
    current_impact = bulk_facility_impact(owner=owner, facility_ids=facility_ids, space=space, lock_assignments=True)
    if impact_token != current_impact["impact_token"]:
        raise ValidationError({"impact_token": "The impact changed; refresh the impact preview and retry."})
    if current_impact["removed_assignment_count"] and reactivate:
        require_reason(reason, confirm)
    facilities = _resolve_facility_ids(facility_ids)
    notes_by_id = notes_by_id or {}
    rows = []
    restored = []
    for facility_id in facility_ids:
        facility = facilities[facility_id]
        assignment = model.objects.select_for_update().filter(**{owner_field: owner, "facility": facility}).first()
        if assignment is None:
            assignment = model(**{owner_field: owner, "facility": facility, "notes": notes_by_id.get(str(facility_id), ""), "is_active": True})
            assignment.save()
            rows.append(assignment)
        elif not assignment.is_active:
            if not reactivate:
                raise ValidationError({"facility_ids": "A removed assignment requires explicit reactivation."})
            assignment.is_active = True
            if str(facility_id) in notes_by_id:
                assignment.notes = notes_by_id[str(facility_id)]
            assignment.save(update_fields=["is_active", "notes", "updated_at"])
            restored.append(assignment)
            _audit(actor=actor, action=AuditEvent.Action.CATALOGUE_ASSIGNMENT_REACTIVATED, entity_type=entity_type, entity_id=owner.pk, metadata={"facility_id": facility.pk})
        elif str(facility_id) in notes_by_id:
            assignment.notes = notes_by_id[str(facility_id)]
            assignment.save(update_fields=["notes", "updated_at"])
    _audit(actor=actor, action=AuditEvent.Action.CATALOGUE_BULK_ASSIGNED, entity_type=entity_type, entity_id=owner.pk, reason=reason, metadata={"requested_count": len(facility_ids), "created_count": len(rows) - len(restored), "reactivated_count": len(restored), "impact_token": impact_token})
    return rows + restored
