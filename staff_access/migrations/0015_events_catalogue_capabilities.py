from django.db import migrations


CAPABILITIES = (
    (
        "EVENTS_FACILITY_CATALOGUE_MANAGE",
        "Events facility catalogue management",
        "Manage centralized facility categories and facility definitions.",
    ),
    (
        "EVENTS_LAYOUT_CATALOGUE_MANAGE",
        "Events layout catalogue management",
        "Manage centralized layout types.",
    ),
)


def seed_catalogue_capabilities(apps, schema_editor):
    Capability = apps.get_model("staff_access", "CapabilityDefinition")
    Role = apps.get_model("staff_access", "StaffRole")
    Default = apps.get_model("staff_access", "RoleCapabilityDefault")
    admin_role = Role.objects.get(code="CRM_ADMIN")
    for code, name, description in CAPABILITIES:
        capability, _ = Capability.objects.update_or_create(
            code=code,
            defaults={"name": name, "description": description, "is_active": True},
        )
        Default.objects.update_or_create(
            role=admin_role,
            capability=capability,
            defaults={"is_enabled": True},
        )


def remove_catalogue_capabilities(apps, schema_editor):
    Capability = apps.get_model("staff_access", "CapabilityDefinition")
    Default = apps.get_model("staff_access", "RoleCapabilityDefault")
    capability_ids = list(Capability.objects.filter(code__in=[code for code, _name, _description in CAPABILITIES]).values_list("id", flat=True))
    Default.objects.filter(capability_id__in=capability_ids).delete()
    Capability.objects.filter(id__in=capability_ids).delete()


class Migration(migrations.Migration):
    dependencies = [("staff_access", "0014_events_venue_location_capabilities")]
    operations = [migrations.RunPython(seed_catalogue_capabilities, remove_catalogue_capabilities)]
