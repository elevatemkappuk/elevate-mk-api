import uuid

from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):
    dependencies = [("events", "0020_speaker_public_id")]

    operations = [
        migrations.CreateModel(
            name="EventRegistrationConfig",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("registration_method", models.CharField(choices=[("NATIVE", "Native"), ("EXTERNAL", "External"), ("NONE", "None")], default="NONE", max_length=16)),
                ("eligibility_policy", models.JSONField(blank=True, default=dict)),
                ("capacity", models.PositiveIntegerField(blank=True, null=True)),
                ("registration_open_at", models.DateTimeField(blank=True, null=True)),
                ("registration_close_at", models.DateTimeField(blank=True, null=True)),
                ("cancellation_deadline", models.DateTimeField(blank=True, null=True)),
                ("is_paused", models.BooleanField(default=False)),
                ("revision", models.PositiveBigIntegerField(default=1, editable=False)),
                ("first_registration_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("event", models.OneToOneField(on_delete=models.deletion.PROTECT, related_name="registration_config", to="events.event")),
            ],
            options={
                "indexes": [models.Index(fields=["registration_method", "is_paused"], name="event_reg_config_method_idx"), models.Index(fields=["registration_close_at"], name="event_reg_config_close_idx")],
                "constraints": [
                    models.CheckConstraint(condition=Q(capacity__isnull=True) | Q(capacity__gt=0), name="event_registration_config_capacity_positive"),
                    models.CheckConstraint(condition=Q(registration_close_at__isnull=True) | Q(registration_open_at__isnull=True) | Q(registration_close_at__gte=models.F("registration_open_at")), name="event_registration_config_window_ordered"),
                    models.CheckConstraint(condition=Q(revision__gte=1), name="event_registration_config_revision_positive"),
                ],
            },
        ),
        migrations.AddField(model_name="eventparticipation", name="registration_lifecycle", field=models.CharField(blank=True, choices=[("CONFIRMED", "Confirmed"), ("PENDING_RECONFIRMATION", "Pending reconfirmation"), ("EXPIRED", "Expired"), ("CANCELLED", "Cancelled")], max_length=32, null=True)),
        migrations.AddField(model_name="eventparticipation", name="registration_method", field=models.CharField(blank=True, choices=[("NATIVE", "Native"), ("EXTERNAL", "External"), ("STAFF", "Staff")], max_length=16, null=True)),
        migrations.AddField(model_name="eventparticipation", name="registration_lifecycle_changed_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.CreateModel(
            name="Ticket",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("public_id", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("status", models.CharField(choices=[("ISSUED", "Issued"), ("REPLACED", "Replaced"), ("REVOKED", "Revoked")], default="ISSUED", max_length=16)),
                ("is_current", models.BooleanField(default=True)),
                ("credential_digest", models.CharField(blank=True, editable=False, max_length=64, null=True)),
                ("credential_ciphertext", models.BinaryField(blank=True, editable=False, null=True)),
                ("credential_nonce", models.BinaryField(blank=True, editable=False, max_length=12, null=True)),
                ("credential_key_version", models.CharField(blank=True, editable=False, max_length=64, null=True)),
                ("replaced_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("revoked_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("participation", models.ForeignKey(on_delete=models.deletion.PROTECT, related_name="tickets", to="events.eventparticipation")),
            ],
            options={
                "ordering": ["participation_id", "-created_at", "-id"],
                "indexes": [models.Index(fields=["participation", "is_current"], name="ticket_part_current_idx"), models.Index(fields=["status", "created_at"], name="ticket_status_created_idx")],
                "constraints": [
                    models.UniqueConstraint(condition=Q(is_current=True), fields=("participation",), name="ticket_one_current_per_participation"),
                    models.UniqueConstraint(condition=Q(credential_digest__isnull=False), fields=("credential_digest",), name="ticket_credential_digest_unique"),
                    models.CheckConstraint(condition=Q(credential_digest__isnull=True, credential_ciphertext__isnull=True, credential_nonce__isnull=True, credential_key_version__isnull=True) | Q(credential_digest__isnull=False, credential_ciphertext__isnull=False, credential_nonce__isnull=False, credential_key_version__isnull=False), name="ticket_credential_material_complete"),
                    models.CheckConstraint(condition=Q(is_current=True, status="ISSUED") | Q(is_current=False), name="ticket_current_issued_shape"),
                ],
            },
        ),
    ]
