from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
from django.db.models import Q
import django.utils.timezone
import community.models


class Migration(migrations.Migration):
    dependencies = [
        ("community", "0013_communitycontentreport_communitymoderationaction_and_more"),
        ("events", "0023_event_attendee_discovery"),
        ("people", "0004_normalize_person_demographic_values"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="communityprofile",
            name="attendance_visible",
            field=models.BooleanField(default=False),
        ),
        migrations.CreateModel(
            name="CommunityAttendanceVisibilityRestriction",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("reason", models.TextField(max_length=1000, validators=[community.models.validate_non_empty_text])),
                ("imposed_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("removed_at", models.DateTimeField(blank=True, null=True)),
                ("removal_reason", models.TextField(blank=True, max_length=1000)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("event", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="attendance_visibility_restrictions", to="events.event")),
                ("imposed_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="attendance_restrictions_imposed", to=settings.AUTH_USER_MODEL)),
                ("person", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="attendance_visibility_restrictions", to="people.person")),
                ("removed_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="attendance_restrictions_removed", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(condition=~Q(reason=""), name="attn_restrict_reason_required"),
                    models.CheckConstraint(condition=(Q(removed_at__isnull=True, removed_by__isnull=True, removal_reason="") | Q(removed_at__isnull=False)), name="attn_restrict_removal_consistent"),
                    models.UniqueConstraint(condition=Q(removed_at__isnull=True, event__isnull=False), fields=("person", "event"), name="attn_restrict_event_active_unique"),
                    models.UniqueConstraint(condition=Q(removed_at__isnull=True, event__isnull=True), fields=("person",), name="attn_restrict_global_active_unique"),
                ],
                "indexes": [
                    models.Index(fields=["person", "removed_at"], name="attn_restrict_person_idx"),
                    models.Index(fields=["event", "removed_at"], name="attn_restrict_event_idx"),
                ],
            },
        ),
    ]
