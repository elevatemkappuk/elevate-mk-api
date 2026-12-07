from django.core.exceptions import PermissionDenied, ValidationError as DjangoValidationError
from django.http import Http404
from rest_framework import status
from rest_framework.response import Response

from sponsors.recognition_serializers import HistoricalRecognitionCorrectionSerializer, RecognitionRelationshipSerializer, RetrospectiveRecognitionSerializer
from sponsors.recognition_services import retrospectively_authorize_recognition, set_inheritance_exclusion, set_recognition_suppression, update_historical_recognition
from sponsors.views import SponsorBaseView
from sponsors.models import EventRecognitionSuppression, EventSponsorshipExclusion, HistoricalEventSponsorRecognition
from sponsors.services import can_archive, can_manage


class RecognitionMutationView(SponsorBaseView):
    mode = "exclusion"
    active = True

    def post(self, request, event_id, arrangement_id):
        if not can_manage(request.user):
            return self.deny(operation=f"API_{self.mode.upper()}", reason_code="SPONSOR_MANAGEMENT_REQUIRED")
        serializer = RecognitionRelationshipSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = serializer.validated_data
        service = set_inheritance_exclusion if self.mode == "exclusion" else set_recognition_suppression
        try:
            record = service(event_id=event_id, arrangement_id=arrangement_id, actor=request.user,
                             active=self.active, request=request, **values)
        except (EventSponsorshipExclusion.DoesNotExist, EventRecognitionSuppression.DoesNotExist):
            raise Http404
        except DjangoValidationError as exc:
            if "expected_revision" in getattr(exc, "message_dict", {}):
                return Response(exc.message_dict, status=status.HTTP_409_CONFLICT)
            return self.error(exc)
        except PermissionDenied:
            return self.deny(operation=f"API_{self.mode.upper()}")
        return Response({"id": record.pk, "revision": record.revision, "is_active": record.is_active})


class RestoreInheritanceExclusionView(RecognitionMutationView):
    mode = "exclusion"
    active = False


class RecognitionSuppressionMutationView(RecognitionMutationView):
    mode = "suppression"


class RestoreRecognitionSuppressionView(RecognitionMutationView):
    mode = "suppression"
    active = False


class HistoricalRecognitionCorrectionView(SponsorBaseView):
    def post(self, request, recognition_id):
        if not can_archive(request.user):
            return self.deny(operation="API_HISTORICAL_RECOGNITION_CORRECTION", reason_code="CRM_ADMIN_REQUIRED")
        serializer = HistoricalRecognitionCorrectionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            record = update_historical_recognition(recognition_id=recognition_id, actor=request.user, request=request, **serializer.validated_data)
        except HistoricalEventSponsorRecognition.DoesNotExist:
            raise Http404
        except DjangoValidationError as exc:
            if "expected_revision" in getattr(exc, "message_dict", {}):
                return Response(exc.message_dict, status=status.HTTP_409_CONFLICT)
            return self.error(exc)
        except PermissionDenied:
            return self.deny(operation="API_HISTORICAL_RECOGNITION_CORRECTION", reason_code="CRM_ADMIN_REQUIRED")
        return Response({"id": record.pk, "revision": record.revision, "public_recognition_authorized": record.public_recognition_authorized, "recognition_withdrawn": record.recognition_withdrawn})


class RetrospectiveRecognitionView(SponsorBaseView):
    authorize = True

    def post(self, request, recognition_id):
        if not can_manage(request.user):
            return self.deny(operation="API_HISTORICAL_RECOGNITION_RETROSPECTIVE", reason_code="SPONSOR_MANAGEMENT_REQUIRED")
        serializer = RetrospectiveRecognitionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            record = retrospectively_authorize_recognition(
                recognition_id=recognition_id, actor=request.user, request=request,
                authorize=self.authorize, **serializer.validated_data,
            )
        except HistoricalEventSponsorRecognition.DoesNotExist:
            raise Http404
        except DjangoValidationError as exc:
            if "expected_revision" in getattr(exc, "message_dict", {}):
                return Response(exc.message_dict, status=status.HTTP_409_CONFLICT)
            return self.error(exc)
        except PermissionDenied:
            return self.deny(operation="API_HISTORICAL_RECOGNITION_RETROSPECTIVE")
        return Response({"id": record.pk, "revision": record.revision, "public_recognition_authorized": record.public_recognition_authorized, "recognition_withdrawn": record.recognition_withdrawn})


class HistoricalRecognitionWithdrawalView(RetrospectiveRecognitionView):
    authorize = False
