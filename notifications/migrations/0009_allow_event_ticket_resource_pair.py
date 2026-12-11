from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):
    dependencies = [("notifications", "0008_event_notification_kind")]

    operations = [
        migrations.RemoveConstraint(
            model_name="transactionalemailjob",
            name="transactional_email_job_single_resource",
        ),
        migrations.AddConstraint(
            model_name="transactionalemailjob",
            constraint=models.CheckConstraint(
                condition=(
                    Q(invitation__isnull=False, email_change_request__isnull=True, staff_invitation__isnull=True, staff_email_change_request__isnull=True, password_reset_user__isnull=True, participation__isnull=True, ticket__isnull=True)
                    | Q(invitation__isnull=True, email_change_request__isnull=False, staff_invitation__isnull=True, staff_email_change_request__isnull=True, password_reset_user__isnull=True, participation__isnull=True, ticket__isnull=True)
                    | Q(invitation__isnull=True, email_change_request__isnull=True, staff_invitation__isnull=False, staff_email_change_request__isnull=True, password_reset_user__isnull=True, participation__isnull=True, ticket__isnull=True)
                    | Q(invitation__isnull=True, email_change_request__isnull=True, staff_invitation__isnull=True, staff_email_change_request__isnull=False, password_reset_user__isnull=True, participation__isnull=True, ticket__isnull=True)
                    | Q(invitation__isnull=True, email_change_request__isnull=True, staff_invitation__isnull=True, staff_email_change_request__isnull=True, password_reset_user__isnull=False, participation__isnull=True, ticket__isnull=True)
                    | Q(invitation__isnull=True, email_change_request__isnull=True, staff_invitation__isnull=True, staff_email_change_request__isnull=True, password_reset_user__isnull=True, participation__isnull=False, ticket__isnull=True)
                    | Q(invitation__isnull=True, email_change_request__isnull=True, staff_invitation__isnull=True, staff_email_change_request__isnull=True, password_reset_user__isnull=True, participation__isnull=True, ticket__isnull=False)
                    | Q(invitation__isnull=True, email_change_request__isnull=True, staff_invitation__isnull=True, staff_email_change_request__isnull=True, password_reset_user__isnull=True, participation__isnull=False, ticket__isnull=False)
                ),
                name="transactional_email_job_single_resource",
            ),
        ),
    ]
