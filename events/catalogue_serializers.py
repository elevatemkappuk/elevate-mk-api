from rest_framework import serializers

from events.models import FacilityCategory, FacilityDefinition, LayoutType


class CatalogueMutationSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=4000, required=False, allow_blank=False)
    confirm = serializers.BooleanField(required=False, default=False)
    expected_updated_at = serializers.DateTimeField(required=False, allow_null=True)


class FacilityCategoryCatalogueSerializer(serializers.ModelSerializer):
    class Meta:
        model = FacilityCategory
        fields = ["public_id", "name", "description", "is_active", "display_order", "created_at", "updated_at"]
        read_only_fields = ["public_id", "created_at", "updated_at"]


class FacilityDefinitionCatalogueSerializer(serializers.ModelSerializer):
    category_public_id = serializers.UUIDField(source="category.public_id", read_only=True, allow_null=True)

    class Meta:
        model = FacilityDefinition
        fields = ["id", "name", "slug", "category", "category_public_id", "description", "is_active", "created_at", "updated_at"]
        read_only_fields = ["id", "slug", "category_public_id", "created_at", "updated_at"]


class LayoutTypeCatalogueSerializer(serializers.ModelSerializer):
    class Meta:
        model = LayoutType
        fields = ["public_id", "name", "slug", "description", "icon_identifier", "is_active", "display_order", "created_at", "updated_at"]
        read_only_fields = ["public_id", "slug", "created_at", "updated_at"]


class CatalogueOrderSerializer(serializers.Serializer):
    identifiers = serializers.ListField(child=serializers.UUIDField(), min_length=1, max_length=100)


class FacilityOrderSerializer(serializers.Serializer):
    identifiers = serializers.ListField(child=serializers.IntegerField(min_value=1), min_length=1, max_length=100)


class FacilityBulkAssignmentSerializer(serializers.Serializer):
    facility_ids = serializers.ListField(child=serializers.IntegerField(min_value=1), min_length=1, max_length=100)
    reactivate = serializers.BooleanField(default=False)
    notes_by_id = serializers.DictField(child=serializers.CharField(max_length=4000, allow_blank=True), required=False)
    reason = serializers.CharField(max_length=4000, required=False, allow_blank=False)
    confirm = serializers.BooleanField(default=False)
    impact_token = serializers.CharField(max_length=128, required=False, allow_blank=False)

    def validate_facility_ids(self, value):
        if len(set(value)) != len(value):
            raise serializers.ValidationError("Facility identifiers must be unique.")
        return value

    def validate(self, attrs):
        unknown = set((attrs.get("notes_by_id") or {})) - {str(identifier) for identifier in attrs.get("facility_ids", [])}
        if unknown:
            raise serializers.ValidationError({"notes_by_id": "Notes may only target requested facility identifiers."})
        return attrs


class CatalogueImpactSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=4000, required=False, allow_blank=False)
    confirm = serializers.BooleanField(default=False)
    expected_updated_at = serializers.DateTimeField(required=False, allow_null=True)
