from datetime import datetime, timezone
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase

from events.models import Event, EventSeries
from sponsors.models import (
    ArrangementScope,
    ArrangementStatus,
    ContributionType,
    ElevateCommitment,
    EventRecognitionSuppression,
    EventSponsorRecognitionSnapshot,
    EventSponsorshipExclusion,
    HistoricalEventSponsorRecognition,
    HistoricalEventSponsorshipSource,
    HistoricalSourceProvenance,
    Sponsor,
    SponsorBranding,
    SponsorshipAgreementDocument,
    SponsorshipArrangement,
    SponsorshipContribution,
    SponsorType,
)


class SponsorModelTests(TestCase):
    def setUp(self):
        self.individual = Sponsor.objects.create(
            sponsor_type=SponsorType.INDIVIDUAL,
            first_name="Ada",
            last_name="Lovelace",
            individual_email="ada@example.com",
        )
        self.organization = Sponsor.objects.create(
            sponsor_type=SponsorType.ORGANIZATION,
            organization_name="Analytical Engines Ltd",
        )

    def test_identity_shape_and_display_name(self):
        self.assertEqual(self.individual.display_name, "Ada Lovelace")
        self.assertEqual(self.organization.display_name, "Analytical Engines Ltd")
        with self.assertRaises(ValidationError):
            Sponsor(sponsor_type=SponsorType.INDIVIDUAL, first_name="", last_name="Lovelace").full_clean()

    def test_arrangement_scope_and_confirmation_rules(self):
        arrangement = SponsorshipArrangement(
            sponsor=self.organization,
            scope=ArrangementScope.ORGANIZATION_WIDE,
            contribution_type=ContributionType.FINANCIAL,
            status=ArrangementStatus.CONFIRMED,
            agreed_amount=Decimal("100.00"),
        )
        with self.assertRaises(ValidationError):
            arrangement.full_clean()
        arrangement.start_date = datetime(2026, 1, 1, tzinfo=timezone.utc).date()
        arrangement.full_clean()
        arrangement.save()

    def test_monetary_constraint_and_zero_value_draft(self):
        arrangement = SponsorshipArrangement.objects.create(
            sponsor=self.organization,
            scope=ArrangementScope.ORGANIZATION_WIDE,
            contribution_type=ContributionType.FINANCIAL,
            agreed_amount=Decimal("0.00"),
            received_amount=Decimal("0.00"),
        )
        self.assertEqual(arrangement.outstanding_amount, Decimal("0.00"))
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                SponsorshipArrangement.objects.bulk_create([SponsorshipArrangement(
                    sponsor=self.organization,
                    scope=ArrangementScope.ORGANIZATION_WIDE,
                    contribution_type=ContributionType.FINANCIAL,
                    agreed_amount=Decimal("10.00"),
                    received_amount=Decimal("11.00"),
                )])

    def test_multiple_children_and_protected_deletion(self):
        arrangement = SponsorshipArrangement.objects.create(
            sponsor=self.organization,
            scope=ArrangementScope.ORGANIZATION_WIDE,
            contribution_type=ContributionType.MIXED,
        )
        SponsorshipContribution.objects.create(arrangement=arrangement, description="Venue support")
        SponsorshipContribution.objects.create(arrangement=arrangement, description="Printing")
        ElevateCommitment.objects.create(arrangement=arrangement, description="Mentorship")
        SponsorshipAgreementDocument.objects.create(
            arrangement=arrangement,
            storage_object_key="agreements/a.pdf",
            original_filename="agreement.pdf",
        )
        self.assertEqual(arrangement.contributions.count(), 2)
        self.assertEqual(arrangement.elevate_commitments.count(), 1)
        self.assertEqual(arrangement.agreement_documents.count(), 1)
        with self.assertRaises(PermissionDenied):
            self.organization.delete()

    def test_only_one_active_branding(self):
        SponsorBranding.objects.create(sponsor=self.organization, storage_object_key="branding/one.png")
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                SponsorBranding.objects.create(sponsor=self.organization, storage_object_key="branding/two.png")
        SponsorBranding.objects.create(sponsor=self.organization, storage_object_key="branding/two.png", is_active=False)

    def test_historical_recognition_sources_and_snapshot(self):
        series = EventSeries.objects.create(
            title="Sponsor series",
            timezone="UTC",
            first_start_at=datetime(2026, 2, 1, 12, tzinfo=timezone.utc),
            generation_until=datetime(2026, 12, 31, 12, tzinfo=timezone.utc),
            recurrence_rule='{"frequency":"WEEKLY","interval":1}',
        )
        event = Event.objects.create(
            name="Sponsor history event",
            series=series,
            start_at=datetime(2026, 3, 1, 12, tzinfo=timezone.utc),
            timezone="UTC",
        )
        snapshot = EventSponsorRecognitionSnapshot.objects.create(
            event=event,
            historical_cutoff_at=datetime(2026, 3, 1, 13, tzinfo=timezone.utc),
            source_event_start_at=event.start_at,
            source_event_status=Event.Status.SCHEDULED,
            source_event_updated_at=event.updated_at,
        )
        recognition = HistoricalEventSponsorRecognition.objects.create(
            snapshot=snapshot,
            event=event,
            sponsor=self.organization,
            historical_display_name="Analytical Engines Ltd",
            effective_at=event.start_at,
        )
        arrangement = SponsorshipArrangement.objects.create(
            sponsor=self.organization,
            scope=ArrangementScope.ORGANIZATION_WIDE,
            contribution_type=ContributionType.NON_FINANCIAL,
        )
        HistoricalEventSponsorshipSource.objects.create(
            recognition=recognition,
            arrangement=arrangement,
            provenance=HistoricalSourceProvenance.DIRECT,
        )
        self.assertEqual(recognition.source_arrangements.count(), 1)
        self.assertEqual(snapshot.recognitions.count(), 1)
        other_series = EventSeries.objects.create(
            title="Other sponsor series",
            timezone="UTC",
            first_start_at=datetime(2026, 2, 1, 12, tzinfo=timezone.utc),
            generation_until=datetime(2026, 12, 31, 12, tzinfo=timezone.utc),
            recurrence_rule='{"frequency":"WEEKLY","interval":1}',
        )
        other_arrangement = SponsorshipArrangement.objects.create(
            sponsor=self.organization,
            scope=ArrangementScope.EVENT_SERIES,
            event_series=other_series,
            contribution_type=ContributionType.NON_FINANCIAL,
        )
        with self.assertRaises(ValidationError):
            HistoricalEventSponsorshipSource(
                recognition=recognition,
                arrangement=other_arrangement,
                provenance=HistoricalSourceProvenance.INHERITED,
            ).full_clean()
        with self.assertRaises(PermissionDenied):
            snapshot.delete()
        with self.assertRaises(PermissionDenied):
            recognition.delete()

    def test_exclusion_and_suppression_are_unique(self):
        series = EventSeries.objects.create(
            title="Suppression series",
            timezone="UTC",
            first_start_at=datetime(2026, 2, 1, 12, tzinfo=timezone.utc),
            generation_until=datetime(2026, 12, 31, 12, tzinfo=timezone.utc),
            recurrence_rule='{"frequency":"WEEKLY","interval":1}',
        )
        event = Event.objects.create(
            name="Suppression event",
            series=series,
            start_at=datetime(2026, 3, 1, 12, tzinfo=timezone.utc),
            timezone="UTC",
        )
        arrangement = SponsorshipArrangement.objects.create(
            sponsor=self.organization,
            scope=ArrangementScope.EVENT_SERIES,
            event_series=series,
            contribution_type=ContributionType.NON_FINANCIAL,
        )
        EventSponsorshipExclusion.objects.create(arrangement=arrangement, event=event, reason="Not applicable")
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                EventSponsorshipExclusion.objects.bulk_create([EventSponsorshipExclusion(arrangement=arrangement, event=event, reason="Duplicate")])
        EventRecognitionSuppression.objects.create(arrangement=arrangement, event=event, reason="Private event")
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                EventRecognitionSuppression.objects.bulk_create([EventRecognitionSuppression(arrangement=arrangement, event=event, reason="Duplicate")])
