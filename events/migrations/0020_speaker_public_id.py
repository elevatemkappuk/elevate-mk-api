import uuid

from django.db import migrations, models


def populate_public_ids(apps, schema_editor):
    Speaker = apps.get_model("events", "Speaker")
    seen = set()
    for speaker in Speaker.objects.filter(public_id__isnull=True).iterator():
        value = uuid.uuid4()
        while value in seen:
            value = uuid.uuid4()
        seen.add(value)
        Speaker.objects.filter(pk=speaker.pk).update(public_id=value)


class Migration(migrations.Migration):
    dependencies = [("events", "0019_consumer_content_governance")]
    operations = [
        migrations.AddField(
            model_name="speaker",
            name="public_id",
            field=models.UUIDField(null=True, editable=False),
        ),
        migrations.RunPython(populate_public_ids, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="speaker",
            name="public_id",
            field=models.UUIDField(default=uuid.uuid4, editable=False, unique=True),
        ),
    ]
