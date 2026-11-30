from django.db import migrations, models


def _backfill_email_change_integrity(apps, schema_editor):
    request_model = apps.get_model("staff_access", "StaffEmailChangeRequest")
    for change in request_model.objects.select_related("user").filter(existing_email=""):
        change.existing_email = change.user.email
        change.reason = change.reason or "Legacy administrative email-change request."
        change.save(update_fields=["existing_email", "reason"])


class Migration(migrations.Migration):
    dependencies = [("staff_access", "0011_staffinvitation_target_and_reason")]

    operations = [
        migrations.AddField(
            model_name="staffemailchangerequest",
            name="existing_email",
            field=models.EmailField(default="", max_length=254),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="staffemailchangerequest",
            name="reason",
            field=models.TextField(default=""),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="staffemailchangerequest",
            name="cancelled_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(
            code=_backfill_email_change_integrity,
            reverse_code=migrations.RunPython.noop,
        ),
    ]
