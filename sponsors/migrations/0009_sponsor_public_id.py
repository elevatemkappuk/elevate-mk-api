import uuid

from django.db import migrations, models


def populate_public_ids(apps, schema_editor):
    Sponsor = apps.get_model("sponsors", "Sponsor")
    seen = set()
    for sponsor in Sponsor.objects.filter(public_id__isnull=True).iterator():
        value = uuid.uuid4()
        while value in seen:
            value = uuid.uuid4()
        seen.add(value)
        Sponsor.objects.filter(pk=sponsor.pk).update(public_id=value)


class Migration(migrations.Migration):
    dependencies = [("sponsors", "0008_sponsor_linkedin_url")]
    operations = [
        migrations.AddField(
            model_name="sponsor",
            name="public_id",
            field=models.UUIDField(null=True, editable=False),
        ),
        migrations.RunPython(populate_public_ids, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="sponsor",
            name="public_id",
            field=models.UUIDField(default=uuid.uuid4, editable=False, unique=True),
        ),
    ]
