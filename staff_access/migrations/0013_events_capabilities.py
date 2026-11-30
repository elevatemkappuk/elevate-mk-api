from django.db import migrations

EVENT_CAPABILITIES = (
    ("EVENTS_READ", "Events read", "Read event records and permitted event metadata."),
    ("EVENTS_CREATE", "Events create", "Create draft event records."),
    ("EVENTS_EDIT", "Events edit", "Edit event content and schedule details."),
    ("EVENTS_SERIES_MANAGE", "Events series management", "Create and manage recurring event series."),
    ("EVENTS_MEDIA_MANAGE", "Events media management", "Manage event and series media."),
    ("EVENTS_VENUE_MANAGE", "Events venue management", "Manage reusable venues and snapshots."),
    ("EVENTS_ONLINE_ACCESS_READ", "Events online access read", "Read protected online joining information."),
    ("EVENTS_TAXONOMY_MANAGE", "Events taxonomy management", "Manage event categories and tags."),
    ("EVENTS_PUBLISH", "Events publish", "Publish and unpublish event content."),
    ("EVENTS_CANCEL", "Events cancel", "Cancel and postpone events."),
    ("EVENTS_ARCHIVE", "Events archive", "Archive event records."),
    ("EVENTS_RESTORE", "Events restore", "Restore archived event records."),
    ("EVENTS_DELETE", "Events delete", "Permanently delete eligible event records."),
)
ROLE_DEFAULTS = {
    "CRM_VIEWER": {"EVENTS_READ"},
    "CRM_MANAGER": {"EVENTS_READ", "EVENTS_CREATE", "EVENTS_EDIT", "EVENTS_SERIES_MANAGE", "EVENTS_MEDIA_MANAGE", "EVENTS_VENUE_MANAGE", "EVENTS_ONLINE_ACCESS_READ"},
    "CRM_ADMIN": {code for code, _name, _description in EVENT_CAPABILITIES},
}

def seed_events_capabilities(apps, schema_editor):
    Capability = apps.get_model("staff_access", "CapabilityDefinition")
    Role = apps.get_model("staff_access", "StaffRole")
    Default = apps.get_model("staff_access", "RoleCapabilityDefault")
    capabilities = {}
    for code, name, description in EVENT_CAPABILITIES:
        capabilities[code], _ = Capability.objects.update_or_create(code=code, defaults={"name": name, "description": description, "is_active": True})
    for role_code, codes in ROLE_DEFAULTS.items():
        role = Role.objects.get(code=role_code)
        for code in codes:
            Default.objects.update_or_create(role=role, capability=capabilities[code], defaults={"is_enabled": True})

def remove_events_capabilities(apps, schema_editor):
    Capability = apps.get_model("staff_access", "CapabilityDefinition")
    Capability.objects.filter(code__in=[code for code, _name, _description in EVENT_CAPABILITIES]).delete()

class Migration(migrations.Migration):
    dependencies = [("staff_access", "0012_staffemailchangerequest_integrity")]
    operations = [migrations.RunPython(seed_events_capabilities, remove_events_capabilities)]
