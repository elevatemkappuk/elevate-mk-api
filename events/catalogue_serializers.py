from uuid import UUID

from rest_framework import serializers

from events.models import FacilityCategory, FacilityDefinition, LayoutType


class StrictInputSerializerMixin:
    def to_internal_value(self, data):
        writable = {name for name, field in self.fields.items() if not field.read_only}
        unknown = set(data) - writable
        if unknown:
            raise serializers.ValidationError({name: "This field is not writable." for name in sorted(unknown)})
        return super().to_internal_value(data)


class CatalogueMutationSerializer(StrictInputSerializerMixin, serializers.Serializer):
    reason = serializers.CharField(max_length=4000, required=False, allow_blank=False)
    confirm = serializers.BooleanField(required=False, default=False)
    expected_updated_at = serializers.DateTimeField(required=False, allow_null=True)
    impact_token = serializers.CharField(max_length=128, required=False, allow_blank=False)


class FacilityCategoryPublicIdField(serializers.RelatedField):
    queryset = FacilityCategory.objects.all()
    allow_null = True
    required = False

    def to_representation(self, value):
        return str(value.public_id) if value is not None else None

    def to_internal_value(self, data):
        if data in (None, ""):
            return None
        try:
            public_id = UUID(str(data))
            category = self.get_queryset().get(public_id=public_id)
        except (TypeError, ValueError, FacilityCategory.DoesNotExist):
            raise serializers.ValidationError("The selected facility category does not exist.")
        if not category.is_active:
            raise serializers.ValidationError("Inactive categories cannot be newly associated.")
        return category


class FacilityCategoryCatalogueSerializer(StrictInputSerializerMixin, serializers.ModelSerializer):
    class Meta:
        model = FacilityCategory
        fields = ["public_id", "name", "description", "is_active", "display_order", "created_at", "updated_at"]
        read_only_fields = ["public_id", "created_at", "updated_at"]


class FacilityDefinitionCatalogueSerializer(StrictInputSerializerMixin, serializers.ModelSerializer):
    category = FacilityCategoryPublicIdField(allow_null=True, required=False)
    category_public_id = serializers.UUIDField(source="category.public_id", read_only=True, allow_null=True)

    class Meta:
        model = FacilityDefinition
        fields = ["id", "name", "slug", "category", "category_public_id", "description", "is_active", "created_at", "updated_at"]
        read_only_fields = ["id", "slug", "category_public_id", "created_at", "updated_at"]


class LayoutTypeCatalogueSerializer(StrictInputSerializerMixin, serializers.ModelSerializer):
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
