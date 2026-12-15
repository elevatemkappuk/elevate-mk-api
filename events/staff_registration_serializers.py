from rest_framework import serializers


class EventRegistrationConfigSerializer(serializers.Serializer):
    expected_revision = serializers.IntegerField(required=False, min_value=1, write_only=True)
    registration_method = serializers.CharField(required=False)
    eligibility_policy = serializers.DictField(required=False)
    capacity = serializers.IntegerField(required=False, allow_null=True, min_value=1)
    registration_open_at = serializers.DateTimeField(required=False, allow_null=True)
    registration_close_at = serializers.DateTimeField(required=False, allow_null=True)
    cancellation_deadline = serializers.DateTimeField(required=False, allow_null=True)
    is_paused = serializers.BooleanField(required=False)
    revision = serializers.IntegerField(read_only=True)


class EventRegistrationOverrideSerializer(serializers.Serializer):
    expected_revision = serializers.IntegerField(required=False, min_value=1, write_only=True)
    registration_open_at = serializers.DateTimeField(required=False, allow_null=True)
    registration_close_at = serializers.DateTimeField(required=False, allow_null=True)
    cancellation_deadline = serializers.DateTimeField(required=False, allow_null=True)
    is_paused = serializers.BooleanField(required=False)
    justification = serializers.CharField(max_length=4000, allow_blank=False)


class EligibilityImpactPreviewSerializer(serializers.Serializer):
    expected_revision = serializers.IntegerField(min_value=1)
    eligibility_policy = serializers.DictField()


class EligibilityImpactConfirmSerializer(serializers.Serializer):
    expected_revision = serializers.IntegerField(min_value=1)
    eligibility_policy = serializers.DictField()
    impact_token = serializers.CharField(max_length=4096, allow_blank=False)
    confirm = serializers.BooleanField()


class StaffParticipationCreateSerializer(serializers.Serializer):
    person_id = serializers.IntegerField(min_value=1)
    justification = serializers.CharField(max_length=4000, allow_blank=False)


class ParticipationCommandSerializer(serializers.Serializer):
    justification = serializers.CharField(required=False, max_length=4000, allow_blank=False)
    expected_registration_version = serializers.IntegerField(required=False, min_value=1)
    expected_reconfirmation_version = serializers.IntegerField(required=False, min_value=0)
    target_lifecycle = serializers.CharField(required=False)


class ParticipationProjectionSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    event_id = serializers.IntegerField()
    person = serializers.DictField()
    status = serializers.CharField()
    registration_lifecycle = serializers.CharField(allow_null=True)
    registration_method = serializers.CharField(allow_null=True)
    registration_version = serializers.IntegerField()
    reconfirmation_version = serializers.IntegerField()
    reconfirmation_deadline = serializers.DateTimeField(allow_null=True)
    registered_at = serializers.DateTimeField(allow_null=True)
    ticket = serializers.DictField(allow_null=True)
    ticket_history = serializers.ListField(child=serializers.DictField(), read_only=True)

