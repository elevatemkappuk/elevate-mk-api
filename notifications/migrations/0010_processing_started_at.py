from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("notifications", "0009_allow_event_ticket_resource_pair")]

    operations = [
        migrations.AddField(
            model_name="transactionalemailjob",
            name="processing_started_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
