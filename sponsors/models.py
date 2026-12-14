from decimal import Decimal
import uuid

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.utils import timezone
from urllib.parse import urlsplit


class NonDeletingQuerySet(models.QuerySet):
    def delete(self):
        raise PermissionDenied("Sponsor records cannot be permanently deleted.")


class NonDeletingManager(models.Manager):
    def get_queryset(self):
        return NonDeletingQuerySet(self.model, using=self._db)


class SponsorType(models.TextChoices):
    INDIVIDUAL = "INDIVIDUAL", "Individual"
    ORGANIZATION = "ORGANIZATION", "Organization"


class ArrangementScope(models.TextChoices):
    EVENT = "EVENT", "Event"
    EVENT_SERIES = "EVENT_SERIES", "Event Series"
    ORGANIZATION_WIDE = "ORGANIZATION_WIDE", "Organization-wide"


class ContributionType(models.TextChoices):
    FINANCIAL = "FINANCIAL", "Financial"
    NON_FINANCIAL = "NON_FINANCIAL", "Non-financial"
    MIXED = "MIXED", "Mixed"


class ArrangementStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    CONFIRMED = "CONFIRMED", "Confirmed"
    TERMINATED = "TERMINATED", "Terminated"
    CANCELLED = "CANCELLED", "Cancelled"


def validate_contribution_financial_fields(*, contribution_type, agreed_amount, received_amount, payment_due_date):
    """Reject cash terms that cannot belong to a non-financial agreement."""
    if contribution_type != ContributionType.NON_FINANCIAL:
        return {}
    errors = {}
    if agreed_amount is not None:
        errors["agreed_amount"] = "Non-financial agreements cannot include an agreed cash amount."
    if received_amount not in (None, Decimal("0.00")):
        errors["received_amount"] = "Non-financial agreements cannot include received cash."
    if payment_due_date is not None:
        errors["payment_due_date"] = "Non-financial agreements cannot have a payment due date."
    return errors


class FulfilmentStatus(models.TextChoices):
    AGREED = "AGREED", "Agreed"
    PARTIALLY_FULFILLED = "PARTIALLY_FULFILLED", "Partially fulfilled"
    FULFILLED = "FULFILLED", "Fulfilled"
    NOT_FULFILLED = "NOT_FULFILLED", "Not fulfilled"
    CANCELLED = "CANCELLED", "Cancelled"


class HistoricalSourceProvenance(models.TextChoices):
    DIRECT = "DIRECT", "Direct"
    INHERITED = "INHERITED", "Inherited"


class SnapshotCaptureReason(models.TextChoices):
    COMPLETION = "COMPLETION", "Event completion"
    CORRECTION = "CORRECTION", "Administrative correction"
    RETROSPECTIVE = "RETROSPECTIVE", "Retrospective publication"


class Sponsor(models.Model):
    objects = NonDeletingManager()
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    sponsor_type = models.CharField(max_length=20, choices=SponsorType.choices)
    first_name = models.CharField(max_length=150, blank=True)
    last_name = models.CharField(max_length=150, blank=True)
    organization_name = models.CharField(max_length=255, blank=True)
    website_url = models.URLField(max_length=500, blank=True)
    linkedin_url = models.URLField(max_length=500, blank=True)
    description = models.TextField(blank=True)
    industry = models.CharField(max_length=150, blank=True)
    location = models.CharField(max_length=255, blank=True)
    individual_email = models.EmailField(blank=True)
    individual_phone = models.CharField(max_length=80, blank=True)
    organization_contact_email = models.EmailField(blank=True)
    organization_contact_phone = models.CharField(max_length=80, blank=True)
    organization_representative_name = models.CharField(max_length=255, blank=True)
    organization_representative_job_title = models.CharField(max_length=255, blank=True)
    organization_representative_email = models.EmailField(blank=True)
    organization_representative_phone = models.CharField(max_length=80, blank=True)
    is_archived = models.BooleanField(default=False)
    revision = models.PositiveBigIntegerField(default=1, editable=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="sponsors_created")
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="sponsors_updated")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["organization_name", "last_name", "first_name", "id"]
        constraints = [models.CheckConstraint(condition=Q(sponsor_type="INDIVIDUAL", first_name__gt="", last_name__gt="", organization_name="") | Q(sponsor_type="ORGANIZATION", organization_name__gt="", first_name="", last_name=""), name="sponsor_identity_shape"), models.CheckConstraint(condition=Q(revision__gt=0), name="sponsor_revision_positive")]
        indexes = [models.Index(fields=["sponsor_type", "is_archived", "id"], name="sponsor_type_archive_idx"), models.Index(fields=["organization_name", "last_name", "first_name", "id"], name="sponsor_name_idx")]

    @property
    def display_name(self):
        return self.organization_name.strip() if self.sponsor_type == SponsorType.ORGANIZATION else f"{self.first_name} {self.last_name}".strip()

    def clean(self):
        errors = {}
        if self.sponsor_type == SponsorType.INDIVIDUAL:
            if not self.first_name.strip(): errors["first_name"] = "First name is required."
            if not self.last_name.strip(): errors["last_name"] = "Last name is required."
            if self.organization_name.strip(): errors["organization_name"] = "Organization name is not valid for an individual."
        elif self.sponsor_type == SponsorType.ORGANIZATION:
            if not self.organization_name.strip(): errors["organization_name"] = "Organization name is required."
            if self.first_name.strip() or self.last_name.strip(): errors["first_name"] = "Individual names are not valid for an organization."
        else: errors["sponsor_type"] = "Choose a Sponsor type."
        if self.linkedin_url.strip():
            hostname = (urlsplit(self.linkedin_url.strip()).hostname or "").casefold().removeprefix("www.")
            if hostname != "linkedin.com" and not hostname.endswith(".linkedin.com"):
                errors["linkedin_url"] = "LinkedIn URL must use the linkedin.com domain."
        if errors: raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionDenied("Sponsors cannot be permanently deleted.")


class SponsorBranding(models.Model):
    objects = NonDeletingManager()
    sponsor = models.ForeignKey(Sponsor, on_delete=models.PROTECT, related_name="branding_records")
    storage_object_key = models.CharField(max_length=500, unique=True)
    original_filename = models.CharField(max_length=255, blank=True)
    mime_type = models.CharField(max_length=120, blank=True)
    file_size = models.PositiveBigIntegerField(null=True, blank=True)
    width = models.PositiveIntegerField(null=True, blank=True)
    height = models.PositiveIntegerField(null=True, blank=True)
    alt_text = models.CharField(max_length=255, blank=True)
    revision = models.PositiveBigIntegerField(default=1, editable=False)
    is_active = models.BooleanField(default=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="sponsor_branding_uploaded")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=["sponsor"], condition=Q(is_active=True), name="sponsor_branding_one_active"), models.CheckConstraint(condition=Q(revision__gt=0), name="sponsor_branding_revision_positive"), models.CheckConstraint(condition=Q(file_size__isnull=True) | Q(file_size__gt=0), name="sponsor_branding_file_size_positive")]
        indexes = [models.Index(fields=["sponsor", "is_active", "id"], name="sponsor_branding_active_idx")]
    def save(self, *args, **kwargs):
        if not self.storage_object_key.strip(): raise ValidationError({"storage_object_key": "A storage reference is required."})
        return super().save(*args, **kwargs)
    def delete(self, *args, **kwargs): raise PermissionDenied("Branding must be retired through a service.")


class SponsorshipArrangement(models.Model):
    objects = NonDeletingManager()
    sponsor = models.ForeignKey(Sponsor, on_delete=models.PROTECT, related_name="arrangements")
    scope = models.CharField(max_length=20, choices=ArrangementScope.choices)
    event = models.ForeignKey("events.Event", on_delete=models.PROTECT, null=True, blank=True, related_name="sponsorship_arrangements")
    event_series = models.ForeignKey("events.EventSeries", on_delete=models.PROTECT, null=True, blank=True, related_name="sponsorship_arrangements")
    contribution_type = models.CharField(max_length=16, choices=ContributionType.choices)
    agreement_summary = models.TextField(blank=True)
    agreement_date = models.DateField(null=True, blank=True)
    agreed_amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    received_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    payment_due_date = models.DateField(null=True, blank=True)
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=ArrangementStatus.choices, default=ArrangementStatus.DRAFT)
    publication_authorized = models.BooleanField(default=False)
    revision = models.PositiveBigIntegerField(default=1, editable=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="sponsorship_arrangements_created")
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="sponsorship_arrangements_updated")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    class Meta:
        constraints = [models.CheckConstraint(condition=Q(scope="EVENT", event__isnull=False, event_series__isnull=True) | Q(scope="EVENT_SERIES", event__isnull=True, event_series__isnull=False) | Q(scope="ORGANIZATION_WIDE", event__isnull=True, event_series__isnull=True), name="sponsor_arrangement_scope_shape"), models.CheckConstraint(condition=Q(end_date__isnull=True) | Q(start_date__isnull=True) | Q(end_date__gte=F("start_date")), name="sponsor_arrangement_date_range"), models.CheckConstraint(condition=Q(agreed_amount__isnull=True) | Q(agreed_amount__gte=0), name="sponsor_arrangement_agreed_nonnegative"), models.CheckConstraint(condition=Q(received_amount__gte=0), name="sponsor_arrangement_received_nonnegative"), models.CheckConstraint(condition=Q(agreed_amount__isnull=True, received_amount=Decimal("0.00")) | Q(agreed_amount__isnull=False, received_amount__lte=F("agreed_amount")), name="sponsor_arrangement_received_not_over_agreed"), models.CheckConstraint(condition=Q(revision__gt=0), name="sponsor_arrangement_revision_positive")]
        indexes = [models.Index(fields=["sponsor", "status", "start_date", "id"], name="sponsor_arrangement_state_idx"), models.Index(fields=["event", "status", "start_date"], name="sponsor_arrangement_event_idx"), models.Index(fields=["event_series", "status", "start_date"], name="sponsor_arrangement_series_idx")]
    def clean(self):
        errors = {}
        if self.scope == ArrangementScope.EVENT and (not self.event_id or self.event_series_id): errors["scope"] = "Event agreements require one Event."
        if self.scope == ArrangementScope.EVENT_SERIES and (not self.event_series_id or self.event_id): errors["scope"] = "Event Series agreements require one Event Series."
        if self.scope == ArrangementScope.ORGANIZATION_WIDE and (self.event_id or self.event_series_id): errors["scope"] = "Organisation-wide agreements have no target."
        if self.status == ArrangementStatus.CONFIRMED and not self.start_date: errors["start_date"] = "Confirmed agreements require a start date."
        if self.status == ArrangementStatus.CONFIRMED and self.contribution_type in {ContributionType.FINANCIAL, ContributionType.MIXED} and (self.agreed_amount is None or self.agreed_amount <= 0) and not getattr(self, "_allow_zero_confirmed_amount", False): errors["agreed_amount"] = "Financial confirmation requires a positive amount."
        errors.update(validate_contribution_financial_fields(
            contribution_type=self.contribution_type,
            agreed_amount=self.agreed_amount,
            received_amount=self.received_amount,
            payment_due_date=self.payment_due_date,
        ))
        if self.agreed_amount is not None and self.received_amount > self.agreed_amount: errors["received_amount"] = "Received amount cannot exceed agreed amount."
        if errors: raise ValidationError(errors)
    @property
    def outstanding_amount(self): return None if self.agreed_amount is None else self.agreed_amount - self.received_amount

    @property
    def payment_status(self):
        """Backend-authoritative payment presentation for financial arrangements."""
        if self.contribution_type == ContributionType.NON_FINANCIAL or self.agreed_amount is None:
            return "NOT_APPLICABLE"
        if self.received_amount >= self.agreed_amount:
            return "PAID"
        if self.received_amount > Decimal("0.00"):
            return "PARTIALLY_PAID"
        if self.payment_due_date and self.payment_due_date < timezone.localdate():
            return "UNPAID"
        return "AGREED"

    @property
    def payment_overdue(self):
        return bool(
            self.payment_due_date
            and self.payment_due_date < timezone.localdate()
            and self.outstanding_amount is not None
            and self.outstanding_amount > Decimal("0.00")
            and self.payment_status in {"UNPAID", "PARTIALLY_PAID"}
        )

    @property
    def effective_status(self):
        """Return the date-derived lifecycle state exposed by the arrangement API."""
        if self.status == ArrangementStatus.DRAFT:
            return ArrangementStatus.DRAFT
        if self.status == ArrangementStatus.TERMINATED:
            return "TERMINATED"
        if self.status == ArrangementStatus.CANCELLED:
            return "CANCELLED"
        today = timezone.localdate()
        if self.start_date and self.start_date > today:
            return "SCHEDULED"
        if self.end_date and self.end_date < today:
            return "ENDED"
        return "ACTIVE"

    def save(self, *args, **kwargs): self.full_clean(); return super().save(*args, **kwargs)
    def delete(self, *args, **kwargs): raise PermissionDenied("Agreements cannot be permanently deleted.")


class SponsorshipContribution(models.Model):
    objects = NonDeletingManager()
    arrangement = models.ForeignKey(SponsorshipArrangement, on_delete=models.PROTECT, related_name="contributions")
    description = models.TextField()
    estimated_value_gbp = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    target_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=24, choices=FulfilmentStatus.choices, default=FulfilmentStatus.AGREED)
    revision = models.PositiveBigIntegerField(default=1, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    class Meta:
        constraints = [models.CheckConstraint(condition=Q(estimated_value_gbp__isnull=True) | Q(estimated_value_gbp__gte=0), name="sponsor_contribution_estimate_nonnegative")]
    def delete(self, *args, **kwargs): raise PermissionDenied("Contributions cannot be permanently deleted.")


class ElevateCommitment(models.Model):
    objects = NonDeletingManager()
    arrangement = models.ForeignKey(SponsorshipArrangement, on_delete=models.PROTECT, related_name="elevate_commitments")
    description = models.TextField()
    estimated_value_gbp = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    target_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=24, choices=FulfilmentStatus.choices, default=FulfilmentStatus.AGREED)
    revision = models.PositiveBigIntegerField(default=1, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    class Meta:
        constraints = [models.CheckConstraint(condition=Q(estimated_value_gbp__isnull=True) | Q(estimated_value_gbp__gte=0), name="elevate_commitment_estimate_nonnegative")]
    def delete(self, *args, **kwargs): raise PermissionDenied("Commitments cannot be permanently deleted.")


class SponsorshipAgreementDocument(models.Model):
    objects = NonDeletingManager()
    arrangement = models.ForeignKey(SponsorshipArrangement, on_delete=models.PROTECT, related_name="agreement_documents")
    storage_object_key = models.CharField(max_length=500, unique=True)
    original_filename = models.CharField(max_length=255)
    mime_type = models.CharField(max_length=120, blank=True)
    file_size = models.PositiveBigIntegerField(null=True, blank=True)
    revision = models.PositiveBigIntegerField(default=1, editable=False)
    is_active = models.BooleanField(default=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="sponsorship_documents_uploaded")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(condition=Q(revision__gt=0), name="sponsor_agreement_document_revision_positive"),
            models.CheckConstraint(condition=Q(file_size__isnull=True) | Q(file_size__gt=0), name="sponsor_agreement_document_file_size_positive"),
        ]
        indexes = [models.Index(fields=["arrangement", "is_active", "id"], name="sponsor_agreement_active_idx")]
    def delete(self, *args, **kwargs): raise PermissionDenied("Agreement documents cannot be permanently deleted.")


class EventSponsorshipExclusion(models.Model):
    objects = NonDeletingManager()
    arrangement = models.ForeignKey(SponsorshipArrangement, on_delete=models.PROTECT, related_name="event_exclusions")
    event = models.ForeignKey("events.Event", on_delete=models.PROTECT, related_name="sponsorship_exclusions")
    reason = models.TextField()
    is_active = models.BooleanField(default=True)
    revision = models.PositiveBigIntegerField(default=1, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=["arrangement", "event"], name="sponsor_event_exclusion_unique")]
    def clean(self):
        if self.arrangement_id and self.arrangement.scope != ArrangementScope.EVENT_SERIES: raise ValidationError({"arrangement": "Exclusions require Event Series agreements."})
        if self.arrangement_id and self.event_id and self.event.series_id != self.arrangement.event_series_id: raise ValidationError({"event": "The Event must belong to the agreement's Event Series."})
    def save(self, *args, **kwargs): self.full_clean(); return super().save(*args, **kwargs)
    def delete(self, *args, **kwargs): raise PermissionDenied("Sponsorship exclusions cannot be permanently deleted.")


class EventRecognitionSuppression(models.Model):
    objects = NonDeletingManager()
    arrangement = models.ForeignKey(SponsorshipArrangement, on_delete=models.PROTECT, related_name="recognition_suppressions")
    event = models.ForeignKey("events.Event", on_delete=models.PROTECT, related_name="recognition_suppressions")
    reason = models.TextField()
    is_active = models.BooleanField(default=True)
    revision = models.PositiveBigIntegerField(default=1, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=["arrangement", "event"], name="sponsor_recognition_suppression_unique")]
    def clean(self):
        if not self.reason.strip(): raise ValidationError({"reason": "A suppression reason is required."})
        if self.arrangement_id and self.arrangement.scope not in {ArrangementScope.EVENT, ArrangementScope.EVENT_SERIES}:
            raise ValidationError({"arrangement": "Suppression requires an Event or Event Series agreement."})
        if self.arrangement_id and self.event_id:
            if self.arrangement.scope == ArrangementScope.EVENT and self.event_id != self.arrangement.event_id:
                raise ValidationError({"event": "The Event must match the agreement's Event."})
            if self.arrangement.scope == ArrangementScope.EVENT_SERIES and self.event.series_id != self.arrangement.event_series_id:
                raise ValidationError({"event": "The Event must belong to the agreement's Event Series."})
    def save(self, *args, **kwargs): self.full_clean(); return super().save(*args, **kwargs)
    def delete(self, *args, **kwargs): raise PermissionDenied("Recognition suppressions cannot be permanently deleted.")


class EventSponsorRecognitionSnapshot(models.Model):
    objects = NonDeletingManager()
    event = models.OneToOneField("events.Event", on_delete=models.PROTECT, related_name="sponsor_recognition_snapshot")
    historical_cutoff_at = models.DateTimeField()
    source_event_start_at = models.DateTimeField()
    source_event_end_at = models.DateTimeField(null=True, blank=True)
    source_event_status = models.CharField(max_length=20)
    source_event_updated_at = models.DateTimeField()
    capture_reason = models.CharField(max_length=16, choices=SnapshotCaptureReason.choices, default=SnapshotCaptureReason.COMPLETION)
    is_final = models.BooleanField(default=True)
    historical_facts = models.JSONField(default=dict, blank=True, editable=False)
    revision = models.PositiveBigIntegerField(default=1, editable=False)
    recorded_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        constraints = [models.CheckConstraint(condition=Q(source_event_end_at__isnull=True) | Q(source_event_end_at__gt=F("source_event_start_at")), name="sponsor_snapshot_event_dates")]
    def delete(self, *args, **kwargs): raise PermissionDenied("Historical Sponsor snapshots cannot be permanently deleted.")


class HistoricalEventSponsorRecognition(models.Model):
    objects = NonDeletingManager()
    snapshot = models.ForeignKey(EventSponsorRecognitionSnapshot, on_delete=models.PROTECT, related_name="recognitions")
    event = models.ForeignKey("events.Event", on_delete=models.PROTECT, related_name="historical_sponsor_recognitions")
    sponsor = models.ForeignKey(Sponsor, on_delete=models.PROTECT, related_name="historical_event_recognitions")
    historical_display_name = models.CharField(max_length=255)
    historical_branding_storage_object_key = models.CharField(max_length=500, blank=True)
    recognition_order = models.PositiveIntegerField(null=True, blank=True)
    public_recognition_authorized = models.BooleanField(default=False)
    recognition_withdrawn = models.BooleanField(default=False)
    effective_at = models.DateTimeField()
    revision = models.PositiveBigIntegerField(default=1, editable=False)
    corrected_at = models.DateTimeField(null=True, blank=True)
    corrected_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="historical_sponsor_recognition_corrections")
    correction_reason = models.TextField(blank=True)
    recorded_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=["event", "sponsor"], name="historical_event_sponsor_unique")]
    def clean(self):
        if not self.historical_display_name.strip(): raise ValidationError({"historical_display_name": "A historical display name is required."})
        if self.snapshot_id and self.event_id and self.snapshot.event_id != self.event_id: raise ValidationError({"snapshot": "Snapshot and recognition must belong to the same Event."})
    def save(self, *args, **kwargs): self.full_clean(); return super().save(*args, **kwargs)
    def delete(self, *args, **kwargs): raise PermissionDenied("Historical Sponsor recognition cannot be permanently deleted.")


class HistoricalEventSponsorshipSource(models.Model):
    objects = NonDeletingManager()
    recognition = models.ForeignKey(HistoricalEventSponsorRecognition, on_delete=models.PROTECT, related_name="source_arrangements")
    arrangement = models.ForeignKey(SponsorshipArrangement, on_delete=models.PROTECT, related_name="historical_recognition_sources")
    provenance = models.CharField(max_length=10, choices=HistoricalSourceProvenance.choices)
    source_revision = models.PositiveBigIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=["recognition", "arrangement"], name="historical_source_recognition_arrangement_unique")]
    def clean(self):
        if self.recognition_id and self.arrangement_id:
            if self.recognition.sponsor_id != self.arrangement.sponsor_id:
                raise ValidationError({"arrangement": "The source agreement must belong to the recognition Sponsor."})
            if self.recognition.event_id and self.arrangement.scope == ArrangementScope.EVENT and self.arrangement.event_id != self.recognition.event_id:
                raise ValidationError({"arrangement": "The Event source must match the historical recognition Event."})
            if self.recognition.event_id and self.arrangement.scope == ArrangementScope.EVENT_SERIES and self.recognition.event.series_id != self.arrangement.event_series_id:
                raise ValidationError({"arrangement": "The Event Series source must contain the historical recognition Event."})
    def save(self, *args, **kwargs): self.full_clean(); return super().save(*args, **kwargs)
    def delete(self, *args, **kwargs): raise PermissionDenied("Historical Sponsor sources cannot be permanently deleted.")
