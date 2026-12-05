from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):
    dependencies = [("events", "0005_venue_location_domain")]

    operations = [
        migrations.AddField("venuespace", "arrival_instructions", models.TextField(blank=True)),
        migrations.AddField("venuespace", "accessibility_information", models.TextField(blank=True)),
        migrations.AddField("venuespace", "restricted_arrival_instructions", models.TextField(blank=True)),
        migrations.AddField("venuespace", "internal_notes", models.TextField(blank=True)),
        migrations.AlterField("venuehirerate", "amount", models.DecimalField(blank=True, decimal_places=2, max_digits=10, null=True)),
        migrations.AddField("venuehirerate", "charging_basis", models.CharField(choices=[("FIXED", "Fixed price"), ("STARTING_FROM", "Starting from"), ("FREE", "Free"), ("QUOTE_REQUIRED", "Quotation required")], default="FIXED", max_length=16)),
        migrations.AddField("venuehirerate", "conditions", models.TextField(blank=True)),
        migrations.AddField("venuehirerate", "vat_notes", models.TextField(blank=True)),
        migrations.AlterField("venuespacehirerate", "amount", models.DecimalField(blank=True, decimal_places=2, max_digits=10, null=True)),
        migrations.AddField("venuespacehirerate", "charging_basis", models.CharField(choices=[("FIXED", "Fixed price"), ("STARTING_FROM", "Starting from"), ("FREE", "Free"), ("QUOTE_REQUIRED", "Quotation required")], default="FIXED", max_length=16)),
        migrations.AddField("venuespacehirerate", "conditions", models.TextField(blank=True)),
        migrations.AddField("venuespacehirerate", "vat_notes", models.TextField(blank=True)),
        migrations.AddField("facilitydefinition", "category", models.CharField(blank=True, max_length=120)),
        migrations.AddField("venuephoto", "is_cover", models.BooleanField(default=False)),
        migrations.AddField("venuespacephoto", "is_cover", models.BooleanField(default=False)),
        migrations.RemoveConstraint("venuehirerate", "venue_hire_rate_nonnegative"),
        migrations.AddConstraint("venuehirerate", models.CheckConstraint(condition=Q(amount__isnull=True) | Q(amount__gte=0), name="venue_hire_rate_nonnegative")),
        migrations.AddConstraint("venuehirerate", models.CheckConstraint(condition=(Q(charging_basis="QUOTE_REQUIRED", amount__isnull=True)) | (Q(charging_basis="FREE", amount=0)) | (Q(charging_basis__in=["FIXED", "STARTING_FROM"], amount__isnull=False)), name="venue_hire_rate_basis_shape")),
        migrations.RemoveConstraint("venuespacehirerate", "venue_space_hire_rate_nonnegative"),
        migrations.AddConstraint("venuespacehirerate", models.CheckConstraint(condition=Q(amount__isnull=True) | Q(amount__gte=0), name="venue_space_hire_rate_nonnegative")),
        migrations.AddConstraint("venuespacehirerate", models.CheckConstraint(condition=(Q(charging_basis="QUOTE_REQUIRED", amount__isnull=True)) | (Q(charging_basis="FREE", amount=0)) | (Q(charging_basis__in=["FIXED", "STARTING_FROM"], amount__isnull=False)), name="venue_space_hire_rate_basis_shape")),
        migrations.AddConstraint("venuephoto", models.UniqueConstraint(fields=["venue"], condition=Q(is_active=True, is_cover=True), name="venue_photo_one_active_cover_unique")),
        migrations.AddConstraint("venuespacephoto", models.UniqueConstraint(fields=["space"], condition=Q(is_active=True, is_cover=True), name="venue_space_photo_one_active_cover_unique")),
    ]
