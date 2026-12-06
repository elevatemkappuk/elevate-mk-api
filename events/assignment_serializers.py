from rest_framework import serializers

from events.models import EventSeriesSpeaker, EventSpeaker, SpeakerAssignmentRole
from events.speaker_serializers import SpeakerCreateSerializer, SpeakerRepresentationSerializer


class StrictAssignmentInputMixin:
    def to_internal_value(self, data):
        writable = {name for name, field in self.fields.items() if not field.read_only}
        unknown = set(data) - writable
        if unknown:
            raise serializers.ValidationError({name: "This field is not writable." for name in sorted(unknown)})
        return super().to_internal_value(data)


class SpeakerAssignmentCreateSerializer(StrictAssignmentInputMixin, serializers.Serializer):
    primary_role = serializers.ChoiceField(choices=SpeakerAssignmentRole.choices, default=SpeakerAssignmentRole.SPEAKER)
    speaker_id = serializers.IntegerField(required=False, min_value=1)
    speaker = SpeakerCreateSerializer(required=False)

    def validate(self, attrs):
        if (attrs.get("speaker_id") is None) == (attrs.get("speaker") is None):
            raise serializers.ValidationError("Provide exactly one of speaker_id or speaker.")
        return attrs


class SpeakerAssignmentPatchSerializer(StrictAssignmentInputMixin, serializers.Serializer):
    primary_role = serializers.ChoiceField(choices=SpeakerAssignmentRole.choices, required=True)
    expected_revision = serializers.IntegerField(min_value=1, required=True)


class SpeakerAssignmentLifecycleSerializer(StrictAssignmentInputMixin, serializers.Serializer):
    expected_revision = serializers.IntegerField(min_value=1, required=True)


class EventSpeakerAssignmentSerializer(serializers.ModelSerializer):
    assignment_type = serializers.SerializerMethodField()
    parent_id = serializers.IntegerField(source="event_id", read_only=True)
    parent_name = serializers.CharField(source="event.name", read_only=True)
    speaker = SpeakerRepresentationSerializer(read_only=True)
    active = serializers.SerializerMethodField()

    class Meta:
        model = EventSpeaker
        fields = ["id", "assignment_type", "parent_id", "parent_name", "speaker", "primary_role", "revision", "active", "removed_at", "created_at", "updated_at"]
        read_only_fields = fields

    def get_assignment_type(self, instance):
        return "EVENT"

    def get_active(self, instance):
        return instance.removed_at is None


class EventSeriesSpeakerAssignmentSerializer(serializers.ModelSerializer):
    assignment_type = serializers.SerializerMethodField()
    parent_id = serializers.IntegerField(source="series_id", read_only=True)
    parent_name = serializers.CharField(source="series.title", read_only=True)
    speaker = SpeakerRepresentationSerializer(read_only=True)
    active = serializers.SerializerMethodField()

    class Meta:
        model = EventSeriesSpeaker
        fields = ["id", "assignment_type", "parent_id", "parent_name", "speaker", "primary_role", "revision", "active", "removed_at", "created_at", "updated_at"]
        read_only_fields = fields

    def get_assignment_type(self, instance):
        return "EVENT_SERIES"

    def get_active(self, instance):
        return instance.removed_at is None


class SpeakerAssignmentHistorySerializer(serializers.Serializer):
    id = serializers.IntegerField()
    assignment_type = serializers.CharField()
    parent_id = serializers.IntegerField()
    parent_name = serializers.CharField()
    primary_role = serializers.CharField()
    revision = serializers.IntegerField()
    active = serializers.BooleanField()
    removed_at = serializers.DateTimeField(allow_null=True)
    start_at = serializers.DateTimeField(allow_null=True)
    end_at = serializers.DateTimeField(allow_null=True)
    timezone = serializers.CharField(allow_null=True)
    status = serializers.CharField(allow_null=True)
    publication_status = serializers.CharField(allow_null=True)
