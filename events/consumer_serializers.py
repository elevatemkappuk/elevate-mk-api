"""Explicit, non-CRM response projections for consumer Event access."""

from rest_framework import serializers

from events.models import Event


class ConsumerEventSerializer(serializers.ModelSerializer):
    category = serializers.CharField(source="category.name", read_only=True, allow_null=True)
    venue = serializers.CharField(source="venue.name", read_only=True, allow_null=True)

    class Meta:
        model = Event
        fields = [
            "public_id", "slug", "name", "short_description", "description_html",
            "start_at", "end_at", "timezone", "format", "location_name", "venue",
            "category", "status",
        ]
        read_only_fields = fields
