from django.utils import timezone
from rest_framework import serializers

from events.models import EventAgenda


class StrictAgendaInputSerializer(serializers.Serializer):
    def to_internal_value(self, data):
        writable = {name for name, field in self.fields.items() if not field.read_only}
        unknown = set(data) - writable
        if unknown:
            raise serializers.ValidationError({name: "This field is not writable." for name in sorted(unknown)})
        return super().to_internal_value(data)


class AgendaSpeakerProjectionSerializer(serializers.Serializer):
    id = serializers.IntegerField(source="event_speaker_id")
    display_name = serializers.CharField()
    primary_role = serializers.CharField()


class AgendaItemSerializer(serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    title = serializers.CharField(max_length=255)
    description = serializers.CharField(max_length=4000, allow_blank=True)
    start_at = serializers.DateTimeField()
    revision = serializers.IntegerField(read_only=True)
    speakers = AgendaSpeakerProjectionSerializer(many=True, read_only=True)


class AgendaSerializer(serializers.Serializer):
    agenda_id = serializers.IntegerField(allow_null=True)
    event_id = serializers.IntegerField()
    publication_status = serializers.ChoiceField(choices=EventAgenda.PublicationStatus.choices)
    revision = serializers.IntegerField(allow_null=True)
    items = AgendaItemSerializer(many=True)


class AgendaMutationResponseSerializer(serializers.Serializer):
    item = AgendaItemSerializer()
    agenda = AgendaSerializer()


class AgendaItemCreateSerializer(StrictAgendaInputSerializer):
    title = serializers.CharField(max_length=255, allow_blank=False, trim_whitespace=True)
    description = serializers.CharField(max_length=4000, required=False, allow_blank=True)
    start_at = serializers.DateTimeField()
    event_speaker_ids = serializers.ListField(child=serializers.IntegerField(min_value=1), required=False, allow_empty=True)
    expected_agenda_revision = serializers.IntegerField(min_value=1, required=True, allow_null=True)

    def validate_start_at(self, value):
        if timezone.is_naive(value):
            raise serializers.ValidationError("A timezone-aware datetime is required.")
        return value


class AgendaItemUpdateSerializer(StrictAgendaInputSerializer):
    title = serializers.CharField(max_length=255, allow_blank=False, trim_whitespace=True, required=False)
    description = serializers.CharField(max_length=4000, allow_blank=True, required=False)
    start_at = serializers.DateTimeField(required=False)
    event_speaker_ids = serializers.ListField(child=serializers.IntegerField(min_value=1), required=False, allow_empty=True)
    expected_revision = serializers.IntegerField(min_value=1, required=True)

    def validate_start_at(self, value):
        if timezone.is_naive(value):
            raise serializers.ValidationError("A timezone-aware datetime is required.")
        return value


class AgendaItemRemoveSerializer(StrictAgendaInputSerializer):
    expected_revision = serializers.IntegerField(min_value=1, required=True)
    expected_agenda_revision = serializers.IntegerField(min_value=1, required=True)
    expected_agenda_publication_status = serializers.ChoiceField(choices=EventAgenda.PublicationStatus.choices, required=True)
    expected_agenda_item_count = serializers.IntegerField(min_value=1, required=True)
    confirm_deletion = serializers.BooleanField(required=True)

    def validate_confirm_deletion(self, value):
        if not value:
            raise serializers.ValidationError("Explicit deletion confirmation is required.")
        return value


class AgendaRevisionActionSerializer(StrictAgendaInputSerializer):
    expected_agenda_revision = serializers.IntegerField(min_value=1, required=True)
    confirm = serializers.BooleanField(required=True)

    def validate_confirm(self, value):
        if not value:
            raise serializers.ValidationError("Explicit confirmation is required.")
        return value


class AgendaReschedulePreviewSerializer(StrictAgendaInputSerializer):
    start_at = serializers.DateTimeField()
    end_at = serializers.DateTimeField(allow_null=True, required=False)
    timezone = serializers.CharField(source="timezone_name", max_length=64, required=False, allow_blank=False, trim_whitespace=True)

    def validate(self, attrs):
        if timezone.is_naive(attrs["start_at"]) or (attrs.get("end_at") is not None and timezone.is_naive(attrs["end_at"])):
            raise serializers.ValidationError({"start_at": "Timezone-aware datetimes are required."})
        if attrs.get("end_at") is not None and attrs["end_at"] <= attrs["start_at"]:
            raise serializers.ValidationError({"end_at": "The end date and time must be later than the start date and time."})
        return attrs


class AgendaRescheduleSerializer(AgendaReschedulePreviewSerializer):
    reason = serializers.CharField(max_length=4000, allow_blank=False, trim_whitespace=True)
    agenda_mode = serializers.ChoiceField(choices=("REJECT_INVALID", "SHIFT_AGENDA"), default="REJECT_INVALID")
    expected_event_schedule = serializers.DictField(required=False)
    expected_agenda_revision = serializers.IntegerField(min_value=1, required=False)


class EventDeletionAgendaReviewSerializer(StrictAgendaInputSerializer):
    confirmation_text = serializers.CharField(max_length=32, allow_blank=False, trim_whitespace=True)
    expected_agenda_revision = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    expected_agenda_publication_status = serializers.ChoiceField(choices=EventAgenda.PublicationStatus.choices, required=False, allow_null=True)
    expected_agenda_item_count = serializers.IntegerField(min_value=0, required=False, allow_null=True)
