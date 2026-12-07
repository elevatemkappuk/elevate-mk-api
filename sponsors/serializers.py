from rest_framework import serializers

from sponsors.models import Sponsor, SponsorType


class SponsorWriteSerializer(serializers.Serializer):
    sponsor_type = serializers.ChoiceField(choices=SponsorType.choices)
    first_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    last_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    organization_name = serializers.CharField(max_length=255, required=False, allow_blank=True)
    website_url = serializers.URLField(max_length=500, required=False, allow_blank=True)
    linkedin_url = serializers.URLField(max_length=500, required=False, allow_blank=True)
    description = serializers.CharField(required=False, allow_blank=True)
    industry = serializers.CharField(max_length=150, required=False, allow_blank=True)
    location = serializers.CharField(max_length=255, required=False, allow_blank=True)
    individual_email = serializers.EmailField(required=False, allow_blank=True)
    individual_phone = serializers.CharField(max_length=80, required=False, allow_blank=True)
    organization_contact_email = serializers.EmailField(required=False, allow_blank=True)
    organization_contact_phone = serializers.CharField(max_length=80, required=False, allow_blank=True)
    organization_representative_name = serializers.CharField(max_length=255, required=False, allow_blank=True)
    organization_representative_job_title = serializers.CharField(max_length=255, required=False, allow_blank=True)
    organization_representative_email = serializers.EmailField(required=False, allow_blank=True)
    organization_representative_phone = serializers.CharField(max_length=80, required=False, allow_blank=True)

    def to_internal_value(self, data):
        unknown = set(data) - set(self.fields)
        if unknown:
            raise serializers.ValidationError({name: "This field is not writable." for name in sorted(unknown)})
        return super().to_internal_value(data)


class SponsorCreateSerializer(SponsorWriteSerializer):
    confirm_distinct = serializers.BooleanField(required=False, default=False, write_only=True)
    duplicate_confirmation = serializers.CharField(required=False, allow_blank=False, write_only=True)


class SponsorUpdateSerializer(SponsorWriteSerializer):
    expected_revision = serializers.IntegerField(min_value=1, required=True, write_only=True)
    confirm_distinct = serializers.BooleanField(required=False, default=False, write_only=True)
    duplicate_confirmation = serializers.CharField(required=False, allow_blank=False, write_only=True)

    def validate(self, attrs):
        if "expected_revision" not in attrs:
            raise serializers.ValidationError({"expected_revision": "The current Sponsor revision is required."})
        return attrs


class SponsorLifecycleSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=("archive", "restore"))
    expected_revision = serializers.IntegerField(min_value=1)
    justification = serializers.CharField(max_length=4000, allow_blank=False)

    def validate_justification(self, value):
        if not value.strip():
            raise serializers.ValidationError("A justification is required.")
        return value.strip()


class SponsorQuerySerializer(serializers.Serializer):
    q = serializers.CharField(required=False, allow_blank=True)
    sponsor_type = serializers.ChoiceField(choices=SponsorType.choices, required=False)
    classification = serializers.ChoiceField(choices=("CURRENT", "UPCOMING", "FORMER", "PROSPECTIVE"), required=False)
    lifecycle = serializers.ChoiceField(choices=("active", "archived", "all"), default="active")
    ordering = serializers.ChoiceField(choices=("name", "-name", "created", "-created"), default="name")
    page = serializers.IntegerField(min_value=1, required=False)
    page_size = serializers.IntegerField(min_value=1, max_value=100, required=False, default=25)


class SponsorRepresentationSerializer(serializers.ModelSerializer):
    display_name = serializers.CharField(read_only=True)
    classification = serializers.SerializerMethodField()
    is_private_projection = serializers.SerializerMethodField()

    class Meta:
        model = Sponsor
        fields = ["id", "sponsor_type", "display_name", "first_name", "last_name", "organization_name",
                  "description", "industry", "location", "website_url", "linkedin_url", "individual_email", "individual_phone",
                  "organization_contact_email", "organization_contact_phone", "organization_representative_name",
                  "organization_representative_job_title", "organization_representative_email",
                  "organization_representative_phone", "is_archived", "revision", "created_at", "updated_at",
                  "classification", "is_private_projection"]
        read_only_fields = fields

    def get_classification(self, instance):
        return self.context.get("classification_getter", lambda obj: "PROSPECTIVE")(instance)

    def get_is_private_projection(self, instance):
        return bool(self.context.get("private_projection", False))

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not self.context.get("private_projection", False):
            for field in ("first_name", "last_name", "individual_email", "individual_phone",
                          "organization_representative_name", "organization_representative_job_title",
                          "organization_representative_email", "organization_representative_phone"):
                data[field] = None if field.endswith(("email", "phone")) else ""
        return data


class SponsorActivitySerializer(serializers.Serializer):
    id = serializers.IntegerField()
    action = serializers.CharField()
    occurred_at = serializers.DateTimeField()
    actor = serializers.SerializerMethodField()
    changes = serializers.SerializerMethodField()
    metadata = serializers.SerializerMethodField()

    def get_actor(self, instance):
        actor = instance.actor_user
        return None if actor is None else {"id": actor.pk, "email": actor.email if self.context.get("private_projection") else None}

    def get_changes(self, instance):
        return {str(key): {"changed": True} for key in (instance.changes or {})}

    def get_metadata(self, instance):
        allowed = {"operation", "outcome", "reason_provided", "fields"}
        return {key: value for key, value in (instance.metadata or {}).items() if key in allowed}

