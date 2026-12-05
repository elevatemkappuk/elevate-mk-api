import re
import unicodedata
from django.db import migrations, models
import django.db.models.deletion
import uuid


STARTER_CATEGORIES = (
    ("Technology", 1),
    ("Accessibility", 2),
    ("Hospitality", 3),
    ("General", 4),
)

STARTER_FACILITIES = (
    ("Technology", ("Wi-Fi", "Projector", "Display screen", "Sound system", "Microphones", "Video conferencing")),
    ("Accessibility", ("Wheelchair access", "Accessible toilets", "Lift", "Hearing loop")),
    ("Hospitality", ("Kitchen", "Catering", "Bar", "Refreshments")),
    ("General", ("Parking", "EV charging", "Air conditioning", "Heating", "Outdoor space", "Breakout rooms", "Reception area", "Toilets", "Cloakroom")),
)

STARTER_LAYOUTS = (
    ("Theatre", "theatre", "Rows of chairs facing a stage", 1),
    ("Classroom", "classroom", "Tables and chairs facing a presenter", 2),
    ("Banquet", "banquet", "Tables arranged for dining", 3),
    ("Cabaret", "cabaret", "Seating arranged for dining and presentations", 4),
    ("Boardroom", "boardroom", "Seating around a central table", 5),
    ("U-shape", "u_shape", "Tables arranged in a U-shape", 6),
    ("Hollow square", "hollow_square", "Tables surrounding an open centre", 7),
    ("Standing reception", "standing_reception", "Open space for standing guests", 8),
    ("Exhibition", "exhibition", "Space arranged for exhibition stands", 9),
)


def normalize(value):
    value = unicodedata.normalize("NFKC", str(value or "")).casefold()
    value = "".join(character for character in value if character.isalnum())
    if not value:
        raise RuntimeError("Catalogue migration encountered an empty normalized name.")
    return value


def slugify(value):
    value = unicodedata.normalize("NFKC", str(value or "")).casefold()
    value = re.sub(r"[^a-z0-9]+", "-", value)
    return value.strip("-")[:140] or "catalogue-item"


def unique_slug(Definition, name):
    base = slugify(name)
    candidate = base
    suffix = 2
    while Definition.objects.filter(slug=candidate).exists():
        candidate = f"{base[: max(1, 140 - len(str(suffix)) - 1)]}-{suffix}"
        suffix += 1
    return candidate


def assert_layout_tables_empty(apps, schema_editor):
    VenueLayout = apps.get_model("events", "VenueLayoutCapacity")
    SpaceLayout = apps.get_model("events", "VenueSpaceLayoutCapacity")
    venue_count = VenueLayout.objects.count()
    space_count = SpaceLayout.objects.count()
    if venue_count or space_count:
        raise RuntimeError(
            "Catalogue layout transition requires empty layout tables; "
            f"VenueLayoutCapacity={venue_count}, VenueSpaceLayoutCapacity={space_count}."
        )


def seed_catalogue(apps, schema_editor):
    Category = apps.get_model("events", "FacilityCategory")
    Definition = apps.get_model("events", "FacilityDefinition")
    Layout = apps.get_model("events", "LayoutType")

    category_by_key = {}
    for name, display_order in STARTER_CATEGORIES:
        key = normalize(name)
        category, _ = Category.objects.get_or_create(
            normalized_name=key,
            defaults={"name": name, "display_order": display_order, "is_active": True},
        )
        category_by_key[key] = category

    for name, display_order in STARTER_CATEGORIES:
        key = normalize(name)
        existing = Category.objects.filter(normalized_name=key).first()
        if existing is not None:
            category_by_key[key] = existing

    for category_name, names in STARTER_FACILITIES:
        category = category_by_key[normalize(category_name)]
        for name in names:
            key = normalize(name)
            Definition.objects.get_or_create(
                normalized_name=key,
                defaults={
                    "name": name,
                    "slug": unique_slug(Definition, name),
                    "category_ref_id": category.pk,
                    "is_active": True,
                },
            )

    for name, icon_identifier, description, display_order in STARTER_LAYOUTS:
        Layout.objects.get_or_create(
            normalized_name=normalize(name),
            defaults={
                "name": name,
                "slug": slugify(name),
                "icon_identifier": icon_identifier,
                "description": description,
                "display_order": display_order,
                "is_active": True,
            },
        )


def backfill_facility_categories(apps, schema_editor):
    Category = apps.get_model("events", "FacilityCategory")
    Definition = apps.get_model("events", "FacilityDefinition")
    seen_names = {}
    seen_categories = {}
    for definition in Definition.objects.order_by("id").iterator():
        key = normalize(definition.name)
        if key in seen_names:
            raise RuntimeError(
                f"Facility normalized-name conflict between ids {seen_names[key]} and {definition.pk}."
            )
        seen_names[key] = definition.pk
        category = None
        if definition.category:
            category_key = normalize(definition.category)
            category = seen_categories.get(category_key)
            if category is None:
                category, _ = Category.objects.get_or_create(
                    normalized_name=category_key,
                    defaults={"name": definition.category, "is_active": True},
                )
                seen_categories[category_key] = category
        definition.normalized_name = key
        definition.category_ref_id = category.pk if category else None
        definition.save(update_fields=["normalized_name", "category_ref_id"])


def prevent_unsafe_reverse(apps, schema_editor):
    raise RuntimeError(
        "events.0009_catalogue_foundation is irreversible. Restore from a verified "
        "database backup or perform an explicitly approved forward recovery."
    )


class Migration(migrations.Migration):
    atomic = True
    dependencies = [("events", "0008_stage5_venue_photo_security_and_ordering")]

    operations = [
        migrations.CreateModel(
            name="FacilityCategory",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("public_id", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("name", models.CharField(max_length=120)),
                ("normalized_name", models.CharField(max_length=120)),
                ("description", models.TextField(blank=True)),
                ("is_active", models.BooleanField(default=True)),
                ("display_order", models.PositiveIntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={"ordering": ["display_order", "name", "id"]},
        ),
        migrations.CreateModel(
            name="LayoutType",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("public_id", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("name", models.CharField(max_length=120)),
                ("slug", models.SlugField(editable=False, max_length=140, unique=True)),
                ("normalized_name", models.CharField(max_length=120)),
                ("description", models.TextField(blank=True)),
                ("icon_identifier", models.CharField(blank=True, max_length=64)),
                ("is_active", models.BooleanField(default=True)),
                ("display_order", models.PositiveIntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={"ordering": ["display_order", "name", "id"]},
        ),
        migrations.AddField("facilitydefinition", "normalized_name", models.CharField(default="", max_length=120), preserve_default=False),
        migrations.AddField("facilitydefinition", "category_ref", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="facilities", to="events.facilitycategory")),
        migrations.AddField("venuelayoutcapacity", "layout_type", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="venue_assignments", to="events.layouttype")),
        migrations.AddField("venuelayoutcapacity", "is_active", models.BooleanField(default=True)),
        migrations.AddField("venuespacelayoutcapacity", "layout_type", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="space_assignments", to="events.layouttype")),
        migrations.AddField("venuespacelayoutcapacity", "is_active", models.BooleanField(default=True)),
        migrations.RunPython(assert_layout_tables_empty, migrations.RunPython.noop),
        migrations.RunPython(backfill_facility_categories, migrations.RunPython.noop),
        migrations.RunPython(seed_catalogue, migrations.RunPython.noop),
        migrations.RemoveField("facilitydefinition", "category"),
        migrations.RenameField("facilitydefinition", "category_ref", "category"),
        migrations.AlterField("facilitycategory", "normalized_name", models.CharField(editable=False, max_length=120)),
        migrations.AlterField("layouttype", "normalized_name", models.CharField(editable=False, max_length=120)),
        migrations.RemoveConstraint("venuelayoutcapacity", "venue_layout_capacity_unique"),
        migrations.RemoveConstraint("venuespacelayoutcapacity", "venue_space_layout_capacity_unique"),
        migrations.RemoveField("venuelayoutcapacity", "layout_code"),
        migrations.RemoveField("venuespacelayoutcapacity", "layout_code"),
        migrations.AlterField("facilitydefinition", "normalized_name", models.CharField(editable=False, max_length=120)),
        migrations.AlterField("facilitydefinition", "category", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="facilities", to="events.facilitycategory")),
        migrations.AlterField("venuelayoutcapacity", "layout_type", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="venue_assignments", to="events.layouttype")),
        migrations.AlterField("venuespacelayoutcapacity", "layout_type", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="space_assignments", to="events.layouttype")),
        migrations.AlterField("facilitydefinition", "slug", models.SlugField(editable=False, max_length=140, unique=True)),
        migrations.AddConstraint("facilitycategory", models.CheckConstraint(condition=~models.Q(normalized_name=""), name="facility_category_normalized_name_nonempty")),
        migrations.AddConstraint("facilitycategory", models.UniqueConstraint(fields=["normalized_name"], name="facility_cat_norm_unique")),
        migrations.AddIndex("facilitycategory", models.Index(fields=["is_active", "display_order", "id"], name="facility_category_order_idx")),
        migrations.AddConstraint("layouttype", models.CheckConstraint(condition=~models.Q(normalized_name=""), name="layout_type_normalized_name_nonempty")),
        migrations.AddConstraint("layouttype", models.UniqueConstraint(fields=["normalized_name"], name="layout_type_norm_unique")),
        migrations.AddIndex("layouttype", models.Index(fields=["is_active", "display_order", "id"], name="layout_type_order_idx")),
        migrations.AddConstraint("facilitydefinition", models.CheckConstraint(condition=~models.Q(normalized_name=""), name="facility_definition_normalized_name_nonempty")),
        migrations.AddConstraint("facilitydefinition", models.UniqueConstraint(fields=["normalized_name"], name="facility_def_norm_unique")),
        migrations.AlterModelOptions("venuelayoutcapacity", options={"ordering": ["venue_id", "layout_type_id", "id"]}),
        migrations.AlterModelOptions("venuespacelayoutcapacity", options={"ordering": ["space_id", "layout_type_id", "id"]}),
        migrations.AddConstraint("venuelayoutcapacity", models.UniqueConstraint(fields=["venue", "layout_type"], name="venue_layout_capacity_unique")),
        migrations.AddConstraint("venuespacelayoutcapacity", models.UniqueConstraint(fields=["space", "layout_type"], name="venue_space_layout_capacity_unique")),
        # This final guard runs before any earlier operation during reversal.
        # Legacy columns are removed, so a lossless reverse conversion is not
        # possible and Django must refuse the rollback explicitly.
        migrations.RunPython(migrations.RunPython.noop, prevent_unsafe_reverse),
    ]
