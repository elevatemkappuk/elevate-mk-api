from rest_framework import serializers

from sponsors.models import SponsorBranding, SponsorshipAgreementDocument


class SponsorBrandingSerializer(serializers.ModelSerializer):
    class Meta:
        model = SponsorBranding
        fields = ("id", "original_filename", "mime_type", "file_size", "width", "height", "alt_text", "revision", "is_active", "created_at", "updated_at")


class SponsorBrandingUploadSerializer(serializers.Serializer):
    file = serializers.FileField(required=True)
    expected_revision = serializers.IntegerField(min_value=1, required=True)
    alt_text = serializers.CharField(max_length=255, required=False, allow_blank=True)


class SponsorBrandingPatchSerializer(serializers.Serializer):
    file = serializers.FileField(required=False)
    expected_revision = serializers.IntegerField(min_value=1, required=True)
    expected_sponsor_revision = serializers.IntegerField(min_value=1, required=False)
    alt_text = serializers.CharField(max_length=255, required=False, allow_blank=True)


class AgreementDocumentSerializer(serializers.ModelSerializer):
    class Meta:
        model = SponsorshipAgreementDocument
        fields = ("id", "original_filename", "mime_type", "file_size", "revision", "is_active", "created_at", "updated_at")


class AgreementDocumentUploadSerializer(serializers.Serializer):
    file = serializers.FileField(required=True)
    expected_revision = serializers.IntegerField(min_value=1, required=True)


class AgreementDocumentPatchSerializer(serializers.Serializer):
    file = serializers.FileField(required=False)
    original_filename = serializers.CharField(max_length=255, required=False)
    expected_revision = serializers.IntegerField(min_value=1, required=True)
    expected_arrangement_revision = serializers.IntegerField(min_value=1, required=False)
