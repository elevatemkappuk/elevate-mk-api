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
    reason = serializers.SerializerMethodField()
    context = serializers.SerializerMethodField()
    status_before = serializers.SerializerMethodField()
    status_after = serializers.SerializerMethodField()

    def get_actor(self, instance):
        actor = instance.actor_user
        if actor is None:
            return None
        person = getattr(actor, "person", None)
        display_name = " ".join(
            value.strip() for value in (getattr(person, "first_name", ""), getattr(person, "last_name", ""))
            if value and value.strip()
        ) or None
        return {
            "id": actor.pk,
            "display_name": display_name,
            "full_name": display_name,
            "email": actor.email if self.context.get("private_projection") else None,
            "contact_restricted": not bool(display_name),
        }

    def get_changes(self, instance):
        if not self.context.get("private_projection"):
            return {}
        changes = instance.changes if isinstance(instance.changes, dict) else {}
        operation = (instance.metadata or {}).get("operation")
        if operation in {
            "SPONSOR_ARRANGEMENT_CONFIRMED",
            "SPONSOR_ARRANGEMENT_TERMINATED",
            "SPONSOR_ARRANGEMENT_CANCELLED",
            "SPONSOR_ARRANGEMENT_RENEWED",
            "SPONSOR_ARCHIVED",
            "SPONSOR_RESTORED",
        }:
            return {}
        if operation == "SPONSOR_ARRANGEMENT_AMENDED":
            allowed_fields = {
                "agreement_summary", "agreed_amount", "received_amount",
                "payment_due_date", "start_date", "end_date", "contribution_type",
            }
            return {
                str(field): value
                for field, value in changes.items()
                if str(field) in allowed_fields
                and isinstance(value, dict)
                and ("from" in value or "to" in value)
            }
        return {str(key): {"changed": True} for key in changes}

    def get_metadata(self, instance):
        if not self.context.get("private_projection"):
            return {"operation": (instance.metadata or {}).get("operation")} if (instance.metadata or {}).get("operation") else {}
        allowed = {"operation", "outcome", "reason_provided", "fields"}
        return {key: value for key, value in (instance.metadata or {}).items() if key in allowed}

    def get_reason(self, instance):
        if not self.context.get("private_projection"):
            return None
        metadata = instance.metadata or {}
        value = metadata.get("reason") or metadata.get("justification")
        return str(value) if value else None

    def get_context(self, instance):
        metadata = instance.metadata or {}
        arrangement_id = metadata.get("arrangement_id")
        event_id = metadata.get("event_id")
        arrangements = self.context.get("arrangements", {})
        events = self.context.get("events", {})
        arrangement = arrangements.get(str(arrangement_id)) if arrangement_id is not None else None
        event = events.get(str(event_id)) if event_id is not None else None
        historical = self.context.get("historical", {}).get(str(instance.entity_id)) if instance.entity_type == "HistoricalEventSponsorRecognition" else None
        if historical is not None:
            event = event or historical.event
            arrangement = arrangement or historical.source_arrangements.first().arrangement if historical.source_arrangements.exists() else arrangement
        if arrangement is not None:
            event = event or events.get(str(arrangement.event_id))
        result = {}
        if event is not None:
            result.update({"event_id": event.pk, "event_name": event.name})
        if arrangement is not None:
            result["arrangement_id"] = arrangement.pk
            result["arrangement_label"] = "Sponsorship arrangement"
        if (metadata.get("operation") or "") == "SPONSOR_ARRANGEMENT_RENEWED" and arrangement is not None:
            predecessor_id = metadata.get("renewed_from_arrangement_id")
            predecessor = arrangements.get(str(predecessor_id)) if predecessor_id is not None else None
            if predecessor is not None and predecessor.sponsor_id == arrangement.sponsor_id:
                result["renewed_from"] = {
                    "id": predecessor.pk,
                    "sponsor_name": predecessor.sponsor.display_name,
                    "start_date": predecessor.start_date,
                    "end_date": predecessor.end_date,
                    "effective_status": predecessor.effective_status,
                    "agreed_amount": format(predecessor.agreed_amount, ".2f") if self.context.get("private_projection") and predecessor.agreed_amount is not None else None,
                }
        return result or None

    def get_status_before(self, instance):
        if not self.context.get("private_projection", False):
            return None
        return (instance.metadata or {}).get("status_before")

    def get_status_after(self, instance):
        if not self.context.get("private_projection", False):
            return None
        return (instance.metadata or {}).get("status_after")

