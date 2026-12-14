import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.files.storage import default_storage
from django.http import FileResponse, Http404
from django.urls import reverse
from rest_framework import permissions, status
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import FormParser, MultiPartParser, JSONParser
from rest_framework.response import Response
from rest_framework.views import APIView
from drf_spectacular.utils import extend_schema, extend_schema_view

from accounts.authentication import CRM_SESSION_AUTHENTICATION_CLASSES
from events.models import Venue, VenuePhoto, VenueSpace, VenueSpacePhoto
from events.photo_services import (
    _require_photo_manage, _require_photo_read, create_photo, photo_access,
    photo_response, remove_photo, reorder_photos, update_photo,
)
from events.serializers import VenuePhotoReorderSerializer, VenuePhotoSerializer, VenuePhotoUpdateSerializer, VenuePhotoUploadSerializer
from staff_access.permissions import HasCrmOperationalAccess


logger = logging.getLogger(__name__)


class VenuePhotoBaseView(APIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [permissions.IsAuthenticated, HasCrmOperationalAccess]
    owner_type = "venue"

    def owner(self, kwargs):
        if self.owner_type == "venue":
            return Venue.objects.get(pk=kwargs["venue_pk"])
        return VenueSpace.objects.get(pk=kwargs["space_pk"], venue_id=kwargs["venue_pk"])

    def model(self):
        return VenuePhoto if self.owner_type == "venue" else VenueSpacePhoto

    def owner_field(self):
        return "venue_id" if self.owner_type == "venue" else "space_id"

    def deny(self, request=None, *, operation="venue_photo_denied", venue_pk=None, space_pk=None, photo_id=None):
        logger.warning(
            "Venue photo request denied: operation=%s status=403 owner_type=%s venue_id=%s space_id=%s photo_id=%s actor_id=%s",
            operation,
            self.owner_type,
            venue_pk,
            space_pk,
            photo_id,
            getattr(getattr(request, "user", None), "pk", None),
        )
        return Response({"detail": "You do not have the required capability."}, status=status.HTTP_403_FORBIDDEN)

    def get_photo(self, owner, photo_id, active_only=False):
        filters = {self.owner_field(): owner.pk, "pk": photo_id}
        if active_only:
            filters["is_active"] = True
        return self.model().objects.get(**filters)


@extend_schema_view(
    get=extend_schema(operation_id="venue_photos_list"),
    post=extend_schema(operation_id="venue_photos_create"),
)
class VenuePhotoListCreateView(VenuePhotoBaseView):
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    photo_statuses = {"active", "inactive", "all"}

    def get(self, request, venue_pk, space_pk=None):
        if not (self._read(request)):
            return self.deny()
        try:
            owner = self.owner({"venue_pk": venue_pk, "space_pk": space_pk})
        except (Venue.DoesNotExist, VenueSpace.DoesNotExist):
            raise Http404
        photo_status = request.query_params.get("status", "active").lower()
        if photo_status not in self.photo_statuses:
            raise ValidationError({"status": "Use one of: active, inactive, all."})
        queryset = self.model().objects.filter(**{self.owner_field(): owner.pk})
        if photo_status != "all":
            queryset = queryset.filter(is_active=photo_status == "active")
        return Response([photo_response(photo) for photo in queryset.order_by("-is_cover", "display_order", "id")])

    def post(self, request, venue_pk, space_pk=None):
        if not self._manage(request):
            return self.deny(request, operation="venue_photo_upload_denied", venue_pk=venue_pk, space_pk=space_pk)
        serializer = VenuePhotoUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = dict(serializer.validated_data)
        uploaded_file = values.pop("file")
        try:
            photo = create_photo(owner_type=self.owner_type, owner=self.owner({"venue_pk": venue_pk, "space_pk": space_pk}), actor=request.user, request=request, uploaded_file=uploaded_file, **values)
        except DjangoValidationError as exc:
            detail = exc.message_dict if hasattr(exc, "message_dict") else exc.messages
            raise ValidationError(detail) from exc
        except (Venue.DoesNotExist, VenueSpace.DoesNotExist):
            raise Http404
        return Response(photo_response(photo), status=status.HTTP_201_CREATED)

    def _read(self, request):
        from staff_access.models import CapabilityDefinition
        from staff_access.permissions import user_has_capability
        return user_has_capability(request.user, CapabilityDefinition.EVENTS_READ, request=request) and user_has_capability(request.user, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ, request=request)

    def _manage(self, request):
        from staff_access.models import CapabilityDefinition
        from staff_access.permissions import user_has_capability
        return user_has_capability(request.user, CapabilityDefinition.EVENTS_VENUE_MANAGE, request=request) and user_has_capability(request.user, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_MANAGE, request=request)


@extend_schema_view(
    get=extend_schema(operation_id="venue_space_photos_list"),
    post=extend_schema(operation_id="venue_space_photos_create"),
)
class VenueSpacePhotoListCreateView(VenuePhotoListCreateView):
    owner_type = "space"

@extend_schema_view(
    get=extend_schema(operation_id="venue_photos_retrieve"),
    post=extend_schema(operation_id="venue_photos_detail_create"),
    patch=extend_schema(operation_id="venue_photos_update"),
    delete=extend_schema(operation_id="venue_photos_delete"),
)
class VenuePhotoDetailView(VenuePhotoListCreateView):
    def patch(self, request, venue_pk, photo_id, space_pk=None):
        if not self._manage(request):
            return self.deny(request, operation="venue_photo_update_denied", venue_pk=venue_pk, space_pk=space_pk, photo_id=photo_id)
        serializer = VenuePhotoUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        values = dict(serializer.validated_data)
        uploaded_file = values.pop("file", None)
        try:
            photo = update_photo(owner_type=self.owner_type, owner=self.owner({"venue_pk": venue_pk, "space_pk": space_pk}), photo_id=photo_id, actor=request.user, request=request, uploaded_file=uploaded_file, **values)
        except DjangoValidationError as exc:
            detail = exc.message_dict if hasattr(exc, "message_dict") else exc.messages
            raise ValidationError(detail) from exc
        except (Venue.DoesNotExist, VenueSpace.DoesNotExist):
            raise Http404
        return Response(photo_response(photo))

    def get(self, request, venue_pk, photo_id, space_pk=None):
        if not self._read(request):
            return self.deny()
        try:
            photo = self.get_photo(self.owner({"venue_pk": venue_pk, "space_pk": space_pk}), photo_id)
        except (Venue.DoesNotExist, VenueSpace.DoesNotExist, VenuePhoto.DoesNotExist, VenueSpacePhoto.DoesNotExist):
            raise Http404
        return Response(photo_response(photo))

    def delete(self, request, venue_pk, photo_id, space_pk=None):
        if not self._manage(request):
            return self.deny(request, operation="venue_photo_delete_denied", venue_pk=venue_pk, space_pk=space_pk, photo_id=photo_id)
        try:
            photo = remove_photo(owner_type=self.owner_type, owner=self.owner({"venue_pk": venue_pk, "space_pk": space_pk}), photo_id=photo_id, actor=request.user, request=request)
        except (Venue.DoesNotExist, VenueSpace.DoesNotExist):
            raise Http404
        return Response(photo_response(photo), status=status.HTTP_200_OK)


@extend_schema_view(
    get=extend_schema(operation_id="venue_space_photos_retrieve"),
    post=extend_schema(operation_id="venue_space_photos_detail_create"),
    patch=extend_schema(operation_id="venue_space_photos_update"),
    delete=extend_schema(operation_id="venue_space_photos_delete"),
)
class VenueSpacePhotoDetailView(VenuePhotoDetailView):
    owner_type = "space"

    def get(self, request, venue_pk, space_pk, photo_id):
        return super().get(request, venue_pk=venue_pk, photo_id=photo_id, space_pk=space_pk)

    def patch(self, request, venue_pk, space_pk, photo_id):
        return super().patch(request, venue_pk=venue_pk, photo_id=photo_id, space_pk=space_pk)

    def delete(self, request, venue_pk, space_pk, photo_id):
        return super().delete(request, venue_pk=venue_pk, photo_id=photo_id, space_pk=space_pk)


@extend_schema_view(
    get=extend_schema(operation_id="venue_photos_reorder_list"),
    post=extend_schema(operation_id="venue_photos_reorder"),
)
class VenuePhotoReorderView(VenuePhotoListCreateView):
    def post(self, request, venue_pk, space_pk=None):
        if not self._manage(request):
            return self.deny(request, operation="venue_photo_reorder_denied", venue_pk=venue_pk, space_pk=space_pk)
        serializer = VenuePhotoReorderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        ordered = reorder_photos(owner_type=self.owner_type, owner=self.owner({"venue_pk": venue_pk, "space_pk": space_pk}), actor=request.user, request=request, **serializer.validated_data)
        return Response([photo_response(photo) for photo in ordered])


@extend_schema_view(
    get=extend_schema(operation_id="venue_space_photos_reorder_list"),
    post=extend_schema(operation_id="venue_space_photos_reorder"),
)
class VenueSpacePhotoReorderView(VenuePhotoReorderView):
    owner_type = "space"


class ProtectedVenuePhotoReadView(VenuePhotoBaseView):
    """Apply private-response headers to successful and handled error responses."""

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        response["Referrer-Policy"] = "no-referrer"
        return response


class VenuePhotoAccessView(ProtectedVenuePhotoReadView):
    access_route = "venue-photo-preview"

    def get(self, request, venue_pk, photo_id, space_pk=None):
        if not self._read(request):
            return self.deny()
        try:
            owner = self.owner({"venue_pk": venue_pk, "space_pk": space_pk})
            photo = self.get_photo(owner, photo_id, active_only=True)
        except (Venue.DoesNotExist, VenueSpace.DoesNotExist, VenuePhoto.DoesNotExist, VenueSpacePhoto.DoesNotExist):
            raise Http404
        route_kwargs = {"venue_pk": venue_pk, "photo_id": photo_id}
        if space_pk is not None:
            route_kwargs["space_pk"] = space_pk
        response = Response(photo_access(photo=photo, preview_url=reverse(self.access_route, kwargs=route_kwargs)))
        return response

    def _read(self, request):
        from staff_access.models import CapabilityDefinition
        from staff_access.permissions import user_has_capability
        return user_has_capability(request.user, CapabilityDefinition.EVENTS_READ, request=request) and user_has_capability(request.user, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ, request=request)


class VenueSpacePhotoAccessView(VenuePhotoAccessView):
    owner_type = "space"
    access_route = "venue-space-photo-preview"

    def get(self, request, venue_pk, space_pk, photo_id):
        return super().get(request, venue_pk=venue_pk, photo_id=photo_id, space_pk=space_pk)


class VenuePhotoPreviewView(ProtectedVenuePhotoReadView):
    preview_route = "venue-photo-preview"

    def get(self, request, venue_pk, photo_id, space_pk=None):
        if not self._read(request):
            return self.deny()
        try:
            owner = self.owner({"venue_pk": venue_pk, "space_pk": space_pk})
            photo = self.get_photo(owner, photo_id, active_only=True)
            handle = default_storage.open(photo.storage_object_key, "rb")
        except (Venue.DoesNotExist, VenueSpace.DoesNotExist, VenuePhoto.DoesNotExist, VenueSpacePhoto.DoesNotExist, FileNotFoundError, OSError):
            raise Http404
        response = FileResponse(handle, content_type=photo.mime_type)
        response["Content-Disposition"] = "inline"
        return response

    def _read(self, request):
        from staff_access.models import CapabilityDefinition
        from staff_access.permissions import user_has_capability
        return user_has_capability(request.user, CapabilityDefinition.EVENTS_READ, request=request) and user_has_capability(request.user, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ, request=request)


class VenueSpacePhotoPreviewView(VenuePhotoPreviewView):
    owner_type = "space"
    preview_route = "venue-space-photo-preview"

    def get(self, request, venue_pk, space_pk, photo_id):
        return super().get(request, venue_pk=venue_pk, photo_id=photo_id, space_pk=space_pk)
