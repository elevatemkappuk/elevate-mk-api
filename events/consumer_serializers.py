"""Explicit, non-CRM response projections for consumer Event access."""

from rest_framework import serializers

from events.consumer_access import classify_event_lifecycle
from events.consumer_access import is_active_consumer_member
from events.models import Event


class ConsumerPositiveIdListField(serializers.ListField):
    """Accept repeated IDs and the documented comma-separated form."""

    def to_internal_value(self, data):
        if isinstance(data, str):
            data = [data]
        expanded = []
        for value in data:
            expanded.extend(str(value).split(","))
        return super().to_internal_value(expanded)


class ConsumerEventQuerySerializer(serializers.Serializer):
    page = serializers.IntegerField(required=False, min_value=1)
    page_size = serializers.IntegerField(required=False, min_value=1, max_value=50)
    q = serializers.CharField(required=False, allow_blank=True, max_length=100)
    from_date = serializers.DateField(required=False)
    to_date = serializers.DateField(required=False)
    category = ConsumerPositiveIdListField(
        child=serializers.IntegerField(min_value=1), required=False
    )
    format = serializers.ChoiceField(choices=Event.Format.choices, required=False)
    location = serializers.CharField(required=False, allow_blank=True, max_length=100)
    audience = serializers.ChoiceField(
        choices=(Event.Visibility.PUBLIC, Event.Visibility.MEMBERS_ONLY),
        required=False,
    )
    series = serializers.UUIDField(required=False)
    status = serializers.ChoiceField(choices=Event.Status.choices, required=False)
    lifecycle = serializers.ChoiceField(
        choices=("upcoming", "ongoing", "past", "all"), default="upcoming"
    )
    next_event = serializers.BooleanField(required=False, default=False)

    def to_internal_value(self, data):
        allowed = set(self.fields)
        unknown = sorted(set(data.keys()) - allowed)
        if unknown:
            raise serializers.ValidationError({key: "Unsupported query parameter." for key in unknown})
        return super().to_internal_value(data)

    def validate(self, attrs):
        if attrs.get("from_date") and attrs.get("to_date") and attrs["from_date"] > attrs["to_date"]:
            raise serializers.ValidationError({"to_date": "to_date must be on or after from_date."})
        return attrs


class ConsumerEventSerializer(serializers.ModelSerializer):
    category = serializers.CharField(source="category.name", read_only=True, allow_null=True)
    venue = serializers.CharField(source="venue.name", read_only=True, allow_null=True)
    lifecycle = serializers.SerializerMethodField()

    class Meta:
        model = Event
        fields = [
            "public_id", "slug", "name", "short_description", "description_html",
            "start_at", "end_at", "timezone", "format", "location_name", "venue",
            "category", "status", "lifecycle",
        ]
        read_only_fields = fields

    def get_lifecycle(self, instance):
        return classify_event_lifecycle(instance, now=self.context.get("lifecycle_now"))


class ConsumerEventDiscoverySerializer(ConsumerEventSerializer):
    """Suppress restricted fields for anonymous promotional previews."""

    def to_representation(self, instance):
        data = super().to_representation(instance)
        user = self.context.get("request").user if self.context.get("request") else None
        if instance.visibility == Event.Visibility.MEMBERS_ONLY and not is_active_consumer_member(user):
            return {
                "public_id": data["public_id"], "slug": data["slug"], "name": data["name"],
                "start_at": data["start_at"], "end_at": data["end_at"], "timezone": data["timezone"],
                "format": data["format"], "category": data["category"], "status": data["status"],
                "lifecycle": data["lifecycle"], "promotional_summary": instance.promotional_summary,
                "location": instance.location_name or None, "membership_required": True,
            }
        return data
