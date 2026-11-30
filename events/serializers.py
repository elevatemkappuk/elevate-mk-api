from rest_framework import serializers

from events.models import Event, EventMedia, EventCategory, EventSeries, EventTag, Venue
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
        read_only_fields = ["id", "public_id", "first_published_at", "created_at", "updated_at"]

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
        fields = "__all__"
        read_only_fields = ["id", "public_id", "created_at", "updated_at"]


class EventMediaSerializer(serializers.ModelSerializer):
    class Meta:
        model = EventMedia
        fields = ["id", "public_id", "event", "series", "source_media", "purpose", "media_kind", "source_type", "external_provider", "external_video_id", "original_filename", "mime_type", "file_size", "title", "caption", "alt_text", "duration_seconds", "width", "height", "display_order", "access_mode", "is_active", "created_at", "updated_at"]
        read_only_fields = ["id", "public_id", "source_type", "original_filename", "mime_type", "file_size", "created_at", "updated_at"]
