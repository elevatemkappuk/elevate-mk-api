from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import django.core.validators


class Migration(migrations.Migration):
    dependencies = [
        ("events", "0011_event_taxonomy_foundation"),
        ("professional_profiles", "0002_seed_industries_and_finalize_career_stage"),
        ("skills", "0002_seed_skills"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="Speaker",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("first_name", models.CharField(max_length=150)),
                ("last_name", models.CharField(max_length=150)),
                ("professional_headline", models.CharField(blank=True, max_length=255)),
                ("job_title", models.CharField(blank=True, max_length=255)),
                ("company_or_organisation", models.CharField(blank=True, max_length=255)),
                ("biography", models.TextField(blank=True)),
                ("linkedin_url", models.URLField(blank=True, max_length=500, validators=[django.core.validators.URLValidator(schemes=["http", "https"])])),
                ("website_url", models.URLField(blank=True, max_length=500, validators=[django.core.validators.URLValidator(schemes=["http", "https"])])),
                ("is_archived", models.BooleanField(default=False)),
                ("privacy_restricted", models.BooleanField(default=False)),
                ("revision", models.PositiveBigIntegerField(default=1, editable=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="speakers_created", to=settings.AUTH_USER_MODEL)),
                ("industry", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="speakers", to="professional_profiles.industry")),
                ("updated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="speakers_updated", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "ordering": ["last_name", "first_name", "id"],
                "indexes": [
                    models.Index(fields=["is_archived", "last_name", "first_name", "id"], name="speaker_active_name_idx"),
                    models.Index(fields=["privacy_restricted", "is_archived", "id"], name="speaker_privacy_idx"),
                ],
            },
        ),
        migrations.CreateModel(
            name="SpeakerSkill",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("skill", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="speaker_skill_links", to="skills.skill")),
                ("speaker", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="speaker_skills", to="events.speaker")),
            ],
            options={
                "ordering": ["skill__name", "skill_id"],
                "constraints": [models.UniqueConstraint(fields=("speaker", "skill"), name="speaker_skill_unique")],
            },
        ),
        migrations.AddField(
            model_name="speaker",
            name="areas_of_expertise",
            field=models.ManyToManyField(blank=True, related_name="speakers", through="events.SpeakerSkill", to="skills.skill"),
        ),
    ]
