import logging
from uuid import UUID

from django.core.exceptions import PermissionDenied, ValidationError as DjangoValidationError
from django.db.models import Q
from django.http import Http404
from rest_framework import status
from rest_framework.response import Response
from drf_spectacular.utils import extend_schema, extend_schema_view

from audit.models import AuditEvent
from events.catalogue_services import (
    BATCH_LIMIT,
    CATALOGUE_MUTATION_CAPABILITY,
    LAYOUT_MUTATION_CAPABILITY,
    _audit,
    _impact_for_category,
    _impact_for_facility,
    _impact_for_layout,
    bulk_facility_impact,
    category_impact,
    facility_impact,
    layout_impact,
    bulk_assign_facilities,
    reorder_catalogue,
    require_capability,
    save_category,
    save_facility,
    save_layout_type,
)
from events.models import (
    FacilityCategory,
    FacilityDefinition,
    LayoutType,
    Venue,
    VenueFacility,
    VenueSpace,
    VenueSpaceFacility,
)
from events.venue_serializers import VenueFacilitySerializer, VenueSpaceFacilitySerializer
from events.venue_views import VenueBaseView
from staff_access.models import CapabilityDefinition
from staff_access.permissions import user_has_capability
from .catalogue_serializers import (
    CatalogueImpactSerializer,
    CatalogueOrderSerializer,
    FacilityBulkAssignmentSerializer,
    FacilityCategoryCatalogueSerializer,
    FacilityDefinitionCatalogueSerializer,
    FacilityOrderSerializer,
    LayoutTypeCatalogueSerializer,
    CatalogueMutationSerializer,
)

logger = logging.getLogger(__name__)


def _denial(request, operation):
    from audit.models import AuditEvent
    from audit.services import record_audit_event

    try:
        record_audit_event(
            action=AuditEvent.Action.CATALOGUE_AUTHORIZATION_DENIED,
            actor_user=request.user if getattr(request.user, "is_authenticated", False) else None,
            entity_type="CatalogueAuthorization",
            entity_id=None,
            metadata={"operation": operation, "outcome": "DENIED"},
        )
    except Exception:
        logger.exception("Failed to persist catalogue authorization denial audit event.")
    return Response({"detail": "You do not have the required capability."}, status=status.HTTP_403_FORBIDDEN)


class CatalogueBaseView(VenueBaseView):
    def require(self, request, capability, operation):
        if not user_has_capability(request.user, capability, request=request):
            return _denial(request, operation)
        return None

    def require_any(self, request, capabilities, operation):
        if not any(user_has_capability(request.user, capability, request=request) for capability in capabilities):
            return _denial(request, operation)
        return None

    def mutate(self, request, callback):
        try:
            return callback()
        except PermissionDenied:
            return _denial(request, "catalogue_mutation")
        except DjangoValidationError as exc:
            return self.validation_error(exc)


def _catalogue_queryset(model, request):
    queryset = model.objects.all()
    active = request.query_params.get("active")
    if active in {"true", "false"}:
        queryset = queryset.filter(is_active=active == "true")
    search = request.query_params.get("q", "").strip()
    if search:
        queryset = queryset.filter(Q(name__icontains=search) | Q(description__icontains=search))
    return queryset


def _catalogue_record(model, identifier):
    try:
        return model.objects.get(public_id=identifier)
    except (model.DoesNotExist, ValueError, TypeError, DjangoValidationError):
        try:
            return model.objects.get(pk=int(identifier))
        except (model.DoesNotExist, ValueError, TypeError):
            raise Http404


def _facility_record(identifier):
    try:
        return FacilityDefinition.objects.get(pk=int(identifier))
    except (FacilityDefinition.DoesNotExist, TypeError, ValueError):
        raise Http404


def _split_command_data(data):
    command_fields = {"impact_token", "expected_updated_at", "confirm", "reason"}
    editable = {key: value for key, value in data.items() if key not in command_fields}
    metadata = {key: value for key, value in data.items() if key in command_fields}
    command = CatalogueMutationSerializer(data=metadata)
    command.is_valid(raise_exception=True)
    return editable, command.validated_data


def _safe_activity_value(value):
    if isinstance(value, dict):
        return {key: _safe_activity_value(item) for key, item in value.items() if key != "impact_token"}
    if isinstance(value, list):
        return [_safe_activity_value(item) for item in value]
    return value


@extend_schema_view(
    get=extend_schema(operation_id="catalogue_categories_list"),
    post=extend_schema(operation_id="catalogue_categories_create"),
)
class FacilityCategoryCatalogueView(CatalogueBaseView):
    def get(self, request):
        denial = self.require_any(
            request,
            (CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ, CATALOGUE_MUTATION_CAPABILITY),
            "facility_category_list",
        )
        if denial:
            return denial
        return Response(FacilityCategoryCatalogueSerializer(_catalogue_queryset(FacilityCategory, request), many=True).data)

    def post(self, request):
        denial = self.require(request, CATALOGUE_MUTATION_CAPABILITY, "facility_category_create")
        if denial:
            return denial
        serializer = FacilityCategoryCatalogueSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        result = self.mutate(request, lambda: save_category(actor=request.user, request=request, **serializer.validated_data))
        if isinstance(result, Response):
            return result
        return Response(FacilityCategoryCatalogueSerializer(result).data, status=status.HTTP_201_CREATED)


@extend_schema_view(
    get=extend_schema(operation_id="catalogue_categories_retrieve"),
    patch=extend_schema(operation_id="catalogue_categories_update"),
)
class FacilityCategoryCatalogueDetailView(CatalogueBaseView):
    def _get(self, pk):
        return _catalogue_record(FacilityCategory, pk)

    def get(self, request, pk):
        denial = self.require_any(
            request,
            (CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ, CATALOGUE_MUTATION_CAPABILITY),
            "facility_category_detail",
        )
        if denial:
            return denial
        return Response(FacilityCategoryCatalogueSerializer(self._get(pk)).data)

    def patch(self, request, pk):
        denial = self.require(request, CATALOGUE_MUTATION_CAPABILITY, "facility_category_update")
        if denial:
            return denial
        instance = self._get(pk)
        payload, meta = _split_command_data(request.data)
        serializer = FacilityCategoryCatalogueSerializer(instance, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        result = self.mutate(request, lambda: save_category(actor=request.user, request=request, category=instance, **meta, **serializer.validated_data))
        if isinstance(result, Response):
            return result
        return Response(FacilityCategoryCatalogueSerializer(result).data)

    def get_impact(self, request, pk):
        denial = self.require(request, CATALOGUE_MUTATION_CAPABILITY, "facility_category_impact")
        if denial:
            return denial
        category = self._get(pk)
        return Response({"catalogue_type": "facility_category", "id": category.public_id, "impact": _impact_for_category(category)})


@extend_schema_view(
    get=extend_schema(operation_id="catalogue_facilities_list"),
    post=extend_schema(operation_id="catalogue_facilities_create"),
)
class FacilityDefinitionCatalogueView(CatalogueBaseView):
    def get(self, request):
        denial = self.require_any(
            request,
            (CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ, CATALOGUE_MUTATION_CAPABILITY),
            "facility_list",
        )
        if denial:
            return denial
        queryset = _catalogue_queryset(FacilityDefinition, request).select_related("category")
        category = request.query_params.get("category")
        if category:
            try:
                category = UUID(category)
            except (TypeError, ValueError):
                return Response({"category": ["Use a valid category public UUID."]}, status=status.HTTP_400_BAD_REQUEST)
            queryset = queryset.filter(category__public_id=category)
        return Response(FacilityDefinitionCatalogueSerializer(queryset.order_by("category__display_order", "name", "id"), many=True).data)

    def post(self, request):
        denial = self.require(request, CATALOGUE_MUTATION_CAPABILITY, "facility_create")
        if denial:
            return denial
        serializer = FacilityDefinitionCatalogueSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        result = self.mutate(request, lambda: save_facility(actor=request.user, request=request, **serializer.validated_data))
        if isinstance(result, Response):
            return result
        return Response(FacilityDefinitionCatalogueSerializer(result).data, status=status.HTTP_201_CREATED)


@extend_schema_view(
    get=extend_schema(operation_id="catalogue_facilities_retrieve"),
    patch=extend_schema(operation_id="catalogue_facilities_update"),
)
class FacilityDefinitionCatalogueDetailView(CatalogueBaseView):
    def _get(self, pk):
        try:
            return FacilityDefinition.objects.get(pk=pk)
        except FacilityDefinition.DoesNotExist:
            raise Http404

    def get(self, request, pk):
        denial = self.require_any(
            request,
            (CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ, CATALOGUE_MUTATION_CAPABILITY),
            "facility_detail",
        )
        if denial:
            return denial
        return Response(FacilityDefinitionCatalogueSerializer(self._get(pk)).data)

    def patch(self, request, pk):
        denial = self.require(request, CATALOGUE_MUTATION_CAPABILITY, "facility_update")
        if denial:
            return denial
        instance = self._get(pk)
        payload, meta = _split_command_data(request.data)
        serializer = FacilityDefinitionCatalogueSerializer(instance, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        result = self.mutate(request, lambda: save_facility(actor=request.user, request=request, facility=instance, **meta, **serializer.validated_data))
        if isinstance(result, Response):
            return result
        return Response(FacilityDefinitionCatalogueSerializer(result).data)

    def get_impact(self, request, pk):
        denial = self.require(request, CATALOGUE_MUTATION_CAPABILITY, "facility_impact")
        if denial:
            return denial
        facility = self._get(pk)
        return Response({"catalogue_type": "facility", "id": facility.pk, "impact": _impact_for_facility(facility)})


@extend_schema_view(
    get=extend_schema(operation_id="catalogue_layout_types_list"),
    post=extend_schema(operation_id="catalogue_layout_types_create"),
)
class LayoutTypeCatalogueView(CatalogueBaseView):
    def get(self, request):
        denial = self.require_any(
            request,
            (CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ, LAYOUT_MUTATION_CAPABILITY),
            "layout_type_list",
        )
        if denial:
            return denial
        return Response(LayoutTypeCatalogueSerializer(_catalogue_queryset(LayoutType, request), many=True).data)

    def post(self, request):
        denial = self.require(request, LAYOUT_MUTATION_CAPABILITY, "layout_type_create")
        if denial:
            return denial
        serializer = LayoutTypeCatalogueSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        result = self.mutate(request, lambda: save_layout_type(actor=request.user, request=request, **serializer.validated_data))
        if isinstance(result, Response):
            return result
        return Response(LayoutTypeCatalogueSerializer(result).data, status=status.HTTP_201_CREATED)


@extend_schema_view(
    get=extend_schema(operation_id="catalogue_layout_types_retrieve"),
    patch=extend_schema(operation_id="catalogue_layout_types_update"),
)
class LayoutTypeCatalogueDetailView(CatalogueBaseView):
    def _get(self, pk):
        return _catalogue_record(LayoutType, pk)

    def get(self, request, pk):
        denial = self.require_any(
            request,
            (CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ, LAYOUT_MUTATION_CAPABILITY),
            "layout_type_detail",
        )
        if denial:
            return denial
        return Response(LayoutTypeCatalogueSerializer(self._get(pk)).data)

    def patch(self, request, pk):
        denial = self.require(request, LAYOUT_MUTATION_CAPABILITY, "layout_type_update")
        if denial:
            return denial
        instance = self._get(pk)
        payload, meta = _split_command_data(request.data)
        serializer = LayoutTypeCatalogueSerializer(instance, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        result = self.mutate(request, lambda: save_layout_type(actor=request.user, request=request, layout_type=instance, **meta, **serializer.validated_data))
        if isinstance(result, Response):
            return result
        return Response(LayoutTypeCatalogueSerializer(result).data)

    def get_impact(self, request, pk):
        denial = self.require(request, LAYOUT_MUTATION_CAPABILITY, "layout_type_impact")
        if denial:
            return denial
        layout = self._get(pk)
        return Response({"catalogue_type": "layout_type", "id": layout.public_id, "impact": _impact_for_layout(layout)})


class CatalogueImpactView(CatalogueBaseView):
    def get(self, request, entity_type, pk):
        if entity_type == "category":
            denial = self.require(request, CATALOGUE_MUTATION_CAPABILITY, "facility_category_impact")
            if denial:
                return denial
            record = _catalogue_record(FacilityCategory, pk)
            return Response({"catalogue_type": "facility_category", "id": record.public_id, "updated_at": record.updated_at, "impact": category_impact(record)})
        if entity_type == "facility":
            denial = self.require(request, CATALOGUE_MUTATION_CAPABILITY, "facility_impact")
            if denial:
                return denial
            record = _facility_record(pk)
            return Response({"catalogue_type": "facility", "id": record.pk, "updated_at": record.updated_at, "impact": facility_impact(record)})
        if entity_type == "layout":
            denial = self.require(request, LAYOUT_MUTATION_CAPABILITY, "layout_type_impact")
            if denial:
                return denial
            record = _catalogue_record(LayoutType, pk)
            return Response({"catalogue_type": "layout_type", "id": record.public_id, "updated_at": record.updated_at, "impact": layout_impact(record)})
        raise Http404


class CatalogueActivityView(CatalogueBaseView):
    def get(self, request, entity_type, entity_id):
        capability = {
            "FacilityCategory": CATALOGUE_MUTATION_CAPABILITY,
            "FacilityDefinition": CATALOGUE_MUTATION_CAPABILITY,
            "LayoutType": LAYOUT_MUTATION_CAPABILITY,
        }.get(entity_type)
        if entity_type == "EventsCatalogue":
            if entity_id != "events.0009_catalogue_foundation":
                raise Http404
            denial = self.require(request, CATALOGUE_MUTATION_CAPABILITY, "catalogue_activity")
            if denial:
                return denial
            denial = self.require(request, LAYOUT_MUTATION_CAPABILITY, "catalogue_activity")
            if denial:
                return denial
            entity_ids = [str(entity_id)]
        elif capability is None:
            raise Http404
        else:
            denial = self.require(request, capability, "catalogue_activity")
            if denial:
                return denial
            if entity_type == "FacilityCategory":
                record = _catalogue_record(FacilityCategory, entity_id)
                entity_ids = [str(record.public_id), str(record.pk)]
            elif entity_type == "LayoutType":
                record = _catalogue_record(LayoutType, entity_id)
                entity_ids = [str(record.public_id), str(record.pk)]
            else:
                record = _facility_record(entity_id)
                entity_ids = [str(record.pk)]
        rows = AuditEvent.objects.filter(entity_type=entity_type, entity_id__in=entity_ids, action__startswith="CATALOGUE_").order_by("-occurred_at", "-id")[:100]
        return Response([{
            "id": row.id,
            "action": row.action,
            "occurred_at": row.occurred_at,
            "actor_id": row.actor_user_id,
            "provenance_source": row.provenance_source,
            "changes": {str(key): {"changed": True} for key in (row.changes or {})},
            "metadata": _safe_activity_value({key: row.metadata[key] for key in ("source", "facility_categories", "facility_definitions", "layout_types", "operation", "outcome", "reason_provided", "impact") if key in (row.metadata or {})}),
        } for row in rows])


class CatalogueLifecycleView(CatalogueBaseView):
    def post(self, request, entity_type, pk):
        payload = dict(request.data)
        action = payload.pop("action", None)
        if action not in {"deactivate", "reactivate"}:
            return Response({"action": ["Use deactivate or reactivate."]}, status=status.HTTP_400_BAD_REQUEST)
        capability = LAYOUT_MUTATION_CAPABILITY if entity_type == "layout" else CATALOGUE_MUTATION_CAPABILITY
        denial = self.require(request, capability, "catalogue_lifecycle")
        if denial:
            return denial
        command = CatalogueMutationSerializer(data=payload)
        command.is_valid(raise_exception=True)
        metadata = command.validated_data
        try:
            if entity_type == "category":
                instance = _catalogue_record(FacilityCategory, pk)
                callback = save_category
                serializer_class = FacilityCategoryCatalogueSerializer
            elif entity_type == "facility":
                instance = _facility_record(pk)
                callback = save_facility
                serializer_class = FacilityDefinitionCatalogueSerializer
            elif entity_type == "layout":
                instance = _catalogue_record(LayoutType, pk)
                callback = save_layout_type
                serializer_class = LayoutTypeCatalogueSerializer
            else:
                raise Http404
        except (FacilityCategory.DoesNotExist, FacilityDefinition.DoesNotExist, LayoutType.DoesNotExist):
            raise Http404
        result = self.mutate(request, lambda: callback(
            actor=request.user,
            request=request,
            **({"category": instance} if entity_type == "category" else {"facility": instance} if entity_type == "facility" else {"layout_type": instance}),
            is_active=action == "reactivate",
            **metadata,
        ))
        if isinstance(result, Response):
            return result
        return Response(serializer_class(result).data)


class CatalogueReorderView(CatalogueBaseView):
    model = None
    capability = CATALOGUE_MUTATION_CAPABILITY
    serializer_class = CatalogueOrderSerializer

    def post(self, request):
        denial = self.require(request, self.capability, "catalogue_reorder")
        if denial:
            return denial
        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        rows = self.mutate(request, lambda: reorder_catalogue(actor=request.user, request=request, model=self.model, capability=self.capability, **serializer.validated_data))
        if isinstance(rows, Response):
            return rows
        return Response({"updated": len(rows)})


class FacilityCategoryReorderView(CatalogueReorderView):
    model = FacilityCategory


class LayoutTypeReorderView(CatalogueReorderView):
    model = LayoutType
    capability = LAYOUT_MUTATION_CAPABILITY


class FacilityBulkAssignmentView(CatalogueBaseView):
    space = False

    def post(self, request, venue_pk, space_pk=None):
        if not user_has_capability(request.user, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_MANAGE, request=request):
            return _denial(request, "facility_bulk_assignment")
        serializer = FacilityBulkAssignmentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            owner = VenueSpace.objects.get(pk=space_pk, venue_id=venue_pk) if self.space else Venue.objects.get(pk=venue_pk)
        except (Venue.DoesNotExist, VenueSpace.DoesNotExist):
            raise Http404
        values = dict(serializer.validated_data)
        reason = values.pop("reason", None)
        confirm = values.pop("confirm", False)
        impact_token = values.pop("impact_token", None)
        result = self.mutate(request, lambda: bulk_assign_facilities(owner=owner, actor=request.user, request=request, space=self.space, reason=reason, confirm=confirm, impact_token=impact_token, **values))
        if isinstance(result, Response):
            return result
        serializer_class = VenueSpaceFacilitySerializer if self.space else VenueFacilitySerializer
        return Response(serializer_class(result, many=True).data)


class SpaceFacilityBulkAssignmentView(FacilityBulkAssignmentView):
    space = True


class FacilityBulkImpactView(CatalogueBaseView):
    space = False

    def get(self, request, venue_pk, space_pk=None):
        if not user_has_capability(request.user, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_MANAGE, request=request):
            return _denial(request, "facility_bulk_impact")
        raw_ids = request.query_params.get("facility_ids", "")
        try:
            facility_ids = [int(value) for value in raw_ids.split(",") if value.strip()]
        except ValueError:
            return Response({"facility_ids": ["Facility identifiers must be integers."]}, status=status.HTTP_400_BAD_REQUEST)
        if not facility_ids or len(facility_ids) > BATCH_LIMIT or len(set(facility_ids)) != len(facility_ids):
            return Response({"facility_ids": ["Provide unique facility identifiers within the batch limit."]}, status=status.HTTP_400_BAD_REQUEST)
        try:
            owner = VenueSpace.objects.get(pk=space_pk, venue_id=venue_pk) if self.space else Venue.objects.get(pk=venue_pk)
        except (Venue.DoesNotExist, VenueSpace.DoesNotExist):
            raise Http404
        return Response(bulk_facility_impact(owner=owner, facility_ids=facility_ids, space=self.space))


class SpaceFacilityBulkImpactView(FacilityBulkImpactView):
    space = True
