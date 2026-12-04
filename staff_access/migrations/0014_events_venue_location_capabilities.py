from django.db import migrations


CAPABILITIES = (
    ("EVENTS_VENUE_OPERATIONS_READ", "Events venue operations read", "Read permitted venue and space operational information."),
    ("EVENTS_VENUE_OPERATIONS_MANAGE", "Events venue operations management", "Manage permitted venue and space operational information."),
    ("EVENTS_VENUE_CONTACT_READ", "Events venue contact read", "Read permitted venue contact information."),
    ("EVENTS_VENUE_CONTACT_MANAGE", "Events venue contact management", "Manage venue contact information."),
    ("EVENTS_LOCATION_RESTRICTED_READ", "Events restricted location read", "Read restricted arrival and location information."),
    ("EVENTS_LOCATION_RESTRICTED_MANAGE", "Events restricted location management", "Manage restricted arrival and location information."),
    ("EVENTS_LOCATION_SNAPSHOT_REFRESH", "Events location snapshot refresh", "Refresh eligible historical Event and Series location snapshots."),
    ("EVENTS_VENUE_ARCHIVE", "Events venue archive", "Archive eligible venues and spaces."),
    ("EVENTS_VENUE_RESTORE", "Events venue restore", "Restore archived venues and spaces to inactive state."),
)

ROLE_DEFAULTS = {
    "CRM_MANAGER": {
        "EVENTS_VENUE_OPERATIONS_READ",
        "EVENTS_VENUE_OPERATIONS_MANAGE",
        "EVENTS_VENUE_CONTACT_READ",
        "EVENTS_VENUE_CONTACT_MANAGE",
        "EVENTS_LOCATION_RESTRICTED_READ",
        "EVENTS_LOCATION_RESTRICTED_MANAGE",
    },
    "CRM_ADMIN": {code for code, _name, _description in CAPABILITIES} | {"EVENTS_LOCATION_SNAPSHOT_REFRESH"},
}


def seed_capabilities(apps, schema_editor):
    Capability = apps.get_model("staff_access", "CapabilityDefinition")
    Role = apps.get_model("staff_access", "StaffRole")
    Default = apps.get_model("staff_access", "RoleCapabilityDefault")
    capability_rows = {}
    for code, name, description in CAPABILITIES:
        capability_rows[code], _ = Capability.objects.update_or_create(
            code=code,
            defaults={"name": name, "description": description, "is_active": True},
        )
    for role_code, codes in ROLE_DEFAULTS.items():
        role = Role.objects.get(code=role_code)
        for code in codes:
            Default.objects.update_or_create(
                role=role,
                capability=capability_rows[code],
                defaults={"is_enabled": True},
            )


def remove_capabilities(apps, schema_editor):
    Capability = apps.get_model("staff_access", "CapabilityDefinition")
    Default = apps.get_model("staff_access", "RoleCapabilityDefault")
    codes = [code for code, _name, _description in CAPABILITIES]
    capability_ids = list(Capability.objects.filter(code__in=codes).values_list("id", flat=True))
    Default.objects.filter(capability_id__in=capability_ids).delete()
    Capability.objects.filter(id__in=capability_ids).delete()


class Migration(migrations.Migration):
    dependencies = [("staff_access", "0013_events_capabilities")]
    operations = [migrations.RunPython(seed_capabilities, remove_capabilities)]
