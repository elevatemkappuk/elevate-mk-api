import logging

from django.core.exceptions import PermissionDenied, ValidationError as DjangoValidationError
from django.core.files.storage import default_storage
from django.http import FileResponse, Http404
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.http import content_disposition_header
from rest_framework import status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView
from drf_spectacular.utils import extend_schema, extend_schema_view

from accounts.authentication import CRM_SESSION_AUTHENTICATION_CLASSES
from sponsors.media_serializers import (
    AgreementDocumentPatchSerializer, AgreementDocumentSerializer,
    AgreementDocumentUploadSerializer, SponsorBrandingPatchSerializer,
    SponsorBrandingSerializer, SponsorBrandingUploadSerializer,
)
from sponsors.media_services import (
    branding_access, document_access, remove_agreement_document, remove_branding,
    update_agreement_document, update_branding, upload_agreement_document,
    upload_branding,
)
from sponsors.models import HistoricalEventSponsorRecognition, Sponsor, SponsorBranding, SponsorshipAgreementDocument, SponsorshipArrangement
from sponsors.services import can_manage, is_crm_user, private_projection, record_sponsor_denial
from sponsors.views import SponsorAdmissionPermission
from staff_access.models import CapabilityDefinition
from staff_access.permissions import user_has_capability


logger = logging.getLogger(__name__)


def _validation_detail(exc):
    return getattr(exc, "message_dict", {"detail": exc.messages})


def _branding_projection(branding, request):
    data = SponsorBrandingSerializer(branding).data
    kwargs = {"pk": branding.sponsor_id, "branding_id": branding.pk}
    data["preview_url"] = request.build_absolute_uri(reverse("sponsor-branding-preview", kwargs=kwargs))
    data["access_url"] = request.build_absolute_uri(reverse("sponsor-branding-access", kwargs=kwargs))
    return data


def _document_projection(document, request):
    data = AgreementDocumentSerializer(document).data
    kwargs = {"arrangement_pk": document.arrangement_id, "document_id": document.pk}
    data["access_url"] = request.build_absolute_uri(reverse("sponsor-agreement-document-access", kwargs=kwargs))
    return data


class SponsorMediaBaseView(APIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [SponsorAdmissionPermission]

    def dispatch(self, request, *args, **kwargs):
        response = super().dispatch(request, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        response["Pragma"] = "no-cache"
        response["Expires"] = "0"
        response["Referrer-Policy"] = "no-referrer"
        return response

    def deny(self, *, operation, sponsor_id=None, arrangement_id=None, detail="You do not have permission to manage Sponsor media."):
        record_sponsor_denial(
            request=self.request,
            operation=operation,
            sponsor_id=sponsor_id or arrangement_id,
            reason_code="SPONSOR_MANAGEMENT_REQUIRED",
        )
        return Response({"detail": detail}, status=status.HTTP_403_FORBIDDEN)

    def require_manage(self, *, operation, sponsor_id=None, arrangement_id=None):
        if not can_manage(self.request.user):
            return self.deny(operation=operation, sponsor_id=sponsor_id, arrangement_id=arrangement_id)
        return None


@extend_schema_view(
    get=extend_schema(operation_id="sponsor_branding_list"),
    post=extend_schema(operation_id="sponsor_branding_create"),
)
class SponsorBrandingListCreateView(SponsorMediaBaseView):
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get(self, request, pk):
        if not Sponsor.objects.filter(pk=pk).exists():
            raise Http404
        state = request.query_params.get("status", "active").lower()
        if state not in {"active", "inactive", "all"}:
            return Response({"status": "Use one of: active, inactive, all."}, status=status.HTTP_400_BAD_REQUEST)
        queryset = SponsorBranding.objects.filter(sponsor_id=pk)
        if state != "all":
            queryset = queryset.filter(is_active=state == "active")
        return Response([_branding_projection(item, request) for item in queryset.order_by("-is_active", "-created_at", "-id")])

    def post(self, request, pk):
        denied = self.require_manage(operation="API_POST_SPONSOR_BRANDING", sponsor_id=pk)
        if denied:
            return denied
        serializer = SponsorBrandingUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = dict(serializer.validated_data)
        uploaded_file = values.pop("file")
        try:
            branding = upload_branding(sponsor_id=pk, actor=request.user, request=request, uploaded_file=uploaded_file, **values)
        except Sponsor.DoesNotExist:
            raise Http404
        except (DjangoValidationError, PermissionDenied) as exc:
            if isinstance(exc, PermissionDenied):
                return self.deny(operation="API_POST_SPONSOR_BRANDING", sponsor_id=pk)
            return Response(_validation_detail(exc), status=status.HTTP_400_BAD_REQUEST)
        return Response(_branding_projection(branding, request), status=status.HTTP_201_CREATED)


@extend_schema_view(
    get=extend_schema(operation_id="sponsor_branding_retrieve"),
    patch=extend_schema(operation_id="sponsor_branding_update"),
    delete=extend_schema(operation_id="sponsor_branding_delete"),
)
class SponsorBrandingDetailView(SponsorMediaBaseView):
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def _get(self, pk, branding_id):
        try:
            return SponsorBranding.objects.get(pk=branding_id, sponsor_id=pk)
        except SponsorBranding.DoesNotExist:
            raise Http404

    def get(self, request, pk, branding_id):
        return Response(_branding_projection(self._get(pk, branding_id), request))

    def patch(self, request, pk, branding_id):
        denied = self.require_manage(operation="API_PATCH_SPONSOR_BRANDING", sponsor_id=pk)
        if denied:
            return denied
        serializer = SponsorBrandingPatchSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        values = dict(serializer.validated_data)
        uploaded_file = values.pop("file", None)
        try:
            branding = update_branding(sponsor_id=pk, branding_id=branding_id, actor=request.user, request=request, uploaded_file=uploaded_file, **values)
        except SponsorBranding.DoesNotExist:
            raise Http404
        except (DjangoValidationError, PermissionDenied) as exc:
            if isinstance(exc, PermissionDenied):
                return self.deny(operation="API_PATCH_SPONSOR_BRANDING", sponsor_id=pk)
            if "expected_revision" in getattr(exc, "message_dict", {}) or "expected_sponsor_revision" in getattr(exc, "message_dict", {}):
                return Response(_validation_detail(exc), status=status.HTTP_409_CONFLICT)
            return Response(_validation_detail(exc), status=status.HTTP_400_BAD_REQUEST)
        return Response(_branding_projection(branding, request))

    def delete(self, request, pk, branding_id):
        denied = self.require_manage(operation="API_DELETE_SPONSOR_BRANDING", sponsor_id=pk)
        if denied:
            return denied
        serializer = SponsorBrandingPatchSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        values = dict(serializer.validated_data)
        try:
            branding = remove_branding(sponsor_id=pk, branding_id=branding_id, actor=request.user, request=request, **values)
        except SponsorBranding.DoesNotExist:
            raise Http404
        except (DjangoValidationError, PermissionDenied) as exc:
            if isinstance(exc, PermissionDenied):
                return self.deny(operation="API_DELETE_SPONSOR_BRANDING", sponsor_id=pk)
            if "expected_revision" in getattr(exc, "message_dict", {}) or "expected_sponsor_revision" in getattr(exc, "message_dict", {}):
                return Response(_validation_detail(exc), status=status.HTTP_409_CONFLICT)
            return Response(_validation_detail(exc), status=status.HTTP_400_BAD_REQUEST)
        return Response(_branding_projection(branding, request))


class SponsorBrandingProtectedReadView(SponsorMediaBaseView):
    def _get_active(self, pk, branding_id):
        try:
            return SponsorBranding.objects.get(pk=branding_id, sponsor_id=pk, is_active=True)
        except SponsorBranding.DoesNotExist:
            raise Http404


class SponsorBrandingAccessView(SponsorBrandingProtectedReadView):
    def get(self, request, pk, branding_id):
        branding = self._get_active(pk, branding_id)
        payload = branding_access(
            branding=branding,
            preview_url=reverse("sponsor-branding-preview", kwargs={"pk": pk, "branding_id": branding_id}),
        )
        return Response(payload)


class SponsorBrandingPreviewView(SponsorBrandingProtectedReadView):
    def get(self, request, pk, branding_id):
        branding = self._get_active(pk, branding_id)
        branding_access(
            branding=branding,
            preview_url=reverse("sponsor-branding-preview", kwargs={"pk": pk, "branding_id": branding_id}),
        )
        try:
            stream = default_storage.open(branding.storage_object_key, "rb")
        except (FileNotFoundError, OSError):
            raise Http404("Branding file is unavailable.")
        response = FileResponse(stream, content_type=branding.mime_type or "application/octet-stream")
        response["Content-Disposition"] = "inline"
        return response


class HistoricalRecognitionBrandingPreviewView(SponsorMediaBaseView):
    def get(self, request, recognition_id):
        if not user_has_capability(request.user, CapabilityDefinition.EVENTS_READ, request=request):
            return self.deny(operation="API_GET_HISTORICAL_RECOGNITION_BRANDING")
        try:
            record = HistoricalEventSponsorRecognition.objects.get(pk=recognition_id)
        except HistoricalEventSponsorRecognition.DoesNotExist:
            raise Http404
        key = record.historical_branding_storage_object_key
        if not key.startswith("sponsor-branding:"):
            raise Http404
        try:
            branding_id = int(key.split(":", 1)[1])
        except (IndexError, TypeError, ValueError):
            raise Http404
        branding = SponsorBranding.objects.filter(pk=branding_id, sponsor_id=record.sponsor_id).first()
        if not branding:
            raise Http404
        try:
            stream = default_storage.open(branding.storage_object_key, "rb")
        except (FileNotFoundError, OSError):
            raise Http404("Historical branding file is unavailable.")
        response = FileResponse(stream, content_type=branding.mime_type or "application/octet-stream")
        response["Content-Disposition"] = "inline"
        return response


@extend_schema_view(
    get=extend_schema(operation_id="sponsor_documents_list"),
    post=extend_schema(operation_id="sponsor_documents_create"),
)
class AgreementDocumentListCreateView(SponsorMediaBaseView):
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def _arrangement(self, arrangement_pk):
        try:
            return SponsorshipArrangement.objects.get(pk=arrangement_pk)
        except SponsorshipArrangement.DoesNotExist:
            raise Http404

    def get(self, request, arrangement_pk):
        arrangement = self._arrangement(arrangement_pk)
        if not private_projection(request.user):
            return self.deny(operation="API_GET_SPONSOR_AGREEMENT_DOCUMENTS", arrangement_id=arrangement_pk,
                             detail="You do not have permission to access agreement documents.")
        state = request.query_params.get("status", "active").lower()
        if state not in {"active", "inactive", "all"}:
            return Response({"status": "Use one of: active, inactive, all."}, status=status.HTTP_400_BAD_REQUEST)
        queryset = SponsorshipAgreementDocument.objects.filter(arrangement=arrangement)
        if state != "all":
            queryset = queryset.filter(is_active=state == "active")
        return Response([_document_projection(item, request) for item in queryset.order_by("-created_at", "-id")])

    def post(self, request, arrangement_pk):
        denied = self.require_manage(operation="API_POST_SPONSOR_AGREEMENT_DOCUMENT", arrangement_id=arrangement_pk)
        if denied:
            return denied
        serializer = AgreementDocumentUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = dict(serializer.validated_data)
        uploaded_file = values.pop("file")
        try:
            document = upload_agreement_document(arrangement_id=arrangement_pk, actor=request.user, request=request, uploaded_file=uploaded_file, **values)
        except SponsorshipArrangement.DoesNotExist:
            raise Http404
        except (DjangoValidationError, PermissionDenied) as exc:
            if isinstance(exc, PermissionDenied):
                return self.deny(operation="API_POST_SPONSOR_AGREEMENT_DOCUMENT", arrangement_id=arrangement_pk)
            return Response(_validation_detail(exc), status=status.HTTP_400_BAD_REQUEST)
        return Response(_document_projection(document, request), status=status.HTTP_201_CREATED)


@extend_schema_view(
    get=extend_schema(operation_id="sponsor_documents_retrieve"),
    patch=extend_schema(operation_id="sponsor_documents_update"),
    delete=extend_schema(operation_id="sponsor_documents_delete"),
)
class AgreementDocumentDetailView(SponsorMediaBaseView):
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def _get(self, arrangement_pk, document_id):
        try:
            return SponsorshipAgreementDocument.objects.get(pk=document_id, arrangement_id=arrangement_pk)
        except SponsorshipAgreementDocument.DoesNotExist:
            raise Http404

    def get(self, request, arrangement_pk, document_id):
        if not private_projection(request.user):
            return self.deny(operation="API_GET_SPONSOR_AGREEMENT_DOCUMENT", arrangement_id=arrangement_pk,
                             detail="You do not have permission to access agreement documents.")
        return Response(_document_projection(self._get(arrangement_pk, document_id), request))

    def patch(self, request, arrangement_pk, document_id):
        denied = self.require_manage(operation="API_PATCH_SPONSOR_AGREEMENT_DOCUMENT", arrangement_id=arrangement_pk)
        if denied:
            return denied
        serializer = AgreementDocumentPatchSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        values = dict(serializer.validated_data)
        uploaded_file = values.pop("file", None)
        try:
            document = update_agreement_document(arrangement_id=arrangement_pk, document_id=document_id, actor=request.user, request=request, uploaded_file=uploaded_file, **values)
        except SponsorshipAgreementDocument.DoesNotExist:
            raise Http404
        except (DjangoValidationError, PermissionDenied) as exc:
            if isinstance(exc, PermissionDenied):
                return self.deny(operation="API_PATCH_SPONSOR_AGREEMENT_DOCUMENT", arrangement_id=arrangement_pk)
            if "expected_revision" in getattr(exc, "message_dict", {}) or "expected_arrangement_revision" in getattr(exc, "message_dict", {}):
                return Response(_validation_detail(exc), status=status.HTTP_409_CONFLICT)
            return Response(_validation_detail(exc), status=status.HTTP_400_BAD_REQUEST)
        return Response(_document_projection(document, request))

    def delete(self, request, arrangement_pk, document_id):
        denied = self.require_manage(operation="API_DELETE_SPONSOR_AGREEMENT_DOCUMENT", arrangement_id=arrangement_pk)
        if denied:
            return denied
        serializer = AgreementDocumentPatchSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        values = {key: value for key, value in serializer.validated_data.items() if key in {"expected_revision", "expected_arrangement_revision"}}
        try:
            document = remove_agreement_document(arrangement_id=arrangement_pk, document_id=document_id, actor=request.user, request=request, **values)
        except SponsorshipAgreementDocument.DoesNotExist:
            raise Http404
        except (DjangoValidationError, PermissionDenied) as exc:
            if isinstance(exc, PermissionDenied):
                return self.deny(operation="API_DELETE_SPONSOR_AGREEMENT_DOCUMENT", arrangement_id=arrangement_pk)
            if "expected_revision" in getattr(exc, "message_dict", {}) or "expected_arrangement_revision" in getattr(exc, "message_dict", {}):
                return Response(_validation_detail(exc), status=status.HTTP_409_CONFLICT)
            return Response(_validation_detail(exc), status=status.HTTP_400_BAD_REQUEST)
        return Response(_document_projection(document, request))


class AgreementDocumentProtectedReadView(SponsorMediaBaseView):
    def _get_active(self, arrangement_pk, document_id):
        try:
            return SponsorshipAgreementDocument.objects.get(
                pk=document_id, arrangement_id=arrangement_pk, is_active=True,
            )
        except SponsorshipAgreementDocument.DoesNotExist:
            raise Http404


class AgreementDocumentAccessView(AgreementDocumentProtectedReadView):
    def get(self, request, arrangement_pk, document_id):
        if not private_projection(request.user):
            return self.deny(operation="API_GET_SPONSOR_AGREEMENT_DOCUMENT_ACCESS", arrangement_id=arrangement_pk,
                             detail="You do not have permission to access agreement documents.")
        document = self._get_active(arrangement_pk, document_id)
        payload = document_access(
            document=document,
            preview_url=reverse("sponsor-agreement-document-preview", kwargs={"arrangement_pk": arrangement_pk, "document_id": document_id}),
        )
        return Response(payload)


class AgreementDocumentPreviewView(AgreementDocumentProtectedReadView):
    def get(self, request, arrangement_pk, document_id):
        if not private_projection(request.user):
            return self.deny(operation="API_GET_SPONSOR_AGREEMENT_DOCUMENT_PREVIEW", arrangement_id=arrangement_pk,
                             detail="You do not have permission to access agreement documents.")
        document = self._get_active(arrangement_pk, document_id)
        delivery = document_access(document=document, preview_url="")
        if delivery["delivery"] == "signed-url":
            response = redirect(delivery["url"])
            response["Cache-Control"] = "private, no-store"
            return response
        try:
            stream = default_storage.open(document.storage_object_key, "rb")
        except (FileNotFoundError, OSError):
            raise Http404("Agreement document is unavailable.")
        response = FileResponse(stream, content_type=document.mime_type or "application/pdf")
        response["Content-Disposition"] = content_disposition_header(False, document.original_filename or "agreement.pdf")
        return response
