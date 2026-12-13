from django.db import migrations


def add_capability(apps, schema_editor):
    Capability = apps.get_model("staff_access", "CapabilityDefinition")
    capability, _ = Capability.objects.update_or_create(
        code="EVENTS_CONSUMER_CONTENT_MANAGE",
        defaults={
            "name": "Events consumer content management",
            "description": "Approve Event content for controlled consumer visibility.",
            "is_active": True,
        },
    )
    admin_role = apps.get_model("staff_access", "StaffRole").objects.get(code="CRM_ADMIN")
    apps.get_model("staff_access", "RoleCapabilityDefault").objects.update_or_create(
        role=admin_role,
        capability=capability,
        defaults={"is_enabled": True},
    )


def remove_capability(apps, schema_editor):
    Capability = apps.get_model("staff_access", "CapabilityDefinition")
    capability = Capability.objects.filter(code="EVENTS_CONSUMER_CONTENT_MANAGE").first()
    if capability is not None:
        apps.get_model("staff_access", "RoleCapabilityDefault").objects.filter(capability=capability).delete()
        capability.delete()


class Migration(migrations.Migration):
    dependencies = [("staff_access", "0017_speaker_privacy_capability")]
    operations = [migrations.RunPython(add_capability, remove_capability)]
