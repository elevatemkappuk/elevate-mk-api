from rest_framework import serializers

from sponsors.serializers import SponsorRepresentationSerializer


class RecognitionRelationshipSerializer(serializers.Serializer):
    expected_revision = serializers.IntegerField(min_value=1)
    reason = serializers.CharField(max_length=4000, allow_blank=False)

    def validate_reason(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("A justification is required.")
        return value


class HistoricalRecognitionCorrectionSerializer(serializers.Serializer):
    expected_revision = serializers.IntegerField(min_value=1)
    justification = serializers.CharField(max_length=4000, allow_blank=False)
    public_recognition_authorized = serializers.BooleanField(required=False)
    recognition_withdrawn = serializers.BooleanField(required=False)

    def validate_justification(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("A justification is required.")
        return value


class RetrospectiveRecognitionSerializer(serializers.Serializer):
    expected_revision = serializers.IntegerField(min_value=1)
    justification = serializers.CharField(max_length=4000, allow_blank=False)

    def validate_justification(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("A justification is required.")
        return value


class RecognitionArrangementSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    scope = serializers.CharField()
    revision = serializers.IntegerField()
    status = serializers.CharField()
    publication_authorized = serializers.BooleanField()
    provenance = serializers.CharField()
    excluded = serializers.BooleanField()
    suppressed = serializers.BooleanField()
    exclusion_revision = serializers.IntegerField(allow_null=True)
    suppression_revision = serializers.IntegerField(allow_null=True)


class ContextualRecognitionSerializer(serializers.Serializer):
    sponsor = serializers.SerializerMethodField()
    sponsor_id = serializers.IntegerField()
    arrangements = RecognitionArrangementSerializer(many=True)
    recognition_authorized = serializers.BooleanField()
    suppressed = serializers.BooleanField()

    def get_sponsor(self, instance):
        return SponsorRepresentationSerializer(instance["sponsor"], context={
            "request": self.context.get("request"),
            "private_projection": self.context.get("private_projection", False),
            "classification_getter": self.context.get("classification_getter"),
        }).data


class HistoricalRecognitionSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    event_id = serializers.IntegerField()
    event_name = serializers.CharField()
    event_end_at = serializers.DateTimeField(allow_null=True)
    event_timezone = serializers.CharField(allow_blank=True)
    completion_recorded_at = serializers.DateTimeField(allow_null=True)
    sponsor_id = serializers.IntegerField()
    historical_display_name = serializers.CharField()
    historical_branding_available = serializers.BooleanField()
    historical_branding_preview_url = serializers.CharField(allow_null=True, allow_blank=True)
    recognition_order = serializers.IntegerField(allow_null=True)
    public_recognition_authorized = serializers.BooleanField()
    recognition_withdrawn = serializers.BooleanField()
    effective_at = serializers.DateTimeField()
    recorded_at = serializers.DateTimeField()
    revision = serializers.IntegerField()
    corrected_at = serializers.DateTimeField(allow_null=True)
    source_arrangements = serializers.ListField()
    available_actions = serializers.ListField()
