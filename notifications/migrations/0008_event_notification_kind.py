from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("notifications", "0007_event_resource_jobs"),
        ("events", "0022_participation_reconfirmation_fields"),
    ]

    operations = [
        migrations.AddField(
            model_name="transactionalemailjob",
            name="notification_kind",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
    ]
