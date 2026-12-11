from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):
    dependencies = [("events", "0021_registration_ticket_foundation")]

    operations = [
        migrations.AddField(model_name="eventparticipation", name="registration_version", field=models.PositiveBigIntegerField(default=1, editable=False)),
        migrations.AddField(model_name="eventparticipation", name="reconfirmation_version", field=models.PositiveBigIntegerField(default=0, editable=False)),
        migrations.AddField(model_name="eventparticipation", name="reconfirmation_deadline", field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="eventparticipation", name="registration_expires_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.AddConstraint(model_name="eventparticipation", constraint=models.CheckConstraint(condition=Q(registration_version__gte=1), name="event_part_registration_version_positive")),
        migrations.AddConstraint(model_name="eventparticipation", constraint=models.CheckConstraint(condition=Q(reconfirmation_version__gte=0), name="event_part_reconfirmation_version_nonnegative")),
    ]
