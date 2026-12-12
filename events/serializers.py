import json
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from rest_framework import serializers

from events.models import Event, EventMedia, EventCategory, EventPublicationSchedule, EventSeries, EventTag, Venue, VenueSpace
from events.location_contract import (
    LocationSource,
    SERVER_MANAGED_LOCATION_FIELDS,
    VENUE_GENERAL_RESPONSE_FIELDS,
    project_legacy_snapshot,
    project_location_details,
    project_location_snapshot,
)
from events.services import sanitize_description_html


class EventCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = EventCategory
        fields = ["id", "name", "slug", "description", "is_active"]
        read_only_fields = ["id", "is_active"]


class EventTagSerializer(serializers.ModelSerializer):
    class Meta:
        model = EventTag
        fields = ["id", "name", "slug", "description", "is_active"]
        read_only_fields = ["id", "is_active"]


class EventTaxonomyMutationSerializer(serializers.Serializer):
    """Command metadata shared by taxonomy PATCH and lifecycle endpoints."""

    reason = serializers.CharField(max_length=4000, required=False, allow_blank=False)
    confirm = serializers.BooleanField(required=False, default=False)
    expected_updated_at = serializers.DateTimeField(required=False, allow_null=True)
    impact_token = serializers.CharField(max_length=128, required=False, allow_blank=False)
    action = serializers.ChoiceField(choices=["deactivate", "reactivate"], required=False)

    def to_internal_value(self, data):
        writable = {name for name, field in self.fields.items() if not field.read_only}
        unknown = set(data) - writable
        if unknown:
            raise serializers.ValidationError({name: "This field is not writable." for name in sorted(unknown)})
        return super().to_internal_value(data)


class VenueSerializer(serializers.ModelSerializer):
    class Meta:
        model = Venue
        fields = ["id", *VENUE_GENERAL_RESPONSE_FIELDS]


class StrictEventInputSerializerMixin:
    """Reject unknown or response-only fields instead of silently dropping them."""

    def to_internal_value(self, data):
        writable = {name for name, field in self.fields.items() if not field.read_only}
        unknown = set(data) - writable
        if unknown:
            raise serializers.ValidationError({name: "This field is not writable." for name in sorted(unknown)})
        return super().to_internal_value(data)


def _project_snapshot_representation(data):
    data["venue_snapshot"] = project_legacy_snapshot(data.get("venue_snapshot"))
    return data


def _project_location_snapshot_representation(data, request):
    from staff_access.models import CapabilityDefinition
    from staff_access.permissions import user_has_capability
    restricted = bool(request and user_has_capability(request.user, CapabilityDefinition.EVENTS_LOCATION_RESTRICTED_READ, request=request))
    data["venue_snapshot"] = project_location_snapshot(data.get("venue_snapshot"), restricted_allowed=restricted)
    data["location_details"] = project_location_details(data.get("location_details"), restricted_allowed=restricted)
    return data


class EventSeriesFutureUpdateSerializer(serializers.Serializer):
    from_occurrence_key = serializers.CharField(max_length=160, allow_blank=False)
    changes = serializers.DictField()
    include_customized = serializers.BooleanField(default=False)

    allowed_fields = {
        "title", "short_description", "description_html", "format", "online_platform",
        "online_join_url", "online_access_instructions", "visibility", "venue", "category",
        "venue_space", "tags", "default_duration_minutes",
    }

    def validate_changes(self, value):
        unknown = sorted(set(value) - self.allowed_fields)
        if unknown:
            raise serializers.ValidationError({field: "This field cannot be applied to future occurrences." for field in unknown})
        if not value:
            raise serializers.ValidationError("At least one future-series change is required.")
        return value


class EventSeriesRecurrencePreviewSerializer(serializers.Serializer):
    """Validated, non-persistent recurrence configuration for pre-creation preview."""

    timezone = serializers.CharField(max_length=64)
    first_start_at = serializers.DateTimeField()
    default_duration_minutes = serializers.IntegerField(min_value=1, max_value=1440)
    frequency = serializers.ChoiceField(choices=["WEEKLY", "MONTHLY", "ANNUALLY"])
    interval = serializers.IntegerField(min_value=1, max_value=52, default=1)
    generation_mode = serializers.ChoiceField(choices=["FINITE", "ROLLING"])
    generation_until = serializers.DateTimeField(required=False, allow_null=True)
    rolling_horizon_days = serializers.IntegerField(min_value=1, max_value=366, default=180)

    def validate_timezone(self, value):
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, TypeError):
            raise serializers.ValidationError("Enter a valid IANA timezone.")
        return value

    def validate(self, attrs):
        if attrs["first_start_at"].tzinfo is None:
            raise serializers.ValidationError({"first_start_at": "The first occurrence must include a timezone."})
        if attrs["generation_mode"] == "FINITE":
            boundary = attrs.get("generation_until")
            if boundary is None:
                raise serializers.ValidationError({"generation_until": "Finite series require an end boundary."})
            if boundary < attrs["first_start_at"]:
                raise serializers.ValidationError({"generation_until": "The finite end boundary must not precede the first occurrence."})
        else:
            attrs["generation_until"] = None
        return attrs


class EventSeriesExcludedOccurrenceSerializer(serializers.Serializer):
    occurrence_key = serializers.CharField(max_length=160, allow_blank=False)
    reason = serializers.CharField(max_length=255, required=False, allow_blank=True)


class EventPublicationScheduleSerializer(serializers.ModelSerializer):
    class Meta:
        model = EventPublicationSchedule
        fields = ["id", "event", "action", "execute_at", "status", "idempotency_key", "attempts", "processed_at", "last_error_code", "created_at", "updated_at"]
        read_only_fields = ["id", "event", "status", "idempotency_key", "attempts", "processed_at", "last_error_code", "created_at", "updated_at"]


class LocationRefreshSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=4000)
    confirm = serializers.BooleanField()
    expected_revision = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    expected_candidate_revision = serializers.CharField(required=False, allow_blank=True, allow_null=True)


class LocationBulkRefreshSerializer(serializers.Serializer):
    record_ids = serializers.ListField(child=serializers.IntegerField(min_value=1), allow_empty=False)
    reason = serializers.CharField(max_length=4000)
    confirm = serializers.BooleanField()
    expected_revisions = serializers.DictField(required=False)


class SeriesRecoverySerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=4000)
    confirm = serializers.BooleanField()
    expected_revision = serializers.CharField(required=False, allow_blank=False)
    limit = serializers.IntegerField(min_value=1, max_value=100, required=False, default=100)


class EventSerializer(StrictEventInputSerializerMixin, serializers.ModelSerializer):
    expected_updated_at = serializers.DateTimeField(required=False, write_only=True)
    series_title = serializers.CharField(source="series.title", read_only=True, allow_null=True)
    category_name = serializers.CharField(source="category.name", read_only=True, allow_null=True)
    venue_name = serializers.CharField(source="venue.name", read_only=True, allow_null=True)
    venue_space_name = serializers.CharField(source="venue_space.name", read_only=True, allow_null=True)
    location_source = serializers.ChoiceField(choices=LocationSource.VALUES, required=False, allow_null=True)
    location_details = serializers.JSONField(required=False, allow_null=True)
    venue_space = serializers.PrimaryKeyRelatedField(queryset=VenueSpace.objects.all(), required=False, allow_null=True)
    tag_names = serializers.SlugRelatedField(source="tags", many=True, read_only=True, slug_field="name")
    deletion_eligible = serializers.SerializerMethodField()
    agenda_deletion_consequences = serializers.SerializerMethodField()

    class Meta:
        model = Event
        fields = [
            "id", "public_id", "name", "slug", "short_description", "description_html",
            "series", "series_title", "series_occurrence_key", "is_customized_occurrence", "start_at", "end_at",
            "timezone", "location_name", "format", "venue", "venue_space", "venue_space_name", "location_source", "location_details", "venue_snapshot", "online_platform",
            "online_join_url", "online_access_instructions", "visibility", "status",
            "public_promotion_enabled", "promotional_summary", "promotional_cover_media",
            "expected_updated_at",
            "publication_status", "first_published_at", "publication_at", "is_archived", "completed_at", "completed_by",
            "cancelled_at", "cancellation_reason", "category", "category_name", "venue_name", "tags", "tag_names", "deletion_eligible", "agenda_deletion_consequences", "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "public_id", "series", "series_occurrence_key", "is_customized_occurrence",
            "venue_snapshot", "status", "publication_status", "first_published_at", "publication_at",
            "is_archived", "cancelled_at", "cancellation_reason", "completed_at", "completed_by", "created_at", "updated_at",
        ]

    def validate_description_html(self, value):
        return sanitize_description_html(value)

    def get_deletion_eligible(self, instance):
        from events.services import event_deletion_eligibility
        return event_deletion_eligibility(instance)["eligible"]

    def get_agenda_deletion_consequences(self, instance):
        agenda = getattr(instance, "agenda", None)
        if agenda is None:
            return None
        return {
            "agenda_id": agenda.pk,
            "publication_status": agenda.publication_status,
            "revision": agenda.revision,
            "item_count": agenda.items.count(),
            "will_be_removed": True,
        }

    def get_location_source(self, instance):
        if instance.location_source:
            return instance.location_source
        if instance.format == Event.Format.ONLINE:
            return LocationSource.ONLINE
        if instance.venue_id:
            return LocationSource.REUSABLE_VENUE
        if instance.location_name:
            return LocationSource.LEGACY_UNSTRUCTURED
        return None

    def validate(self, attrs):
        managed_fields = sorted(SERVER_MANAGED_LOCATION_FIELDS.intersection(self.initial_data))
        if managed_fields:
            raise serializers.ValidationError({field: "This field is server-managed." for field in managed_fields})
        request = self.context.get("request")
        if request is not None and any(field in attrs for field in ("online_join_url", "online_access_instructions", "online_platform")):
            from staff_access.models import CapabilityDefinition
            from staff_access.permissions import user_has_capability
            if not user_has_capability(request.user, CapabilityDefinition.EVENTS_ONLINE_ACCESS_READ, request=request):
                raise serializers.ValidationError("Online joining information requires the Events online-access capability.")
        errors = {}
        start_at = attrs.get("start_at", self.instance.start_at if self.instance else None)
        end_at = attrs.get("end_at", self.instance.end_at if self.instance else None)
        if start_at is not None and end_at is not None and end_at <= start_at:
            errors["end_at"] = "The end date and time must be later than the start date and time."
        if attrs.get("category") is not None and not attrs["category"].is_active:
            errors["category"] = "Only active categories may be assigned."
        tags = attrs.get("tags")
        if tags is not None:
            if len(tags) != len({tag.pk for tag in tags}):
                errors["tags"] = "Each tag may be selected only once."
            elif any(not tag.is_active for tag in tags):
                errors["tags"] = "Only active tags may be assigned."
        if errors:
            raise serializers.ValidationError(errors)
        return attrs

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get("request")
        if not instance.location_source:
            data["location_source"] = self.get_location_source(instance)
        _project_location_snapshot_representation(data, request)
        allowed = False
        if request is not None:
            from staff_access.permissions import user_has_capability
            from staff_access.models import CapabilityDefinition
            allowed = user_has_capability(request.user, CapabilityDefinition.EVENTS_ONLINE_ACCESS_READ, request=request)
        if not allowed:
            for field in ("online_join_url", "online_access_instructions"):
                data.pop(field, None)
        return data


class EventSeriesSerializer(StrictEventInputSerializerMixin, serializers.ModelSerializer):
    category_name = serializers.CharField(source="category.name", read_only=True, allow_null=True)
    tag_names = serializers.SlugRelatedField(source="tags", many=True, read_only=True, slug_field="name")
    venue_space_name = serializers.CharField(source="venue_space.name", read_only=True, allow_null=True)
    location_source = serializers.ChoiceField(choices=LocationSource.VALUES, required=False, allow_null=True)
    location_details = serializers.JSONField(required=False, allow_null=True)
    venue_space = serializers.PrimaryKeyRelatedField(queryset=VenueSpace.objects.all(), required=False, allow_null=True)

    class Meta:
        model = EventSeries
        fields = ["id", "public_id", "title", "short_description", "description_html", "category", "category_name", "tags", "tag_names", "venue", "venue_space", "venue_space_name", "location_source", "location_details", "venue_snapshot", "format", "online_platform", "online_join_url", "online_access_instructions", "visibility", "timezone", "first_start_at", "default_duration_minutes", "recurrence_rule", "generation_mode", "generation_until", "rolling_horizon_days", "is_active", "created_at", "updated_at"]
        read_only_fields = ["id", "public_id", "venue_snapshot", "created_at", "updated_at"]

    def validate_description_html(self, value):
        return sanitize_description_html(value)

    def get_location_source(self, instance):
        if instance.location_source:
            return instance.location_source
        if instance.format == Event.Format.ONLINE:
            return LocationSource.ONLINE
        if instance.venue_id:
            return LocationSource.REUSABLE_VENUE
        return None

    def validate(self, attrs):
        managed_fields = sorted(SERVER_MANAGED_LOCATION_FIELDS.intersection(self.initial_data))
        if managed_fields:
            raise serializers.ValidationError({field: "This field is server-managed." for field in managed_fields})
        request = self.context.get("request")
        if request is not None and any(field in attrs for field in ("online_join_url", "online_access_instructions", "online_platform")):
            from staff_access.models import CapabilityDefinition
            from staff_access.permissions import user_has_capability
            if not user_has_capability(request.user, CapabilityDefinition.EVENTS_ONLINE_ACCESS_READ, request=request):
                raise serializers.ValidationError("Online joining information requires the Events online-access capability.")
        if "recurrence_rule" in attrs:
            try:
                rule = json.loads(attrs["recurrence_rule"])
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise serializers.ValidationError({"recurrence_rule": "Recurrence must be valid JSON."}) from exc
            if not isinstance(rule, dict) or rule.get("frequency") not in {"WEEKLY", "MONTHLY", "ANNUALLY"}:
                raise serializers.ValidationError({"recurrence_rule": "Frequency must be WEEKLY, MONTHLY or ANNUALLY."})
            interval = rule.get("interval", 1)
            if isinstance(interval, bool) or not isinstance(interval, int) or not 1 <= interval <= 52:
                raise serializers.ValidationError({"recurrence_rule": "Interval must be between 1 and 52."})
        if "default_duration_minutes" in attrs and attrs["default_duration_minutes"] < 1:
            raise serializers.ValidationError({"default_duration_minutes": "Duration must be at least one minute."})
        if "rolling_horizon_days" in attrs and not 1 <= attrs["rolling_horizon_days"] <= 366:
            raise serializers.ValidationError({"rolling_horizon_days": "Rolling horizons must be between 1 and 366 days."})
        errors = {}
        if attrs.get("category") is not None and not attrs["category"].is_active:
            errors["category"] = "Only active categories may be assigned."
        tags = attrs.get("tags")
        if tags is not None:
            if len(tags) != len({tag.pk for tag in tags}):
                errors["tags"] = "Each tag may be selected only once."
            elif any(not tag.is_active for tag in tags):
                errors["tags"] = "Only active tags may be assigned."
        if errors:
            raise serializers.ValidationError(errors)
        return attrs

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get("request")
        if not instance.location_source:
            data["location_source"] = self.get_location_source(instance)
        _project_location_snapshot_representation(data, request)
        allowed = False
        if request is not None:
            from staff_access.models import CapabilityDefinition
            from staff_access.permissions import user_has_capability
            allowed = user_has_capability(request.user, CapabilityDefinition.EVENTS_ONLINE_ACCESS_READ, request=request)
        if not allowed:
            data.pop("online_join_url", None)
            data.pop("online_access_instructions", None)
        return data


class EventMediaAccessSerializer(serializers.Serializer):
    delivery = serializers.ChoiceField(choices=("signed-url", "api-stream"), read_only=True)
    url = serializers.CharField(read_only=True)
    expires_in = serializers.IntegerField(min_value=1, max_value=300, allow_null=True, read_only=True)


class EventActivityMediaSummarySerializer(serializers.Serializer):
    title = serializers.CharField(allow_blank=True)
    filename = serializers.CharField(allow_blank=True)
    media_kind = serializers.CharField(allow_blank=True)
    purpose = serializers.CharField(allow_blank=True)
    source_type = serializers.CharField(allow_blank=True)
    external_provider = serializers.CharField(allow_blank=True)
    access_mode = serializers.CharField(allow_blank=True)
    display_order = serializers.IntegerField(allow_null=True)


class EventActivityEntrySerializer(serializers.Serializer):
    id = serializers.IntegerField()
    action = serializers.CharField()
    entity_type = serializers.CharField()
    occurred_at = serializers.DateTimeField()
    actor_name = serializers.CharField()
    changes = serializers.DictField()
    operation = serializers.CharField(allow_null=True)
    media = EventActivityMediaSummarySerializer(allow_null=True)
    previous_media = EventActivityMediaSummarySerializer(allow_null=True)
    reason = serializers.CharField(allow_blank=True, allow_null=True, required=False)
    category = serializers.CharField(required=False)
    operation_title = serializers.CharField(required=False)
    participant = serializers.DictField(allow_null=True, required=False)
    summary = serializers.CharField(allow_blank=True, allow_null=True, required=False)
    previous_values = serializers.DictField(allow_null=True, required=False)
    resulting_values = serializers.DictField(allow_null=True, required=False)
    overridden_restriction = serializers.CharField(allow_blank=True, allow_null=True, required=False)
    effective_cancellation_deadline = serializers.CharField(allow_blank=True, allow_null=True, required=False)
    capacity_reservations_released = serializers.IntegerField(allow_null=True, required=False)
    ticket_public_id = serializers.CharField(allow_blank=True, allow_null=True, required=False)
    override_justification = serializers.CharField(allow_blank=True, allow_null=True, required=False)


class EventMediaSerializer(serializers.ModelSerializer):
    revision = serializers.IntegerField(read_only=True)
    class Meta:
        model = EventMedia
        fields = ["id", "public_id", "event", "series", "source_media", "purpose", "media_kind", "source_type", "external_provider", "external_video_id", "original_filename", "mime_type", "file_size", "title", "caption", "alt_text", "duration_seconds", "width", "height", "display_order", "revision", "access_mode", "is_active", "created_at", "updated_at"]
        read_only_fields = ["id", "public_id", "event", "series", "source_media", "purpose", "media_kind", "source_type", "original_filename", "mime_type", "file_size", "created_at", "updated_at"]


class EventPublicationScheduleRequestSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=EventPublicationSchedule.Action.choices)
    execute_at = serializers.DateTimeField()
    idempotency_key = serializers.CharField(max_length=160, allow_blank=False, trim_whitespace=True)

    def validate_execute_at(self, value):
        if value.tzinfo is None:
            raise serializers.ValidationError("A timezone-aware datetime is required.")
        return value


class EventRescheduleSerializer(serializers.Serializer):
    start_at = serializers.DateTimeField()
    end_at = serializers.DateTimeField(required=False, allow_null=True)
    timezone = serializers.CharField(source="timezone_name", max_length=64, required=False, allow_blank=False, trim_whitespace=True)
    reason = serializers.CharField(max_length=4000, allow_blank=False, trim_whitespace=True)
    agenda_mode = serializers.ChoiceField(choices=("REJECT_INVALID", "SHIFT_AGENDA"), default="REJECT_INVALID")
    expected_event_schedule = serializers.DictField(required=False)
    expected_agenda_revision = serializers.IntegerField(min_value=1, required=False)

    def validate(self, attrs):
        if attrs["start_at"].tzinfo is None or (attrs.get("end_at") is not None and attrs["end_at"].tzinfo is None):
            raise serializers.ValidationError({"start_at": "Timezone-aware datetimes are required."})
        if attrs.get("end_at") is not None and attrs["end_at"] <= attrs["start_at"]:
            raise serializers.ValidationError({"end_at": "The end date and time must be later than the start date and time."})
        return attrs


class EventCompletionSerializer(serializers.Serializer):
    confirm_completion = serializers.BooleanField()
    justification = serializers.CharField(max_length=4000, allow_blank=False, trim_whitespace=True)
    actual_end_at = serializers.DateTimeField(required=False, allow_null=True)

    def validate_actual_end_at(self, value):
        if value is not None and value.tzinfo is None:
            raise serializers.ValidationError("A timezone-aware datetime is required.")
        return value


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
    expected_revision = serializers.IntegerField(min_value=1, required=True, write_only=True)
    title = serializers.CharField(max_length=255, required=False, allow_blank=True)
    caption = serializers.CharField(required=False, allow_blank=True)
    alt_text = serializers.CharField(max_length=255, required=False, allow_blank=True)
    access_mode = serializers.ChoiceField(choices=EventMedia.AccessMode.choices, required=False)
    display_order = serializers.IntegerField(min_value=0, required=False)
    is_active = serializers.BooleanField(required=False)


class EventMediaRemovalSerializer(serializers.Serializer):
    expected_revision = serializers.IntegerField(min_value=1, required=True, write_only=True)


class VenuePhotoSerializer(serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    caption = serializers.CharField(allow_blank=True, required=False)
    title = serializers.CharField(allow_blank=True, required=False)
    alt_text = serializers.CharField(allow_blank=True, required=False)
    mime_type = serializers.CharField(read_only=True)
    file_size = serializers.IntegerField(read_only=True, allow_null=True)
    width = serializers.IntegerField(read_only=True, allow_null=True)
    height = serializers.IntegerField(read_only=True, allow_null=True)
    display_order = serializers.IntegerField(read_only=True)
    is_cover = serializers.BooleanField(read_only=True)
    is_active = serializers.BooleanField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class VenuePhotoUploadSerializer(serializers.Serializer):
    file = serializers.FileField()
    caption = serializers.CharField(required=False, allow_blank=True, max_length=2000)
    title = serializers.CharField(required=False, allow_blank=True, max_length=255)
    alt_text = serializers.CharField(required=False, allow_blank=True, max_length=255)
    is_cover = serializers.BooleanField(required=False, default=False)


class VenuePhotoUpdateSerializer(serializers.Serializer):
    file = serializers.FileField(required=False)
    caption = serializers.CharField(required=False, allow_blank=True, max_length=2000)
    title = serializers.CharField(required=False, allow_blank=True, max_length=255)
    alt_text = serializers.CharField(required=False, allow_blank=True, max_length=255)
    is_cover = serializers.BooleanField(required=False)
    is_active = serializers.BooleanField(required=False)


class VenuePhotoReorderSerializer(serializers.Serializer):
    photo_ids = serializers.ListField(child=serializers.IntegerField(min_value=1), allow_empty=True)
