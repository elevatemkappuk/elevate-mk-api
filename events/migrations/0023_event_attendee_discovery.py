from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
from django.db.models import Q


def backfill_discovery_configs(apps, schema_editor):
    Event = apps.get_model("events", "Event")
    Config = apps.get_model("events", "EventAttendeeDiscoveryConfig")
    Config.objects.bulk_create(
        (
            Config(event_id=event_id, is_enabled=True, revision=1)
            for event_id in Event.objects.values_list("id", flat=True).iterator(chunk_size=1000)
        ),
        batch_size=1000,
    )


class Migration(migrations.Migration):
    dependencies = [
        ("events", "0022_participation_reconfirmation_fields"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="eventparticipation",
            name="attendance_visible",
            field=models.BooleanField(blank=True, default=None, null=True),
        ),
        migrations.CreateModel(
            name="EventAttendeeDiscoveryConfig",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("is_enabled", models.BooleanField(default=True)),
                ("revision", models.PositiveBigIntegerField(default=1, editable=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("event", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="attendee_discovery_config", to="events.event")),
                ("updated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="event_attendee_discovery_configs_updated", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(condition=Q(revision__gte=1), name="event_attendee_rev_positive"),
                ],
            },
        ),
        migrations.RunPython(backfill_discovery_configs, migrations.RunPython.noop),
    ]
