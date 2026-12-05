import unicodedata

from django.db import migrations, models
from django.utils.text import slugify
from django.utils import timezone


# These are deliberately small, deterministic defaults. Existing rows are not
# reactivated or renamed when this migration is applied.
STARTER_CATEGORIES = (
    ("Celebrations", "celebrations", "Celebratory and milestone events."),
    ("Community events", "community-events", "Events serving or bringing together a community."),
    ("Conferences", "conferences", "Conferences and large professional gatherings."),
    ("Exhibitions", "exhibitions", "Exhibitions and showcases."),
    ("Networking", "networking", "Networking and relationship-building events."),
    ("Panel discussions", "panel-discussions", "Moderated discussions with multiple speakers."),
    ("Seminars", "seminars", "Talks and focused educational sessions."),
    ("Social events", "social-events", "Social gatherings and activities."),
    ("Webinars", "webinars", "Online seminars and presentations."),
    ("Workshops", "workshops", "Interactive learning and practical sessions."),
)
STARTER_TAGS = (
    ("Business growth", "business-growth", "Business growth and commercial development."),
    ("Career development", "career-development", "Career skills and progression."),
    ("Community", "community", "Community-focused content."),
    ("Digital skills", "digital-skills", "Digital skills and capability building."),
    ("Entrepreneurship", "entrepreneurship", "Entrepreneurship and founders."),
    ("Finance", "finance", "Finance and financial capability."),
    ("Health and wellbeing", "health-and-wellbeing", "Health and wellbeing topics."),
    ("Innovation", "innovation", "Innovation and new ideas."),
    ("Investment", "investment", "Investment and investing topics."),
    ("Leadership", "leadership", "Leadership development and practice."),
    ("Marketing", "marketing", "Marketing and communications."),
    ("Mentoring", "mentoring", "Mentoring and coaching."),
    ("Personal development", "personal-development", "Personal growth and development."),
    ("Professional development", "professional-development", "Professional learning and development."),
    ("Technology", "technology", "Technology and digital innovation."),
)


def normalize_name(value):
    normalized = unicodedata.normalize("NFKC", str(value or "")).casefold()
    normalized = "".join(character for character in normalized if character.isalnum())
    if not normalized:
        raise RuntimeError("Event taxonomy names must contain at least one letter or number.")
    return normalized


def available_slug(model, requested, max_length):
    base = slugify(requested)[:max_length].strip("-") or "item"
    candidate = base
    suffix = 2
    while model.objects.filter(slug=candidate).exists():
        suffix_text = f"-{suffix}"
        candidate = f"{base[:max_length - len(suffix_text)]}{suffix_text}"
        suffix += 1
    return candidate


def backfill_and_seed_taxonomy(apps, schema_editor):
    Category = apps.get_model("events", "EventCategory")
    Tag = apps.get_model("events", "EventTag")

    for model in (Category, Tag):
        seen = {}
        for row in model.objects.order_by("id"):
            normalized = normalize_name(row.name)
            previous_id = seen.get(normalized)
            if previous_id is not None:
                raise RuntimeError(
                    f"Cannot add normalized taxonomy uniqueness: {model.__name__} rows "
                    f"{previous_id} and {row.pk} normalize to {normalized!r}."
                )
            seen[normalized] = row.pk
            row.normalized_name = normalized
            row.save(update_fields=["normalized_name"])

    for name, requested_slug, description in STARTER_CATEGORIES:
        normalized = normalize_name(name)
        Category.objects.get_or_create(
            normalized_name=normalized,
            defaults={
                "name": name,
                "slug": available_slug(Category, requested_slug, 140),
                "description": description,
                "is_active": True,
            },
        )
    for name, requested_slug, description in STARTER_TAGS:
        normalized = normalize_name(name)
        Tag.objects.get_or_create(
            normalized_name=normalized,
            defaults={
                "name": name,
                "slug": available_slug(Tag, requested_slug, 100),
                "description": description,
                "is_active": True,
            },
        )

    AuditEvent = apps.get_model("audit", "AuditEvent")
    provenance_id = "events.0011_event_taxonomy_foundation"
    AuditEvent.objects.get_or_create(
        provenance_source="MIGRATION",
        provenance_id=provenance_id,
        defaults={
            "actor_user_id": None,
            "action": "CATALOGUE_INITIALIZED",
            "entity_type": "EventsTaxonomy",
            "entity_id": provenance_id,
            "changes": {},
            "metadata": {
                "source": provenance_id,
                "starter_categories": len(STARTER_CATEGORIES),
                "starter_tags": len(STARTER_TAGS),
            },
            "audit_domain": "OPERATIONAL",
            "provenance_trusted": True,
            "occurred_at": timezone.now(),
        },
    )


class Migration(migrations.Migration):
    dependencies = [
        ("audit", "0032_alter_auditevent_action"),
        ("events", "0010_catalogue_initialization_audit"),
    ]

    operations = [
        migrations.AddField(
            model_name="eventcategory",
            name="normalized_name",
            field=models.CharField(default="", max_length=120),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="eventtag",
            name="description",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="eventtag",
            name="normalized_name",
            field=models.CharField(default="", max_length=80),
            preserve_default=False,
        ),
        migrations.RunPython(backfill_and_seed_taxonomy, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="eventcategory",
            name="normalized_name",
            field=models.CharField(editable=False, max_length=120),
        ),
        migrations.AlterField(
            model_name="eventtag",
            name="normalized_name",
            field=models.CharField(editable=False, max_length=80),
        ),
        migrations.AddConstraint(
            model_name="eventcategory",
            constraint=models.CheckConstraint(
                condition=~models.Q(normalized_name=""),
                name="event_category_normalized_name_nonempty",
            ),
        ),
        migrations.AddConstraint(
            model_name="eventcategory",
            constraint=models.UniqueConstraint(fields=("normalized_name",), name="event_category_norm_unique"),
        ),
        migrations.AddConstraint(
            model_name="eventtag",
            constraint=models.CheckConstraint(
                condition=~models.Q(normalized_name=""),
                name="event_tag_normalized_name_nonempty",
            ),
        ),
        migrations.AddConstraint(
            model_name="eventtag",
            constraint=models.UniqueConstraint(fields=("normalized_name",), name="event_tag_norm_unique"),
        ),
        migrations.AddIndex(
            model_name="eventcategory",
            index=models.Index(fields=("is_active", "name", "id"), name="event_category_active_name_idx"),
        ),
        migrations.AddIndex(
            model_name="eventtag",
            index=models.Index(fields=("is_active", "name", "id"), name="event_tag_active_name_idx"),
        ),
    ]
