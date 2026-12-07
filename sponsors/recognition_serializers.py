from rest_framework import serializers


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
