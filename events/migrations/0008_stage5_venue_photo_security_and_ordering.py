from django.conf import settings
from django.db import migrations, models
from django.db.models import Q
import django.db.models.deletion
import uuid


def normalize_gallery_order(apps, schema_editor):
    import uuid
    Venue = apps.get_model("events", "Venue")
    VenueSpace = apps.get_model("events", "VenueSpace")
    for Model in (Venue, VenueSpace):
        for row in Model.objects.filter(photo_storage_namespace__isnull=True).iterator():
            row.photo_storage_namespace = uuid.uuid4()
            row.save(update_fields=["photo_storage_namespace"])
    for model_name, owner_field in (("VenuePhoto", "venue_id"), ("VenueSpacePhoto", "space_id")):
        Model = apps.get_model("events", model_name)
        owner_ids = Model.objects.filter(is_active=True, is_cover=False).values_list(owner_field, flat=True).distinct()
        for owner_id in owner_ids:
            rows = list(Model.objects.filter(**{owner_field: owner_id}, is_active=True, is_cover=False).order_by("display_order", "id"))
            for position, row in enumerate(rows):
                if row.display_order != position:
                    Model.objects.filter(pk=row.pk).update(display_order=position)


class Migration(migrations.Migration):
    dependencies = [
        ("events", "0007_stage4_recovery_state"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField("venue", "photo_storage_namespace", models.UUIDField(blank=True, editable=False, null=True)),
        migrations.AddField("venuespace", "photo_storage_namespace", models.UUIDField(blank=True, editable=False, null=True)),
        migrations.AddField("venuephoto", "caption", models.TextField(blank=True)),
        migrations.AddField("venuephoto", "file_size", models.PositiveBigIntegerField(blank=True, null=True)),
        migrations.AddField("venuephoto", "width", models.PositiveIntegerField(blank=True, null=True)),
        migrations.AddField("venuephoto", "height", models.PositiveIntegerField(blank=True, null=True)),
        migrations.AddField("venuephoto", "updated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="venue_photos_updated", to=settings.AUTH_USER_MODEL)),
        migrations.AddField("venuespacephoto", "caption", models.TextField(blank=True)),
        migrations.AddField("venuespacephoto", "file_size", models.PositiveBigIntegerField(blank=True, null=True)),
        migrations.AddField("venuespacephoto", "width", models.PositiveIntegerField(blank=True, null=True)),
        migrations.AddField("venuespacephoto", "height", models.PositiveIntegerField(blank=True, null=True)),
        migrations.AddField("venuespacephoto", "updated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="venue_space_photos_updated", to=settings.AUTH_USER_MODEL)),
        migrations.RunPython(normalize_gallery_order, migrations.RunPython.noop),
        migrations.AlterField("venue", "photo_storage_namespace", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
        migrations.AlterField("venuespace", "photo_storage_namespace", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
        migrations.AddConstraint("venuephoto", models.UniqueConstraint(condition=Q(is_active=True, is_cover=False), fields=["venue", "display_order"], name="venue_photo_gallery_order_unique")),
        migrations.AddConstraint("venuespacephoto", models.UniqueConstraint(condition=Q(is_active=True, is_cover=False), fields=["space", "display_order"], name="venue_space_photo_gallery_order_unique")),
    ]
