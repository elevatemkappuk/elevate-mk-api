from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from events.models import Speaker
from professional_profiles.models import Industry
from skills.models import Skill
from staff_access.models import CapabilityDefinition
from staff_access.permissions import user_has_capability


class SpeakerIndustrySerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()


class SpeakerSkillSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()


class SpeakerRepresentationSerializer(serializers.ModelSerializer):
    industry = serializers.SerializerMethodField()
    areas_of_expertise = serializers.SerializerMethodField()
    event_assignment_count = serializers.SerializerMethodField()
    event_series_assignment_count = serializers.SerializerMethodField()

    class Meta:
        model = Speaker
        fields = [
            "id", "first_name", "last_name", "professional_headline", "job_title",
            "company_or_organisation", "industry", "areas_of_expertise", "biography",
            "linkedin_url", "website_url", "is_archived", "privacy_restricted",
            "revision", "created_at", "updated_at", "event_assignment_count",
            "event_series_assignment_count",
        ]
        read_only_fields = fields

    def get_industry(self, instance):
        return {"id": instance.industry_id, "name": instance.industry.name} if instance.industry_id else None

    def get_areas_of_expertise(self, instance):
        return [{"id": skill.pk, "name": skill.name} for skill in instance.areas_of_expertise.all()]

    def get_event_assignment_count(self, instance):
        return getattr(instance, "event_assignment_count", instance.event_assignments.filter(removed_at__isnull=True).count())

    def get_event_series_assignment_count(self, instance):
        return getattr(instance, "event_series_assignment_count", instance.series_assignments.filter(removed_at__isnull=True).count())


class SpeakerWriteSerializer(serializers.Serializer):
    first_name = serializers.CharField(max_length=150)
    last_name = serializers.CharField(max_length=150)
    professional_headline = serializers.CharField(max_length=255, required=False, allow_blank=True)
    job_title = serializers.CharField(max_length=255, required=False, allow_blank=True)
    company_or_organisation = serializers.CharField(max_length=255, required=False, allow_blank=True)
    industry = serializers.PrimaryKeyRelatedField(queryset=Industry.objects.filter(is_active=True), required=False, allow_null=True)
    areas_of_expertise = serializers.PrimaryKeyRelatedField(queryset=Skill.objects.filter(is_active=True), many=True, required=False)
    biography = serializers.CharField(required=False, allow_blank=True)
    linkedin_url = serializers.URLField(max_length=500, required=False, allow_blank=True, allow_null=True)
    website_url = serializers.URLField(max_length=500, required=False, allow_blank=True, allow_null=True)

    def to_internal_value(self, data):
        writable = set(self.fields)
        unknown = set(data) - writable
        if unknown:
            raise serializers.ValidationError({name: "This field is not writable." for name in sorted(unknown)})
        return super().to_internal_value(data)


class SpeakerCreateSerializer(SpeakerWriteSerializer):
    confirm_distinct = serializers.BooleanField(required=False, default=False, write_only=True)
    duplicate_confirmation = serializers.CharField(required=False, allow_blank=False, write_only=True)


class SpeakerUpdateSerializer(SpeakerWriteSerializer):
    expected_revision = serializers.IntegerField(min_value=1, required=True, write_only=True)


class SpeakerLifecycleSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=["archive", "restore"])
    expected_revision = serializers.IntegerField(min_value=1, required=True)


class SpeakerPrivacySerializer(serializers.Serializer):
    justification = serializers.CharField(max_length=4000, allow_blank=False, trim_whitespace=True)
    expected_revision = serializers.IntegerField(min_value=1, required=True)

    def validate_justification(self, value):
        if not value.strip():
            raise serializers.ValidationError("A justification is required.")
        return value


class SpeakerDirectoryQuerySerializer(serializers.Serializer):
    q = serializers.CharField(required=False, allow_blank=True)
    lifecycle = serializers.ChoiceField(choices=["active", "archived", "all"], default="active")
    privacy = serializers.ChoiceField(choices=["restricted", "unrestricted", "all"], default="all")
    industry = serializers.IntegerField(min_value=1, required=False)
    skill = serializers.IntegerField(min_value=1, required=False)
    event = serializers.IntegerField(min_value=1, required=False)
    event_series = serializers.IntegerField(min_value=1, required=False)
    ordering = serializers.ChoiceField(choices=["name", "-name", "created", "-created"], default="name")
    page = serializers.IntegerField(min_value=1, required=False)
    page_size = serializers.IntegerField(min_value=1, max_value=100, required=False, default=25)


class SpeakerAuditActorSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    email = serializers.EmailField(allow_null=True)


class SpeakerActivitySerializer(serializers.Serializer):
    id = serializers.IntegerField()
    action = serializers.CharField()
    actor = serializers.SerializerMethodField()
    occurred_at = serializers.DateTimeField()
    changes = serializers.SerializerMethodField()
    metadata = serializers.SerializerMethodField()

    def get_actor(self, instance):
        actor = instance.actor_user
        if actor is None:
            return None
        viewer = getattr(self.context.get("request"), "user", None)
        can_view_contact = bool(viewer and user_has_capability(viewer, CapabilityDefinition.PERSON_CONTACT_READ))
        return {"id": actor.pk, "email": actor.email if can_view_contact else None, "contact_restricted": not can_view_contact}

    def get_changes(self, instance):
        return {str(key): {"changed": True} for key in (instance.changes or {})}

    def get_metadata(self, instance):
        metadata = instance.metadata or {}
        allowed = {"operation", "outcome", "reason_provided", "fields"}
        return {key: metadata[key] for key in allowed if key in metadata and key != "protected_justification"}


class SpeakerPrivacyAuditSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    action = serializers.CharField()
    entity_type = serializers.CharField()
    entity_id = serializers.CharField(allow_null=True)
    actor = serializers.SerializerMethodField()
    occurred_at = serializers.DateTimeField()
    changes = serializers.JSONField()
    justification = serializers.SerializerMethodField()
    outcome = serializers.SerializerMethodField()

    def get_actor(self, instance):
        actor = instance.actor_user
        if actor is None:
            return None
        viewer = getattr(self.context.get("request"), "user", None)
        can_view_contact = bool(viewer and user_has_capability(viewer, CapabilityDefinition.PERSON_CONTACT_READ))
        return {"id": actor.pk, "email": actor.email if can_view_contact else None, "contact_restricted": not can_view_contact}

    def get_justification(self, instance):
        return (instance.metadata or {}).get("protected_justification")

    def get_outcome(self, instance):
        return (instance.metadata or {}).get("outcome")


class PaginatedSpeakerAuditSerializer(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.URLField(allow_null=True)
    previous = serializers.URLField(allow_null=True)
    results = SpeakerActivitySerializer(many=True)

