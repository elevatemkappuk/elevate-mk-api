from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from events.models import (
    FacilityCategory, FacilityDefinition, LayoutType, VenueContact, VenueFacility, VenueHireRate,
    VenueLayoutCapacity, VenueSpace, VenueSpaceFacility, VenueSpaceHireRate,
    VenueSpaceLayoutCapacity,
)
from events.catalogue import normalize_catalogue_name
from events.serializers import VenueSerializer
from staff_access.models import CapabilityDefinition
from staff_access.permissions import user_has_capability


def _has(serializer, capability):
    request = serializer.context.get("request")
    return request is not None and user_has_capability(request.user, capability, request=request)


class FacilityCategoryNameField(serializers.RelatedField):
    queryset = FacilityCategory.objects.all()
    allow_null = True
    required = False

    def to_representation(self, value):
        return value.name if value is not None else ""

    def to_internal_value(self, data):
        if data in (None, ""):
            return None
        try:
            key = normalize_catalogue_name(data)
            return self.get_queryset().get(normalized_name=key, is_active=True)
        except (DjangoValidationError, TypeError, ValueError, FacilityCategory.DoesNotExist):
            raise serializers.ValidationError("The selected facility category does not exist or is inactive.")


class ParentScopedSerializerMixin:
    parent_field = None

    def validate(self, attrs):
        if self.parent_field and self.parent_field in self.initial_data:
            raise serializers.ValidationError({self.parent_field: "The parent is determined by the URL."})
        return attrs


class VenueManagementSerializer(VenueSerializer):
    class Meta(VenueSerializer.Meta):
        fields = [
            "id", "name", "address_line_1", "address_line_2", "town", "postcode", "country_code",
            "latitude", "longitude", "official_website", "directions", "parking", "accessibility_information",
            "restricted_arrival_instructions", "internal_notes", "maximum_capacity", "lifecycle_state", "is_active",
        ]
        read_only_fields = ["id", "lifecycle_state", "is_active"]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not _has(self, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ):
            data.pop("parking", None)
        if not _has(self, CapabilityDefinition.EVENTS_LOCATION_RESTRICTED_READ):
            data.pop("restricted_arrival_instructions", None)
        if not _has(self, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ):
            data.pop("internal_notes", None)
        return data

    def validate(self, attrs):
        if "lifecycle_state" in self.initial_data or "is_active" in self.initial_data:
            raise serializers.ValidationError({"lifecycle_state": "Use the lifecycle endpoint."})
        return super().validate(attrs)


class VenueSpaceSerializer(ParentScopedSerializerMixin, serializers.ModelSerializer):
    parent_field = "venue"
    class Meta:
        model = VenueSpace
        fields = [
            "id", "venue", "name", "code", "floor", "room_number", "description", "maximum_capacity",
            "arrival_instructions", "accessibility_information", "restricted_arrival_instructions", "internal_notes",
            "lifecycle_state", "is_active", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "venue", "lifecycle_state", "is_active", "created_at", "updated_at"]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not _has(self, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ):
            for field in ("arrival_instructions", "accessibility_information", "internal_notes"):
                data.pop(field, None)
        if not _has(self, CapabilityDefinition.EVENTS_LOCATION_RESTRICTED_READ):
            data.pop("restricted_arrival_instructions", None)
        return data

    def validate(self, attrs):
        if "lifecycle_state" in self.initial_data or "is_active" in self.initial_data:
            raise serializers.ValidationError({"lifecycle_state": "Use the lifecycle endpoint."})
        return super().validate(attrs)


class VenueLayoutCapacitySerializer(ParentScopedSerializerMixin, serializers.ModelSerializer):
    parent_field = "venue"
    layout_code = serializers.SlugRelatedField(source="layout_type", slug_field="slug", queryset=LayoutType.objects.all())
    reactivate = serializers.BooleanField(write_only=True, required=False, default=False)
    class Meta:
        model = VenueLayoutCapacity
        fields = ["id", "venue", "layout_code", "capacity", "is_active", "reactivate", "created_at", "updated_at"]
        read_only_fields = ["id", "venue", "created_at", "updated_at"]


class VenueSpaceLayoutCapacitySerializer(ParentScopedSerializerMixin, serializers.ModelSerializer):
    parent_field = "space"
    layout_code = serializers.SlugRelatedField(source="layout_type", slug_field="slug", queryset=LayoutType.objects.all())
    reactivate = serializers.BooleanField(write_only=True, required=False, default=False)
    class Meta:
        model = VenueSpaceLayoutCapacity
        fields = ["id", "space", "layout_code", "capacity", "is_active", "reactivate", "created_at", "updated_at"]
        read_only_fields = ["id", "space", "created_at", "updated_at"]


class VenueHireRateSerializer(ParentScopedSerializerMixin, serializers.ModelSerializer):
    parent_field = "venue"
    class Meta:
        model = VenueHireRate
        fields = ["id", "venue", "name", "amount", "currency_code", "unit", "charging_basis", "conditions", "vat_notes", "is_active", "created_at", "updated_at"]
        read_only_fields = ["id", "venue", "created_at", "updated_at"]


class VenueSpaceHireRateSerializer(ParentScopedSerializerMixin, serializers.ModelSerializer):
    parent_field = "space"
    class Meta:
        model = VenueSpaceHireRate
        fields = ["id", "space", "name", "amount", "currency_code", "unit", "charging_basis", "conditions", "vat_notes", "is_active", "created_at", "updated_at"]
        read_only_fields = ["id", "space", "created_at", "updated_at"]


class FacilityDefinitionSerializer(serializers.ModelSerializer):
    category = FacilityCategoryNameField()

    class Meta:
        model = FacilityDefinition
        fields = ["id", "name", "slug", "category", "description", "is_active", "created_at", "updated_at"]
        read_only_fields = ["id", "slug", "created_at", "updated_at"]


class VenueFacilitySerializer(ParentScopedSerializerMixin, serializers.ModelSerializer):
    parent_field = "venue"
    reactivate = serializers.BooleanField(write_only=True, required=False, default=False)
    class Meta:
        model = VenueFacility
        fields = ["id", "venue", "facility", "notes", "is_active", "reactivate", "created_at", "updated_at"]
        read_only_fields = ["id", "venue", "created_at", "updated_at"]


class VenueSpaceFacilitySerializer(ParentScopedSerializerMixin, serializers.ModelSerializer):
    parent_field = "space"
    reactivate = serializers.BooleanField(write_only=True, required=False, default=False)
    class Meta:
        model = VenueSpaceFacility
        fields = ["id", "space", "facility", "notes", "is_active", "reactivate", "created_at", "updated_at"]
        read_only_fields = ["id", "space", "created_at", "updated_at"]


class VenueContactSerializer(ParentScopedSerializerMixin, serializers.ModelSerializer):
    parent_field = "venue"
    class Meta:
        model = VenueContact
        fields = ["id", "venue", "name", "role", "email", "phone", "notes", "is_primary", "is_active", "created_at", "updated_at"]
        read_only_fields = ["id", "venue", "created_at", "updated_at"]


class LifecycleActionSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=["deactivate", "reactivate", "archive", "restore"])
    reason = serializers.CharField(max_length=4000, allow_blank=False)
    confirm = serializers.BooleanField(default=False)


class DuplicateVenueSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255)
    address_line_1 = serializers.CharField(max_length=255, required=False, allow_blank=True)
    address_line_2 = serializers.CharField(max_length=255, required=False, allow_blank=True)
    town = serializers.CharField(max_length=120, required=False, allow_blank=True)
    postcode = serializers.CharField(max_length=40, required=False, allow_blank=True)
    exclude_id = serializers.IntegerField(required=False, allow_null=True)
