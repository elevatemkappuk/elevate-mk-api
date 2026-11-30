from rest_framework import serializers

from events.models import Event, EventMedia, EventCategory, EventPublicationSchedule, EventSeries, EventTag, Venue
from events.services import sanitize_description_html


class EventCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = EventCategory
        fields = ["id", "name", "slug", "description", "is_active"]


class EventTagSerializer(serializers.ModelSerializer):
    class Meta:
        model = EventTag
        fields = ["id", "name", "slug", "is_active"]


class VenueSerializer(serializers.ModelSerializer):
    class Meta:
        model = Venue
        fields = ["id", "name", "address_line_1", "address_line_2", "town", "postcode", "country_code", "directions", "accessibility_information", "is_active"]


class EventSerializer(serializers.ModelSerializer):
    class Meta:
        model = Event
        fields = [
            "id", "public_id", "name", "slug", "short_description", "description_html",
            "series", "series_occurrence_key", "is_customized_occurrence", "start_at", "end_at",
            "timezone", "location_name", "format", "venue", "venue_snapshot", "online_platform",
            "online_join_url", "online_access_instructions", "visibility", "status",
            "publication_status", "first_published_at", "publication_at", "is_archived",
            "cancelled_at", "cancellation_reason", "category", "tags", "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "public_id", "series", "series_occurrence_key", "is_customized_occurrence",
            "venue_snapshot", "status", "publication_status", "first_published_at", "publication_at",
            "is_archived", "cancelled_at", "cancellation_reason", "created_at", "updated_at",
        ]

    def validate_description_html(self, value):
        return sanitize_description_html(value)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get("request")
        allowed = False
        if request is not None:
            from staff_access.permissions import user_has_capability
            from staff_access.models import CapabilityDefinition
            allowed = user_has_capability(request.user, CapabilityDefinition.EVENTS_ONLINE_ACCESS_READ, request=request)
        if not allowed:
            for field in ("online_join_url", "online_access_instructions"):
                data.pop(field, None)
        return data


class EventSeriesSerializer(serializers.ModelSerializer):
    class Meta:
        model = EventSeries
        fields = ["id", "public_id", "title", "short_description", "description_html", "category", "tags", "venue", "venue_snapshot", "format", "online_platform", "online_join_url", "online_access_instructions", "visibility", "timezone", "first_start_at", "default_duration_minutes", "recurrence_rule", "generation_mode", "generation_until", "rolling_horizon_days", "is_active", "created_at", "updated_at"]
        read_only_fields = ["id", "public_id", "created_at", "updated_at"]

    def validate_description_html(self, value):
        return sanitize_description_html(value)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get("request")
        allowed = False
        if request is not None:
            from staff_access.models import CapabilityDefinition
            from staff_access.permissions import user_has_capability
            allowed = user_has_capability(request.user, CapabilityDefinition.EVENTS_ONLINE_ACCESS_READ, request=request)
        if not allowed:
            data.pop("online_join_url", None)
            data.pop("online_access_instructions", None)
        return data


class EventMediaSerializer(serializers.ModelSerializer):
    class Meta:
        model = EventMedia
        fields = ["id", "public_id", "event", "series", "source_media", "purpose", "media_kind", "source_type", "external_provider", "external_video_id", "original_filename", "mime_type", "file_size", "title", "caption", "alt_text", "duration_seconds", "width", "height", "display_order", "access_mode", "is_active", "created_at", "updated_at"]
        read_only_fields = ["id", "public_id", "event", "series", "source_media", "purpose", "media_kind", "source_type", "original_filename", "mime_type", "file_size", "created_at", "updated_at"]


class EventPublicationScheduleRequestSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=EventPublicationSchedule.Action.choices)
    execute_at = serializers.DateTimeField()
    idempotency_key = serializers.CharField(max_length=160, allow_blank=False, trim_whitespace=True)


class EventMediaCreateSerializer(serializers.Serializer):
    purpose = serializers.ChoiceField(choices=EventMedia.Purpose.choices)
    media_kind = serializers.ChoiceField(choices=EventMedia.Kind.choices)
    file = serializers.FileField(required=False, allow_null=True)
    external_provider = serializers.CharField(max_length=20, required=False, allow_blank=True)
    external_video_id = serializers.CharField(max_length=255, required=False, allow_blank=True)
    title = serializers.CharField(max_length=255, required=False, allow_blank=True)
    caption = serializers.CharField(required=False, allow_blank=True)
    alt_text = serializers.CharField(max_length=255, required=False, allow_blank=True)
    access_mode = serializers.ChoiceField(choices=EventMedia.AccessMode.choices, required=False)

    def validate(self, attrs):
        if attrs.get("file") and attrs.get("external_video_id"):
            raise serializers.ValidationError("Choose an uploaded file or an external video reference, not both.")
        if not attrs.get("file") and not attrs.get("external_video_id"):
            raise serializers.ValidationError("An uploaded file or external video reference is required.")
        return attrs


class EventMediaUpdateSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=255, required=False, allow_blank=True)
    caption = serializers.CharField(required=False, allow_blank=True)
    alt_text = serializers.CharField(max_length=255, required=False, allow_blank=True)
    access_mode = serializers.ChoiceField(choices=EventMedia.AccessMode.choices, required=False)
    display_order = serializers.IntegerField(min_value=0, required=False)
    is_active = serializers.BooleanField(required=False)
