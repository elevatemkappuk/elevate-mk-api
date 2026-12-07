from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.files.storage import default_storage
from django.http import FileResponse, Http404
from django.urls import reverse
from rest_framework import permissions, status
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.authentication import CRM_SESSION_AUTHENTICATION_CLASSES
from events.media_access import api_stream_payload
from events.models import Speaker, SpeakerPhoto
from events.speaker_photo_services import _photo_projection, remove_speaker_photo, save_speaker_photo
from events.speaker_serializers import SpeakerPhotoSerializer, SpeakerPhotoUploadSerializer
from events.speaker_views import SpeakerAdmissionPermission, _record_speaker_denial
from staff_access.models import CapabilityDefinition
from staff_access.permissions import user_has_capability


class SpeakerPhotoBaseView(APIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [permissions.IsAuthenticated, SpeakerAdmissionPermission]

    def get_speaker(self, pk):
        try:
            return Speaker.objects.get(pk=pk)
        except Speaker.DoesNotExist:
            raise Http404

    def can_read(self, request):
        return user_has_capability(request.user, CapabilityDefinition.EVENTS_READ, request=request)

    def deny(self, request, operation):
        _record_speaker_denial(request, speaker_id=self.kwargs.get("pk"))
        return Response({"detail": "You do not have the required capability."}, status=status.HTTP_403_FORBIDDEN)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        response["Referrer-Policy"] = "no-referrer"
        return response


class SpeakerPhotoView(SpeakerPhotoBaseView):
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, pk):
        if not user_has_capability(request.user, CapabilityDefinition.EVENTS_EDIT, request=request):
            return self.deny(request, "SPEAKER_PHOTO_WRITE")
        serializer = SpeakerPhotoUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            photo = save_speaker_photo(speaker=self.get_speaker(pk), actor=request.user, request=request, uploaded_file=serializer.validated_data["file"], expected_revision=serializer.validated_data["expected_revision"])
        except DjangoValidationError as exc:
            detail = exc.message_dict if hasattr(exc, "message_dict") else exc.messages
            raise ValidationError(detail) from exc
        data = SpeakerPhotoSerializer(_photo_projection(photo)).data
        data["speaker_revision"] = photo.speaker_revision
        return Response(data, status=status.HTTP_201_CREATED)

    def delete(self, request, pk):
        if not user_has_capability(request.user, CapabilityDefinition.EVENTS_EDIT, request=request):
            return self.deny(request, "SPEAKER_PHOTO_REMOVE")
        expected_revision = request.data.get("expected_revision", request.query_params.get("expected_revision"))
        try:
            speaker = remove_speaker_photo(speaker=self.get_speaker(pk), actor=request.user, request=request, expected_revision=int(expected_revision))
        except (TypeError, ValueError):
            raise ValidationError({"expected_revision": "A valid Speaker revision is required."})
        except DjangoValidationError as exc:
            detail = exc.message_dict if hasattr(exc, "message_dict") else exc.messages
            raise ValidationError(detail) from exc
        return Response({"photograph": None, "revision": speaker.revision})


class SpeakerPhotoAccessView(SpeakerPhotoBaseView):
    def get(self, request, pk):
        if not self.can_read(request):
            return self.deny(request, "SPEAKER_PHOTO_READ")
        speaker = self.get_speaker(pk)
        photo = SpeakerPhoto.objects.filter(speaker=speaker, is_active=True).first()
        if photo is None:
            raise Http404
        return Response(api_stream_payload(storage_key=photo.storage_object_key, preview_url=reverse("speaker-photo-preview", kwargs={"pk": pk})))


class SpeakerPhotoPreviewView(SpeakerPhotoBaseView):
    def get(self, request, pk):
        if not self.can_read(request):
            return self.deny(request, "SPEAKER_PHOTO_PREVIEW")
        speaker = self.get_speaker(pk)
        photo = SpeakerPhoto.objects.filter(speaker=speaker, is_active=True).first()
        if photo is None:
            raise Http404
        try:
            handle = default_storage.open(photo.storage_object_key, "rb")
        except (FileNotFoundError, OSError):
            raise Http404
        response = FileResponse(handle, content_type=photo.mime_type)
        response["Content-Disposition"] = "inline"
        return response
