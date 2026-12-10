from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("sponsors", "0001_initial")]

    operations = [
        migrations.AddField(
            model_name="sponsor",
            name="website_url",
            field=models.URLField(blank=True, max_length=500),
        ),
    ]
