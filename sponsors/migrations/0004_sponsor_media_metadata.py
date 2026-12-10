from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):
    dependencies = [("sponsors", "0003_sponsorshiparrangement_agreement_date")]

    operations = [
        migrations.AddField(
            model_name="sponsorbranding",
            name="height",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="sponsorbranding",
            name="width",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddConstraint(
            model_name="sponsorshipagreementdocument",
            constraint=models.CheckConstraint(
                condition=Q(("revision__gt", 0)),
                name="sponsor_agreement_document_revision_positive",
            ),
        ),
        migrations.AddConstraint(
            model_name="sponsorshipagreementdocument",
            constraint=models.CheckConstraint(
                condition=Q(("file_size__isnull", True), ("file_size__gt", 0), _connector="OR"),
                name="sponsor_agreement_document_file_size_positive",
            ),
        ),
        migrations.AddIndex(
            model_name="sponsorshipagreementdocument",
            index=models.Index(
                fields=["arrangement", "is_active", "id"],
                name="sponsor_agreement_active_idx",
            ),
        ),
    ]
