import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxLengthValidator
from django.db import models
from django.utils import timezone

from people.models import Person

from community.photos import community_profile_photo_upload_to


def validate_non_empty_text(value):
    if not value or not value.strip():
        raise ValidationError("This field cannot be empty.")


class JoinSubmissionReceipt(models.Model):
    class Status(models.TextChoices):
        ACCEPTED = "ACCEPTED", "Accepted"

    key_hash = models.CharField(max_length=64, unique=True)
    request_digest = models.CharField(max_length=64)
    status = models.CharField(max_length=20, choices=Status.choices)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]


class CommunityProfile(models.Model):
    """Community-owned presentation and onboarding state for a Person."""

    person = models.OneToOneField(
        Person,
        on_delete=models.PROTECT,
        related_name="community_profile",
    )
    asset_namespace_id = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False,
    )
    directory_id = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False,
    )
    directory_visible = models.BooleanField(default=True)
    attendance_visible = models.BooleanField(default=False)
    email_visible = models.BooleanField(default=False)
    mobile_visible = models.BooleanField(default=False)
    bio = models.TextField(
        blank=True,
        max_length=400,
        validators=[MaxLengthValidator(400)],
    )
    photo = models.ImageField(
        upload_to=community_profile_photo_upload_to,
        blank=True,
        null=True,
        max_length=500,
    )
    person_preexisted_community = models.BooleanField(default=False, editable=False)
    review_acknowledged_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def review_required(self):
        return self.person_preexisted_community and self.review_acknowledged_at is None

    def __str__(self):
        return f"Community profile for {self.person}"


class CommunityAttendanceVisibilityRestriction(models.Model):
    """CRM-admin visibility suppression for one Person globally or per Event."""

    person = models.ForeignKey(
        Person,
        on_delete=models.PROTECT,
        related_name="attendance_visibility_restrictions",
    )
    event = models.ForeignKey(
        "events.Event",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="attendance_visibility_restrictions",
    )
    reason = models.TextField(max_length=1000, validators=[validate_non_empty_text])
    imposed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="attendance_restrictions_imposed",
    )
    imposed_at = models.DateTimeField(default=timezone.now)
    removed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="attendance_restrictions_removed",
    )
    removed_at = models.DateTimeField(null=True, blank=True)
    removal_reason = models.TextField(max_length=1000, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(reason=""),
                name="attn_restrict_reason_required",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(removed_at__isnull=True, removed_by__isnull=True, removal_reason="")
                    | models.Q(removed_at__isnull=False)
                ),
                name="attn_restrict_removal_consistent",
            ),
            models.UniqueConstraint(
                fields=["person", "event"],
                condition=models.Q(removed_at__isnull=True, event__isnull=False),
                name="attn_restrict_event_active_unique",
            ),
            models.UniqueConstraint(
                fields=["person"],
                condition=models.Q(removed_at__isnull=True, event__isnull=True),
                name="attn_restrict_global_active_unique",
            ),
        ]
        indexes = [
            models.Index(fields=["person", "removed_at"], name="attn_restrict_person_idx"),
            models.Index(fields=["event", "removed_at"], name="attn_restrict_event_idx"),
        ]

    @property
    def is_active(self):
        return self.removed_at is None

    def clean(self):
        super().clean()
        if not self.reason or not self.reason.strip():
            raise ValidationError({"reason": "A non-empty restriction reason is required."})
        if self.removed_at is None:
            if self.removed_by_id is not None or self.removal_reason:
                raise ValidationError({"removed_at": "Removal metadata requires a removal timestamp."})
        elif not self.removal_reason or not self.removal_reason.strip():
            raise ValidationError({"removal_reason": "A non-empty removal reason is required."})

    def __str__(self):
        scope = f"Event {self.event_id}" if self.event_id else "global"
        return f"Attendance visibility restriction for Person {self.person_id} ({scope})"


class CommunityConnection(models.Model):
    """A mutual Community relationship between one unordered Person pair."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        ACCEPTED = "ACCEPTED", "Accepted"
        DECLINED = "DECLINED", "Declined"
        DISCONNECTED = "DISCONNECTED", "Disconnected"

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    person_low = models.ForeignKey(
        Person,
        on_delete=models.PROTECT,
        related_name="community_connections_low",
    )
    person_high = models.ForeignKey(
        Person,
        on_delete=models.PROTECT,
        related_name="community_connections_high",
    )
    requester = models.ForeignKey(
        Person,
        on_delete=models.PROTECT,
        related_name="community_connection_requests",
    )
    status = models.CharField(max_length=20, choices=Status.choices)
    requested_at = models.DateTimeField(default=timezone.now)
    accepted_at = models.DateTimeField(null=True, blank=True)
    declined_at = models.DateTimeField(null=True, blank=True)
    disconnected_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["person_low", "person_high"],
                name="community_connection_pair_unique",
            ),
            models.CheckConstraint(
                condition=models.Q(person_low__lt=models.F("person_high")),
                name="community_connection_pair_canonical",
            ),
            models.CheckConstraint(
                condition=~models.Q(person_low=models.F("person_high")),
                name="community_connection_no_self_pair",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(requester=models.F("person_low"))
                    | models.Q(requester=models.F("person_high"))
                ),
                name="community_connection_requester_in_pair",
            ),
        ]
        indexes = [
            models.Index(fields=["person_low", "status"], name="community_conn_low_status_idx"),
            models.Index(fields=["person_high", "status"], name="community_conn_high_status_idx"),
            models.Index(fields=["requester", "status"], name="community_conn_req_status_idx"),
        ]

    @property
    def recipient(self):
        """Return the participant other than the persisted requester."""
        return self.person_high if self.requester_id == self.person_low_id else self.person_low

    def __str__(self):
        return f"Community connection {self.public_id} ({self.status})"


class CommunityPost(models.Model):
    """A text-first, member-authored Community publication."""

    class Purpose(models.TextChoices):
        ASK = "ASK", "Ask"
        OFFER = "OFFER", "Offer"
        OPPORTUNITY = "OPPORTUNITY", "Opportunity"
        UPDATE = "UPDATE", "Update"

    class Audience(models.TextChoices):
        ELEVATE_COMMUNITY = "ELEVATE_COMMUNITY", "Elevate Community"
        CONNECTIONS = "CONNECTIONS", "Connections"

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        AUTHOR_DELETED = "AUTHOR_DELETED", "Author deleted"
        MODERATOR_REMOVED = "MODERATOR_REMOVED", "Moderator removed"

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    author = models.ForeignKey(
        Person,
        on_delete=models.PROTECT,
        related_name="community_posts",
    )
    purpose = models.CharField(max_length=20, choices=Purpose.choices)
    headline = models.CharField(
        max_length=120,
        validators=[validate_non_empty_text, MaxLengthValidator(120)],
    )
    body = models.TextField(
        max_length=2000,
        validators=[validate_non_empty_text, MaxLengthValidator(2000)],
    )
    audience = models.CharField(max_length=20, choices=Audience.choices)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    edited_at = models.DateTimeField(null=True, blank=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    removed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["status", "-created_at", "-id"], name="cpost_status_created_idx"),
            models.Index(fields=["purpose", "status", "-created_at", "-id"], name="cpost_purpose_idx"),
            models.Index(fields=["audience", "status", "-created_at", "-id"], name="cpost_audience_idx"),
            models.Index(fields=["author", "status", "-created_at", "-id"], name="cpost_author_idx"),
        ]

    def clean(self):
        errors = {}
        if self.author_id and getattr(self.author, "record_type", None) != Person.RecordType.BUSINESS:
            errors["author"] = "Community posts must be authored by a BUSINESS Person."
        if isinstance(self.headline, str) and not self.headline.strip():
            errors["headline"] = "Headline cannot be empty."
        if isinstance(self.body, str) and not self.body.strip():
            errors["body"] = "Body cannot be empty."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"Community post {self.public_id}"


class CommunityPostIdempotencyReceipt(models.Model):
    """Bounded replay record for an authenticated Community post creation."""

    author = models.ForeignKey(
        Person,
        on_delete=models.PROTECT,
        related_name="community_post_idempotency_receipts",
    )
    key_hash = models.CharField(max_length=64)
    request_digest = models.CharField(max_length=64)
    post = models.OneToOneField(
        CommunityPost,
        on_delete=models.PROTECT,
        related_name="idempotency_receipt",
    )
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["author", "key_hash"],
                name="community_post_idempotency_unique",
            ),
        ]
        indexes = [
            models.Index(fields=["author", "expires_at"], name="cpost_receipt_expiry_idx"),
        ]


class CommunityPostReply(models.Model):
    """A flat conversational reply belonging to one Community post."""

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        AUTHOR_DELETED = "AUTHOR_DELETED", "Author deleted"
        MODERATOR_REMOVED = "MODERATOR_REMOVED", "Moderator removed"

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    post = models.ForeignKey(
        CommunityPost,
        on_delete=models.PROTECT,
        related_name="replies",
    )
    author = models.ForeignKey(
        Person,
        on_delete=models.PROTECT,
        related_name="community_post_replies",
    )
    reply_to = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="child_replies",
    )
    body = models.TextField(
        max_length=1000,
        validators=[validate_non_empty_text, MaxLengthValidator(1000)],
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    edited_at = models.DateTimeField(null=True, blank=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    removed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["created_at", "id"]
        indexes = [
            models.Index(fields=["post", "status", "created_at", "id"], name="cpreply_post_status_idx"),
            models.Index(fields=["author", "status", "created_at", "id"], name="cpreply_author_status_idx"),
        ]

    def clean(self):
        errors = {}
        if self.author_id and getattr(self.author, "record_type", None) != Person.RecordType.BUSINESS:
            errors["author"] = "Community replies must be authored by a BUSINESS Person."
        if self.post_id and self.reply_to_id:
            if self.reply_to.post_id != self.post_id:
                errors["reply_to"] = "The reply target must belong to the same post."
            elif self._state.adding and self.reply_to.status != self.Status.ACTIVE:
                errors["reply_to"] = "The reply target is no longer available."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"Community reply {self.public_id}"


class CommunityPostReplyIdempotencyReceipt(models.Model):
    """Bounded replay record for one member's reply creation on one post."""

    author = models.ForeignKey(
        Person,
        on_delete=models.PROTECT,
        related_name="community_post_reply_idempotency_receipts",
    )
    post = models.ForeignKey(
        CommunityPost,
        on_delete=models.PROTECT,
        related_name="reply_idempotency_receipts",
    )
    key_hash = models.CharField(max_length=64)
    request_digest = models.CharField(max_length=64)
    reply = models.OneToOneField(
        CommunityPostReply,
        on_delete=models.PROTECT,
        related_name="idempotency_receipt",
    )
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["author", "post", "key_hash"],
                name="community_reply_idempotency_unique",
            ),
        ]
        indexes = [
            models.Index(fields=["author", "post", "expires_at"], name="cpreply_receipt_expiry_idx"),
        ]


class CommunityContentReport(models.Model):
    class Reason(models.TextChoices):
        OFF_TOPIC = "OFF_TOPIC", "Off topic"
        SPAM_OR_EXCESSIVE_PROMOTION = "SPAM_OR_EXCESSIVE_PROMOTION", "Spam or excessive promotion"
        INAPPROPRIATE_OR_ABUSIVE = "INAPPROPRIATE_OR_ABUSIVE", "Inappropriate or abusive"
        MISLEADING_OR_SUSPICIOUS = "MISLEADING_OR_SUSPICIOUS", "Misleading or suspicious"
        OTHER = "OTHER", "Other"

    class Status(models.TextChoices):
        OPEN = "OPEN", "Open"
        DISMISSED = "DISMISSED", "Dismissed"
        RESOLVED = "RESOLVED", "Resolved"

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    reporter = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="community_content_reports")
    post = models.ForeignKey(CommunityPost, null=True, blank=True, on_delete=models.PROTECT, related_name="content_reports")
    reply = models.ForeignKey(CommunityPostReply, null=True, blank=True, on_delete=models.PROTECT, related_name="content_reports")
    reason = models.CharField(max_length=40, choices=Reason.choices)
    details = models.TextField(max_length=1000, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.OPEN)
    moderator = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="community_moderated_reports")
    resolution = models.TextField(max_length=1000, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=(models.Q(post__isnull=False, reply__isnull=True) | models.Q(post__isnull=True, reply__isnull=False)),
                name="community_report_exactly_one_target",
            ),
            models.UniqueConstraint(fields=["reporter", "post"], condition=models.Q(status="OPEN", post__isnull=False), name="community_report_open_post_unique"),
            models.UniqueConstraint(fields=["reporter", "reply"], condition=models.Q(status="OPEN", reply__isnull=False), name="community_report_open_reply_unique"),
        ]
        indexes = [models.Index(fields=["status", "created_at"], name="comm_report_status_created")]

    def clean(self):
        if bool(self.post_id) == bool(self.reply_id):
            raise ValidationError("A report must target exactly one piece of content.")

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


class CommunityModerationAction(models.Model):
    class Action(models.TextChoices):
        DISMISSED = "DISMISSED", "Report dismissed"
        CONTENT_REMOVED = "CONTENT_REMOVED", "Content removed"
        CONTENT_RESTORED = "CONTENT_RESTORED", "Content restored"

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    action = models.CharField(max_length=30, choices=Action.choices)
    moderator = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="community_moderation_actions")
    report = models.ForeignKey(CommunityContentReport, null=True, blank=True, on_delete=models.SET_NULL, related_name="moderation_actions")
    post = models.ForeignKey(CommunityPost, null=True, blank=True, on_delete=models.PROTECT, related_name="moderation_actions")
    reply = models.ForeignKey(CommunityPostReply, null=True, blank=True, on_delete=models.PROTECT, related_name="moderation_actions")
    resolution = models.TextField(max_length=1000, blank=True)
    occurred_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-occurred_at", "-id"]
        constraints = [models.CheckConstraint(condition=(models.Q(post__isnull=False, reply__isnull=True) | models.Q(post__isnull=True, reply__isnull=False)), name="community_moderation_action_exactly_one_target")]

    def clean(self):
        if bool(self.post_id) == bool(self.reply_id):
            raise ValidationError("A moderation action must target exactly one piece of content.")

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


class CommunityAccountInvitation(models.Model):
    """Single Community account-activation lifecycle for one Person."""

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    person = models.ForeignKey(
        Person,
        on_delete=models.PROTECT,
        related_name="community_account_invitations",
    )
    intended_email = models.EmailField()
    token_hash = models.CharField(max_length=64, blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    superseded_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["token_hash"], name="community_invite_token_idx"),
            models.Index(fields=["person", "expires_at", "used_at", "revoked_at", "superseded_at"], name="community_invite_state_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["person"],
                condition=models.Q(used_at__isnull=True, revoked_at__isnull=True, superseded_at__isnull=True),
                name="community_one_current_invitation",
            ),
        ]

    @property
    def is_current(self):
        return self.used_at is None and self.revoked_at is None and self.superseded_at is None

    @property
    def is_usable(self):
        return (
            self.is_current
            and self.token_hash is not None
            and self.expires_at > timezone.now()
        )

    def __str__(self):
        return f"Community activation for Person {self.person_id} ({self.intended_email})"


class CommunityEmailChangeRequest(models.Model):
    """Pending, request-only lifecycle for a member email change."""

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    person = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="community_email_change_requests")
    user = models.ForeignKey("accounts.User", on_delete=models.PROTECT, related_name="community_email_change_requests")
    previous_email = models.EmailField()
    requested_email = models.EmailField()
    token_hash = models.CharField(max_length=64, blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    superseded_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["token_hash"], name="comm_email_change_token_idx"),
            models.Index(fields=["person", "expires_at", "used_at", "revoked_at", "superseded_at"], name="comm_email_change_state_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["person"],
                condition=models.Q(used_at__isnull=True, revoked_at__isnull=True, superseded_at__isnull=True),
                name="community_one_current_email_change",
            ),
        ]

    @property
    def is_current(self):
        return self.used_at is None and self.revoked_at is None and self.superseded_at is None

    @property
    def is_usable(self):
        return self.is_current and self.token_hash is not None and self.expires_at > timezone.now()

    def __str__(self):
        return f"Community email change {self.public_id} for Person {self.person_id}"
