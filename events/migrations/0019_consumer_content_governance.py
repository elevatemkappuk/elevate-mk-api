from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("events", "0018_eventmedia_revision")]

    operations = [
        migrations.AddField(
            model_name="event",
            name="public_promotion_enabled",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="event",
            name="promotional_summary",
            field=models.CharField(blank=True, max_length=500),
        ),
        migrations.AddField(
            model_name="event",
            name="promotional_cover_media",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="promoted_event_covers",
                to="events.eventmedia",
            ),
        ),
        migrations.AddField(
            model_name="speaker",
            name="consumer_visibility_enabled",
            field=models.BooleanField(default=False),
        ),
    ]
