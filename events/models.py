import json
import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from people.models import Person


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
    venue_snapshot = models.JSONField(default=dict, blank=True)
    online_platform = models.CharField(max_length=100, blank=True)
    online_join_url = models.TextField(blank=True)
    online_access_instructions = models.TextField(blank=True)
    visibility = models.CharField(max_length=24, choices=Visibility.choices, default=Visibility.PUBLIC)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.SCHEDULED)
    publication_status = models.CharField(max_length=20, choices=PublicationStatus.choices, default=PublicationStatus.UNPUBLISHED)
    first_published_at = models.DateTimeField(null=True, blank=True, editable=False)
    publication_at = models.DateTimeField(null=True, blank=True)
    is_archived = models.BooleanField(default=False)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancellation_reason = models.TextField(blank=True)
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
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, TypeError):
            raise ValidationError({"timezone": "Enter a valid IANA timezone."})
        if self.format == self.Format.ONLINE and not (self.online_join_url or self.online_access_instructions):
            raise ValidationError({"online_join_url": "Online events require joining information."})
        if self.status == self.Status.CANCELLED and not self.cancellation_reason.strip():
            raise ValidationError({"cancellation_reason": "Cancellation reason is required."})

    def __str__(self):
        return self.name


class EventParticipation(models.Model):
    class Status(models.TextChoices):
        REGISTERED = "REGISTERED", "Registered"
        ATTENDED = "ATTENDED", "Attended"
        CANCELLED = "CANCELLED", "Cancelled"

    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name="participations")
    person = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="event_participations")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.REGISTERED)
    ticket_quantity = models.PositiveIntegerField(null=True, blank=True)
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
        ]

    def __str__(self):
        return f"{self.person} at {self.event}"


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


class EventCategory(models.Model):
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=140, unique=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name", "id"]


class EventTag(models.Model):
    name = models.CharField(max_length=80)
    slug = models.SlugField(max_length=100, unique=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name", "id"]


class Venue(models.Model):
    name = models.CharField(max_length=255)
    address_line_1 = models.CharField(max_length=255, blank=True)
    address_line_2 = models.CharField(max_length=255, blank=True)
    town = models.CharField(max_length=120, blank=True)
    postcode = models.CharField(max_length=40, blank=True)
    country_code = models.CharField(max_length=2, blank=True)
    directions = models.TextField(blank=True)
    accessibility_information = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="venues_created")
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="venues_updated")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name", "id"]

    def snapshot(self):
        return {field: getattr(self, field) for field in ("name", "address_line_1", "address_line_2", "town", "postcode", "country_code", "directions", "accessibility_information")}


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
