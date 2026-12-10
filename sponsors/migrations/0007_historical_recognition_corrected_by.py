from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("sponsors", "0006_event_sponsor_snapshot_facts")]
    operations = [migrations.AddField(
        model_name="historicaleventsponsorrecognition",
        name="corrected_by",
        field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="historical_sponsor_recognition_corrections", to=settings.AUTH_USER_MODEL),
    )]
