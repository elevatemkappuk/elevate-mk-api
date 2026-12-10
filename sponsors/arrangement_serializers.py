from decimal import Decimal

from rest_framework import serializers

from sponsors.models import (
    ArrangementScope,
    ArrangementStatus,
    ContributionType,
    ElevateCommitment,
    FulfilmentStatus,
    Sponsor,
    SponsorshipArrangement,
    SponsorshipContribution,
    validate_contribution_financial_fields,
)
from sponsors.serializers import SponsorRepresentationSerializer
from sponsors.services import can_manage
from sponsors.arrangement_services import renewal_available


class StrictInputMixin:
    def to_internal_value(self, data):
        writable = {name for name, field in self.fields.items() if not field.read_only}
        unknown = set(data) - writable
        if unknown:
            raise serializers.ValidationError({name: "This field is not writable." for name in sorted(unknown)})
        return super().to_internal_value(data)


class ArrangementFinancialFieldsMixin(serializers.Serializer):
    agreement_summary = serializers.CharField(required=False, allow_blank=True)
    agreement_date = serializers.DateField(required=False, allow_null=True)
    agreed_amount = serializers.DecimalField(max_digits=12, decimal_places=2, required=False, allow_null=True, min_value=Decimal("0.00"))
    received_amount = serializers.DecimalField(max_digits=12, decimal_places=2, required=False, min_value=Decimal("0.00"))
    payment_due_date = serializers.DateField(required=False, allow_null=True)
    start_date = serializers.DateField(required=False, allow_null=True)
    end_date = serializers.DateField(required=False, allow_null=True)
    contribution_type = serializers.ChoiceField(choices=ContributionType.choices, required=False)

    def validate(self, attrs):
        start = attrs.get("start_date", getattr(self.instance, "start_date", None))
        end = attrs.get("end_date", getattr(self.instance, "end_date", None))
        if start and end and end < start:
            raise serializers.ValidationError({"end_date": "End date cannot precede start date."})
        agreed = attrs.get("agreed_amount", getattr(self.instance, "agreed_amount", None))
        received = attrs.get("received_amount", getattr(self.instance, "received_amount", Decimal("0.00")))
        if agreed is not None and received > agreed:
            raise serializers.ValidationError({"received_amount": "Received amount cannot exceed agreed amount."})
        errors = validate_contribution_financial_fields(
            contribution_type=attrs.get("contribution_type", getattr(self.instance, "contribution_type", None)),
            agreed_amount=agreed,
            received_amount=received,
            payment_due_date=attrs.get("payment_due_date", getattr(self.instance, "payment_due_date", None)),
        )
        if errors:
            raise serializers.ValidationError(errors)
        return attrs


class ArrangementCreateSerializer(StrictInputMixin, ArrangementFinancialFieldsMixin, serializers.Serializer):
    sponsor_id = serializers.PrimaryKeyRelatedField(queryset=Sponsor.objects.all(), source="sponsor")
    scope = serializers.ChoiceField(choices=ArrangementScope.choices)
    event_id = serializers.IntegerField(required=False, allow_null=True, min_value=1)
    event_series_id = serializers.IntegerField(required=False, allow_null=True, min_value=1)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        scope = attrs.get("scope")
        event_id = attrs.get("event_id")
        series_id = attrs.get("event_series_id")
        if scope == ArrangementScope.EVENT and (not event_id or series_id):
            raise serializers.ValidationError({"scope": "Event agreements require exactly one Event target."})
        if scope == ArrangementScope.EVENT_SERIES and (not series_id or event_id):
            raise serializers.ValidationError({"scope": "Event Series agreements require exactly one Event Series target."})
        if scope == ArrangementScope.ORGANIZATION_WIDE and (event_id or series_id):
            raise serializers.ValidationError({"scope": "Organisation-wide agreements have no target."})
        return attrs


class ArrangementDraftPatchSerializer(StrictInputMixin, ArrangementFinancialFieldsMixin, serializers.Serializer):
    expected_revision = serializers.IntegerField(min_value=1, required=True)
    scope = serializers.ChoiceField(choices=ArrangementScope.choices, required=False)
    event_id = serializers.IntegerField(required=False, allow_null=True, min_value=1)
    event_series_id = serializers.IntegerField(required=False, allow_null=True, min_value=1)


class ArrangementConfirmSerializer(StrictInputMixin, serializers.Serializer):
    expected_revision = serializers.IntegerField(min_value=1, required=True)


class ArrangementPublicRecognitionSerializer(StrictInputMixin, serializers.Serializer):
    expected_revision = serializers.IntegerField(min_value=1, required=True)
    justification = serializers.CharField(max_length=4000, allow_blank=False, required=True)

    def validate_justification(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("A justification is required.")
        return value


class ArrangementAmendSerializer(StrictInputMixin, ArrangementFinancialFieldsMixin, serializers.Serializer):
    expected_revision = serializers.IntegerField(min_value=1, required=True)
    reason = serializers.CharField(max_length=4000, required=False, allow_blank=False, write_only=True)

    def validate_reason(self, value):
        if not value.strip():
            raise serializers.ValidationError("A reason is required when recording an amendment.")
        return value.strip()


class ArrangementLifecycleSerializer(StrictInputMixin, serializers.Serializer):
    action = serializers.ChoiceField(choices=(ArrangementStatus.TERMINATED, ArrangementStatus.CANCELLED))
    expected_revision = serializers.IntegerField(min_value=1, required=True)
    reason = serializers.CharField(max_length=4000, allow_blank=False)

    def validate_reason(self, value):
        if not value.strip():
            raise serializers.ValidationError("A reason is required.")
        return value.strip()


class ArrangementRenewSerializer(StrictInputMixin, serializers.Serializer):
    expected_revision = serializers.IntegerField(min_value=1, required=True)
    reason = serializers.CharField(max_length=4000, allow_blank=False, required=True)
    start_date = serializers.DateField(required=False, allow_null=True)
    end_date = serializers.DateField(required=False, allow_null=True)
    agreement_summary = serializers.CharField(required=False, allow_blank=True)
    agreement_date = serializers.DateField(required=False, allow_null=True)
    agreed_amount = serializers.DecimalField(max_digits=12, decimal_places=2, required=False, allow_null=True, min_value=Decimal("0.00"))
    payment_due_date = serializers.DateField(required=False, allow_null=True)
    contribution_type = serializers.ChoiceField(choices=ContributionType.choices, required=False)

    def validate(self, attrs):
        attrs["reason"] = attrs["reason"].strip()
        if not attrs["reason"]:
            raise serializers.ValidationError({"reason": "A reason is required when recording a renewal."})
        start, end = attrs.get("start_date"), attrs.get("end_date")
        if start and end and end < start:
            raise serializers.ValidationError({"end_date": "End date cannot precede start date."})
        return attrs


class ArrangementQuerySerializer(serializers.Serializer):
    q = serializers.CharField(required=False, allow_blank=True)
    sponsor_id = serializers.IntegerField(required=False, min_value=1)
    scope = serializers.ChoiceField(choices=ArrangementScope.choices, required=False)
    status = serializers.ChoiceField(choices=ArrangementStatus.choices, required=False)
    effective_status = serializers.ChoiceField(choices=("DRAFT", "SCHEDULED", "ACTIVE", "ENDED", "TERMINATED", "CANCELLED"), required=False)
    contribution_type = serializers.ChoiceField(choices=ContributionType.choices, required=False)
    event_id = serializers.IntegerField(required=False, min_value=1)
    event_series_id = serializers.IntegerField(required=False, min_value=1)
    ordering = serializers.ChoiceField(choices=("sponsor", "-sponsor", "start", "-start", "created", "-created"), default="-start")
    page_size = serializers.IntegerField(min_value=1, max_value=100, required=False, default=25)


class ArrangementChildCreateSerializer(StrictInputMixin, serializers.Serializer):
    expected_revision = serializers.IntegerField(min_value=1, required=True, write_only=True)
    description = serializers.CharField()
    estimated_value_gbp = serializers.DecimalField(max_digits=12, decimal_places=2, required=False, allow_null=True, min_value=Decimal("0.00"))
    target_date = serializers.DateField(required=False, allow_null=True)
    status = serializers.ChoiceField(choices=FulfilmentStatus.choices, required=False, default=FulfilmentStatus.AGREED)

    def validate_description(self, value):
        if not value.strip():
            raise serializers.ValidationError("A description is required.")
        return value.strip()


class ArrangementChildPatchSerializer(StrictInputMixin, serializers.Serializer):
    expected_revision = serializers.IntegerField(min_value=1, required=True, write_only=True)
    expected_arrangement_revision = serializers.IntegerField(min_value=1, required=False, write_only=True)
    description = serializers.CharField(required=False)
    estimated_value_gbp = serializers.DecimalField(max_digits=12, decimal_places=2, required=False, allow_null=True, min_value=Decimal("0.00"))
    target_date = serializers.DateField(required=False, allow_null=True)
    status = serializers.ChoiceField(choices=FulfilmentStatus.choices, required=False)

    def validate_description(self, value):
        if not value.strip():
            raise serializers.ValidationError("A description is required.")
        return value.strip()


class ArrangementChildRepresentationSerializer(serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    arrangement_id = serializers.IntegerField(read_only=True)
    description = serializers.CharField(read_only=True)
    estimated_value_gbp = serializers.DecimalField(max_digits=12, decimal_places=2, allow_null=True, read_only=True)
    target_date = serializers.DateField(allow_null=True, read_only=True)
    status = serializers.CharField(read_only=True)
    revision = serializers.IntegerField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)
    is_private_projection = serializers.SerializerMethodField()

    def get_is_private_projection(self, instance):
        return bool(self.context.get("private_projection", False))

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not self.context.get("private_projection", False):
            data["estimated_value_gbp"] = None
        return data


ARRANGEMENT_ACTIVITY_LABELS = {
    "SPONSOR_ARRANGEMENT_CREATED": "Agreement created",
    "SPONSOR_ARRANGEMENT_DRAFT_UPDATED": "Draft agreement updated",
    "SPONSOR_ARRANGEMENT_CONFIRMED": "Agreement confirmed",
    "SPONSOR_ARRANGEMENT_AMENDED": "Agreement amended",
    "SPONSOR_ARRANGEMENT_TERMINATED": "Agreement terminated",
    "SPONSOR_ARRANGEMENT_CANCELLED": "Agreement cancelled",
    "SPONSOR_ARRANGEMENT_RENEWED": "Agreement renewed",
    "SPONSOR_ARRANGEMENT_PUBLIC_RECOGNITION_AUTHORIZED": "Public recognition authorised",
    "SPONSOR_ARRANGEMENT_PUBLIC_RECOGNITION_WITHDRAWN": "Public recognition withdrawn",
    "SPONSOR_ARRANGEMENT_CONTRIBUTION_CREATED": "Non-financial contribution added",
    "SPONSOR_ARRANGEMENT_CONTRIBUTION_UPDATED": "Non-financial contribution updated",
    "SPONSOR_ARRANGEMENT_COMMITMENT_CREATED": "Elevate commitment added",
    "SPONSOR_ARRANGEMENT_COMMITMENT_UPDATED": "Elevate commitment updated",
    "SPONSOR_AGREEMENT_DOCUMENT_UPLOADED": "Agreement document uploaded",
    "SPONSOR_AGREEMENT_DOCUMENT_REPLACED": "Agreement document replaced",
    "SPONSOR_AGREEMENT_DOCUMENT_METADATA_UPDATED": "Agreement document details updated",
    "SPONSOR_AGREEMENT_DOCUMENT_REMOVED": "Agreement document removed",
    "INHERITANCE_EXCLUSION_UPDATED": "Recognition inheritance updated",
    "RECOGNITION_SUPPRESSION_UPDATED": "Recognition suppression updated",
    "HISTORICAL_RECOGNITION_PUBLISHED": "Historical recognition authorised",
    "HISTORICAL_RECOGNITION_WITHDRAWN": "Historical recognition withdrawn",
    "HISTORICAL_RECOGNITION_CORRECTED": "Historical recognition corrected",
}


class ArrangementActivitySerializer(serializers.Serializer):
    id = serializers.IntegerField()
    action = serializers.CharField()
    label = serializers.SerializerMethodField()
    occurred_at = serializers.DateTimeField()
    entity_type = serializers.CharField()
    entity_id = serializers.CharField(allow_null=True)
    actor = serializers.SerializerMethodField()
    fields = serializers.SerializerMethodField(method_name="get_activity_fields")
    changes = serializers.SerializerMethodField()
    reason = serializers.SerializerMethodField()
    context = serializers.SerializerMethodField()
    status_before = serializers.SerializerMethodField()
    status_after = serializers.SerializerMethodField()

    def _operation(self, instance):
        return str((instance.metadata or {}).get("operation") or "")

    def get_label(self, instance):
        operation = self._operation(instance)
        return ARRANGEMENT_ACTIVITY_LABELS.get(operation, "Agreement activity")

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


    def get_reason(self, instance):
        if not self.context.get("private_projection", False):
            return None
        metadata = instance.metadata or {}
        value = metadata.get("reason") or metadata.get("justification")
        return str(value) if value else None

    def get_context(self, instance):
        arrangement = self.context.get("arrangement")
        if arrangement is None:
            return None
        event = arrangement.event
        if event is None:
            event_id = (instance.metadata or {}).get("event_id")
            event = self.context.get("events", {}).get(str(event_id)) if event_id else None
        result = {"arrangement_id": arrangement.pk, "arrangement_label": "Sponsorship agreement"}
        if event is not None:
            result.update({"event_id": event.pk, "event_name": event.name})
        if self._operation(instance) == "SPONSOR_ARRANGEMENT_RENEWED":
            lineage = self.context.get("renewal_lineage", {}).get(str(arrangement.pk), {})
            related = lineage.get("predecessor") if str(instance.entity_id) == str(arrangement.pk) else None
            if related is None:
                related = next((item for item in lineage.get("successors", []) if str(item.pk) == str(instance.entity_id)), None)
            if related is not None:
                result["related_arrangement"] = {
                    "id": related.pk,
                    "sponsor_name": related.sponsor.display_name,
                    "start_date": related.start_date,
                    "end_date": related.end_date,
                    "effective_status": related.effective_status,
                    "agreed_amount": format(related.agreed_amount, ".2f") if self.context.get("private_projection") and related.agreed_amount is not None else None,
                }
        return result

    def get_status_before(self, instance):
        if not self.context.get("private_projection", False):
            return None
        return (instance.metadata or {}).get("status_before")

    def get_status_after(self, instance):
        if not self.context.get("private_projection", False):
            return None
        return (instance.metadata or {}).get("status_after")

    def get_activity_fields(self, instance):
        if not self.context.get("private_projection", False):
            return []
        if self._operation(instance) in {
            "SPONSOR_ARRANGEMENT_CONFIRMED",
            "SPONSOR_ARRANGEMENT_TERMINATED",
            "SPONSOR_ARRANGEMENT_CANCELLED",
            "SPONSOR_ARRANGEMENT_RENEWED",
        }:
            return []
        fields = (instance.metadata or {}).get("fields")
        if not isinstance(fields, (list, tuple)):
            fields = list((instance.changes or {}).keys())
        hidden = {"agreed_amount", "received_amount", "estimated_value_gbp", "payment_due_date", "agreement_summary"}
        return [str(field) for field in fields if str(field) not in hidden]

    def get_changes(self, instance):
        if not self.context.get("private_projection", False):
            return {}
        operation = self._operation(instance)
        if operation in {"SPONSOR_ARRANGEMENT_CONFIRMED", "SPONSOR_ARRANGEMENT_TERMINATED", "SPONSOR_ARRANGEMENT_CANCELLED"}:
            changes = instance.changes if isinstance(instance.changes, dict) else {}
            status = changes.get("status")
            return {"status": status} if isinstance(status, dict) and ("from" in status or "to" in status) else {}
        if operation != "SPONSOR_ARRANGEMENT_AMENDED":
            return {}
        allowed_fields = {
            "agreement_summary", "agreed_amount", "received_amount",
            "payment_due_date", "start_date", "end_date", "contribution_type",
        }
        changes = instance.changes if isinstance(instance.changes, dict) else {}
        return {
            str(field): value
            for field, value in changes.items()
            if str(field) in allowed_fields
            if isinstance(value, dict) and ("from" in value or "to" in value)
        }


class ArrangementLineageSerializer(serializers.ModelSerializer):
    sponsor_name = serializers.CharField(source="sponsor.display_name", read_only=True)
    effective_status = serializers.CharField(read_only=True)
    agreed_amount = serializers.SerializerMethodField()

    class Meta:
        model = SponsorshipArrangement
        fields = ["id", "sponsor_name", "start_date", "end_date", "effective_status", "agreed_amount"]

    def get_agreed_amount(self, instance):
        if not self.context.get("private_projection", False) or instance.agreed_amount is None:
            return None
        return format(instance.agreed_amount, ".2f")

class ArrangementRepresentationSerializer(serializers.ModelSerializer):
    sponsor = serializers.SerializerMethodField()
    sponsor_id = serializers.IntegerField(read_only=True)
    display_name = serializers.SerializerMethodField()
    effective_status = serializers.CharField(read_only=True)
    payment_status = serializers.CharField(read_only=True)
    payment_overdue = serializers.BooleanField(read_only=True)
    outstanding_amount = serializers.SerializerMethodField()
    total_contribution_estimate = serializers.SerializerMethodField()
    total_commitment_estimate = serializers.SerializerMethodField()
    target = serializers.SerializerMethodField()
    is_private_projection = serializers.SerializerMethodField()
    contributions = serializers.SerializerMethodField()
    elevate_commitments = serializers.SerializerMethodField()
    recognition_status = serializers.SerializerMethodField()
    available_recognition_actions = serializers.SerializerMethodField()
    available_actions = serializers.SerializerMethodField()
    renewal_lineage = serializers.SerializerMethodField()

    class Meta:
        model = SponsorshipArrangement
        fields = [
            "id", "sponsor_id", "sponsor", "display_name", "scope", "target", "contribution_type",
            "agreement_summary", "agreed_amount", "received_amount", "outstanding_amount",
            "agreement_date",
            "total_contribution_estimate", "total_commitment_estimate", "payment_due_date",
            "start_date", "end_date", "status", "effective_status", "payment_status", "payment_overdue", "publication_authorized",
            "revision", "created_at", "updated_at", "is_private_projection", "contributions",
            "recognition_status", "available_recognition_actions",
            "available_actions",
            "renewal_lineage",
            "elevate_commitments",
        ]
        read_only_fields = fields

    def _private(self):
        return bool(self.context.get("private_projection", False))

    def get_recognition_status(self, instance):
        return "AUTHORISED" if instance.publication_authorized else "PRIVATE"

    def get_available_recognition_actions(self, instance):
        user = self.context.get("request").user if self.context.get("request") else None
        if not user or not can_manage(user) or instance.status != ArrangementStatus.CONFIRMED or instance.sponsor.is_archived:
            return []
        return ["WITHDRAW"] if instance.publication_authorized else ["AUTHORISE"]

    def get_available_actions(self, instance):
        user = self.context.get("request").user if self.context.get("request") else None
        if not user or not can_manage(user):
            return []
        return ["renew"] if renewal_available(instance) else []

    def get_renewal_lineage(self, instance):
        lineage = self.context.get("renewal_lineage", {}).get(str(instance.pk))
        if not lineage:
            return {"predecessor": None, "successors": []}
        context = {"private_projection": self._private()}
        return {
            "predecessor": ArrangementLineageSerializer(lineage["predecessor"], context=context).data if lineage["predecessor"] else None,
            "successors": ArrangementLineageSerializer(lineage["successors"], many=True, context=context).data,
        }

    def get_sponsor(self, instance):
        return SponsorRepresentationSerializer(
            instance.sponsor,
            context={"request": self.context.get("request"), "private_projection": self._private(), "classification_getter": self.context.get("classification_getter")},
        ).data

    def get_display_name(self, instance):
        return instance.sponsor.display_name

    def get_outstanding_amount(self, instance):
        if not self._private() or instance.outstanding_amount is None:
            return None
        return format(instance.outstanding_amount, ".2f")

    def get_total_contribution_estimate(self, instance):
        if not self._private():
            return None
        values = [item.estimated_value_gbp for item in instance.contributions.all() if item.estimated_value_gbp is not None and item.status != FulfilmentStatus.CANCELLED]
        return sum(values, Decimal("0.00")) if values else None

    def get_total_commitment_estimate(self, instance):
        if not self._private():
            return None
        values = [item.estimated_value_gbp for item in instance.elevate_commitments.all() if item.estimated_value_gbp is not None and item.status != FulfilmentStatus.CANCELLED]
        return sum(values, Decimal("0.00")) if values else None

    def get_target(self, instance):
        if instance.scope == ArrangementScope.EVENT and instance.event_id:
            return {"type": "EVENT", "id": instance.event_id, "name": instance.event.name}
        if instance.scope == ArrangementScope.EVENT_SERIES and instance.event_series_id:
            return {"type": "EVENT_SERIES", "id": instance.event_series_id, "name": instance.event_series.title}
        return {"type": "ORGANIZATION_WIDE", "id": None, "name": None}

    def get_is_private_projection(self, instance):
        return self._private()

    def get_contributions(self, instance):
        return ArrangementChildRepresentationSerializer(
            instance.contributions.all().order_by("id"), many=True,
            context={"private_projection": self._private()},
        ).data

    def get_elevate_commitments(self, instance):
        return ArrangementChildRepresentationSerializer(
            instance.elevate_commitments.all().order_by("id"), many=True,
            context={"private_projection": self._private()},
        ).data

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not self._private():
            for field in ("agreement_summary", "agreed_amount", "received_amount", "payment_due_date"):
                data[field] = None
        return data
