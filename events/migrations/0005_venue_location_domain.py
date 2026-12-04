from django.conf import settings
from django.db import migrations, models
from django.db.models import Q
import django.db.models.deletion


def map_venue_lifecycle(apps, schema_editor):
    Venue = apps.get_model("events", "Venue")
    Venue.objects.filter(is_active=True).update(lifecycle_state="ACTIVE")
    Venue.objects.filter(is_active=False).update(lifecycle_state="INACTIVE")


class Migration(migrations.Migration):
    dependencies = [
        ("events", "0004_eventmedia_series_one_active_cover"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField("venue", "latitude", models.DecimalField(blank=True, decimal_places=6, max_digits=9, null=True)),
        migrations.AddField("venue", "longitude", models.DecimalField(blank=True, decimal_places=6, max_digits=9, null=True)),
        migrations.AddField("venue", "official_website", models.URLField(blank=True, max_length=500)),
        migrations.AddField("venue", "parking", models.TextField(blank=True)),
        migrations.AddField("venue", "restricted_arrival_instructions", models.TextField(blank=True)),
        migrations.AddField("venue", "internal_notes", models.TextField(blank=True)),
        migrations.AddField("venue", "maximum_capacity", models.PositiveIntegerField(blank=True, null=True)),
        migrations.AddField("venue", "lifecycle_state", models.CharField(choices=[("ACTIVE", "Active"), ("INACTIVE", "Inactive"), ("ARCHIVED", "Archived")], default="ACTIVE", max_length=12)),
        migrations.CreateModel(
            name="VenueSpace",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=255)), ("code", models.CharField(blank=True, max_length=80)),
                ("floor", models.CharField(blank=True, max_length=80)), ("room_number", models.CharField(blank=True, max_length=80)),
                ("description", models.TextField(blank=True)), ("maximum_capacity", models.PositiveIntegerField(blank=True, null=True)),
                ("lifecycle_state", models.CharField(choices=[("ACTIVE", "Active"), ("INACTIVE", "Inactive"), ("ARCHIVED", "Archived")], default="ACTIVE", max_length=12)),
                ("is_active", models.BooleanField(default=True)), ("created_at", models.DateTimeField(auto_now_add=True)), ("updated_at", models.DateTimeField(auto_now=True)),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="venue_spaces_created", to=settings.AUTH_USER_MODEL)),
                ("updated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="venue_spaces_updated", to=settings.AUTH_USER_MODEL)),
                ("venue", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="spaces", to="events.venue")),
            ], options={"ordering": ["venue_id", "name", "id"]},
        ),
        migrations.AddField("event", "venue_space", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="events", to="events.venuespace")),
        migrations.AddField("event", "location_source", models.CharField(blank=True, choices=[("ONLINE", "Online"), ("REUSABLE_VENUE", "Reusable Venue"), ("ONE_OFF_STRUCTURED", "One Off Structured"), ("LEGACY_UNSTRUCTURED", "Legacy Unstructured")], max_length=32, null=True)),
        migrations.AddField("event", "location_details", models.JSONField(blank=True, default=dict, editable=False)),
        migrations.AddField("eventseries", "venue_space", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="series", to="events.venuespace")),
        migrations.AddField("eventseries", "location_source", models.CharField(blank=True, choices=[("ONLINE", "Online"), ("REUSABLE_VENUE", "Reusable Venue"), ("ONE_OFF_STRUCTURED", "One Off Structured"), ("LEGACY_UNSTRUCTURED", "Legacy Unstructured")], max_length=32, null=True)),
        migrations.AddField("eventseries", "location_details", models.JSONField(blank=True, default=dict, editable=False)),
        migrations.CreateModel(
            name="VenueLayoutCapacity",
            fields=[("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")), ("layout_code", models.CharField(max_length=80)), ("capacity", models.PositiveIntegerField()), ("created_at", models.DateTimeField(auto_now_add=True)), ("updated_at", models.DateTimeField(auto_now=True)), ("venue", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="layout_capacities", to="events.venue"))],
            options={"ordering": ["venue_id", "layout_code", "id"]},
        ),
        migrations.CreateModel(
            name="VenueSpaceLayoutCapacity",
            fields=[("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")), ("layout_code", models.CharField(max_length=80)), ("capacity", models.PositiveIntegerField()), ("created_at", models.DateTimeField(auto_now_add=True)), ("updated_at", models.DateTimeField(auto_now=True)), ("space", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="layout_capacities", to="events.venuespace"))],
            options={"ordering": ["space_id", "layout_code", "id"]},
        ),
        migrations.CreateModel(
            name="VenueHireRate",
            fields=[("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")), ("name", models.CharField(max_length=120)), ("amount", models.DecimalField(decimal_places=2, max_digits=10)), ("currency_code", models.CharField(default="GBP", max_length=3)), ("unit", models.CharField(choices=[("HOURLY", "Hourly"), ("DAILY", "Daily"), ("SESSION", "Session"), ("EVENT", "Event"), ("OTHER", "Other")], default="EVENT", max_length=12)), ("is_active", models.BooleanField(default=True)), ("created_at", models.DateTimeField(auto_now_add=True)), ("updated_at", models.DateTimeField(auto_now=True)), ("venue", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="hire_rates", to="events.venue"))], options={"ordering": ["venue_id", "name", "id"]}),
        migrations.CreateModel(
            name="VenueSpaceHireRate",
            fields=[("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")), ("name", models.CharField(max_length=120)), ("amount", models.DecimalField(decimal_places=2, max_digits=10)), ("currency_code", models.CharField(default="GBP", max_length=3)), ("unit", models.CharField(choices=[("HOURLY", "Hourly"), ("DAILY", "Daily"), ("SESSION", "Session"), ("EVENT", "Event"), ("OTHER", "Other")], default="EVENT", max_length=12)), ("is_active", models.BooleanField(default=True)), ("created_at", models.DateTimeField(auto_now_add=True)), ("updated_at", models.DateTimeField(auto_now=True)), ("space", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="hire_rates", to="events.venuespace"))], options={"ordering": ["space_id", "name", "id"]}),
        migrations.CreateModel(name="FacilityDefinition", fields=[("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")), ("name", models.CharField(max_length=120)), ("slug", models.SlugField(max_length=140, unique=True)), ("description", models.TextField(blank=True)), ("is_active", models.BooleanField(default=True)), ("created_at", models.DateTimeField(auto_now_add=True)), ("updated_at", models.DateTimeField(auto_now=True))], options={"ordering": ["name", "id"]}),
        migrations.CreateModel(name="VenueFacility", fields=[("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")), ("notes", models.TextField(blank=True)), ("is_active", models.BooleanField(default=True)), ("created_at", models.DateTimeField(auto_now_add=True)), ("updated_at", models.DateTimeField(auto_now=True)), ("facility", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="venue_assignments", to="events.facilitydefinition")), ("venue", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="facilities", to="events.venue"))], options={"ordering": ["venue_id", "facility_id", "id"]}),
        migrations.CreateModel(name="VenueSpaceFacility", fields=[("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")), ("notes", models.TextField(blank=True)), ("is_active", models.BooleanField(default=True)), ("created_at", models.DateTimeField(auto_now_add=True)), ("updated_at", models.DateTimeField(auto_now=True)), ("facility", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="space_assignments", to="events.facilitydefinition")), ("space", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="facilities", to="events.venuespace"))], options={"ordering": ["space_id", "facility_id", "id"]}),
        migrations.CreateModel(name="VenueContact", fields=[("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")), ("name", models.CharField(max_length=255)), ("role", models.CharField(blank=True, max_length=120)), ("email", models.EmailField(blank=True, max_length=254)), ("phone", models.CharField(blank=True, max_length=80)), ("notes", models.TextField(blank=True)), ("is_primary", models.BooleanField(default=False)), ("is_active", models.BooleanField(default=True)), ("created_at", models.DateTimeField(auto_now_add=True)), ("updated_at", models.DateTimeField(auto_now=True)), ("venue", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="contacts", to="events.venue"))], options={"ordering": ["venue_id", "name", "id"]}),
        migrations.CreateModel(name="VenuePhoto", fields=[("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")), ("storage_object_key", models.CharField(max_length=500)), ("original_filename", models.CharField(blank=True, max_length=255)), ("mime_type", models.CharField(blank=True, max_length=120)), ("title", models.CharField(blank=True, max_length=255)), ("alt_text", models.CharField(blank=True, max_length=255)), ("display_order", models.PositiveIntegerField(default=0)), ("is_active", models.BooleanField(default=True)), ("created_at", models.DateTimeField(auto_now_add=True)), ("updated_at", models.DateTimeField(auto_now=True)), ("uploaded_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="venue_photos_uploaded", to=settings.AUTH_USER_MODEL)), ("venue", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="photos", to="events.venue"))], options={"ordering": ["venue_id", "display_order", "id"]}),
        migrations.CreateModel(name="VenueSpacePhoto", fields=[("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")), ("storage_object_key", models.CharField(max_length=500)), ("original_filename", models.CharField(blank=True, max_length=255)), ("mime_type", models.CharField(blank=True, max_length=120)), ("title", models.CharField(blank=True, max_length=255)), ("alt_text", models.CharField(blank=True, max_length=255)), ("display_order", models.PositiveIntegerField(default=0)), ("is_active", models.BooleanField(default=True)), ("created_at", models.DateTimeField(auto_now_add=True)), ("updated_at", models.DateTimeField(auto_now=True)), ("uploaded_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="venue_space_photos_uploaded", to=settings.AUTH_USER_MODEL)), ("space", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="photos", to="events.venuespace"))], options={"ordering": ["space_id", "display_order", "id"]}),
        migrations.AddConstraint("venue", models.CheckConstraint(condition=(Q(latitude__isnull=True) & Q(longitude__isnull=True)) | (Q(latitude__isnull=False) & Q(longitude__isnull=False)), name="venue_coordinates_paired")),
        migrations.AddConstraint("venue", models.CheckConstraint(condition=Q(latitude__isnull=True) | Q(latitude__gte=-90, latitude__lte=90), name="venue_latitude_bounds")),
        migrations.AddConstraint("venue", models.CheckConstraint(condition=Q(longitude__isnull=True) | Q(longitude__gte=-180, longitude__lte=180), name="venue_longitude_bounds")),
        migrations.AddConstraint("venue", models.CheckConstraint(condition=Q(maximum_capacity__isnull=True) | Q(maximum_capacity__gt=0), name="venue_capacity_positive")),
        migrations.AddConstraint("venue", models.CheckConstraint(condition=(Q(lifecycle_state="ACTIVE") & Q(is_active=True)) | (Q(lifecycle_state__in=["INACTIVE", "ARCHIVED"]) & Q(is_active=False)), name="venue_lifecycle_active_consistent")),
        migrations.AddIndex("venue", models.Index(fields=["lifecycle_state", "is_active", "name"], name="venue_lifecycle_name_idx")),
        migrations.AddConstraint("venuespace", models.UniqueConstraint(fields=["venue", "name"], name="venue_space_venue_name_unique")),
        migrations.AddConstraint("venuespace", models.UniqueConstraint(condition=~Q(code=""), fields=["venue", "code"], name="venue_space_venue_code_unique")),
        migrations.AddConstraint("venuespace", models.CheckConstraint(condition=Q(maximum_capacity__isnull=True) | Q(maximum_capacity__gt=0), name="venue_space_capacity_positive")),
        migrations.AddConstraint("venuespace", models.CheckConstraint(condition=(Q(lifecycle_state="ACTIVE") & Q(is_active=True)) | (Q(lifecycle_state__in=["INACTIVE", "ARCHIVED"]) & Q(is_active=False)), name="venue_space_lifecycle_consistent")),
        migrations.AddIndex("venuespace", models.Index(fields=["venue", "lifecycle_state", "is_active"], name="venue_space_state_idx")),
        migrations.AddConstraint("venuelayoutcapacity", models.UniqueConstraint(fields=["venue", "layout_code"], name="venue_layout_capacity_unique")), migrations.AddConstraint("venuelayoutcapacity", models.CheckConstraint(condition=Q(capacity__gt=0), name="venue_layout_capacity_positive")),
        migrations.AddConstraint("venuespacelayoutcapacity", models.UniqueConstraint(fields=["space", "layout_code"], name="venue_space_layout_capacity_unique")), migrations.AddConstraint("venuespacelayoutcapacity", models.CheckConstraint(condition=Q(capacity__gt=0), name="venue_space_layout_capacity_positive")),
        migrations.AddConstraint("venuehirerate", models.UniqueConstraint(fields=["venue", "name", "unit"], name="venue_hire_rate_unique")), migrations.AddConstraint("venuehirerate", models.CheckConstraint(condition=Q(amount__gte=0), name="venue_hire_rate_nonnegative")),
        migrations.AddConstraint("venuespacehirerate", models.UniqueConstraint(fields=["space", "name", "unit"], name="venue_space_hire_rate_unique")), migrations.AddConstraint("venuespacehirerate", models.CheckConstraint(condition=Q(amount__gte=0), name="venue_space_hire_rate_nonnegative")),
        migrations.AddConstraint("venuefacility", models.UniqueConstraint(fields=["venue", "facility"], name="venue_facility_unique")), migrations.AddConstraint("venuespacefacility", models.UniqueConstraint(fields=["space", "facility"], name="venue_space_facility_unique")),
        migrations.AddConstraint("venuecontact", models.UniqueConstraint(fields=["venue", "name", "email"], name="venue_contact_identity_unique")), migrations.AddConstraint("venuecontact", models.UniqueConstraint(condition=Q(is_primary=True, is_active=True), fields=["venue"], name="venue_contact_active_primary_unique")),
        migrations.RunPython(map_venue_lifecycle, migrations.RunPython.noop),
    ]
