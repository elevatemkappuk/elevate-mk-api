from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("sponsors", "0007_historical_recognition_corrected_by")]

    operations = [
        migrations.AddField(
            model_name="sponsor",
            name="linkedin_url",
            field=models.URLField(blank=True, default="", max_length=500),
            preserve_default=False,
        ),
    ]
