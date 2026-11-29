from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("notifications", "0005_administrative_password_reset")]

    operations = [
        migrations.AlterField(
            model_name="transactionalemailjob",
            name="job_type",
            field=models.CharField(
                choices=[
                    ("COMMUNITY_ACTIVATION", "Community activation"),
                    ("COMMUNITY_EMAIL_CHANGE", "Community email change verification"),
                    ("COMMUNITY_EMAIL_CHANGE_SECURITY", "Community email change security notification"),
                    ("STAFF_INVITATION", "Staff invitation"),
                    ("STAFF_EMAIL_CHANGE", "Staff email change verification"),
                    ("ADMIN_PASSWORD_RESET", "Administrative password reset"),
                    ("STAFF_EMAIL_CHANGE_SECURITY", "Staff email change security notification"),
                ],
                default="COMMUNITY_ACTIVATION",
                max_length=50,
            ),
        ),
    ]
