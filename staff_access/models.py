from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
import uuid


ROLE_DEFAULT_PROPOSAL_OPERATIONS = ("ROLE_DEFAULT_ENABLE", "ROLE_DEFAULT_DISABLE")
INDIVIDUAL_PROPOSAL_OPERATIONS = (
    "INDIVIDUAL_GRANT",
    "INDIVIDUAL_RESTORE",
    "INDIVIDUAL_SUSPEND",
    "INDIVIDUAL_REVOKE",
    "INDIVIDUAL_RESTRICT",
    "INDIVIDUAL_UNRESTRICT",
)
TERMINAL_PROPOSAL_STATUSES = (
    "APPROVED",
    "REJECTED",
    "CANCELLED",
    "EXPIRED",
    "INVALIDATED",
)
CAPABILITY_POLICY_STATE_KEY = "capability-governance"


class StaffRole(models.Model):
    CRM_ROLE_FAMILY = "CRM"
    CRM_ADMIN = "CRM_ADMIN"
    CRM_MANAGER = "CRM_MANAGER"
    CRM_VIEWER = "CRM_VIEWER"

    CANONICAL_ROLES = (
        (CRM_ADMIN, "CRM Administrator"),
        (CRM_MANAGER, "CRM Manager"),
        (CRM_VIEWER, "CRM Viewer"),
    )

    code = models.CharField(max_length=100, unique=True)
    name = models.CharField(max_length=255)
    family = models.CharField(max_length=100, null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["code"]

    @classmethod
    def canonical_codes(cls):
        return {code for code, _name in cls.CANONICAL_ROLES}

    def __str__(self):
        return f"{self.code} ({self.name})"

    def save(self, *args, **kwargs):
        if self.pk and self.code == self.CRM_ADMIN and not self.is_active:
            from staff_access.services import ensure_staff_role_can_be_deactivated

            ensure_staff_role_can_be_deactivated(self)
        super().save(*args, **kwargs)

    def deactivate(self, *, actor_user=None, request=None):
        from staff_access.services import deactivate_staff_role

        return deactivate_staff_role(self, actor_user=actor_user, request=request)


class StaffRoleAssignmentQuerySet(models.QuerySet):
    def active(self):
        return self.filter(is_active=True, revoked_at__isnull=True, role__is_active=True)


class StaffRoleAssignmentManager(models.Manager):
    def get_queryset(self):
        return StaffRoleAssignmentQuerySet(self.model, using=self._db)

    def active(self):
        return self.get_queryset().active()

    def assign_role(self, *, user, role, assigned_by=None, audit=True, return_details=False):
        from staff_access.services import assign_staff_role

        return assign_staff_role(
            user=user,
            role=role,
            assigned_by=assigned_by,
            audit=audit,
            return_details=return_details,
        )


class StaffRoleAssignment(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="staff_role_assignments",
    )
    role = models.ForeignKey(
        StaffRole,
        on_delete=models.PROTECT,
        related_name="assignments",
    )
    role_family = models.CharField(max_length=100, null=True, blank=True)
    is_active = models.BooleanField(default=True)
    assigned_at = models.DateTimeField(default=timezone.now)
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="staff_role_assignments_created",
        null=True,
        blank=True,
    )
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="staff_role_assignments_revoked",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = StaffRoleAssignmentManager()

    def clean(self):
        if self.user_id and self.user.person.record_type == "COMMUNITY":
            raise ValidationError({"user": "Community Users cannot receive CRM roles."})
        role_family = self.role.family if self.role_id and self.role else None
        if self.role_family is None and role_family is not None:
            self.role_family = role_family
        elif role_family != self.role_family:
            raise ValidationError({"role_family": "Role-family metadata must match the assigned role."})

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    class Meta:
        ordering = ["user_id", "role__code", "id"]
        constraints = [
            models.UniqueConstraint(fields=["user", "role"], name="staff_access_user_role_unique"),
            models.UniqueConstraint(
                fields=["user", "role_family"],
                condition=models.Q(
                    is_active=True,
                    revoked_at__isnull=True,
                    role_family__isnull=False,
                ),
                name="staff_access_one_active_role_family",
            ),
        ]

    def __str__(self):
        return f"{self.user.email} -> {self.role.code}"

    def revoke(self, *, revoked_by=None, revoked_at=None, request=None):
        from staff_access.services import revoke_staff_role_assignments

        revoked_assignments = revoke_staff_role_assignments(
            assignments=[self],
            revoked_by=revoked_by,
            revoked_at=revoked_at,
            request=request,
        )
        if revoked_assignments:
            self.refresh_from_db()
        return self

    def _revoke_unchecked(self, *, revoked_by=None, revoked_at=None):
        self.is_active = False
        self.revoked_at = revoked_at or timezone.now()
        self.revoked_by = revoked_by
        self.save(update_fields=["is_active", "revoked_at", "revoked_by", "updated_at"])
        return self

    def reactivate(self, *, assigned_by=None):
        from staff_access.services import assign_staff_role

        return assign_staff_role(
            user=self.user,
            role=self.role,
            assigned_by=assigned_by,
            audit=True,
        )

    def _reactivate_unchecked(self, *, assigned_by=None):
        self.is_active = True
        self.revoked_at = None
        self.revoked_by = None
        self.save(update_fields=["is_active", "revoked_at", "revoked_by", "updated_at"])
        return self


class CapabilityDefinition(models.Model):
    PERSON_CONTACT_READ = "PERSON_CONTACT_READ"
    PERSON_DEMOGRAPHIC_READ = "PERSON_DEMOGRAPHIC_READ"
    PERSON_EXPORT = "PERSON_EXPORT"
    PERSON_RESTRICTED_ACCESS = "PERSON_RESTRICTED_ACCESS"
    PRIVACY_AUDIT_READ = "PRIVACY_AUDIT_READ"
    SPEAKER_PRIVACY_MANAGE = "SPEAKER_PRIVACY_MANAGE"
    LEGAL_HOLD_ADMIN = "LEGAL_HOLD_ADMIN"
    STAFF_CAPABILITY_ADMIN = "STAFF_CAPABILITY_ADMIN"
    EVENTS_READ = "EVENTS_READ"
    EVENTS_CREATE = "EVENTS_CREATE"
    EVENTS_EDIT = "EVENTS_EDIT"
    EVENTS_SERIES_MANAGE = "EVENTS_SERIES_MANAGE"
    EVENTS_MEDIA_MANAGE = "EVENTS_MEDIA_MANAGE"
    EVENTS_CONSUMER_CONTENT_MANAGE = "EVENTS_CONSUMER_CONTENT_MANAGE"
    EVENTS_VENUE_MANAGE = "EVENTS_VENUE_MANAGE"
    EVENTS_VENUE_OPERATIONS_READ = "EVENTS_VENUE_OPERATIONS_READ"
    EVENTS_VENUE_OPERATIONS_MANAGE = "EVENTS_VENUE_OPERATIONS_MANAGE"
    EVENTS_VENUE_CONTACT_READ = "EVENTS_VENUE_CONTACT_READ"
    EVENTS_VENUE_CONTACT_MANAGE = "EVENTS_VENUE_CONTACT_MANAGE"
    EVENTS_LOCATION_RESTRICTED_READ = "EVENTS_LOCATION_RESTRICTED_READ"
    EVENTS_LOCATION_RESTRICTED_MANAGE = "EVENTS_LOCATION_RESTRICTED_MANAGE"
    EVENTS_LOCATION_SNAPSHOT_REFRESH = "EVENTS_LOCATION_SNAPSHOT_REFRESH"
    EVENTS_VENUE_ARCHIVE = "EVENTS_VENUE_ARCHIVE"
    EVENTS_VENUE_RESTORE = "EVENTS_VENUE_RESTORE"
    EVENTS_ONLINE_ACCESS_READ = "EVENTS_ONLINE_ACCESS_READ"
    EVENTS_TAXONOMY_MANAGE = "EVENTS_TAXONOMY_MANAGE"
    EVENTS_CATEGORY_MANAGE = "EVENTS_CATEGORY_MANAGE"
    EVENTS_TAG_MANAGE = "EVENTS_TAG_MANAGE"
    EVENTS_PUBLISH = "EVENTS_PUBLISH"
    EVENTS_CANCEL = "EVENTS_CANCEL"
    EVENTS_ARCHIVE = "EVENTS_ARCHIVE"
    EVENTS_RESTORE = "EVENTS_RESTORE"
    EVENTS_DELETE = "EVENTS_DELETE"
    EVENTS_FACILITY_CATALOGUE_MANAGE = "EVENTS_FACILITY_CATALOGUE_MANAGE"
    EVENTS_LAYOUT_CATALOGUE_MANAGE = "EVENTS_LAYOUT_CATALOGUE_MANAGE"
    EVENTS_PARTICIPATION_READ = "EVENTS_PARTICIPATION_READ"
    EVENTS_PARTICIPATION_MANAGE = "EVENTS_PARTICIPATION_MANAGE"
    EVENTS_TICKET_RESEND = "EVENTS_TICKET_RESEND"
    EVENTS_TICKET_REPLACE = "EVENTS_TICKET_REPLACE"
    EVENTS_PARTICIPATION_OVERRIDE = "EVENTS_PARTICIPATION_OVERRIDE"

    CANONICAL_CAPABILITIES = (
        (PERSON_CONTACT_READ, "Person contact read", "Read permitted Person contact details."),
        (PERSON_DEMOGRAPHIC_READ, "Person demographic read", "Read permitted Person demographic details."),
        (PERSON_EXPORT, "Person export", "Export permitted Person data."),
        (PERSON_RESTRICTED_ACCESS, "Person restricted access", "Additional gate for explicitly approved exceptional workflows."),
        (PRIVACY_AUDIT_READ, "Privacy audit read", "Read privacy audit history where separately authorized."),
        (SPEAKER_PRIVACY_MANAGE, "Speaker privacy management", "Apply or remove privacy restrictions on Speaker records."),
        (LEGAL_HOLD_ADMIN, "Legal hold administration", "Place, release and evaluate legal holds through governed workflows."),
        (STAFF_CAPABILITY_ADMIN, "Staff capability administration", "Administer staff capability permissions through approved governance workflows."),
        (EVENTS_READ, "Events read", "Read event records and permitted event metadata."),
        (EVENTS_CREATE, "Events create", "Create draft event records."),
        (EVENTS_EDIT, "Events edit", "Edit event content and schedule details."),
        (EVENTS_SERIES_MANAGE, "Events series management", "Create and manage recurring event series."),
        (EVENTS_MEDIA_MANAGE, "Events media management", "Manage event and series media."),
        (EVENTS_CONSUMER_CONTENT_MANAGE, "Events consumer content management", "Approve Event content for controlled consumer visibility."),
        (EVENTS_VENUE_MANAGE, "Events venue management", "Manage reusable venues and snapshots."),
        (EVENTS_VENUE_OPERATIONS_READ, "Events venue operations read", "Read permitted venue and space operational information."),
        (EVENTS_VENUE_OPERATIONS_MANAGE, "Events venue operations management", "Manage permitted venue and space operational information."),
        (EVENTS_VENUE_CONTACT_READ, "Events venue contact read", "Read permitted venue contact information."),
        (EVENTS_VENUE_CONTACT_MANAGE, "Events venue contact management", "Manage venue contact information."),
        (EVENTS_LOCATION_RESTRICTED_READ, "Events restricted location read", "Read restricted arrival and location information."),
        (EVENTS_LOCATION_RESTRICTED_MANAGE, "Events restricted location management", "Manage restricted arrival and location information."),
        (EVENTS_LOCATION_SNAPSHOT_REFRESH, "Events location snapshot refresh", "Refresh eligible historical Event and Series location snapshots."),
        (EVENTS_VENUE_ARCHIVE, "Events venue archive", "Archive eligible venues and spaces."),
        (EVENTS_VENUE_RESTORE, "Events venue restore", "Restore archived venues and spaces to inactive state."),
        (EVENTS_ONLINE_ACCESS_READ, "Events online access read", "Read protected online joining information."),
        (EVENTS_TAXONOMY_MANAGE, "Events taxonomy management", "Manage event categories and tags."),
        (EVENTS_CATEGORY_MANAGE, "Events category management", "Manage event categories."),
        (EVENTS_TAG_MANAGE, "Events tag management", "Manage event tags."),
        (EVENTS_PUBLISH, "Events publish", "Publish and unpublish event content."),
        (EVENTS_CANCEL, "Events cancel", "Cancel and postpone events."),
        (EVENTS_ARCHIVE, "Events archive", "Archive event records."),
        (EVENTS_RESTORE, "Events restore", "Restore archived event records."),
        (EVENTS_DELETE, "Events delete", "Permanently delete eligible event records."),
        (EVENTS_FACILITY_CATALOGUE_MANAGE, "Events facility catalogue management", "Manage centralized facility categories and facility definitions."),
        (EVENTS_LAYOUT_CATALOGUE_MANAGE, "Events layout catalogue management", "Manage centralized layout types."),
        (EVENTS_PARTICIPATION_READ, "Events participation read", "Read permitted event participation and ticket status."),
        (EVENTS_PARTICIPATION_MANAGE, "Events participation management", "Manage permitted event participation records."),
        (EVENTS_TICKET_RESEND, "Events ticket resend", "Resend permitted event ticket notifications."),
        (EVENTS_TICKET_REPLACE, "Events ticket replacement", "Replace permitted event tickets through an audited workflow."),
        (EVENTS_PARTICIPATION_OVERRIDE, "Events participation override", "Apply governed participation overrides with justification and audit."),
    )

    code = models.CharField(max_length=64, unique=True)
    name = models.CharField(max_length=255)
    description = models.TextField()
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["code"]

    @classmethod
    def canonical_codes(cls):
        return {code for code, _name, _description in cls.CANONICAL_CAPABILITIES}

    def __str__(self):
        return self.code


class RoleCapabilityDefault(models.Model):
    role = models.ForeignKey(StaffRole, on_delete=models.PROTECT, related_name="capability_defaults")
    capability = models.ForeignKey(CapabilityDefinition, on_delete=models.PROTECT, related_name="role_defaults")
    is_enabled = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["role__code", "capability__code"]
        constraints = [
            models.UniqueConstraint(fields=["role", "capability"], name="staff_role_capability_default_unique"),
        ]
        indexes = [
            models.Index(fields=["role", "is_enabled"], name="staff_role_cap_default_idx"),
        ]


class StaffCapabilityAssignmentQuerySet(models.QuerySet):
    def active(self):
        return self.filter(state=StaffCapabilityAssignment.State.ACTIVE)

    def current(self):
        return self.filter(state__in=StaffCapabilityAssignment.current_states())


class StaffCapabilityAssignment(models.Model):
    class State(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        SUSPENDED = "SUSPENDED", "Suspended"
        REVOKED = "REVOKED", "Revoked"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="staff_capability_assignments",
    )
    capability = models.ForeignKey(
        CapabilityDefinition,
        on_delete=models.PROTECT,
        related_name="assignments",
    )
    state = models.CharField(max_length=20, choices=State.choices, default=State.ACTIVE)
    granted_at = models.DateTimeField(default=timezone.now)
    granted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="staff_capability_assignments_granted",
        null=True,
        blank=True,
    )
    suspended_at = models.DateTimeField(null=True, blank=True)
    suspended_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="staff_capability_assignments_suspended",
        null=True,
        blank=True,
    )
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="staff_capability_assignments_revoked",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = StaffCapabilityAssignmentQuerySet.as_manager()

    @classmethod
    def current_states(cls):
        return [cls.State.ACTIVE, cls.State.SUSPENDED]

    class Meta:
        ordering = ["user_id", "capability__code", "-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "capability"],
                condition=models.Q(state__in=["ACTIVE", "SUSPENDED"]),
                name="staff_capability_one_current_assignment",
            ),
        ]
        indexes = [
            models.Index(fields=["user", "capability", "state"], name="staff_cap_assignment_idx"),
            models.Index(fields=["state", "capability"], name="staff_cap_state_cap_idx"),
        ]


class StaffCapabilityRestrictionQuerySet(models.QuerySet):
    def active(self):
        return self.filter(is_active=True, removed_at__isnull=True)


class StaffCapabilityRestriction(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="staff_capability_restrictions",
    )
    capability = models.ForeignKey(
        CapabilityDefinition,
        on_delete=models.PROTECT,
        related_name="restrictions",
    )
    is_active = models.BooleanField(default=True)
    restricted_at = models.DateTimeField(default=timezone.now)
    restricted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="staff_capability_restrictions_created",
        null=True,
        blank=True,
    )
    removed_at = models.DateTimeField(null=True, blank=True)
    removed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="staff_capability_restrictions_removed",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = StaffCapabilityRestrictionQuerySet.as_manager()

    class Meta:
        ordering = ["user_id", "capability__code", "-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "capability"],
                condition=models.Q(is_active=True, removed_at__isnull=True),
                name="staff_capability_one_active_restriction",
            ),
        ]
        indexes = [
            models.Index(fields=["user", "capability", "is_active"], name="staff_cap_restriction_idx"),
        ]


class CapabilityPolicyState(models.Model):
    """The serialized governance policy version used by proposal approval."""

    singleton_key = models.PositiveSmallIntegerField(default=1, unique=True, editable=False)
    key = models.CharField(max_length=64, unique=True, default=CAPABILITY_POLICY_STATE_KEY)
    version = models.PositiveBigIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)
    baseline_captured_at = models.DateTimeField(default=timezone.now, editable=False)
    baseline_snapshot = models.JSONField(default=dict, editable=False)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="capability_policy_updates",
        null=True,
        blank=True,
    )
    reason = models.TextField(blank=True)

    class Meta:
        ordering = ["key"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(singleton_key=1),
                name="staff_cap_policy_singleton_key",
            ),
            models.CheckConstraint(
                condition=models.Q(key=CAPABILITY_POLICY_STATE_KEY),
                name="staff_cap_policy_singleton_name",
            ),
        ]


class CapabilityProposalQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError("Capability proposal history is managed by governance services.")

    def delete(self):
        raise ValidationError("Capability proposal history is append-only.")


class CapabilityProposalManager(models.Manager.from_queryset(CapabilityProposalQuerySet)):
    pass


class CapabilityProposal(models.Model):
    class Operation(models.TextChoices):
        ROLE_DEFAULT_ENABLE = "ROLE_DEFAULT_ENABLE", "Enable role default"
        ROLE_DEFAULT_DISABLE = "ROLE_DEFAULT_DISABLE", "Disable role default"
        INDIVIDUAL_GRANT = "INDIVIDUAL_GRANT", "Grant individual capability"
        INDIVIDUAL_RESTORE = "INDIVIDUAL_RESTORE", "Restore individual capability"
        INDIVIDUAL_SUSPEND = "INDIVIDUAL_SUSPEND", "Suspend individual capability"
        INDIVIDUAL_REVOKE = "INDIVIDUAL_REVOKE", "Revoke individual capability"
        INDIVIDUAL_RESTRICT = "INDIVIDUAL_RESTRICT", "Restrict individual capability"
        INDIVIDUAL_UNRESTRICT = "INDIVIDUAL_UNRESTRICT", "Remove individual restriction"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"
        CANCELLED = "CANCELLED", "Cancelled"
        EXPIRED = "EXPIRED", "Expired"
        INVALIDATED = "INVALIDATED", "Invalidated"

    ROLE_DEFAULT_OPERATIONS = (
        Operation.ROLE_DEFAULT_ENABLE,
        Operation.ROLE_DEFAULT_DISABLE,
    )
    INDIVIDUAL_OPERATIONS = (
        Operation.INDIVIDUAL_GRANT,
        Operation.INDIVIDUAL_RESTORE,
        Operation.INDIVIDUAL_SUSPEND,
        Operation.INDIVIDUAL_REVOKE,
        Operation.INDIVIDUAL_RESTRICT,
        Operation.INDIVIDUAL_UNRESTRICT,
    )

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    operation = models.CharField(max_length=40, choices=Operation.choices)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    role = models.ForeignKey(
        StaffRole,
        on_delete=models.PROTECT,
        related_name="capability_proposals",
        null=True,
        blank=True,
    )
    target_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="capability_proposals_targeted",
        null=True,
        blank=True,
    )
    capability = models.ForeignKey(
        CapabilityDefinition,
        on_delete=models.PROTECT,
        related_name="proposals",
    )
    proposed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="capability_proposals_created",
    )
    reason = models.TextField()
    policy_version = models.PositiveBigIntegerField()
    expected_target_state = models.JSONField(default=dict)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolution_reason = models.TextField(blank=True)
    controlled_recovery = models.BooleanField(default=False)

    objects = CapabilityProposalManager()

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    (
                    models.Q(
                        ("operation__in", ROLE_DEFAULT_PROPOSAL_OPERATIONS),
                        ("role__isnull", False),
                        ("target_user__isnull", True),
                    )
                    )
                    | (
                        models.Q(
                            ("operation__in", INDIVIDUAL_PROPOSAL_OPERATIONS),
                            ("role__isnull", True),
                            ("target_user__isnull", False),
                        )
                    )
                ),
                name="staff_cap_proposal_target_shape",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(("status", "PENDING"), ("resolved_at__isnull", True))
                    | models.Q(
                        ("status__in", TERMINAL_PROPOSAL_STATUSES),
                        ("resolved_at__isnull", False),
                    )
                ),
                name="staff_cap_proposal_resolution_state",
            ),
            models.CheckConstraint(
                condition=models.Q(expires_at__gt=models.F("created_at")),
                name="staff_cap_proposal_expiry_after_creation",
            ),
            models.UniqueConstraint(
                fields=["role", "capability"],
                condition=models.Q(
                    ("status", "PENDING"),
                    ("operation__in", ROLE_DEFAULT_PROPOSAL_OPERATIONS),
                ),
                name="staff_cap_one_pending_role_proposal",
            ),
            models.UniqueConstraint(
                fields=["target_user", "capability"],
                condition=models.Q(
                    ("status", "PENDING"),
                    ("operation__in", INDIVIDUAL_PROPOSAL_OPERATIONS),
                ),
                name="staff_cap_one_pending_user_proposal",
            ),
        ]
        indexes = [
            models.Index(fields=["status", "expires_at"], name="staff_cap_prop_status_exp_idx"),
            models.Index(fields=["target_user", "capability", "status"], name="staff_cap_prop_user_idx"),
            models.Index(fields=["role", "capability", "status"], name="staff_cap_prop_role_idx"),
        ]

    IMMUTABLE_SUBMISSION_FIELDS = (
        "public_id",
        "operation",
        "role_id",
        "target_user_id",
        "capability_id",
        "proposed_by_id",
        "reason",
        "policy_version",
        "expected_target_state",
        "expires_at",
        "created_at",
    )

    def save(self, *args, **kwargs):
        if self.pk is not None:
            previous = type(self).objects.get(pk=self.pk)
            changed = [
                field
                for field in self.IMMUTABLE_SUBMISSION_FIELDS
                if getattr(previous, field) != getattr(self, field)
            ]
            if changed:
                raise ValidationError(
                    "Capability proposal submission fields are immutable: " + ", ".join(changed)
                )
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Capability proposal history is append-only.")


class CapabilityProposalDecision(models.Model):
    """Immutable terminal decision; policy_version is current at resolution."""

    class Outcome(models.TextChoices):
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"
        CANCELLED = "CANCELLED", "Cancelled"
        EXPIRED = "EXPIRED", "Expired"
        INVALIDATED = "INVALIDATED", "Invalidated"

    proposal = models.OneToOneField(
        CapabilityProposal,
        on_delete=models.PROTECT,
        related_name="decision",
    )
    outcome = models.CharField(max_length=20, choices=Outcome.choices)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="capability_proposal_decisions",
    )
    reason = models.TextField()
    policy_version = models.PositiveBigIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    class QuerySet(models.QuerySet):
        def update(self, **kwargs):
            raise ValidationError("Capability proposal decisions are immutable.")

        def delete(self):
            raise ValidationError("Capability proposal decisions are immutable.")

    objects = models.Manager.from_queryset(QuerySet)()

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValidationError("Capability proposal decisions are immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Capability proposal decisions are immutable.")


class StaffAdministratorProposalQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError("Administrator proposal history is managed by governance services.")

    def delete(self):
        raise ValidationError("Administrator proposal history is append-only.")


class StaffAdministratorProposalManager(models.Manager.from_queryset(StaffAdministratorProposalQuerySet)):
    pass


class StaffAdministratorProposal(models.Model):
    class Operation(models.TextChoices):
        PROMOTE_EXISTING = "PROMOTE_EXISTING", "Promote existing staff"
        ONBOARD = "ONBOARD", "Onboard new staff"
        REACTIVATE = "REACTIVATE", "Reactivate former staff"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        APPROVED = "APPROVED", "Approved"
        EFFECTED = "EFFECTED", "Effected"
        REJECTED = "REJECTED", "Rejected"
        CANCELLED = "CANCELLED", "Cancelled"
        EXPIRED = "EXPIRED", "Expired"
        INVALIDATED = "INVALIDATED", "Invalidated"

    TERMINAL_STATUSES = (
        Status.EFFECTED,
        Status.REJECTED,
        Status.CANCELLED,
        Status.EXPIRED,
        Status.INVALIDATED,
    )

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    operation = models.CharField(max_length=32, choices=Operation.choices)
    target_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="staff_administrator_proposals_targeted",
    )
    requested_role = models.ForeignKey(
        StaffRole,
        on_delete=models.PROTECT,
        related_name="staff_administrator_proposals",
    )
    proposed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="staff_administrator_proposals_created",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="staff_administrator_proposals_approved",
        null=True,
        blank=True,
    )
    reason = models.TextField()
    policy_version = models.PositiveBigIntegerField()
    expected_target_state = models.JSONField(default=dict)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    expires_at = models.DateTimeField()
    invalidation_reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    effected_at = models.DateTimeField(null=True, blank=True)
    resulting_assignment = models.ForeignKey(
        StaffRoleAssignment,
        on_delete=models.PROTECT,
        related_name="administrator_proposals_effected",
        null=True,
        blank=True,
    )
    resulting_invitation = models.ForeignKey(
        "StaffInvitation",
        on_delete=models.PROTECT,
        related_name="administrator_proposals_effected",
        null=True,
        blank=True,
    )

    objects = StaffAdministratorProposalManager()

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(proposed_by=models.F("target_user")),
                name="staff_admin_proposal_no_self_target",
            ),
            models.CheckConstraint(
                condition=models.Q(expires_at__gt=models.F("created_at")),
                name="staff_admin_proposal_expiry_after_creation",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(status="PENDING", decided_at__isnull=True, effected_at__isnull=True)
                    | models.Q(status="APPROVED", decided_at__isnull=False, effected_at__isnull=True)
                    | models.Q(status="EFFECTED", decided_at__isnull=False, effected_at__isnull=False)
                    | models.Q(status__in=("REJECTED", "CANCELLED", "EXPIRED", "INVALIDATED"), decided_at__isnull=False, effected_at__isnull=True)
                ),
                name="staff_admin_proposal_lifecycle_state",
            ),
        ]
        indexes = [
            models.Index(fields=["status", "expires_at"], name="staff_adm_prop_stat_exp"),
            models.Index(fields=["target_user", "status"], name="staff_adm_prop_target"),
        ]

    IMMUTABLE_SUBMISSION_FIELDS = (
        "public_id", "operation", "target_user_id", "requested_role_id", "proposed_by_id",
        "reason", "policy_version", "expected_target_state", "expires_at", "created_at",
    )

    def save(self, *args, **kwargs):
        if self.pk is not None:
            previous = type(self).objects.get(pk=self.pk)
            changed = [field for field in self.IMMUTABLE_SUBMISSION_FIELDS if getattr(previous, field) != getattr(self, field)]
            if changed:
                raise ValidationError("Administrator proposal submission fields are immutable: " + ", ".join(changed))
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Administrator proposal history is append-only.")


class StaffAdministratorProposalDecision(models.Model):
    proposal = models.OneToOneField(
        StaffAdministratorProposal,
        on_delete=models.PROTECT,
        related_name="decision",
    )
    outcome = models.CharField(max_length=20, choices=StaffAdministratorProposal.Status.choices)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="staff_administrator_proposal_decisions",
    )
    reason = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValidationError("Administrator proposal decisions are immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Administrator proposal decisions are immutable.")


class StaffInvitation(models.Model):
    """Durable, single-use staff account invitation state.

    Only a SHA-256 token digest is stored.  Delivery is intentionally kept at
    the service boundary so this model cannot leak a usable invitation secret.
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    intended_email = models.EmailField()
    first_name = models.CharField(max_length=150)
    last_name = models.CharField(max_length=150)
    pending_role_codes = models.JSONField(default=list)
    target_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="staff_invitations_received",
    )
    operation = models.CharField(max_length=32, default="ONBOARD")
    reason = models.TextField(blank=True)
    token_hash = models.CharField(max_length=64, null=True, blank=True, unique=True)
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    superseded_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="staff_invitations_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["intended_email"],
                condition=(
                    models.Q(accepted_at__isnull=True)
                    & models.Q(revoked_at__isnull=True)
                    & models.Q(superseded_at__isnull=True)
                ),
                name="staff_invitation_one_current_email",
            ),
        ]

    def __str__(self):
        return f"Staff invitation for {self.intended_email}"


class StaffEmailChangeRequest(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="staff_email_change_requests",
    )
    requested_email = models.EmailField()
    existing_email = models.EmailField()
    reason = models.TextField()
    token_hash = models.CharField(max_length=64, null=True, blank=True, unique=True)
    expires_at = models.DateTimeField()
    verified_at = models.DateTimeField(null=True, blank=True)
    superseded_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="staff_email_changes_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"Staff email change for {self.user_id}"
