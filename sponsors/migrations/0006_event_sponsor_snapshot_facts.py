from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("sponsors", "0005_alter_sponsorshipagreementdocument_options")]
    operations = [
        migrations.AddField(
            model_name="eventsponsorrecognitionsnapshot",
            name="historical_facts",
            field=models.JSONField(blank=True, default=dict, editable=False),
        ),
    ]
