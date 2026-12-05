from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("events", "0006_stage3_operational_venue_fields"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="EventSeriesRecovery",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("status", models.CharField(choices=[("REQUIRED", "Recovery required"), ("RESOLVED", "Resolved")], default="REQUIRED", max_length=16)),
                ("reason_code", models.CharField(max_length=80)),
                ("source_revision", models.CharField(blank=True, max_length=128)),
                ("last_preview_revision", models.CharField(blank=True, max_length=128)),
                ("detected_at", models.DateTimeField(auto_now_add=True)),
                ("resolved_at", models.DateTimeField(blank=True, null=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("resolved_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="event_series_recoveries_resolved", to=settings.AUTH_USER_MODEL)),
                ("series", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="recovery_state", to="events.eventseries")),
            ],
            options={"indexes": [models.Index(fields=["status", "updated_at"], name="series_recovery_status_idx")]},
        ),
    ]
