import json
import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone

from people.models import Person
from events.location_contract import LocationSource
from events.catalogue import SUPPORTED_LAYOUT_ICON_IDENTIFIERS, backend_slug, normalize_catalogue_name


LOCATION_SOURCE_CHOICES = tuple(
    (value, value.replace("_", " ").title())
    for value in (LocationSource.ONLINE, LocationSource.REUSABLE_VENUE, LocationSource.ONE_OFF_STRUCTURED, LocationSource.LEGACY_UNSTRUCTURED)
)


class VenueLifecycleState(models.TextChoices):
    ACTIVE = "ACTIVE", "Active"
    INACTIVE = "INACTIVE", "Inactive"
    ARCHIVED = "ARCHIVED", "Archived"


class NonDeletingQuerySet(models.QuerySet):
    def delete(self):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("Permanent deletion is prohibited for this resource.")


class NonDeletingManager(models.Manager):
    def get_queryset(self):
        return NonDeletingQuerySet(self.model, using=self._db)


class Event(models.Model):
    class Status(models.TextChoices):
        SCHEDULED = "SCHEDULED", "Scheduled"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"
        POSTPONED = "POSTPONED", "Postponed"

    class PublicationStatus(models.TextChoices):
        UNPUBLISHED = "UNPUBLISHED", "Unpublished"
        SCHEDULED = "SCHEDULED", "Scheduled"
        PUBLISHED = "PUBLISHED", "Published"

    class Visibility(models.TextChoices):
        PUBLIC = "PUBLIC", "Public"
        MEMBERS_ONLY = "MEMBERS_ONLY", "Members only"
        INVITATION_ONLY = "INVITATION_ONLY", "Invitation only"

    class Format(models.TextChoices):
        IN_PERSON = "IN_PERSON", "In person"
        ONLINE = "ONLINE", "Online"

    name = models.CharField(max_length=255)
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    slug = models.SlugField(max_length=180, unique=True, null=True, blank=True)
    short_description = models.CharField(max_length=500, blank=True)
    description_html = models.TextField(blank=True)
    series = models.ForeignKey("events.EventSeries", on_delete=models.PROTECT, related_name="events", null=True, blank=True)
    series_occurrence_key = models.CharField(max_length=160, null=True, blank=True)
    is_customized_occurrence = models.BooleanField(default=False)
    start_at = models.DateTimeField()
    end_at = models.DateTimeField(null=True, blank=True)
    timezone = models.CharField(max_length=64)
    location_name = models.CharField(max_length=255, blank=True)
    format = models.CharField(max_length=20, choices=Format.choices, default=Format.IN_PERSON)
    venue = models.ForeignKey("events.Venue", on_delete=models.PROTECT, related_name="events", null=True, blank=True)
    venue_space = models.ForeignKey("events.VenueSpace", on_delete=models.PROTECT, related_name="events", null=True, blank=True)
    location_source = models.CharField(max_length=32, choices=LOCATION_SOURCE_CHOICES, null=True, blank=True)
    location_details = models.JSONField(default=dict, blank=True, editable=False)
    venue_snapshot = models.JSONField(default=dict, blank=True)
    online_platform = models.CharField(max_length=100, blank=True)
    online_join_url = models.TextField(blank=True)
    online_access_instructions = models.TextField(blank=True)
    visibility = models.CharField(max_length=24, choices=Visibility.choices, default=Visibility.PUBLIC)
    public_promotion_enabled = models.BooleanField(default=False)
    promotional_summary = models.CharField(max_length=500, blank=True)
    promotional_cover_media = models.ForeignKey(
        "events.EventMedia",
        on_delete=models.PROTECT,
        related_name="promoted_event_covers",
        null=True,
        blank=True,
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.SCHEDULED)
    publication_status = models.CharField(max_length=20, choices=PublicationStatus.choices, default=PublicationStatus.UNPUBLISHED)
    first_published_at = models.DateTimeField(null=True, blank=True, editable=False)
    publication_at = models.DateTimeField(null=True, blank=True)
    is_archived = models.BooleanField(default=False)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancellation_reason = models.TextField(blank=True)
    completed_at = models.DateTimeField(null=True, blank=True, editable=False)
    completed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, editable=False, related_name="events_completed")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="events_created")
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="events_updated")
    category = models.ForeignKey("events.EventCategory", on_delete=models.PROTECT, null=True, blank=True, related_name="events")
    tags = models.ManyToManyField("events.EventTag", blank=True, related_name="events")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-start_at", "id"]
        constraints = [
            models.CheckConstraint(condition=Q(end_at__isnull=True) | Q(end_at__gt=models.F("start_at")), name="event_end_after_start"),
            models.UniqueConstraint(fields=["series", "series_occurrence_key"], condition=Q(series__isnull=False, series_occurrence_key__isnull=False), name="event_series_occurrence_unique"),
        ]
        indexes = [
            models.Index(fields=["status", "start_at", "id"], name="event_status_start_idx"),
            models.Index(fields=["publication_status", "start_at"], name="event_pub_start_idx"),
            models.Index(fields=["visibility", "publication_status", "start_at"], name="event_visibility_pub_idx"),
        ]

    def clean(self):
        errors = {}
        if self.end_at is not None and self.start_at is not None and self.end_at <= self.start_at:
            raise ValidationError({"end_at": "The end date and time must be later than the start date and time."})
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, TypeError):
            raise ValidationError({"timezone": "Enter a valid IANA timezone."})
        if self.format == self.Format.ONLINE and not (self.online_join_url or self.online_access_instructions):
            raise ValidationError({"online_join_url": "Online events require joining information."})
        if self.status == self.Status.CANCELLED and not self.cancellation_reason.strip():
            raise ValidationError({"cancellation_reason": "Cancellation reason is required."})
        if self.venue_space_id and not self.venue_id:
            raise ValidationError({"venue_space": "A space requires its parent venue."})
        if self.venue_space_id and self.venue_id and self.venue_space.venue_id != self.venue_id:
            raise ValidationError({"venue_space": "The selected space must belong to the selected venue."})
        if self.location_source == LocationSource.REUSABLE_VENUE and not self.venue_id:
            raise ValidationError({"location_source": "Reusable venue locations require a venue."})
        if self.location_source == LocationSource.ONE_OFF_STRUCTURED and not self.location_details:
            raise ValidationError({"location_details": "Structured locations require location details."})
        if self.public_promotion_enabled:
            if self.visibility != self.Visibility.MEMBERS_ONLY:
                errors["public_promotion_enabled"] = "Promotion is only available for members-only Events."
            if not self.promotional_summary.strip():
                errors["promotional_summary"] = "A promotional summary is required when promotion is enabled."
            if not self.promotional_cover_media_id:
                errors["promotional_cover_media"] = "An approved promotional cover is required when promotion is enabled."
        if self.promotional_cover_media_id:
            cover = self.promotional_cover_media
            if cover.event_id != self.pk:
                errors["promotional_cover_media"] = "The promotional cover must belong to this Event."
            elif not cover.is_active or cover.purpose != EventMedia.Purpose.COVER or cover.media_kind != EventMedia.Kind.IMAGE:
                errors["promotional_cover_media"] = "The promotional cover must be an active Event cover image."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return self.name


class EventAgenda(models.Model):
    class PublicationStatus(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        PUBLISHED = "PUBLISHED", "Published"

    event = models.OneToOneField(Event, on_delete=models.PROTECT, related_name="agenda")
    publication_status = models.CharField(max_length=16, choices=PublicationStatus.choices, default=PublicationStatus.DRAFT)
    revision = models.PositiveBigIntegerField(default=1, editable=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="event_agendas_created")
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="event_agendas_updated")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(publication_status__in=["DRAFT", "PUBLISHED"]), name="event_agenda_publication_status_valid"),
            models.CheckConstraint(condition=Q(revision__gte=1), name="event_agenda_revision_positive"),
        ]


class EventAgendaItem(models.Model):
    agenda = models.ForeignKey(EventAgenda, on_delete=models.PROTECT, related_name="items")
    title = models.CharField(max_length=255)
    description = models.TextField(max_length=4000, blank=True)
    start_at = models.DateTimeField()
    revision = models.PositiveBigIntegerField(default=1, editable=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="event_agenda_items_created")
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="event_agenda_items_updated")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["start_at", "id"]
        constraints = [
            models.UniqueConstraint(fields=["agenda", "start_at"], name="event_agenda_item_start_unique", deferrable=models.Deferrable.IMMEDIATE),
            models.CheckConstraint(condition=Q(revision__gte=1), name="event_agenda_item_revision_positive"),
        ]


class EventAgendaItemSpeaker(models.Model):
    agenda_item = models.ForeignKey(EventAgendaItem, on_delete=models.PROTECT, related_name="speaker_links")
    event_speaker = models.ForeignKey("events.EventSpeaker", on_delete=models.PROTECT, related_name="agenda_item_links")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="event_agenda_speaker_links_created")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["agenda_item", "event_speaker"], name="event_agenda_item_speaker_unique"),
        ]


class EventParticipation(models.Model):
    class Status(models.TextChoices):
        REGISTERED = "REGISTERED", "Registered"
        ATTENDED = "ATTENDED", "Attended"
        CANCELLED = "CANCELLED", "Cancelled"

    class RegistrationLifecycle(models.TextChoices):
        CONFIRMED = "CONFIRMED", "Confirmed"
        PENDING_RECONFIRMATION = "PENDING_RECONFIRMATION", "Pending reconfirmation"
        EXPIRED = "EXPIRED", "Expired"
        CANCELLED = "CANCELLED", "Cancelled"

    class RegistrationMethod(models.TextChoices):
        NATIVE = "NATIVE", "Native"
        EXTERNAL = "EXTERNAL", "External"
        STAFF = "STAFF", "Staff"

    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name="participations")
    person = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="event_participations")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.REGISTERED)
    ticket_quantity = models.PositiveIntegerField(null=True, blank=True)
    registration_lifecycle = models.CharField(max_length=32, choices=RegistrationLifecycle.choices, null=True, blank=True)
    registration_method = models.CharField(max_length=16, choices=RegistrationMethod.choices, null=True, blank=True)
    attendance_visible = models.BooleanField(null=True, blank=True, default=None)
    registration_lifecycle_changed_at = models.DateTimeField(null=True, blank=True)
    registration_version = models.PositiveBigIntegerField(default=1, editable=False)
    reconfirmation_version = models.PositiveBigIntegerField(default=0, editable=False)
    reconfirmation_deadline = models.DateTimeField(null=True, blank=True)
    registration_expires_at = models.DateTimeField(null=True, blank=True)
    registered_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["event_id", "person_id", "id"]
        indexes = [
            models.Index(fields=["person", "event"], name="event_part_person_event_idx"),
            models.Index(fields=["event", "status", "id"], name="event_part_event_status_idx"),
        ]
        constraints = [
            models.UniqueConstraint(fields=["event", "person"], name="event_participation_event_person_unique"),
            models.CheckConstraint(condition=Q(ticket_quantity__isnull=True) | Q(ticket_quantity__gt=0), name="event_part_ticket_positive"),
            models.CheckConstraint(condition=Q(registration_version__gte=1), name="event_part_registration_version_positive"),
            models.CheckConstraint(condition=Q(reconfirmation_version__gte=0), name="event_part_reconfirmation_version_nonnegative"),
        ]

    def __str__(self):
        return f"{self.person} at {self.event}"


class EventRegistrationConfig(models.Model):
    """Registration policy for one concrete Event occurrence.

    This model is the configuration boundary for the Phase 3C/3D service
    layer. Native activation remains disabled by deployment configuration.
    """

    class RegistrationMethod(models.TextChoices):
        NATIVE = "NATIVE", "Native"
        EXTERNAL = "EXTERNAL", "External"
        NONE = "NONE", "None"

    event = models.OneToOneField(Event, on_delete=models.PROTECT, related_name="registration_config")
    registration_method = models.CharField(max_length=16, choices=RegistrationMethod.choices, default=RegistrationMethod.NONE)
    eligibility_policy = models.JSONField(default=dict, blank=True)
    capacity = models.PositiveIntegerField(null=True, blank=True)
    registration_open_at = models.DateTimeField(null=True, blank=True)
    registration_close_at = models.DateTimeField(null=True, blank=True)
    cancellation_deadline = models.DateTimeField(null=True, blank=True)
    is_paused = models.BooleanField(default=False)
    revision = models.PositiveBigIntegerField(default=1, editable=False)
    first_registration_at = models.DateTimeField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(capacity__isnull=True) | Q(capacity__gt=0), name="event_registration_config_capacity_positive"),
            models.CheckConstraint(condition=Q(registration_close_at__isnull=True) | Q(registration_open_at__isnull=True) | Q(registration_close_at__gte=models.F("registration_open_at")), name="event_registration_config_window_ordered"),
            models.CheckConstraint(condition=Q(revision__gte=1), name="event_registration_config_revision_positive"),
        ]
        indexes = [
            models.Index(fields=["registration_method", "is_paused"], name="event_reg_config_method_idx"),
            models.Index(fields=["registration_close_at"], name="event_reg_config_close_idx"),
        ]


class EventAttendeeDiscoveryConfig(models.Model):
    """Event-scoped switch and revision for attendee discovery."""

    event = models.OneToOneField(
        Event,
        on_delete=models.CASCADE,
        related_name="attendee_discovery_config",
    )
    is_enabled = models.BooleanField(default=True)
    revision = models.PositiveBigIntegerField(default=1, editable=False)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="event_attendee_discovery_configs_updated",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(revision__gte=1),
                name="event_attendee_rev_positive",
            ),
        ]


class Ticket(models.Model):
    """Immutable ticket history row with one current row per participation.

    Credential material is encrypted by the Phase 3D service. Validity is
    derived from authoritative identity, event, participation and ticket state;
    no TicketSuspension table is used.
    """

    class Status(models.TextChoices):
        ISSUED = "ISSUED", "Issued"
        REPLACED = "REPLACED", "Replaced"
        REVOKED = "REVOKED", "Revoked"

    participation = models.ForeignKey(EventParticipation, on_delete=models.PROTECT, related_name="tickets")
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.ISSUED)
    is_current = models.BooleanField(default=True)
    credential_digest = models.CharField(max_length=64, null=True, blank=True, editable=False)
    credential_ciphertext = models.BinaryField(null=True, blank=True, editable=False)
    credential_nonce = models.BinaryField(max_length=12, null=True, blank=True, editable=False)
    credential_key_version = models.CharField(max_length=64, null=True, blank=True, editable=False)
    replaced_at = models.DateTimeField(null=True, blank=True, editable=False)
    revoked_at = models.DateTimeField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["participation_id", "-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["participation"], condition=Q(is_current=True), name="ticket_one_current_per_participation"),
            models.UniqueConstraint(fields=["credential_digest"], condition=Q(credential_digest__isnull=False), name="ticket_credential_digest_unique"),
            models.CheckConstraint(condition=Q(credential_digest__isnull=True, credential_ciphertext__isnull=True, credential_nonce__isnull=True, credential_key_version__isnull=True) | Q(credential_digest__isnull=False, credential_ciphertext__isnull=False, credential_nonce__isnull=False, credential_key_version__isnull=False), name="ticket_credential_material_complete"),
            models.CheckConstraint(condition=Q(is_current=True, status="ISSUED") | Q(is_current=False), name="ticket_current_issued_shape"),
        ]
        indexes = [
            models.Index(fields=["participation", "is_current"], name="ticket_part_current_idx"),
            models.Index(fields=["status", "created_at"], name="ticket_status_created_idx"),
        ]


class ExternalEventReference(models.Model):
    """Provider-neutral source identity for an Event or its participation."""

    class ReferenceType(models.TextChoices):
        EVENT = "EVENT", "Event"
        PARTICIPATION = "PARTICIPATION", "Participation"

    provider = models.CharField(max_length=100)
    reference_type = models.CharField(max_length=20, choices=ReferenceType.choices)
    external_id = models.CharField(max_length=255)
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name="external_references")
    participation = models.ForeignKey(
        EventParticipation,
        on_delete=models.PROTECT,
        related_name="external_references",
        null=True,
        blank=True,
    )
    import_record = models.ForeignKey(
        "data_imports.ImportRecord",
        on_delete=models.PROTECT,
        related_name="event_external_references",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "reference_type", "external_id"],
                name="external_event_reference_provider_type_id_unique",
            ),
            models.CheckConstraint(condition=Q(reference_type="EVENT", participation__isnull=True) | Q(reference_type="PARTICIPATION", participation__isnull=False), name="external_event_reference_shape"),
        ]
        indexes = [
            models.Index(fields=["event", "reference_type"], name="ext_event_ref_event_type_idx"),
            models.Index(fields=["participation", "reference_type"], name="ext_event_ref_part_type_idx"),
        ]

    def __str__(self):
        return f"{self.provider} {self.reference_type}: {self.external_id}"


class EventTaxonomyQuerySet(models.QuerySet):
    def delete(self):
        return self.update(is_active=False, updated_at=timezone.now())


class EventTaxonomyManager(models.Manager):
    def get_queryset(self):
        return EventTaxonomyQuerySet(self.model, using=self._db)


class EventCategory(models.Model):
    objects = EventTaxonomyManager()
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=140, unique=True)
    normalized_name = models.CharField(max_length=120, editable=False)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name", "id"]
        constraints = [
            models.CheckConstraint(condition=~Q(normalized_name=""), name="event_category_normalized_name_nonempty"),
            models.UniqueConstraint(fields=["normalized_name"], name="event_category_norm_unique"),
        ]
        indexes = [models.Index(fields=["is_active", "name", "id"], name="event_category_active_name_idx")]

    def clean(self):
        self.normalized_name = normalize_catalogue_name(self.name)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        self.is_active = False
        self.save(update_fields=["is_active", "updated_at"])


class EventTag(models.Model):
    objects = EventTaxonomyManager()
    name = models.CharField(max_length=80)
    slug = models.SlugField(max_length=100, unique=True)
    description = models.TextField(blank=True)
    normalized_name = models.CharField(max_length=80, editable=False)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name", "id"]
        constraints = [
            models.CheckConstraint(condition=~Q(normalized_name=""), name="event_tag_normalized_name_nonempty"),
            models.UniqueConstraint(fields=["normalized_name"], name="event_tag_norm_unique"),
        ]
        indexes = [models.Index(fields=["is_active", "name", "id"], name="event_tag_active_name_idx")]

    def clean(self):
        self.normalized_name = normalize_catalogue_name(self.name)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        self.is_active = False
        self.save(update_fields=["is_active", "updated_at"])


class Venue(models.Model):
    objects = NonDeletingManager()
    photo_storage_namespace = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    name = models.CharField(max_length=255)
    address_line_1 = models.CharField(max_length=255, blank=True)
    address_line_2 = models.CharField(max_length=255, blank=True)
    town = models.CharField(max_length=120, blank=True)
    postcode = models.CharField(max_length=40, blank=True)
    country_code = models.CharField(max_length=2, blank=True)
    directions = models.TextField(blank=True)
    accessibility_information = models.TextField(blank=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    official_website = models.URLField(max_length=500, blank=True)
    parking = models.TextField(blank=True)
    restricted_arrival_instructions = models.TextField(blank=True)
    internal_notes = models.TextField(blank=True)
    maximum_capacity = models.PositiveIntegerField(null=True, blank=True)
    lifecycle_state = models.CharField(max_length=12, choices=VenueLifecycleState.choices, default=VenueLifecycleState.ACTIVE)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="venues_created")
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="venues_updated")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name", "id"]
        constraints = [
            models.CheckConstraint(condition=(Q(latitude__isnull=True) & Q(longitude__isnull=True)) | (Q(latitude__isnull=False) & Q(longitude__isnull=False)), name="venue_coordinates_paired"),
            models.CheckConstraint(condition=Q(latitude__isnull=True) | Q(latitude__gte=-90, latitude__lte=90), name="venue_latitude_bounds"),
            models.CheckConstraint(condition=Q(longitude__isnull=True) | Q(longitude__gte=-180, longitude__lte=180), name="venue_longitude_bounds"),
            models.CheckConstraint(condition=Q(maximum_capacity__isnull=True) | Q(maximum_capacity__gt=0), name="venue_capacity_positive"),
            models.CheckConstraint(condition=(Q(lifecycle_state=VenueLifecycleState.ACTIVE) & Q(is_active=True)) | (Q(lifecycle_state__in=[VenueLifecycleState.INACTIVE, VenueLifecycleState.ARCHIVED]) & Q(is_active=False)), name="venue_lifecycle_active_consistent"),
        ]
        indexes = [models.Index(fields=["lifecycle_state", "is_active", "name"], name="venue_lifecycle_name_idx")]

    def save(self, *args, **kwargs):
        if self.lifecycle_state == VenueLifecycleState.ACTIVE and not self.is_active:
            self.lifecycle_state = VenueLifecycleState.INACTIVE
        elif self.lifecycle_state in {VenueLifecycleState.INACTIVE, VenueLifecycleState.ARCHIVED}:
            self.is_active = False
        else:
            self.is_active = True
        if kwargs.get("update_fields") is not None:
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {"lifecycle_state", "is_active"}
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("Venues cannot be permanently deleted.")

    def snapshot(self):
        return {field: getattr(self, field) for field in ("name", "address_line_1", "address_line_2", "town", "postcode", "country_code", "directions", "accessibility_information")}


class VenueSpace(models.Model):
    objects = NonDeletingManager()
    photo_storage_namespace = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    venue = models.ForeignKey(Venue, on_delete=models.PROTECT, related_name="spaces")
    name = models.CharField(max_length=255)
    code = models.CharField(max_length=80, blank=True)
    floor = models.CharField(max_length=80, blank=True)
    room_number = models.CharField(max_length=80, blank=True)
    description = models.TextField(blank=True)
    arrival_instructions = models.TextField(blank=True)
    accessibility_information = models.TextField(blank=True)
    restricted_arrival_instructions = models.TextField(blank=True)
    internal_notes = models.TextField(blank=True)
    maximum_capacity = models.PositiveIntegerField(null=True, blank=True)
    lifecycle_state = models.CharField(max_length=12, choices=VenueLifecycleState.choices, default=VenueLifecycleState.ACTIVE)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="venue_spaces_created")
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="venue_spaces_updated")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["venue_id", "name", "id"]
        constraints = [
            models.UniqueConstraint(fields=["venue", "name"], name="venue_space_venue_name_unique"),
            models.UniqueConstraint(fields=["venue", "code"], condition=~Q(code=""), name="venue_space_venue_code_unique"),
            models.CheckConstraint(condition=Q(maximum_capacity__isnull=True) | Q(maximum_capacity__gt=0), name="venue_space_capacity_positive"),
            models.CheckConstraint(condition=(Q(lifecycle_state=VenueLifecycleState.ACTIVE) & Q(is_active=True)) | (Q(lifecycle_state__in=[VenueLifecycleState.INACTIVE, VenueLifecycleState.ARCHIVED]) & Q(is_active=False)), name="venue_space_lifecycle_consistent"),
        ]
        indexes = [models.Index(fields=["venue", "lifecycle_state", "is_active"], name="venue_space_state_idx")]

    def clean(self):
        if self.maximum_capacity and self.venue_id and self.venue.maximum_capacity and self.maximum_capacity > self.venue.maximum_capacity:
            raise ValidationError({"maximum_capacity": "Space capacity cannot exceed the parent venue capacity."})

    def save(self, *args, **kwargs):
        if self.lifecycle_state == VenueLifecycleState.ACTIVE and not self.is_active:
            self.lifecycle_state = VenueLifecycleState.INACTIVE
        elif self.lifecycle_state in {VenueLifecycleState.INACTIVE, VenueLifecycleState.ARCHIVED}:
            self.is_active = False
        else:
            self.is_active = True
        if kwargs.get("update_fields") is not None:
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {"lifecycle_state", "is_active"}
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("Venue spaces cannot be permanently deleted.")


class FacilityCatalogueQuerySet(NonDeletingQuerySet):
    pass


class FacilityCatalogueManager(NonDeletingManager):
    def get_queryset(self):
        return FacilityCatalogueQuerySet(self.model, using=self._db)


class SoftRemovalQuerySet(models.QuerySet):
    def delete(self):
        return self.update(is_active=False, updated_at=timezone.now())


class SoftRemovalManager(models.Manager):
    def get_queryset(self):
        return SoftRemovalQuerySet(self.model, using=self._db).filter(is_active=True)


class AllRowsNonDeletingManager(NonDeletingManager):
    """Historical assignment access without exposing queryset hard-delete."""

    pass


class FacilityCategory(models.Model):
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    name = models.CharField(max_length=120)
    normalized_name = models.CharField(max_length=120, editable=False)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    display_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = FacilityCatalogueManager()

    class Meta:
        ordering = ["display_order", "name", "id"]
        constraints = [models.CheckConstraint(condition=~Q(normalized_name=""), name="facility_category_normalized_name_nonempty"), models.UniqueConstraint(fields=["normalized_name"], name="facility_cat_norm_unique")]
        indexes = [models.Index(fields=["is_active", "display_order", "id"], name="facility_category_order_idx")]

    def clean(self):
        self.normalized_name = normalize_catalogue_name(self.name)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        self.is_active = False
        self.save(update_fields=["is_active", "updated_at"])


class LayoutType(models.Model):
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=140, unique=True, editable=False)
    normalized_name = models.CharField(max_length=120, editable=False)
    description = models.TextField(blank=True)
    icon_identifier = models.CharField(max_length=64, blank=True)
    is_active = models.BooleanField(default=True)
    display_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = FacilityCatalogueManager()

    class Meta:
        ordering = ["display_order", "name", "id"]
        constraints = [models.CheckConstraint(condition=~Q(normalized_name=""), name="layout_type_normalized_name_nonempty"), models.UniqueConstraint(fields=["normalized_name"], name="layout_type_norm_unique")]
        indexes = [models.Index(fields=["is_active", "display_order", "id"], name="layout_type_order_idx")]

    def clean(self):
        self.normalized_name = normalize_catalogue_name(self.name)
        if not self.slug:
            self.slug = backend_slug(self.name)
        if self.icon_identifier and self.icon_identifier not in SUPPORTED_LAYOUT_ICON_IDENTIFIERS:
            raise ValidationError({"icon_identifier": "Unsupported layout icon identifier."})

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = backend_slug(self.name)
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        self.is_active = False
        self.save(update_fields=["is_active", "updated_at"])


class VenueLayoutCapacity(models.Model):
    venue = models.ForeignKey(Venue, on_delete=models.PROTECT, related_name="layout_capacities")
    layout_type = models.ForeignKey(LayoutType, on_delete=models.PROTECT, related_name="venue_assignments")
    capacity = models.PositiveIntegerField()
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["venue_id", "layout_type_id", "id"]
        constraints = [models.UniqueConstraint(fields=["venue", "layout_type"], name="venue_layout_capacity_unique"), models.CheckConstraint(condition=Q(capacity__gt=0), name="venue_layout_capacity_positive")]

    objects = SoftRemovalManager()
    all_objects = AllRowsNonDeletingManager()

    def clean(self):
        if self.is_active and self.venue_id and self.venue.maximum_capacity and self.capacity > self.venue.maximum_capacity:
            raise ValidationError({"capacity": "Layout capacity cannot exceed the venue capacity."})

    def delete(self, *args, **kwargs):
        self.is_active = False
        self.save(update_fields=["is_active", "updated_at"])


class VenueSpaceLayoutCapacity(models.Model):
    space = models.ForeignKey(VenueSpace, on_delete=models.PROTECT, related_name="layout_capacities")
    layout_type = models.ForeignKey(LayoutType, on_delete=models.PROTECT, related_name="space_assignments")
    capacity = models.PositiveIntegerField()
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["space_id", "layout_type_id", "id"]
        constraints = [models.UniqueConstraint(fields=["space", "layout_type"], name="venue_space_layout_capacity_unique"), models.CheckConstraint(condition=Q(capacity__gt=0), name="venue_space_layout_capacity_positive")]

    objects = SoftRemovalManager()
    all_objects = AllRowsNonDeletingManager()

    def clean(self):
        if self.is_active and self.space_id and self.space.maximum_capacity and self.capacity > self.space.maximum_capacity:
            raise ValidationError({"capacity": "Layout capacity cannot exceed the space capacity."})
        if self.is_active and self.space_id and self.space.venue.maximum_capacity and self.capacity > self.space.venue.maximum_capacity:
            raise ValidationError({"capacity": "Layout capacity cannot exceed the venue capacity."})

    def delete(self, *args, **kwargs):
        self.is_active = False
        self.save(update_fields=["is_active", "updated_at"])


class VenueHireRate(models.Model):
    class ChargingBasis(models.TextChoices):
        FIXED = "FIXED", "Fixed price"
        STARTING_FROM = "STARTING_FROM", "Starting from"
        FREE = "FREE", "Free"
        QUOTE_REQUIRED = "QUOTE_REQUIRED", "Quotation required"

    class Unit(models.TextChoices):
        HOURLY = "HOURLY", "Hourly"
        DAILY = "DAILY", "Daily"
        SESSION = "SESSION", "Session"
        EVENT = "EVENT", "Event"
        OTHER = "OTHER", "Other"

    venue = models.ForeignKey(Venue, on_delete=models.PROTECT, related_name="hire_rates")
    name = models.CharField(max_length=120)
    amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    currency_code = models.CharField(max_length=3, default="GBP")
    unit = models.CharField(max_length=12, choices=Unit.choices, default=Unit.EVENT)
    charging_basis = models.CharField(max_length=16, choices=ChargingBasis.choices, default=ChargingBasis.FIXED)
    conditions = models.TextField(blank=True)
    vat_notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["venue_id", "name", "id"]
        constraints = [models.UniqueConstraint(fields=["venue", "name", "unit"], name="venue_hire_rate_unique"), models.CheckConstraint(condition=Q(amount__isnull=True) | Q(amount__gte=0), name="venue_hire_rate_nonnegative"), models.CheckConstraint(condition=(Q(charging_basis="QUOTE_REQUIRED", amount__isnull=True)) | (Q(charging_basis="FREE", amount=0)) | (Q(charging_basis__in=["FIXED", "STARTING_FROM"], amount__isnull=False)), name="venue_hire_rate_basis_shape")]


class VenueSpaceHireRate(models.Model):
    space = models.ForeignKey(VenueSpace, on_delete=models.PROTECT, related_name="hire_rates")
    name = models.CharField(max_length=120)
    amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    currency_code = models.CharField(max_length=3, default="GBP")
    unit = models.CharField(max_length=12, choices=VenueHireRate.Unit.choices, default=VenueHireRate.Unit.EVENT)
    charging_basis = models.CharField(max_length=16, choices=VenueHireRate.ChargingBasis.choices, default=VenueHireRate.ChargingBasis.FIXED)
    conditions = models.TextField(blank=True)
    vat_notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["space_id", "name", "id"]
        constraints = [models.UniqueConstraint(fields=["space", "name", "unit"], name="venue_space_hire_rate_unique"), models.CheckConstraint(condition=Q(amount__isnull=True) | Q(amount__gte=0), name="venue_space_hire_rate_nonnegative"), models.CheckConstraint(condition=(Q(charging_basis="QUOTE_REQUIRED", amount__isnull=True)) | (Q(charging_basis="FREE", amount=0)) | (Q(charging_basis__in=["FIXED", "STARTING_FROM"], amount__isnull=False)), name="venue_space_hire_rate_basis_shape")]


class FacilityDefinition(models.Model):
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=140, unique=True, editable=False)
    normalized_name = models.CharField(max_length=120, editable=False)
    category = models.ForeignKey(FacilityCategory, on_delete=models.PROTECT, null=True, blank=True, related_name="facilities")
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = FacilityCatalogueManager()

    class Meta:
        ordering = ["name", "id"]
        constraints = [models.CheckConstraint(condition=~Q(normalized_name=""), name="facility_definition_normalized_name_nonempty"), models.UniqueConstraint(fields=["normalized_name"], name="facility_def_norm_unique")]

    def clean(self):
        self.normalized_name = normalize_catalogue_name(self.name)
        if not self.slug:
            self.slug = backend_slug(self.name)

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = backend_slug(self.name)
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        self.is_active = False
        self.save(update_fields=["is_active", "updated_at"])


class VenueFacility(models.Model):
    venue = models.ForeignKey(Venue, on_delete=models.PROTECT, related_name="facilities")
    facility = models.ForeignKey(FacilityDefinition, on_delete=models.PROTECT, related_name="venue_assignments")
    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["venue_id", "facility_id", "id"]
        constraints = [models.UniqueConstraint(fields=["venue", "facility"], name="venue_facility_unique")]


class VenueSpaceFacility(models.Model):
    space = models.ForeignKey(VenueSpace, on_delete=models.PROTECT, related_name="facilities")
    facility = models.ForeignKey(FacilityDefinition, on_delete=models.PROTECT, related_name="space_assignments")
    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["space_id", "facility_id", "id"]
        constraints = [models.UniqueConstraint(fields=["space", "facility"], name="venue_space_facility_unique")]


class VenueContact(models.Model):
    venue = models.ForeignKey(Venue, on_delete=models.PROTECT, related_name="contacts")
    name = models.CharField(max_length=255)
    role = models.CharField(max_length=120, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=80, blank=True)
    notes = models.TextField(blank=True)
    is_primary = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["venue_id", "name", "id"]
        constraints = [
            models.UniqueConstraint(fields=["venue", "name", "email"], name="venue_contact_identity_unique"),
            models.UniqueConstraint(fields=["venue"], condition=Q(is_primary=True, is_active=True), name="venue_contact_active_primary_unique"),
        ]


class VenuePhoto(models.Model):
    venue = models.ForeignKey(Venue, on_delete=models.PROTECT, related_name="photos")
    storage_object_key = models.CharField(max_length=500)
    original_filename = models.CharField(max_length=255, blank=True)
    mime_type = models.CharField(max_length=120, blank=True)
    caption = models.TextField(blank=True)
    title = models.CharField(max_length=255, blank=True)
    alt_text = models.CharField(max_length=255, blank=True)
    file_size = models.PositiveBigIntegerField(null=True, blank=True)
    width = models.PositiveIntegerField(null=True, blank=True)
    height = models.PositiveIntegerField(null=True, blank=True)
    display_order = models.PositiveIntegerField(default=0)
    is_cover = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="venue_photos_uploaded")
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="venue_photos_updated")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["venue_id", "display_order", "id"]
        constraints = [
            models.UniqueConstraint(fields=["venue"], condition=Q(is_active=True, is_cover=True), name="venue_photo_one_active_cover_unique"),
            models.UniqueConstraint(fields=["venue", "display_order"], condition=Q(is_active=True, is_cover=False), name="venue_photo_gallery_order_unique"),
        ]

    def delete(self, *args, **kwargs):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("Venue photographs cannot be permanently deleted; use soft removal.")


class VenueSpacePhoto(models.Model):
    space = models.ForeignKey(VenueSpace, on_delete=models.PROTECT, related_name="photos")
    storage_object_key = models.CharField(max_length=500)
    original_filename = models.CharField(max_length=255, blank=True)
    mime_type = models.CharField(max_length=120, blank=True)
    caption = models.TextField(blank=True)
    title = models.CharField(max_length=255, blank=True)
    alt_text = models.CharField(max_length=255, blank=True)
    file_size = models.PositiveBigIntegerField(null=True, blank=True)
    width = models.PositiveIntegerField(null=True, blank=True)
    height = models.PositiveIntegerField(null=True, blank=True)
    display_order = models.PositiveIntegerField(default=0)
    is_cover = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="venue_space_photos_uploaded")
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="venue_space_photos_updated")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["space_id", "display_order", "id"]
        constraints = [
            models.UniqueConstraint(fields=["space"], condition=Q(is_active=True, is_cover=True), name="venue_space_photo_one_active_cover_unique"),
            models.UniqueConstraint(fields=["space", "display_order"], condition=Q(is_active=True, is_cover=False), name="venue_space_photo_gallery_order_unique"),
        ]

    def delete(self, *args, **kwargs):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("Space photographs cannot be permanently deleted; use soft removal.")


class EventSeries(models.Model):
    class GenerationMode(models.TextChoices):
        FINITE = "FINITE", "Finite"
        ROLLING = "ROLLING", "Rolling"

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    title = models.CharField(max_length=255)
    short_description = models.CharField(max_length=500, blank=True)
    description_html = models.TextField(blank=True)
    category = models.ForeignKey(EventCategory, on_delete=models.PROTECT, null=True, blank=True, related_name="series")
    tags = models.ManyToManyField(EventTag, blank=True, related_name="series")
    venue = models.ForeignKey(Venue, on_delete=models.PROTECT, null=True, blank=True, related_name="series")
    venue_space = models.ForeignKey(VenueSpace, on_delete=models.PROTECT, null=True, blank=True, related_name="series")
    location_source = models.CharField(max_length=32, choices=LOCATION_SOURCE_CHOICES, null=True, blank=True)
    location_details = models.JSONField(default=dict, blank=True, editable=False)
    venue_snapshot = models.JSONField(default=dict, blank=True)
    format = models.CharField(max_length=20, choices=Event.Format.choices, default=Event.Format.IN_PERSON)
    online_platform = models.CharField(max_length=100, blank=True)
    online_join_url = models.TextField(blank=True)
    online_access_instructions = models.TextField(blank=True)
    visibility = models.CharField(max_length=24, choices=Event.Visibility.choices, default=Event.Visibility.PUBLIC)
    timezone = models.CharField(max_length=64)
    first_start_at = models.DateTimeField()
    default_duration_minutes = models.PositiveIntegerField(default=60)
    recurrence_rule = models.TextField()
    generation_mode = models.CharField(max_length=12, choices=GenerationMode.choices, default=GenerationMode.FINITE)
    generation_until = models.DateTimeField(null=True, blank=True)
    rolling_horizon_days = models.PositiveIntegerField(default=180)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="event_series_created")
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="event_series_updated")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-first_start_at", "id"]

    def clean(self):
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, TypeError):
            raise ValidationError({"timezone": "Enter a valid IANA timezone."})
        if self.generation_mode == self.GenerationMode.FINITE and self.generation_until is None:
            raise ValidationError({"generation_until": "Finite series require an end boundary."})
        if self.generation_mode == self.GenerationMode.FINITE and self.generation_until and self.generation_until < self.first_start_at:
            raise ValidationError({"generation_until": "The finite end boundary must not precede the first occurrence."})
        if self.default_duration_minutes < 1:
            raise ValidationError({"default_duration_minutes": "Duration must be at least one minute."})
        if self.generation_mode == self.GenerationMode.ROLLING and not 1 <= self.rolling_horizon_days <= 366:
            raise ValidationError({"rolling_horizon_days": "Rolling horizons must be between 1 and 366 days."})
        if self.venue_space_id and not self.venue_id:
            raise ValidationError({"venue_space": "A space requires its parent venue."})
        if self.venue_space_id and self.venue_id and self.venue_space.venue_id != self.venue_id:
            raise ValidationError({"venue_space": "The selected space must belong to the selected venue."})
        if self.location_source == LocationSource.REUSABLE_VENUE and not self.venue_id:
            raise ValidationError({"location_source": "Reusable venue locations require a venue."})
        if self.location_source == LocationSource.ONE_OFF_STRUCTURED and not self.location_details:
            raise ValidationError({"location_details": "Structured locations require location details."})
        try:
            rule = json.loads(self.recurrence_rule)
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise ValidationError({"recurrence_rule": "Recurrence must be valid JSON."}) from exc
        if not isinstance(rule, dict) or rule.get("frequency") not in {"WEEKLY", "MONTHLY", "ANNUALLY"}:
            raise ValidationError({"recurrence_rule": "Frequency must be WEEKLY, MONTHLY or ANNUALLY."})
        interval = rule.get("interval", 1)
        if isinstance(interval, bool) or not isinstance(interval, int) or not 1 <= interval <= 52:
            raise ValidationError({"recurrence_rule": "Interval must be between 1 and 52."})
        if self.format == Event.Format.ONLINE and not (self.online_join_url or self.online_access_instructions):
            raise ValidationError({"online_join_url": "Online series require joining information."})


class EventSeriesRecovery(models.Model):
    class Status(models.TextChoices):
        REQUIRED = "REQUIRED", "Recovery required"
        RESOLVED = "RESOLVED", "Resolved"

    series = models.OneToOneField(EventSeries, on_delete=models.CASCADE, related_name="recovery_state")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.REQUIRED)
    reason_code = models.CharField(max_length=80)
    source_revision = models.CharField(max_length=128, blank=True)
    last_preview_revision = models.CharField(max_length=128, blank=True)
    detected_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="event_series_recoveries_resolved")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=["status", "updated_at"], name="series_recovery_status_idx")]


class EventSeriesExcludedOccurrence(models.Model):
    series = models.ForeignKey(EventSeries, on_delete=models.CASCADE, related_name="excluded_occurrences")
    occurrence_key = models.CharField(max_length=160)
    reason = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["series", "occurrence_key"], name="event_series_excluded_occurrence_unique")]


class EventMedia(models.Model):
    class Purpose(models.TextChoices):
        COVER = "COVER", "Cover"
        GALLERY = "GALLERY", "Gallery"
        RESOURCE = "RESOURCE", "Resource"

    class Kind(models.TextChoices):
        IMAGE = "IMAGE", "Image"
        VIDEO = "VIDEO", "Video"
        DOCUMENT = "DOCUMENT", "Document"

    class SourceType(models.TextChoices):
        UPLOAD = "UPLOAD", "Upload"
        EXTERNAL = "EXTERNAL", "External"

    class AccessMode(models.TextChoices):
        PUBLIC = "PUBLIC", "Public"
        MEMBERS_ONLY = "MEMBERS_ONLY", "Members only"
        REGISTERED_ATTENDEES = "REGISTERED_ATTENDEES", "Registered attendees"
        INVITATION_ONLY = "INVITATION_ONLY", "Invitation only"
        STAFF_ONLY = "STAFF_ONLY", "Staff only"

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    event = models.ForeignKey(Event, on_delete=models.CASCADE, null=True, blank=True, related_name="media")
    series = models.ForeignKey(EventSeries, on_delete=models.CASCADE, null=True, blank=True, related_name="media")
    source_media = models.ForeignKey("self", on_delete=models.PROTECT, null=True, blank=True, related_name="occurrence_copies")
    purpose = models.CharField(max_length=12, choices=Purpose.choices)
    media_kind = models.CharField(max_length=12, choices=Kind.choices)
    source_type = models.CharField(max_length=12, choices=SourceType.choices)
    storage_object_key = models.CharField(max_length=500, blank=True)
    external_provider = models.CharField(max_length=20, blank=True)
    external_video_id = models.CharField(max_length=255, blank=True)
    external_url = models.URLField(max_length=500, blank=True)
    original_filename = models.CharField(max_length=255, blank=True)
    mime_type = models.CharField(max_length=120, blank=True)
    file_size = models.PositiveBigIntegerField(null=True, blank=True)
    checksum = models.CharField(max_length=128, blank=True)
    title = models.CharField(max_length=255, blank=True)
    caption = models.TextField(blank=True)
    alt_text = models.CharField(max_length=255, blank=True)
    thumbnail_object_key = models.CharField(max_length=500, blank=True)
    duration_seconds = models.PositiveIntegerField(null=True, blank=True)
    width = models.PositiveIntegerField(null=True, blank=True)
    height = models.PositiveIntegerField(null=True, blank=True)
    display_order = models.PositiveIntegerField(default=0)
    revision = models.PositiveBigIntegerField(default=1, editable=False)
    access_mode = models.CharField(max_length=24, choices=AccessMode.choices, default=AccessMode.STAFF_ONLY)
    is_active = models.BooleanField(default=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="event_media_uploaded")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["display_order", "id"]
        constraints = [
            models.CheckConstraint(condition=Q(event__isnull=False, series__isnull=True) | Q(event__isnull=True, series__isnull=False), name="event_media_one_owner"),
            models.CheckConstraint(condition=Q(purpose="COVER", media_kind="IMAGE", source_type="UPLOAD") | ~Q(purpose="COVER"), name="event_media_cover_shape"),
            models.CheckConstraint(condition=Q(source_type="UPLOAD", storage_object_key__gt="") | Q(source_type="EXTERNAL", external_provider__gt="", external_video_id__gt=""), name="event_media_source_shape"),
            models.UniqueConstraint(fields=["event", "purpose"], condition=Q(purpose="COVER", is_active=True), name="event_one_active_cover"),
            models.UniqueConstraint(fields=["series", "purpose"], condition=Q(purpose="COVER", is_active=True), name="series_one_active_cover"),
            models.CheckConstraint(condition=Q(revision__gt=0), name="event_media_revision_positive"),
        ]

    def clean(self):
        if self.purpose == self.Purpose.COVER and (self.media_kind != self.Kind.IMAGE or self.source_type != self.SourceType.UPLOAD):
            raise ValidationError({"purpose": "A cover must be an uploaded image."})
        if self.source_type == self.SourceType.EXTERNAL:
            if self.media_kind != self.Kind.VIDEO or self.external_provider not in {"YOUTUBE", "VIMEO"} or not self.external_video_id:
                raise ValidationError({"external_provider": "External media must be a YouTube or Vimeo video reference."})
        elif not self.storage_object_key:
            raise ValidationError({"storage_object_key": "Uploaded media requires a storage object."})


class EventDeletionEvidence(models.Model):
    event_public_id = models.UUIDField(unique=True)
    event_name = models.CharField(max_length=255)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    confirmation_text = models.CharField(max_length=80)
    eligibility = models.JSONField(default=dict)
    deleted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-deleted_at", "id"]


class EventPublicationSchedule(models.Model):
    class Action(models.TextChoices):
        PUBLISH = "PUBLISH", "Publish"
        UNPUBLISH = "UNPUBLISH", "Unpublish"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        PROCESSING = "PROCESSING", "Processing"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"
        FAILED = "FAILED", "Failed"

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="publication_schedules")
    action = models.CharField(max_length=12, choices=Action.choices)
    execute_at = models.DateTimeField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    idempotency_key = models.CharField(max_length=160, unique=True)
    attempts = models.PositiveIntegerField(default=0)
    processed_at = models.DateTimeField(null=True, blank=True)
    last_error_code = models.CharField(max_length=80, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=["status", "execute_at"], name="event_schedule_due_idx")]


class Speaker(models.Model):
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    first_name = models.CharField(max_length=150)
    last_name = models.CharField(max_length=150)
    professional_headline = models.CharField(max_length=255, blank=True)
    job_title = models.CharField(max_length=255, blank=True)
    company_or_organisation = models.CharField(max_length=255, blank=True)
    industry = models.ForeignKey(
        "professional_profiles.Industry",
        on_delete=models.PROTECT,
        related_name="speakers",
        null=True,
        blank=True,
    )
    areas_of_expertise = models.ManyToManyField(
        "skills.Skill",
        through="events.SpeakerSkill",
        related_name="speakers",
        blank=True,
    )
    biography = models.TextField(blank=True)
    linkedin_url = models.URLField(max_length=500, blank=True, validators=[URLValidator(schemes=["http", "https"])])
    website_url = models.URLField(max_length=500, blank=True, validators=[URLValidator(schemes=["http", "https"])])
    is_archived = models.BooleanField(default=False)
    privacy_restricted = models.BooleanField(default=False)
    consumer_visibility_enabled = models.BooleanField(default=False)
    revision = models.PositiveBigIntegerField(default=1, editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="speakers_created",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="speakers_updated",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    objects = NonDeletingManager()

    class Meta:
        ordering = ["last_name", "first_name", "id"]
        indexes = [
            models.Index(fields=["is_archived", "last_name", "first_name", "id"], name="speaker_active_name_idx"),
            models.Index(fields=["privacy_restricted", "is_archived", "id"], name="speaker_privacy_idx"),
        ]

    def clean(self):
        errors = {}
        if not self.first_name or not self.first_name.strip():
            errors["first_name"] = "First name is required."
        if not self.last_name or not self.last_name.strip():
            errors["last_name"] = "Last name is required."
        if errors:
            raise ValidationError(errors)

    def delete(self, *args, **kwargs):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("Permanent deletion is prohibited for this resource.")

    def __str__(self):
        return f"{self.first_name} {self.last_name}".strip()


class SpeakerSkill(models.Model):
    speaker = models.ForeignKey(Speaker, on_delete=models.CASCADE, related_name="speaker_skills")
    skill = models.ForeignKey("skills.Skill", on_delete=models.PROTECT, related_name="speaker_skill_links")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["skill__name", "skill_id"]
        constraints = [
            models.UniqueConstraint(fields=["speaker", "skill"], name="speaker_skill_unique"),
        ]


class SpeakerPhoto(models.Model):
    speaker = models.OneToOneField(Speaker, on_delete=models.PROTECT, related_name="photo")
    storage_namespace = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    storage_object_key = models.CharField(max_length=500, unique=True)
    original_filename = models.CharField(max_length=255, blank=True)
    mime_type = models.CharField(max_length=120, blank=True)
    file_size = models.PositiveBigIntegerField(null=True, blank=True)
    width = models.PositiveIntegerField(null=True, blank=True)
    height = models.PositiveIntegerField(null=True, blank=True)
    revision = models.PositiveBigIntegerField(default=1, editable=False)
    is_active = models.BooleanField(default=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="speaker_photos_uploaded")
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="speaker_photos_updated")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["speaker_id"]

    def delete(self, *args, **kwargs):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("Speaker photographs must be removed through the Speaker photo service.")


class SpeakerAssignmentRole(models.TextChoices):
    SPEAKER = "SPEAKER", "Speaker"
    KEYNOTE_SPEAKER = "KEYNOTE_SPEAKER", "Keynote Speaker"
    GUEST_SPEAKER = "GUEST_SPEAKER", "Guest Speaker"
    PANELLIST = "PANELLIST", "Panellist"
    MODERATOR = "MODERATOR", "Moderator"
    HOST = "HOST", "Host"
    MC = "MC", "MC"
    FACILITATOR = "FACILITATOR", "Facilitator"
    WORKSHOP_LEADER = "WORKSHOP_LEADER", "Workshop Leader"
    INTERVIEWER = "INTERVIEWER", "Interviewer"
    INTERVIEWEE = "INTERVIEWEE", "Interviewee"


class EventSpeaker(models.Model):
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name="speaker_assignments")
    speaker = models.ForeignKey(Speaker, on_delete=models.PROTECT, related_name="event_assignments")
    primary_role = models.CharField(max_length=24, choices=SpeakerAssignmentRole.choices, default=SpeakerAssignmentRole.SPEAKER)
    removed_at = models.DateTimeField(null=True, blank=True)
    removed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="event_speaker_assignments_removed")
    revision = models.PositiveBigIntegerField(default=1, editable=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="event_speaker_assignments_created")
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="event_speaker_assignments_updated")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["primary_role", "speaker__last_name", "speaker__first_name", "speaker_id", "id"]
        constraints = [
            models.UniqueConstraint(fields=["event", "speaker"], name="event_speaker_event_speaker_unique"),
        ]
        indexes = [
            models.Index(fields=["event", "removed_at", "primary_role", "speaker"], name="event_speaker_active_idx"),
            models.Index(fields=["speaker", "removed_at", "event"], name="event_speaker_history_idx"),
        ]


class EventSeriesSpeaker(models.Model):
    series = models.ForeignKey(EventSeries, on_delete=models.PROTECT, related_name="speaker_assignments")
    speaker = models.ForeignKey(Speaker, on_delete=models.PROTECT, related_name="series_assignments")
    primary_role = models.CharField(max_length=24, choices=SpeakerAssignmentRole.choices, default=SpeakerAssignmentRole.SPEAKER)
    removed_at = models.DateTimeField(null=True, blank=True)
    removed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="series_speaker_assignments_removed")
    revision = models.PositiveBigIntegerField(default=1, editable=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="series_speaker_assignments_created")
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="series_speaker_assignments_updated")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["primary_role", "speaker__last_name", "speaker__first_name", "speaker_id", "id"]
        constraints = [
            models.UniqueConstraint(fields=["series", "speaker"], name="event_series_speaker_unique"),
        ]
        indexes = [
            models.Index(fields=["series", "removed_at", "primary_role", "speaker"], name="series_speaker_active_idx"),
            models.Index(fields=["speaker", "removed_at", "series"], name="series_speaker_history_idx"),
        ]
