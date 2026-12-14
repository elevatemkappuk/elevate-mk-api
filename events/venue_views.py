import logging

from django.core.exceptions import PermissionDenied, ValidationError as DjangoValidationError
from django.db.models import Q
from django.http import Http404
from rest_framework import permissions, status
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView
from drf_spectacular.utils import extend_schema, extend_schema_view

from accounts.authentication import CRM_SESSION_AUTHENTICATION_CLASSES
from audit.models import AuditEvent
from audit.services import record_audit_event
from events.models import (
    Event, EventSeries, FacilityDefinition, Venue, VenueContact, VenueFacility,
    VenueHireRate, VenueLayoutCapacity, VenueSpace, VenueSpaceFacility,
    VenueSpaceHireRate, VenueSpaceLayoutCapacity,
)
from events.location_contract import redact_location_audit_payload
from events.venue_serializers import (
    DuplicateVenueSerializer, FacilityDefinitionSerializer, LifecycleActionSerializer,
    VenueContactSerializer, VenueFacilitySerializer, VenueHireRateSerializer,
    VenueLayoutCapacitySerializer, VenueManagementSerializer, VenueSpaceFacilitySerializer,
    VenueSpaceHireRateSerializer, VenueSpaceLayoutCapacitySerializer, VenueSpaceSerializer,
)
from events.venue_services import (
    VenueDependencyValidationError, assign_facility, create_space, create_venue, location_dependencies,
    normalized_duplicate_candidates, remove_space_layout, remove_venue_layout, save_contact, save_facility_definition,
    save_space_rate, save_venue_rate, transition_space, transition_venue,
    update_space, update_venue, upsert_space_layout, upsert_venue_layout,
)
from events.catalogue_services import CATALOGUE_MUTATION_CAPABILITY
from staff_access.models import CapabilityDefinition
from staff_access.permissions import HasCrmOperationalAccess, user_has_capability

logger = logging.getLogger(__name__)


class VenueBaseView(APIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [permissions.IsAuthenticated, HasCrmOperationalAccess]

    def allowed(self, request, capability):
        return user_has_capability(request.user, capability, request=request)

    def deny(self):
        request = getattr(self, "request", None)
        if request is not None and request.method in {"POST", "PATCH", "DELETE"} and any(segment in request.path_info for segment in ("/facilities/", "/layouts/", "/catalogue/")):
            try:
                record_audit_event(
                    action=AuditEvent.Action.CATALOGUE_AUTHORIZATION_DENIED,
                    actor_user=request.user if getattr(request.user, "is_authenticated", False) else None,
                    entity_type="CatalogueAuthorization",
                    entity_id=None,
                    metadata={"operation": request.method, "outcome": "DENIED"},
                )
            except Exception:
                logger.exception("Failed to persist catalogue authorization denial audit event.")
        return Response({"detail": "You do not have the required capability."}, status=status.HTTP_403_FORBIDDEN)

    def validation_error(self, exc):
        detail = dict(getattr(exc, "message_dict", {"detail": exc.messages}))
        if isinstance(exc, VenueDependencyValidationError):
            detail["dependencies"] = exc.dependencies
        return Response(detail, status=status.HTTP_400_BAD_REQUEST)


def _audit_response(entity_type, entity_id, *, limit=100):
    rows = AuditEvent.objects.filter(entity_type=entity_type, entity_id=str(entity_id)).order_by("-occurred_at", "-id")[:limit]
    def safe_metadata(metadata):
        metadata = metadata or {}
        return {
            key: metadata[key]
            for key in ("operation", "outcome", "reason_provided")
            if key in metadata
        } | ({"fields": sorted(str(field) for field in metadata["fields"])} if isinstance(metadata.get("fields"), (list, tuple)) else {})

    def safe_changes(changes):
        changes = redact_location_audit_payload(changes or {})
        if not isinstance(changes, dict):
            return {"changed": True}
        return {str(key): {"changed": True} for key in changes}

    return [{
        "id": row.id,
        "action": row.action,
        "occurred_at": row.occurred_at,
        "actor_id": row.actor_user_id,
        "metadata": safe_metadata(row.metadata),
        "changes": safe_changes(row.changes),
    } for row in rows]


def _safe_mutation_response(*, request, instance, serializer_class, capability):
    if user_has_capability(request.user, capability, request=request):
        return serializer_class(instance, context={"request": request}).data
    return {"id": instance.pk}


@extend_schema_view(get=extend_schema(operation_id="venues_list"), post=extend_schema(operation_id="venues_create"))
class VenueDirectoryView(VenueBaseView):
    def get(self, request):
        if not self.allowed(request, CapabilityDefinition.EVENTS_READ):
            return self.deny()
        queryset = Venue.objects.all()
        lifecycle = request.query_params.get("lifecycle")
        if lifecycle:
            queryset = queryset.filter(lifecycle_state__in=[value.strip().upper() for value in lifecycle.split(",")])
        else:
            queryset = queryset.filter(lifecycle_state__in=["ACTIVE", "INACTIVE"])
        query = request.query_params.get("q", "").strip()
        if query:
            queryset = queryset.filter(Q(name__icontains=query) | Q(town__icontains=query) | Q(postcode__icontains=query))
        facility = request.query_params.get("facility")
        if facility:
            if not self.allowed(request, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ):
                return self.deny()
            queryset = queryset.filter(facilities__facility__slug=facility, facilities__is_active=True)
        queryset = queryset.order_by("name", "id").distinct()
        serializer = VenueManagementSerializer(queryset, many=True, context={"request": request})
        if "page" not in request.query_params and "page_size" not in request.query_params:
            return Response(serializer.data)
        paginator = PageNumberPagination()
        try:
            requested_page_size = int(request.query_params.get("page_size", 50))
        except (TypeError, ValueError):
            return Response({"page_size": ["page_size must be an integer."]}, status=status.HTTP_400_BAD_REQUEST)
        if requested_page_size < 1:
            return Response({"page_size": ["page_size must be greater than zero."]}, status=status.HTTP_400_BAD_REQUEST)
        paginator.page_size = min(requested_page_size, 100)
        page = paginator.paginate_queryset(queryset, request, view=self)
        return paginator.get_paginated_response(VenueManagementSerializer(page, many=True, context={"request": request}).data)

    def post(self, request):
        if not self.allowed(request, CapabilityDefinition.EVENTS_VENUE_MANAGE):
            return self.deny()
        serializer = VenueManagementSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        try:
            venue = create_venue(actor=request.user, request=request, **serializer.validated_data)
        except (DjangoValidationError, PermissionDenied) as exc:
            return self.validation_error(exc) if isinstance(exc, DjangoValidationError) else self.deny()
        return Response(VenueManagementSerializer(venue, context={"request": request}).data, status=status.HTTP_201_CREATED)


@extend_schema_view(get=extend_schema(operation_id="venues_retrieve"), patch=extend_schema(operation_id="venues_update"))
class VenueDetailView(VenueBaseView):
    def get_object(self, pk):
        return Venue.objects.get(pk=pk)

    def get(self, request, pk):
        if not self.allowed(request, CapabilityDefinition.EVENTS_READ):
            return self.deny()
        try:
            venue = self.get_object(pk)
        except Venue.DoesNotExist:
            raise Http404
        return Response(VenueManagementSerializer(venue, context={"request": request}).data)

    def patch(self, request, pk):
        try:
            venue = self.get_object(pk)
        except Venue.DoesNotExist:
            raise Http404
        serializer = VenueManagementSerializer(venue, data=request.data, partial=True, context={"request": request})
        serializer.is_valid(raise_exception=True)
        try:
            venue = update_venue(venue=venue, actor=request.user, request=request, **serializer.validated_data)
        except PermissionDenied:
            return self.deny()
        except DjangoValidationError as exc:
            return self.validation_error(exc)
        return Response(VenueManagementSerializer(venue, context={"request": request}).data)


class VenueLifecycleView(VenueBaseView):
    def post(self, request, pk):
        serializer = LifecycleActionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            venue = transition_venue(venue=Venue.objects.get(pk=pk), actor=request.user, request=request, **serializer.validated_data)
        except Venue.DoesNotExist:
            raise Http404
        except PermissionDenied:
            return self.deny()
        except DjangoValidationError as exc:
            return self.validation_error(exc)
        return Response(VenueManagementSerializer(venue, context={"request": request}).data)


class VenueDependenciesView(VenueBaseView):
    def get(self, request, pk):
        if not self.allowed(request, CapabilityDefinition.EVENTS_READ):
            return self.deny()
        try:
            return Response(location_dependencies(venue=Venue.objects.get(pk=pk)))
        except Venue.DoesNotExist:
            raise Http404


class VenueActivityView(VenueBaseView):
    def get(self, request, pk):
        if not self.allowed(request, CapabilityDefinition.EVENTS_READ):
            return self.deny()
        if not Venue.objects.filter(pk=pk).exists():
            raise Http404
        return Response(_audit_response("Venue", pk))


class VenueAssociationsView(VenueBaseView):
    def get(self, request, pk):
        if not self.allowed(request, CapabilityDefinition.EVENTS_READ):
            return self.deny()
        if not Venue.objects.filter(pk=pk).exists():
            raise Http404
        return Response({
            "events": list(Event.objects.filter(venue_id=pk).order_by("-start_at", "id").values("id", "name", "start_at", "status", "publication_status")[:100]),
            "series": list(EventSeries.objects.filter(Q(venue_id=pk) | Q(venue_space__venue_id=pk)).order_by("-first_start_at", "id").values("id", "title", "first_start_at", "is_active")[:100]),
        })


class VenueDuplicateView(VenueBaseView):
    def post(self, request):
        if not self.allowed(request, CapabilityDefinition.EVENTS_VENUE_MANAGE):
            return self.deny()
        serializer = DuplicateVenueSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return Response({"candidates": normalized_duplicate_candidates(**serializer.validated_data)})


@extend_schema_view(
    get=extend_schema(operation_id="venue_spaces_list"),
    post=extend_schema(operation_id="venue_spaces_create"),
)
class VenueSpaceListCreateView(VenueBaseView):
    def get(self, request, venue_pk):
        if not self.allowed(request, CapabilityDefinition.EVENTS_READ):
            return self.deny()
        if not Venue.objects.filter(pk=venue_pk).exists():
            raise Http404
        spaces = VenueSpace.objects.filter(venue_id=venue_pk).order_by("name", "id")
        return Response(VenueSpaceSerializer(spaces, many=True, context={"request": request}).data)

    def post(self, request, venue_pk):
        serializer = VenueSpaceSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        try:
            space = create_space(venue=Venue.objects.get(pk=venue_pk), actor=request.user, request=request, **serializer.validated_data)
        except Venue.DoesNotExist:
            raise Http404
        except PermissionDenied:
            return self.deny()
        except DjangoValidationError as exc:
            return self.validation_error(exc)
        return Response(VenueSpaceSerializer(space, context={"request": request}).data, status=status.HTTP_201_CREATED)


@extend_schema_view(
    get=extend_schema(operation_id="venue_spaces_retrieve"),
    patch=extend_schema(operation_id="venue_spaces_update"),
)
class VenueSpaceDetailView(VenueBaseView):
    def get_space(self, venue_pk, pk):
        return VenueSpace.objects.get(pk=pk, venue_id=venue_pk)

    def get(self, request, venue_pk, pk):
        if not self.allowed(request, CapabilityDefinition.EVENTS_READ):
            return self.deny()
        try:
            return Response(VenueSpaceSerializer(self.get_space(venue_pk, pk), context={"request": request}).data)
        except VenueSpace.DoesNotExist:
            raise Http404

    def patch(self, request, venue_pk, pk):
        try:
            space = self.get_space(venue_pk, pk)
        except VenueSpace.DoesNotExist:
            raise Http404
        serializer = VenueSpaceSerializer(space, data=request.data, partial=True, context={"request": request})
        serializer.is_valid(raise_exception=True)
        try:
            space = update_space(space=space, actor=request.user, request=request, **serializer.validated_data)
        except PermissionDenied:
            return self.deny()
        except DjangoValidationError as exc:
            return self.validation_error(exc)
        return Response(VenueSpaceSerializer(space, context={"request": request}).data)


class VenueSpaceLifecycleView(VenueBaseView):
    def post(self, request, venue_pk, pk):
        serializer = LifecycleActionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            space = VenueSpace.objects.get(pk=pk, venue_id=venue_pk)
            space = transition_space(space=space, actor=request.user, request=request, **serializer.validated_data)
        except VenueSpace.DoesNotExist:
            raise Http404
        except PermissionDenied:
            return self.deny()
        except DjangoValidationError as exc:
            return self.validation_error(exc)
        return Response(VenueSpaceSerializer(space, context={"request": request}).data)


class VenueSpaceDependenciesView(VenueBaseView):
    def get(self, request, venue_pk, pk):
        if not self.allowed(request, CapabilityDefinition.EVENTS_READ):
            return self.deny()
        try:
            return Response(location_dependencies(space=VenueSpace.objects.get(pk=pk, venue_id=venue_pk)))
        except VenueSpace.DoesNotExist:
            raise Http404


class VenueSpaceActivityView(VenueBaseView):
    def get(self, request, venue_pk, pk):
        if not self.allowed(request, CapabilityDefinition.EVENTS_READ):
            return self.deny()
        if not VenueSpace.objects.filter(pk=pk, venue_id=venue_pk).exists():
            raise Http404
        return Response(_audit_response("VenueSpace", pk))


class VenueLayoutView(VenueBaseView):
    def get(self, request, venue_pk):
        if not self.allowed(request, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ):
            return self.deny()
        queryset = VenueLayoutCapacity.objects.filter(venue_id=venue_pk)
        if request.query_params.get("include_removed") == "true":
            if not self.allowed(request, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_MANAGE):
                return self.deny()
            queryset = VenueLayoutCapacity.all_objects.filter(venue_id=venue_pk)
        return Response(VenueLayoutCapacitySerializer(queryset, many=True).data)

    def post(self, request, venue_pk):
        serializer = VenueLayoutCapacitySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            layout = upsert_venue_layout(venue=Venue.objects.get(pk=venue_pk), actor=request.user, request=request, **serializer.validated_data)
        except Venue.DoesNotExist:
            raise Http404
        except PermissionDenied:
            return self.deny()
        except DjangoValidationError as exc:
            return self.validation_error(exc)
        return Response(_safe_mutation_response(request=request, instance=layout, serializer_class=VenueLayoutCapacitySerializer, capability=CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ), status=status.HTTP_201_CREATED)


class VenueSpaceLayoutView(VenueBaseView):
    def get(self, request, venue_pk, space_pk):
        if not self.allowed(request, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ):
            return self.deny()
        queryset = VenueSpaceLayoutCapacity.objects.filter(space_id=space_pk, space__venue_id=venue_pk)
        if request.query_params.get("include_removed") == "true":
            if not self.allowed(request, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_MANAGE):
                return self.deny()
            queryset = VenueSpaceLayoutCapacity.all_objects.filter(space_id=space_pk, space__venue_id=venue_pk)
        return Response(VenueSpaceLayoutCapacitySerializer(queryset, many=True).data)

    def post(self, request, venue_pk, space_pk):
        serializer = VenueSpaceLayoutCapacitySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            layout = upsert_space_layout(space=VenueSpace.objects.get(pk=space_pk, venue_id=venue_pk), actor=request.user, request=request, **serializer.validated_data)
        except VenueSpace.DoesNotExist:
            raise Http404
        except PermissionDenied:
            return self.deny()
        except DjangoValidationError as exc:
            return self.validation_error(exc)
        return Response(_safe_mutation_response(request=request, instance=layout, serializer_class=VenueSpaceLayoutCapacitySerializer, capability=CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ), status=status.HTTP_201_CREATED)


class VenueLayoutDetailView(VenueBaseView):
    def patch(self, request, venue_pk, pk):
        try:
            layout = VenueLayoutCapacity.all_objects.get(pk=pk, venue_id=venue_pk)
        except VenueLayoutCapacity.DoesNotExist:
            raise Http404
        serializer = VenueLayoutCapacitySerializer(layout, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        try:
            values = dict(serializer.validated_data)
            values.setdefault("layout_type", layout.layout_type)
            values.setdefault("capacity", layout.capacity)
            values.setdefault("is_active", layout.is_active)
            values["assignment"] = layout
            saved = upsert_venue_layout(venue=layout.venue, actor=request.user, request=request, **values)
        except PermissionDenied:
            return self.deny()
        except DjangoValidationError as exc:
            return self.validation_error(exc)
        return Response(VenueLayoutCapacitySerializer(saved).data)

    def delete(self, request, venue_pk, pk):
        try:
            layout = VenueLayoutCapacity.all_objects.get(pk=pk, venue_id=venue_pk)
            remove_venue_layout(layout=layout, actor=request.user, request=request)
        except VenueLayoutCapacity.DoesNotExist:
            raise Http404
        except PermissionDenied:
            return self.deny()
        return Response(status=status.HTTP_204_NO_CONTENT)


class VenueSpaceLayoutDetailView(VenueBaseView):
    def patch(self, request, venue_pk, space_pk, pk):
        try:
            layout = VenueSpaceLayoutCapacity.all_objects.get(pk=pk, space_id=space_pk, space__venue_id=venue_pk)
        except VenueSpaceLayoutCapacity.DoesNotExist:
            raise Http404
        serializer = VenueSpaceLayoutCapacitySerializer(layout, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        try:
            values = dict(serializer.validated_data)
            values.setdefault("layout_type", layout.layout_type)
            values.setdefault("capacity", layout.capacity)
            values.setdefault("is_active", layout.is_active)
            values["assignment"] = layout
            saved = upsert_space_layout(space=layout.space, actor=request.user, request=request, **values)
        except PermissionDenied:
            return self.deny()
        except DjangoValidationError as exc:
            return self.validation_error(exc)
        return Response(VenueSpaceLayoutCapacitySerializer(saved).data)

    def delete(self, request, venue_pk, space_pk, pk):
        try:
            layout = VenueSpaceLayoutCapacity.all_objects.get(pk=pk, space_id=space_pk, space__venue_id=venue_pk)
            remove_space_layout(layout=layout, actor=request.user, request=request)
        except VenueSpaceLayoutCapacity.DoesNotExist:
            raise Http404
        except PermissionDenied:
            return self.deny()
        return Response(status=status.HTTP_204_NO_CONTENT)


class VenueRateView(VenueBaseView):
    def get(self, request, venue_pk):
        if not self.allowed(request, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ):
            return self.deny()
        return Response(VenueHireRateSerializer(VenueHireRate.objects.filter(venue_id=venue_pk), many=True).data)

    def post(self, request, venue_pk):
        serializer = VenueHireRateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            rate = save_venue_rate(venue=Venue.objects.get(pk=venue_pk), actor=request.user, request=request, **serializer.validated_data)
        except Venue.DoesNotExist:
            raise Http404
        except PermissionDenied:
            return self.deny()
        except DjangoValidationError as exc:
            return self.validation_error(exc)
        return Response(_safe_mutation_response(request=request, instance=rate, serializer_class=VenueHireRateSerializer, capability=CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ), status=status.HTTP_201_CREATED)


class VenueSpaceRateView(VenueBaseView):
    def get(self, request, venue_pk, space_pk):
        if not self.allowed(request, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ):
            return self.deny()
        return Response(VenueSpaceHireRateSerializer(VenueSpaceHireRate.objects.filter(space_id=space_pk, space__venue_id=venue_pk), many=True).data)

    def post(self, request, venue_pk, space_pk):
        serializer = VenueSpaceHireRateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            rate = save_space_rate(space=VenueSpace.objects.get(pk=space_pk, venue_id=venue_pk), actor=request.user, request=request, **serializer.validated_data)
        except VenueSpace.DoesNotExist:
            raise Http404
        except PermissionDenied:
            return self.deny()
        except DjangoValidationError as exc:
            return self.validation_error(exc)
        return Response(_safe_mutation_response(request=request, instance=rate, serializer_class=VenueSpaceHireRateSerializer, capability=CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ), status=status.HTTP_201_CREATED)


class FacilityDefinitionView(VenueBaseView):
    def get(self, request):
        if not self.allowed(request, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ):
            return self.deny()
        return Response(FacilityDefinitionSerializer(FacilityDefinition.objects.order_by("name", "id"), many=True).data)

    def post(self, request):
        if not self.allowed(request, CATALOGUE_MUTATION_CAPABILITY):
            return self.deny()
        serializer = FacilityDefinitionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            definition = save_facility_definition(actor=request.user, request=request, **serializer.validated_data)
        except PermissionDenied:
            return self.deny()
        except DjangoValidationError as exc:
            return self.validation_error(exc)
        return Response(_safe_mutation_response(request=request, instance=definition, serializer_class=FacilityDefinitionSerializer, capability=CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ), status=status.HTTP_201_CREATED)


class VenueFacilityView(VenueBaseView):
    def get(self, request, venue_pk):
        if not self.allowed(request, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ):
            return self.deny()
        queryset = VenueFacility.objects.filter(venue_id=venue_pk, is_active=True)
        if request.query_params.get("include_removed") == "true":
            if not self.allowed(request, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_MANAGE):
                return self.deny()
            queryset = VenueFacility.objects.filter(venue_id=venue_pk)
        return Response(VenueFacilitySerializer(queryset, many=True).data)

    def post(self, request, venue_pk):
        serializer = VenueFacilitySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            assignment = assign_facility(owner=Venue.objects.get(pk=venue_pk), facility=FacilityDefinition.objects.get(pk=serializer.validated_data["facility"].pk), actor=request.user, request=request, notes=serializer.validated_data.get("notes", ""), is_active=serializer.validated_data.get("is_active", True), reactivate=serializer.validated_data.get("reactivate", False))
        except (Venue.DoesNotExist, FacilityDefinition.DoesNotExist):
            raise Http404
        except PermissionDenied:
            return self.deny()
        except DjangoValidationError as exc:
            return self.validation_error(exc)
        return Response(_safe_mutation_response(request=request, instance=assignment, serializer_class=VenueFacilitySerializer, capability=CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ), status=status.HTTP_201_CREATED)


class VenueSpaceFacilityView(VenueBaseView):
    def get(self, request, venue_pk, space_pk):
        if not self.allowed(request, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ):
            return self.deny()
        queryset = VenueSpaceFacility.objects.filter(space_id=space_pk, space__venue_id=venue_pk, is_active=True)
        if request.query_params.get("include_removed") == "true":
            if not self.allowed(request, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_MANAGE):
                return self.deny()
            queryset = VenueSpaceFacility.objects.filter(space_id=space_pk, space__venue_id=venue_pk)
        return Response(VenueSpaceFacilitySerializer(queryset, many=True).data)

    def post(self, request, venue_pk, space_pk):
        serializer = VenueSpaceFacilitySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            assignment = assign_facility(owner=VenueSpace.objects.get(pk=space_pk, venue_id=venue_pk), facility=FacilityDefinition.objects.get(pk=serializer.validated_data["facility"].pk), actor=request.user, request=request, space=True, notes=serializer.validated_data.get("notes", ""), is_active=serializer.validated_data.get("is_active", True), reactivate=serializer.validated_data.get("reactivate", False))
        except (VenueSpace.DoesNotExist, FacilityDefinition.DoesNotExist):
            raise Http404
        except PermissionDenied:
            return self.deny()
        except DjangoValidationError as exc:
            return self.validation_error(exc)
        return Response(_safe_mutation_response(request=request, instance=assignment, serializer_class=VenueSpaceFacilitySerializer, capability=CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ), status=status.HTTP_201_CREATED)


class VenueFacilityDetailView(VenueBaseView):
    def patch(self, request, venue_pk, pk):
        try:
            assignment = VenueFacility.objects.get(pk=pk, venue_id=venue_pk)
        except VenueFacility.DoesNotExist:
            raise Http404
        serializer = VenueFacilitySerializer(assignment, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        try:
            saved = assign_facility(owner=assignment.venue, facility=assignment.facility, actor=request.user, request=request, notes=serializer.validated_data.get("notes", assignment.notes), is_active=serializer.validated_data.get("is_active", assignment.is_active), reactivate=serializer.validated_data.get("reactivate", False))
        except PermissionDenied:
            return self.deny()
        except DjangoValidationError as exc:
            return self.validation_error(exc)
        return Response(_safe_mutation_response(request=request, instance=saved, serializer_class=VenueFacilitySerializer, capability=CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ))

    def delete(self, request, venue_pk, pk):
        try:
            assignment = VenueFacility.objects.get(pk=pk, venue_id=venue_pk)
        except VenueFacility.DoesNotExist:
            raise Http404
        try:
            saved = assign_facility(owner=assignment.venue, facility=assignment.facility, actor=request.user, request=request, notes=assignment.notes, is_active=False)
        except PermissionDenied:
            return self.deny()
        return Response(_safe_mutation_response(request=request, instance=saved, serializer_class=VenueFacilitySerializer, capability=CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ))


class VenueSpaceFacilityDetailView(VenueBaseView):
    def patch(self, request, venue_pk, space_pk, pk):
        try:
            assignment = VenueSpaceFacility.objects.get(pk=pk, space_id=space_pk, space__venue_id=venue_pk)
        except VenueSpaceFacility.DoesNotExist:
            raise Http404
        serializer = VenueSpaceFacilitySerializer(assignment, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        try:
            saved = assign_facility(owner=assignment.space, facility=assignment.facility, actor=request.user, request=request, space=True, notes=serializer.validated_data.get("notes", assignment.notes), is_active=serializer.validated_data.get("is_active", assignment.is_active), reactivate=serializer.validated_data.get("reactivate", False))
        except PermissionDenied:
            return self.deny()
        except DjangoValidationError as exc:
            return self.validation_error(exc)
        return Response(_safe_mutation_response(request=request, instance=saved, serializer_class=VenueSpaceFacilitySerializer, capability=CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ))

    def delete(self, request, venue_pk, space_pk, pk):
        try:
            assignment = VenueSpaceFacility.objects.get(pk=pk, space_id=space_pk, space__venue_id=venue_pk)
        except VenueSpaceFacility.DoesNotExist:
            raise Http404
        try:
            saved = assign_facility(owner=assignment.space, facility=assignment.facility, actor=request.user, request=request, space=True, notes=assignment.notes, is_active=False)
        except PermissionDenied:
            return self.deny()
        return Response(_safe_mutation_response(request=request, instance=saved, serializer_class=VenueSpaceFacilitySerializer, capability=CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ))


class VenueContactView(VenueBaseView):
    def get(self, request, venue_pk):
        if not self.allowed(request, CapabilityDefinition.EVENTS_VENUE_CONTACT_READ):
            return self.deny()
        return Response(VenueContactSerializer(VenueContact.objects.filter(venue_id=venue_pk), many=True).data)

    def post(self, request, venue_pk):
        serializer = VenueContactSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            contact = save_contact(venue=Venue.objects.get(pk=venue_pk), actor=request.user, request=request, **serializer.validated_data)
        except Venue.DoesNotExist:
            raise Http404
        except PermissionDenied:
            return self.deny()
        except DjangoValidationError as exc:
            return self.validation_error(exc)
        return Response(_safe_mutation_response(request=request, instance=contact, serializer_class=VenueContactSerializer, capability=CapabilityDefinition.EVENTS_VENUE_CONTACT_READ), status=status.HTTP_201_CREATED)


class VenueRateDetailView(VenueBaseView):
    def patch(self, request, venue_pk, pk):
        try:
            rate = VenueHireRate.objects.get(pk=pk, venue_id=venue_pk)
        except VenueHireRate.DoesNotExist:
            raise Http404
        serializer = VenueHireRateSerializer(rate, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        try:
            rate = save_venue_rate(venue=rate.venue, rate=rate, actor=request.user, request=request, **serializer.validated_data)
        except PermissionDenied:
            return self.deny()
        except DjangoValidationError as exc:
            return self.validation_error(exc)
        return Response(_safe_mutation_response(request=request, instance=rate, serializer_class=VenueHireRateSerializer, capability=CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ))


class VenueSpaceRateDetailView(VenueBaseView):
    def patch(self, request, venue_pk, space_pk, pk):
        try:
            rate = VenueSpaceHireRate.objects.get(pk=pk, space_id=space_pk, space__venue_id=venue_pk)
        except VenueSpaceHireRate.DoesNotExist:
            raise Http404
        serializer = VenueSpaceHireRateSerializer(rate, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        try:
            rate = save_space_rate(space=rate.space, rate=rate, actor=request.user, request=request, **serializer.validated_data)
        except PermissionDenied:
            return self.deny()
        except DjangoValidationError as exc:
            return self.validation_error(exc)
        return Response(_safe_mutation_response(request=request, instance=rate, serializer_class=VenueSpaceHireRateSerializer, capability=CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ))


class FacilityDefinitionDetailView(VenueBaseView):
    def patch(self, request, pk):
        if not self.allowed(request, CATALOGUE_MUTATION_CAPABILITY):
            return self.deny()
        try:
            definition = FacilityDefinition.objects.get(pk=pk)
        except FacilityDefinition.DoesNotExist:
            raise Http404
        serializer = FacilityDefinitionSerializer(definition, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        try:
            definition = save_facility_definition(definition=definition, actor=request.user, request=request, **serializer.validated_data)
        except PermissionDenied:
            return self.deny()
        except DjangoValidationError as exc:
            return self.validation_error(exc)
        return Response(_safe_mutation_response(request=request, instance=definition, serializer_class=FacilityDefinitionSerializer, capability=CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ))


class VenueContactDetailView(VenueBaseView):
    def patch(self, request, venue_pk, pk):
        try:
            contact = VenueContact.objects.get(pk=pk, venue_id=venue_pk)
        except VenueContact.DoesNotExist:
            raise Http404
        serializer = VenueContactSerializer(contact, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        try:
            contact = save_contact(venue=contact.venue, contact=contact, actor=request.user, request=request, **serializer.validated_data)
        except PermissionDenied:
            return self.deny()
        except DjangoValidationError as exc:
            return self.validation_error(exc)
        return Response(_safe_mutation_response(request=request, instance=contact, serializer_class=VenueContactSerializer, capability=CapabilityDefinition.EVENTS_VENUE_CONTACT_READ))
