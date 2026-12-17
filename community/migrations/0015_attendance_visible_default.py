from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("community", "0014_attendance_visibility"),
    ]

    operations = [
        migrations.AlterField(
            model_name="communityprofile",
            name="attendance_visible",
            field=models.BooleanField(default=True),
        ),
    ]
