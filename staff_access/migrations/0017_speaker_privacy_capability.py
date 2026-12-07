from django.db import migrations


def add_speaker_privacy_capability(apps, schema_editor):
    Capability = apps.get_model("staff_access", "CapabilityDefinition")
    Capability.objects.update_or_create(
        code="SPEAKER_PRIVACY_MANAGE",
        defaults={
            "name": "Speaker privacy management",
            "description": "Apply or remove privacy restrictions on Speaker records.",
            "is_active": True,
        },
    )


def remove_speaker_privacy_capability(apps, schema_editor):
    apps.get_model("staff_access", "CapabilityDefinition").objects.filter(code="SPEAKER_PRIVACY_MANAGE").delete()


class Migration(migrations.Migration):
    dependencies = [("staff_access", "0016_event_taxonomy_capabilities")]
    operations = [migrations.RunPython(add_speaker_privacy_capability, remove_speaker_privacy_capability)]
