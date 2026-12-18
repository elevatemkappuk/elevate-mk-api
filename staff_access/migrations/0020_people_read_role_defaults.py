from django.db import migrations


ROLE_CODES = ("CRM_MANAGER", "CRM_VIEWER")
CAPABILITY_CODE = "PERSON_DEMOGRAPHIC_READ"


def enable_people_read_defaults(apps, schema_editor):
    CapabilityDefinition = apps.get_model("staff_access", "CapabilityDefinition")
    StaffRole = apps.get_model("staff_access", "StaffRole")
    RoleCapabilityDefault = apps.get_model("staff_access", "RoleCapabilityDefault")

    capability = CapabilityDefinition.objects.get(code=CAPABILITY_CODE)
    for role in StaffRole.objects.filter(code__in=ROLE_CODES):
        RoleCapabilityDefault.objects.update_or_create(
            role=role,
            capability=capability,
            defaults={"is_enabled": True},
        )


def remove_people_read_defaults(apps, schema_editor):
    CapabilityDefinition = apps.get_model("staff_access", "CapabilityDefinition")
    RoleCapabilityDefault = apps.get_model("staff_access", "RoleCapabilityDefault")
    RoleCapabilityDefault.objects.filter(
        role__code__in=ROLE_CODES,
        capability__code=CAPABILITY_CODE,
    ).delete()


class Migration(migrations.Migration):
    dependencies = [("staff_access", "0019_event_participation_capabilities")]

    operations = [migrations.RunPython(enable_people_read_defaults, remove_people_read_defaults)]
