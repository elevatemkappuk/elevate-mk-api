from django.db import migrations
from django.utils import timezone


def record_catalogue_initialization(apps, schema_editor):
    AuditEvent = apps.get_model("audit", "AuditEvent")
    Category = apps.get_model("events", "FacilityCategory")
    Facility = apps.get_model("events", "FacilityDefinition")
    Layout = apps.get_model("events", "LayoutType")
    AuditEvent.objects.get_or_create(
        provenance_source="MIGRATION",
        provenance_id="events.0009_catalogue_foundation",
        defaults={
            "actor_user_id": None,
            "action": "CATALOGUE_INITIALIZED",
            "entity_type": "EventsCatalogue",
            "entity_id": "events.0009_catalogue_foundation",
            "changes": {},
            "metadata": {
                "source": "events.0009_catalogue_foundation",
                "facility_categories": Category.objects.count(),
                "facility_definitions": Facility.objects.count(),
                "layout_types": Layout.objects.count(),
            },
            "audit_domain": "OPERATIONAL",
            "provenance_trusted": True,
            "occurred_at": timezone.now(),
        },
    )


class Migration(migrations.Migration):
    dependencies = [
        ("audit", "0032_alter_auditevent_action"),
        ("events", "0009_catalogue_foundation"),
    ]
    operations = [migrations.RunPython(record_catalogue_initialization, migrations.RunPython.noop)]
