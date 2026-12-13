from django.db import migrations


CAPABILITIES = (
    ("EVENTS_PARTICIPATION_READ", "Events participation read", "Read permitted event participation and ticket status."),
    ("EVENTS_PARTICIPATION_MANAGE", "Events participation management", "Manage permitted event participation records."),
    ("EVENTS_TICKET_RESEND", "Events ticket resend", "Resend permitted event ticket notifications."),
    ("EVENTS_TICKET_REPLACE", "Events ticket replacement", "Replace permitted event tickets through an audited workflow."),
    ("EVENTS_PARTICIPATION_OVERRIDE", "Events participation override", "Apply governed participation overrides with justification and audit."),
)
ROLE_DEFAULTS = {
    "CRM_VIEWER": {"EVENTS_PARTICIPATION_READ"},
    "CRM_MANAGER": {"EVENTS_PARTICIPATION_READ", "EVENTS_PARTICIPATION_MANAGE", "EVENTS_TICKET_RESEND"},
    "CRM_ADMIN": {code for code, _name, _description in CAPABILITIES},
}


def seed_capabilities(apps, schema_editor):
    Capability = apps.get_model("staff_access", "CapabilityDefinition")
    Role = apps.get_model("staff_access", "StaffRole")
    Default = apps.get_model("staff_access", "RoleCapabilityDefault")
    rows = {}
    for code, name, description in CAPABILITIES:
        rows[code], _ = Capability.objects.update_or_create(code=code, defaults={"name": name, "description": description, "is_active": True})
    for role_code, codes in ROLE_DEFAULTS.items():
        role = Role.objects.get(code=role_code)
        for code in codes:
            Default.objects.update_or_create(role=role, capability=rows[code], defaults={"is_enabled": True})


def remove_capabilities(apps, schema_editor):
    Capability = apps.get_model("staff_access", "CapabilityDefinition")
    Default = apps.get_model("staff_access", "RoleCapabilityDefault")
    ids = list(Capability.objects.filter(code__in=[code for code, _name, _description in CAPABILITIES]).values_list("id", flat=True))
    Default.objects.filter(capability_id__in=ids).delete()
    Capability.objects.filter(id__in=ids).delete()


class Migration(migrations.Migration):
    dependencies = [("staff_access", "0018_events_consumer_content_capability")]
    operations = [migrations.RunPython(seed_capabilities, remove_capabilities)]
