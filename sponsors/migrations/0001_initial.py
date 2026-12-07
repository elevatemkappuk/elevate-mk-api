import django.db.models.deletion
from decimal import Decimal
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('events', '0014_speaker_photo'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='EventSponsorRecognitionSnapshot',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('historical_cutoff_at', models.DateTimeField()),
                ('source_event_start_at', models.DateTimeField()),
                ('source_event_end_at', models.DateTimeField(blank=True, null=True)),
                ('source_event_status', models.CharField(max_length=20)),
                ('source_event_updated_at', models.DateTimeField()),
                ('capture_reason', models.CharField(choices=[('COMPLETION', 'Event completion'), ('CORRECTION', 'Administrative correction'), ('RETROSPECTIVE', 'Retrospective publication')], default='COMPLETION', max_length=16)),
                ('is_final', models.BooleanField(default=True)),
                ('revision', models.PositiveBigIntegerField(default=1, editable=False)),
                ('recorded_at', models.DateTimeField(auto_now_add=True)),
                ('event', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='sponsor_recognition_snapshot', to='events.event')),
            ],
        ),
        migrations.CreateModel(
            name='Sponsor',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('sponsor_type', models.CharField(choices=[('INDIVIDUAL', 'Individual'), ('ORGANIZATION', 'Organization')], max_length=20)),
                ('first_name', models.CharField(blank=True, max_length=150)),
                ('last_name', models.CharField(blank=True, max_length=150)),
                ('organization_name', models.CharField(blank=True, max_length=255)),
                ('description', models.TextField(blank=True)),
                ('industry', models.CharField(blank=True, max_length=150)),
                ('location', models.CharField(blank=True, max_length=255)),
                ('individual_email', models.EmailField(blank=True, max_length=254)),
                ('individual_phone', models.CharField(blank=True, max_length=80)),
                ('organization_contact_email', models.EmailField(blank=True, max_length=254)),
                ('organization_contact_phone', models.CharField(blank=True, max_length=80)),
                ('organization_representative_name', models.CharField(blank=True, max_length=255)),
                ('organization_representative_job_title', models.CharField(blank=True, max_length=255)),
                ('organization_representative_email', models.EmailField(blank=True, max_length=254)),
                ('organization_representative_phone', models.CharField(blank=True, max_length=80)),
                ('is_archived', models.BooleanField(default=False)),
                ('revision', models.PositiveBigIntegerField(default=1, editable=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='sponsors_created', to=settings.AUTH_USER_MODEL)),
                ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='sponsors_updated', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'ordering': ['organization_name', 'last_name', 'first_name', 'id'],
            },
        ),
        migrations.CreateModel(
            name='HistoricalEventSponsorRecognition',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('historical_display_name', models.CharField(max_length=255)),
                ('historical_branding_storage_object_key', models.CharField(blank=True, max_length=500)),
                ('recognition_order', models.PositiveIntegerField(blank=True, null=True)),
                ('public_recognition_authorized', models.BooleanField(default=False)),
                ('recognition_withdrawn', models.BooleanField(default=False)),
                ('effective_at', models.DateTimeField()),
                ('revision', models.PositiveBigIntegerField(default=1, editable=False)),
                ('corrected_at', models.DateTimeField(blank=True, null=True)),
                ('correction_reason', models.TextField(blank=True)),
                ('recorded_at', models.DateTimeField(auto_now_add=True)),
                ('event', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='historical_sponsor_recognitions', to='events.event')),
                ('snapshot', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='recognitions', to='sponsors.eventsponsorrecognitionsnapshot')),
                ('sponsor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='historical_event_recognitions', to='sponsors.sponsor')),
            ],
        ),
        migrations.CreateModel(
            name='SponsorBranding',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('storage_object_key', models.CharField(max_length=500, unique=True)),
                ('original_filename', models.CharField(blank=True, max_length=255)),
                ('mime_type', models.CharField(blank=True, max_length=120)),
                ('file_size', models.PositiveBigIntegerField(blank=True, null=True)),
                ('alt_text', models.CharField(blank=True, max_length=255)),
                ('revision', models.PositiveBigIntegerField(default=1, editable=False)),
                ('is_active', models.BooleanField(default=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('sponsor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='branding_records', to='sponsors.sponsor')),
                ('uploaded_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='sponsor_branding_uploaded', to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.CreateModel(
            name='SponsorshipArrangement',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('scope', models.CharField(choices=[('EVENT', 'Event'), ('EVENT_SERIES', 'Event Series'), ('ORGANIZATION_WIDE', 'Organization-wide')], max_length=20)),
                ('contribution_type', models.CharField(choices=[('FINANCIAL', 'Financial'), ('NON_FINANCIAL', 'Non-financial'), ('MIXED', 'Mixed')], max_length=16)),
                ('agreement_summary', models.TextField(blank=True)),
                ('agreed_amount', models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True)),
                ('received_amount', models.DecimalField(decimal_places=2, default=Decimal('0.00'), max_digits=12)),
                ('payment_due_date', models.DateField(blank=True, null=True)),
                ('start_date', models.DateField(blank=True, null=True)),
                ('end_date', models.DateField(blank=True, null=True)),
                ('status', models.CharField(choices=[('DRAFT', 'Draft'), ('CONFIRMED', 'Confirmed'), ('TERMINATED', 'Terminated'), ('CANCELLED', 'Cancelled')], default='DRAFT', max_length=12)),
                ('publication_authorized', models.BooleanField(default=False)),
                ('revision', models.PositiveBigIntegerField(default=1, editable=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='sponsorship_arrangements_created', to=settings.AUTH_USER_MODEL)),
                ('event', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='sponsorship_arrangements', to='events.event')),
                ('event_series', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='sponsorship_arrangements', to='events.eventseries')),
                ('sponsor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='arrangements', to='sponsors.sponsor')),
                ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='sponsorship_arrangements_updated', to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.CreateModel(
            name='SponsorshipAgreementDocument',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('storage_object_key', models.CharField(max_length=500, unique=True)),
                ('original_filename', models.CharField(max_length=255)),
                ('mime_type', models.CharField(blank=True, max_length=120)),
                ('file_size', models.PositiveBigIntegerField(blank=True, null=True)),
                ('revision', models.PositiveBigIntegerField(default=1, editable=False)),
                ('is_active', models.BooleanField(default=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('uploaded_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='sponsorship_documents_uploaded', to=settings.AUTH_USER_MODEL)),
                ('arrangement', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='agreement_documents', to='sponsors.sponsorshiparrangement')),
            ],
        ),
        migrations.CreateModel(
            name='HistoricalEventSponsorshipSource',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('provenance', models.CharField(choices=[('DIRECT', 'Direct'), ('INHERITED', 'Inherited')], max_length=10)),
                ('source_revision', models.PositiveBigIntegerField(default=1)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('recognition', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='source_arrangements', to='sponsors.historicaleventsponsorrecognition')),
                ('arrangement', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='historical_recognition_sources', to='sponsors.sponsorshiparrangement')),
            ],
        ),
        migrations.CreateModel(
            name='EventSponsorshipExclusion',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('reason', models.TextField()),
                ('is_active', models.BooleanField(default=True)),
                ('revision', models.PositiveBigIntegerField(default=1, editable=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('event', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='sponsorship_exclusions', to='events.event')),
                ('arrangement', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='event_exclusions', to='sponsors.sponsorshiparrangement')),
            ],
        ),
        migrations.CreateModel(
            name='EventRecognitionSuppression',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('reason', models.TextField()),
                ('is_active', models.BooleanField(default=True)),
                ('revision', models.PositiveBigIntegerField(default=1, editable=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('event', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='recognition_suppressions', to='events.event')),
                ('arrangement', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='recognition_suppressions', to='sponsors.sponsorshiparrangement')),
            ],
        ),
        migrations.CreateModel(
            name='ElevateCommitment',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('description', models.TextField()),
                ('estimated_value_gbp', models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True)),
                ('target_date', models.DateField(blank=True, null=True)),
                ('status', models.CharField(choices=[('AGREED', 'Agreed'), ('PARTIALLY_FULFILLED', 'Partially fulfilled'), ('FULFILLED', 'Fulfilled'), ('NOT_FULFILLED', 'Not fulfilled'), ('CANCELLED', 'Cancelled')], default='AGREED', max_length=24)),
                ('revision', models.PositiveBigIntegerField(default=1, editable=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('arrangement', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='elevate_commitments', to='sponsors.sponsorshiparrangement')),
            ],
        ),
        migrations.CreateModel(
            name='SponsorshipContribution',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('description', models.TextField()),
                ('estimated_value_gbp', models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True)),
                ('target_date', models.DateField(blank=True, null=True)),
                ('status', models.CharField(choices=[('AGREED', 'Agreed'), ('PARTIALLY_FULFILLED', 'Partially fulfilled'), ('FULFILLED', 'Fulfilled'), ('NOT_FULFILLED', 'Not fulfilled'), ('CANCELLED', 'Cancelled')], default='AGREED', max_length=24)),
                ('revision', models.PositiveBigIntegerField(default=1, editable=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('arrangement', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='contributions', to='sponsors.sponsorshiparrangement')),
            ],
        ),
        migrations.AddConstraint(
            model_name='eventsponsorrecognitionsnapshot',
            constraint=models.CheckConstraint(condition=models.Q(('source_event_end_at__isnull', True), ('source_event_end_at__gt', models.F('source_event_start_at')), _connector='OR'), name='sponsor_snapshot_event_dates'),
        ),
        migrations.AddIndex(
            model_name='sponsor',
            index=models.Index(fields=['sponsor_type', 'is_archived', 'id'], name='sponsor_type_archive_idx'),
        ),
        migrations.AddIndex(
            model_name='sponsor',
            index=models.Index(fields=['organization_name', 'last_name', 'first_name', 'id'], name='sponsor_name_idx'),
        ),
        migrations.AddConstraint(
            model_name='sponsor',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('first_name__gt', ''), ('last_name__gt', ''), ('organization_name', ''), ('sponsor_type', 'INDIVIDUAL')), models.Q(('first_name', ''), ('last_name', ''), ('organization_name__gt', ''), ('sponsor_type', 'ORGANIZATION')), _connector='OR'), name='sponsor_identity_shape'),
        ),
        migrations.AddConstraint(
            model_name='sponsor',
            constraint=models.CheckConstraint(condition=models.Q(('revision__gt', 0)), name='sponsor_revision_positive'),
        ),
        migrations.AddConstraint(
            model_name='historicaleventsponsorrecognition',
            constraint=models.UniqueConstraint(fields=('event', 'sponsor'), name='historical_event_sponsor_unique'),
        ),
        migrations.AddIndex(
            model_name='sponsorbranding',
            index=models.Index(fields=['sponsor', 'is_active', 'id'], name='sponsor_branding_active_idx'),
        ),
        migrations.AddConstraint(
            model_name='sponsorbranding',
            constraint=models.UniqueConstraint(condition=models.Q(('is_active', True)), fields=('sponsor',), name='sponsor_branding_one_active'),
        ),
        migrations.AddConstraint(
            model_name='sponsorbranding',
            constraint=models.CheckConstraint(condition=models.Q(('revision__gt', 0)), name='sponsor_branding_revision_positive'),
        ),
        migrations.AddConstraint(
            model_name='sponsorbranding',
            constraint=models.CheckConstraint(condition=models.Q(('file_size__isnull', True), ('file_size__gt', 0), _connector='OR'), name='sponsor_branding_file_size_positive'),
        ),
        migrations.AddIndex(
            model_name='sponsorshiparrangement',
            index=models.Index(fields=['sponsor', 'status', 'start_date', 'id'], name='sponsor_arrangement_state_idx'),
        ),
        migrations.AddIndex(
            model_name='sponsorshiparrangement',
            index=models.Index(fields=['event', 'status', 'start_date'], name='sponsor_arrangement_event_idx'),
        ),
        migrations.AddIndex(
            model_name='sponsorshiparrangement',
            index=models.Index(fields=['event_series', 'status', 'start_date'], name='sponsor_arrangement_series_idx'),
        ),
        migrations.AddConstraint(
            model_name='sponsorshiparrangement',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('event__isnull', False), ('event_series__isnull', True), ('scope', 'EVENT')), models.Q(('event__isnull', True), ('event_series__isnull', False), ('scope', 'EVENT_SERIES')), models.Q(('event__isnull', True), ('event_series__isnull', True), ('scope', 'ORGANIZATION_WIDE')), _connector='OR'), name='sponsor_arrangement_scope_shape'),
        ),
        migrations.AddConstraint(
            model_name='sponsorshiparrangement',
            constraint=models.CheckConstraint(condition=models.Q(('end_date__isnull', True), ('start_date__isnull', True), ('end_date__gte', models.F('start_date')), _connector='OR'), name='sponsor_arrangement_date_range'),
        ),
        migrations.AddConstraint(
            model_name='sponsorshiparrangement',
            constraint=models.CheckConstraint(condition=models.Q(('agreed_amount__isnull', True), ('agreed_amount__gte', 0), _connector='OR'), name='sponsor_arrangement_agreed_nonnegative'),
        ),
        migrations.AddConstraint(
            model_name='sponsorshiparrangement',
            constraint=models.CheckConstraint(condition=models.Q(('received_amount__gte', 0)), name='sponsor_arrangement_received_nonnegative'),
        ),
        migrations.AddConstraint(
            model_name='sponsorshiparrangement',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('agreed_amount__isnull', True), ('received_amount', Decimal('0.00'))), models.Q(('agreed_amount__isnull', False), ('received_amount__lte', models.F('agreed_amount'))), _connector='OR'), name='sponsor_arrangement_received_not_over_agreed'),
        ),
        migrations.AddConstraint(
            model_name='sponsorshiparrangement',
            constraint=models.CheckConstraint(condition=models.Q(('revision__gt', 0)), name='sponsor_arrangement_revision_positive'),
        ),
        migrations.AddConstraint(
            model_name='historicaleventsponsorshipsource',
            constraint=models.UniqueConstraint(fields=('recognition', 'arrangement'), name='historical_source_recognition_arrangement_unique'),
        ),
        migrations.AddConstraint(
            model_name='eventsponsorshipexclusion',
            constraint=models.UniqueConstraint(fields=('arrangement', 'event'), name='sponsor_event_exclusion_unique'),
        ),
        migrations.AddConstraint(
            model_name='eventrecognitionsuppression',
            constraint=models.UniqueConstraint(fields=('arrangement', 'event'), name='sponsor_recognition_suppression_unique'),
        ),
        migrations.AddConstraint(
            model_name='elevatecommitment',
            constraint=models.CheckConstraint(condition=models.Q(('estimated_value_gbp__isnull', True), ('estimated_value_gbp__gte', 0), _connector='OR'), name='elevate_commitment_estimate_nonnegative'),
        ),
        migrations.AddConstraint(
            model_name='sponsorshipcontribution',
            constraint=models.CheckConstraint(condition=models.Q(('estimated_value_gbp__isnull', True), ('estimated_value_gbp__gte', 0), _connector='OR'), name='sponsor_contribution_estimate_nonnegative'),
        ),
    ]
