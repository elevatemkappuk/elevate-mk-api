from datetime import datetime, timedelta, timezone
from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, close_old_connections, transaction
from django.db import connection
from django.core.management.color import no_style
from django.test import TestCase, TransactionTestCase
from django.utils import timezone as django_timezone

from audit.services import record_audit_event
from audit.models import AuditEvent
from events.models import Event, EventSeries
from accounts.models import User
from people.models import Person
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
from sponsors.recognition_services import (
    complete_event, resolve_event_recognition, retrospectively_authorize_recognition,
    set_inheritance_exclusion, set_recognition_suppression, update_historical_recognition,
)
from sponsors.arrangement_services import amend_arrangement, close_arrangement, renew_arrangement
from sponsors.services import change_lifecycle
from staff_access.models import CapabilityDefinition, RoleCapabilityDefault, StaffRole, StaffRoleAssignment
from config.test_utils import test_actor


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

    def test_event_recognition_uses_event_local_date_and_exclusions(self):
        series = EventSeries.objects.create(
            title="Recognition series",
            timezone="Europe/London",
            first_start_at=datetime(2026, 12, 7, 0, tzinfo=timezone.utc),
            generation_until=datetime(2026, 12, 31, 0, tzinfo=timezone.utc),
            recurrence_rule='{"frequency":"WEEKLY","interval":1}',
        )
        event = Event.objects.create(
            name="Recognition event",
            series=series,
            start_at=datetime(2026, 12, 7, 0, tzinfo=timezone.utc),
            end_at=datetime(2026, 12, 7, 1, tzinfo=timezone.utc),
            timezone="Europe/London",
        )
        arrangement = SponsorshipArrangement.objects.create(
            sponsor=self.organization,
            scope=ArrangementScope.EVENT_SERIES,
            event_series=series,
            contribution_type=ContributionType.NON_FINANCIAL,
            status=ArrangementStatus.CONFIRMED,
            start_date=datetime(2026, 12, 7, tzinfo=timezone.utc).date(),
        )
        rows = resolve_event_recognition(event)
        self.assertEqual([row["sponsor"].pk for row in rows], [self.organization.pk])
        EventSponsorshipExclusion.objects.create(
            arrangement=arrangement,
            event=event,
            reason="Not recognised at this event",
        )
        self.assertEqual(resolve_event_recognition(event), [])

    def test_event_completion_is_idempotent_and_captures_sources(self):
        now = datetime(2026, 12, 8, 21, tzinfo=timezone.utc)
        event = Event.objects.create(
            name="Completed recognition event",
            start_at=now - timedelta(hours=3),
            end_at=now - timedelta(hours=1),
            timezone="UTC",
        )
        arrangement = SponsorshipArrangement.objects.create(
            sponsor=self.organization,
            scope=ArrangementScope.EVENT,
            event=event,
            contribution_type=ContributionType.NON_FINANCIAL,
            status=ArrangementStatus.CONFIRMED,
            start_date=(now - timedelta(days=1)).date(),
            publication_authorized=True,
        )
        branding = SponsorBranding.objects.create(sponsor=self.organization, storage_object_key="branding/history.png")
        Sponsor.objects.filter(pk=self.organization.pk).update(
            created_at=now - timedelta(days=2), updated_at=now - timedelta(days=1)
        )
        SponsorshipArrangement.objects.filter(pk=arrangement.pk).update(
            created_at=now - timedelta(days=2), updated_at=now - timedelta(days=1)
        )
        SponsorBranding.objects.filter(pk=branding.pk).update(
            created_at=now - timedelta(days=2), updated_at=now - timedelta(days=1)
        )
        actor = test_actor()
        completed = complete_event(event=event, actor=actor, confirm_completion=True, justification="The event ended normally")
        self.assertEqual(completed.status, Event.Status.COMPLETED)
        snapshot = EventSponsorRecognitionSnapshot.objects.get(event=event)
        recognition = snapshot.recognitions.get()
        self.assertEqual(recognition.historical_branding_storage_object_key, f"sponsor-branding:{branding.pk}")
        self.assertEqual(recognition.source_arrangements.get().arrangement_id, arrangement.pk)
        self.assertEqual(complete_event(event=completed, actor=actor, confirm_completion=True, justification="Duplicate request").pk, completed.pk)
        self.assertEqual(EventSponsorRecognitionSnapshot.objects.filter(event=event).count(), 1)

    def test_completion_uses_event_end_cutoff_and_preserves_scheduled_end(self):
        now = datetime(2026, 12, 8, 21, tzinfo=timezone.utc)
        scheduled_end = now - timedelta(hours=2)
        event = Event.objects.create(
            name="Delayed recognition event",
            start_at=scheduled_end - timedelta(hours=2),
            end_at=scheduled_end,
            timezone="UTC",
        )
        arrangement = SponsorshipArrangement.objects.create(
            sponsor=self.organization,
            scope=ArrangementScope.EVENT,
            event=event,
            contribution_type=ContributionType.NON_FINANCIAL,
            status=ArrangementStatus.CONFIRMED,
            start_date=(scheduled_end - timedelta(days=1)).date(),
        )
        # Model-created fixtures are moved before the historical cutoff so
        # this test isolates late recognition authorization.
        Sponsor.objects.filter(pk=self.organization.pk).update(
            created_at=scheduled_end - timedelta(days=2),
            updated_at=scheduled_end - timedelta(days=1),
        )
        SponsorshipArrangement.objects.filter(pk=arrangement.pk).update(
            created_at=scheduled_end - timedelta(days=2),
            updated_at=scheduled_end - timedelta(days=1),
            revision=2,
        )
        with patch("django.utils.timezone.now", return_value=scheduled_end + timedelta(minutes=30)):
            record_audit_event(
                action=AuditEvent.Action.EVENT_UPDATED,
                entity_type="SponsorshipArrangement",
                entity_id=arrangement.pk,
                metadata={
                    "operation": "SPONSOR_ARRANGEMENT_PUBLIC_RECOGNITION_AUTHORIZED",
                    "arrangement_id": arrangement.pk,
                },
            )
        actor = test_actor()
        completed = complete_event(
            event=event,
            actor=actor,
            confirm_completion=True,
            justification="Capture the completed Event",
        )
        recognition = EventSponsorRecognitionSnapshot.objects.get(event=event).recognitions.get()
        self.assertEqual(completed.end_at, scheduled_end)
        self.assertEqual(recognition.effective_at, scheduled_end)
        self.assertFalse(recognition.public_recognition_authorized)
        self.assertLess(recognition.effective_at, completed.completed_at)

    def test_completion_requires_validated_actual_end_when_schedule_is_open_ended(self):
        now = datetime(2026, 12, 8, 21, tzinfo=timezone.utc)
        event = Event.objects.create(
            name="Open ended completion event",
            start_at=now - timedelta(hours=2),
            timezone="UTC",
        )
        actor = test_actor()
        with self.assertRaises(ValidationError):
            complete_event(
                event=event,
                actor=actor,
                confirm_completion=True,
                justification="Missing actual end",
            )

    def test_completion_accepts_validated_actual_end_without_rewriting_schedule(self):
        now = datetime(2026, 12, 8, 21, tzinfo=timezone.utc)
        actual_end = now - timedelta(hours=1)
        event = Event.objects.create(
            name="Actual end completion event",
            start_at=actual_end - timedelta(hours=2),
            timezone="UTC",
        )
        actor = test_actor()
        completed = complete_event(
            event=event,
            actor=actor,
            confirm_completion=True,
            justification="Validated actual end recorded",
            actual_end_at=actual_end,
        )
        self.assertEqual(completed.end_at, actual_end)
        self.assertEqual(completed.completed_at.date(), django_timezone.localdate())
        snapshot = EventSponsorRecognitionSnapshot.objects.get(event=event)
        self.assertEqual(snapshot.historical_cutoff_at, actual_end)
        self.assertLess(snapshot.historical_cutoff_at, completed.completed_at)

    def test_late_created_arrangement_is_excluded_from_historical_capture(self):
        cutoff = datetime(2026, 12, 8, 20, tzinfo=timezone.utc)
        event = Event.objects.create(
            name="Late arrangement event",
            start_at=cutoff - timedelta(hours=2),
            end_at=cutoff,
            timezone="UTC",
        )
        arrangement = SponsorshipArrangement.objects.create(
            sponsor=self.organization,
            scope=ArrangementScope.EVENT,
            event=event,
            contribution_type=ContributionType.NON_FINANCIAL,
            status=ArrangementStatus.CONFIRMED,
            start_date=cutoff.date(),
        )
        actor = test_actor()
        complete_event(event=event, actor=actor, confirm_completion=True, justification="Complete without late relationship")
        self.assertFalse(EventSponsorRecognitionSnapshot.objects.get(event=event).recognitions.exists())
        self.assertGreater(arrangement.created_at, cutoff)

    def test_late_confirmation_is_excluded_from_historical_capture(self):
        cutoff = datetime(2026, 12, 8, 20, tzinfo=timezone.utc)
        event = Event.objects.create(
            name="Late confirmation event",
            start_at=cutoff - timedelta(hours=2),
            end_at=cutoff,
            timezone="UTC",
        )
        arrangement = SponsorshipArrangement.objects.create(
            sponsor=self.organization,
            scope=ArrangementScope.EVENT,
            event=event,
            contribution_type=ContributionType.NON_FINANCIAL,
            status=ArrangementStatus.CONFIRMED,
            start_date=cutoff.date(),
        )
        SponsorshipArrangement.objects.filter(pk=arrangement.pk).update(
            created_at=cutoff - timedelta(days=2), updated_at=cutoff - timedelta(days=1)
        )
        with patch("django.utils.timezone.now", return_value=cutoff + timedelta(minutes=30)):
            record_audit_event(
                action=AuditEvent.Action.EVENT_UPDATED,
                entity_type="SponsorshipArrangement",
                entity_id=arrangement.pk,
                metadata={"operation": "SPONSOR_ARRANGEMENT_CONFIRMED", "arrangement_id": arrangement.pk},
            )
        complete_event(event=event, actor=test_actor(), confirm_completion=True, justification="Exclude late confirmation")
        self.assertFalse(EventSponsorRecognitionSnapshot.objects.get(event=event).recognitions.exists())

    def test_post_cutoff_amendment_fails_closed_and_rolls_back_completion(self):
        cutoff = datetime(2026, 12, 8, 20, tzinfo=timezone.utc)
        event = Event.objects.create(
            name="Unverifiable amendment event",
            start_at=cutoff - timedelta(hours=2),
            end_at=cutoff,
            timezone="UTC",
        )
        arrangement = SponsorshipArrangement.objects.create(
            sponsor=self.organization,
            scope=ArrangementScope.EVENT,
            event=event,
            contribution_type=ContributionType.NON_FINANCIAL,
            status=ArrangementStatus.CONFIRMED,
            start_date=cutoff.date(),
        )
        SponsorshipArrangement.objects.filter(pk=arrangement.pk).update(
            created_at=cutoff - timedelta(days=2), updated_at=cutoff - timedelta(days=1), revision=2
        )
        with patch("django.utils.timezone.now", return_value=cutoff + timedelta(minutes=30)):
            record_audit_event(
                action=AuditEvent.Action.EVENT_UPDATED,
                entity_type="SponsorshipArrangement",
                entity_id=arrangement.pk,
                metadata={"operation": "SPONSOR_ARRANGEMENT_AMENDED", "arrangement_id": arrangement.pk},
            )
        with self.assertRaises(ValidationError):
            complete_event(event=event, actor=test_actor(), confirm_completion=True, justification="Reject unverifiable history")
        event.refresh_from_db()
        self.assertEqual(event.status, Event.Status.SCHEDULED)
        self.assertFalse(EventSponsorRecognitionSnapshot.objects.filter(event=event).exists())

    def test_post_cutoff_sponsor_identity_change_fails_closed(self):
        cutoff = datetime(2026, 12, 8, 20, tzinfo=timezone.utc)
        event = Event.objects.create(
            name="Changed identity event",
            start_at=cutoff - timedelta(hours=2),
            end_at=cutoff,
            timezone="UTC",
        )
        arrangement = SponsorshipArrangement.objects.create(
            sponsor=self.organization,
            scope=ArrangementScope.EVENT,
            event=event,
            contribution_type=ContributionType.NON_FINANCIAL,
            status=ArrangementStatus.CONFIRMED,
            start_date=cutoff.date(),
        )
        Sponsor.objects.filter(pk=self.organization.pk).update(
            created_at=cutoff - timedelta(days=2), updated_at=cutoff - timedelta(days=1)
        )
        SponsorshipArrangement.objects.filter(pk=arrangement.pk).update(
            created_at=cutoff - timedelta(days=2), updated_at=cutoff - timedelta(days=1)
        )
        with patch("django.utils.timezone.now", return_value=cutoff + timedelta(minutes=30)):
            record_audit_event(
                action=AuditEvent.Action.EVENT_UPDATED,
                entity_type="Sponsor",
                entity_id=self.organization.pk,
                metadata={"operation": "SPONSOR_UPDATED", "sponsor_id": self.organization.pk},
            )
        with self.assertRaises(ValidationError):
            complete_event(event=event, actor=test_actor(), confirm_completion=True, justification="Reject missing identity evidence")

    def test_historical_branding_preserves_pre_cutoff_logo_after_replacement(self):
        cutoff = datetime(2026, 12, 8, 20, tzinfo=timezone.utc)
        event = Event.objects.create(
            name="Branding history event",
            start_at=cutoff - timedelta(hours=2),
            end_at=cutoff,
            timezone="UTC",
        )
        arrangement = SponsorshipArrangement.objects.create(
            sponsor=self.organization,
            scope=ArrangementScope.EVENT,
            event=event,
            contribution_type=ContributionType.NON_FINANCIAL,
            status=ArrangementStatus.CONFIRMED,
            start_date=cutoff.date(),
        )
        Sponsor.objects.filter(pk=self.organization.pk).update(
            created_at=cutoff - timedelta(days=2), updated_at=cutoff - timedelta(days=1)
        )
        SponsorshipArrangement.objects.filter(pk=arrangement.pk).update(
            created_at=cutoff - timedelta(days=2), updated_at=cutoff - timedelta(days=1)
        )
        old_branding = SponsorBranding.objects.create(sponsor=self.organization, storage_object_key="branding/old.png")
        SponsorBranding.objects.filter(pk=old_branding.pk).update(
            created_at=cutoff - timedelta(days=2), updated_at=cutoff - timedelta(days=1), is_active=False
        )
        AuditEvent.objects.create(
            action=AuditEvent.Action.EVENT_UPDATED,
            entity_type="SponsorBranding",
            entity_id=old_branding.pk,
            metadata={"operation": "SPONSOR_BRANDING_UPLOADED", "sponsor_id": self.organization.pk},
            occurred_at=cutoff - timedelta(days=1),
        )
        new_branding = SponsorBranding.objects.create(sponsor=self.organization, storage_object_key="branding/new.png")
        AuditEvent.objects.create(
            action=AuditEvent.Action.EVENT_UPDATED,
            entity_type="SponsorBranding",
            entity_id=new_branding.pk,
            metadata={"operation": "SPONSOR_BRANDING_REPLACED", "sponsor_id": self.organization.pk},
            occurred_at=cutoff + timedelta(minutes=30),
        )
        recognition = EventSponsorRecognitionSnapshot.objects.get(
            event=complete_event(event=event, actor=test_actor(), confirm_completion=True, justification="Capture historical branding")
        ).recognitions.get()
        self.assertEqual(recognition.historical_branding_storage_object_key, f"sponsor-branding:{old_branding.pk}")

    def test_historical_branding_preserves_pre_cutoff_logo_after_removal(self):
        cutoff = datetime(2026, 12, 8, 20, tzinfo=timezone.utc)
        event = Event.objects.create(name="Removed branding event", start_at=cutoff - timedelta(hours=2), end_at=cutoff, timezone="UTC")
        arrangement = SponsorshipArrangement.objects.create(
            sponsor=self.organization, scope=ArrangementScope.EVENT, event=event,
            contribution_type=ContributionType.NON_FINANCIAL, status=ArrangementStatus.CONFIRMED,
            start_date=cutoff.date(),
        )
        Sponsor.objects.filter(pk=self.organization.pk).update(created_at=cutoff - timedelta(days=2), updated_at=cutoff - timedelta(days=1))
        SponsorshipArrangement.objects.filter(pk=arrangement.pk).update(created_at=cutoff - timedelta(days=2), updated_at=cutoff - timedelta(days=1))
        branding = SponsorBranding.objects.create(sponsor=self.organization, storage_object_key="branding/removed.png")
        SponsorBranding.objects.filter(pk=branding.pk).update(created_at=cutoff - timedelta(days=2), updated_at=cutoff - timedelta(days=1), is_active=False)
        AuditEvent.objects.create(
            action=AuditEvent.Action.EVENT_UPDATED, entity_type="SponsorBranding", entity_id=branding.pk,
            metadata={"operation": "SPONSOR_BRANDING_UPLOADED", "sponsor_id": self.organization.pk},
            occurred_at=cutoff - timedelta(days=1),
        )
        SponsorBranding.objects.filter(pk=branding.pk).update(updated_at=cutoff + timedelta(minutes=30), is_active=False)
        AuditEvent.objects.create(
            action=AuditEvent.Action.EVENT_UPDATED, entity_type="SponsorBranding", entity_id=branding.pk,
            metadata={"operation": "SPONSOR_BRANDING_REMOVED", "sponsor_id": self.organization.pk},
            occurred_at=cutoff + timedelta(minutes=30),
        )
        recognition = EventSponsorRecognitionSnapshot.objects.get(
            event=complete_event(event=event, actor=test_actor(), confirm_completion=True, justification="Capture before logo removal")
        ).recognitions.get()
        self.assertEqual(recognition.historical_branding_storage_object_key, f"sponsor-branding:{branding.pk}")

    def test_historical_suppression_at_cutoff_overrides_later_restoration(self):
        cutoff = datetime(2026, 12, 8, 20, tzinfo=timezone.utc)
        event = Event.objects.create(name="Suppression cutoff event", start_at=cutoff - timedelta(hours=2), end_at=cutoff, timezone="UTC")
        arrangement = SponsorshipArrangement.objects.create(
            sponsor=self.organization, scope=ArrangementScope.EVENT, event=event,
            contribution_type=ContributionType.NON_FINANCIAL, status=ArrangementStatus.CONFIRMED,
            start_date=cutoff.date(), publication_authorized=True,
        )
        Sponsor.objects.filter(pk=self.organization.pk).update(created_at=cutoff - timedelta(days=2), updated_at=cutoff - timedelta(days=1))
        SponsorshipArrangement.objects.filter(pk=arrangement.pk).update(created_at=cutoff - timedelta(days=2), updated_at=cutoff - timedelta(days=1))
        suppression = EventRecognitionSuppression.objects.create(event=event, arrangement=arrangement, reason="Historical privacy decision")
        EventRecognitionSuppression.objects.filter(pk=suppression.pk).update(
            created_at=cutoff - timedelta(days=2), updated_at=cutoff + timedelta(minutes=30), is_active=False
        )
        AuditEvent.objects.create(
            action=AuditEvent.Action.EVENT_UPDATED, entity_type="EventRecognitionSuppression", entity_id=suppression.pk,
            metadata={"operation": "RECOGNITION_SUPPRESSION_UPDATED", "event_id": event.pk, "arrangement_id": arrangement.pk, "active": True},
            occurred_at=cutoff - timedelta(days=1),
        )
        recognition = EventSponsorRecognitionSnapshot.objects.get(
            event=complete_event(event=event, actor=test_actor(), confirm_completion=True, justification="Capture hidden recognition")
        ).recognitions.get()
        self.assertTrue(recognition.recognition_withdrawn)
        self.assertFalse(recognition.public_recognition_authorized)

    def test_multiple_independent_sources_are_preserved_in_historical_capture(self):
        cutoff = datetime(2026, 12, 8, 20, tzinfo=timezone.utc)
        series = EventSeries.objects.create(
            title="Independent source series", timezone="UTC",
            first_start_at=cutoff - timedelta(days=1), generation_until=cutoff + timedelta(days=30),
            recurrence_rule='{"frequency":"WEEKLY","interval":1}',
        )
        event = Event.objects.create(name="Independent sources event", series=series, start_at=cutoff - timedelta(hours=2), end_at=cutoff, timezone="UTC")
        direct = SponsorshipArrangement.objects.create(
            sponsor=self.organization, scope=ArrangementScope.EVENT, event=event,
            contribution_type=ContributionType.NON_FINANCIAL, status=ArrangementStatus.CONFIRMED,
            start_date=cutoff.date(), publication_authorized=True,
        )
        inherited = SponsorshipArrangement.objects.create(
            sponsor=self.organization, scope=ArrangementScope.EVENT_SERIES, event_series=series,
            contribution_type=ContributionType.NON_FINANCIAL, status=ArrangementStatus.CONFIRMED,
            start_date=cutoff.date(), publication_authorized=True,
        )
        Sponsor.objects.filter(pk=self.organization.pk).update(created_at=cutoff - timedelta(days=2), updated_at=cutoff - timedelta(days=1))
        SponsorshipArrangement.objects.filter(pk__in=[direct.pk, inherited.pk]).update(created_at=cutoff - timedelta(days=2), updated_at=cutoff - timedelta(days=1))
        recognition = EventSponsorRecognitionSnapshot.objects.get(
            event=complete_event(event=event, actor=test_actor(), confirm_completion=True, justification="Capture independent sources")
        ).recognitions.get()
        self.assertEqual(set(recognition.source_arrangements.values_list("arrangement_id", flat=True)), {direct.pk, inherited.pk})

    def test_completion_rolls_back_when_historical_recognition_write_fails(self):
        now = datetime(2026, 12, 8, 20, tzinfo=timezone.utc)
        event = Event.objects.create(name="Rollback completion event", start_at=now - timedelta(hours=2), end_at=now, timezone="UTC")
        arrangement = SponsorshipArrangement.objects.create(
            sponsor=self.organization,
            scope=ArrangementScope.EVENT,
            event=event,
            contribution_type=ContributionType.NON_FINANCIAL,
            status=ArrangementStatus.CONFIRMED,
            start_date=now.date(),
        )
        Sponsor.objects.filter(pk=self.organization.pk).update(created_at=now - timedelta(days=2), updated_at=now - timedelta(days=1))
        SponsorshipArrangement.objects.filter(pk=arrangement.pk).update(created_at=now - timedelta(days=2), updated_at=now - timedelta(days=1))
        with patch.object(HistoricalEventSponsorRecognition.objects, "create", side_effect=RuntimeError("test rollback")):
            with self.assertRaises(RuntimeError):
                complete_event(event=event, actor=test_actor(), confirm_completion=True, justification="Verify rollback")
        event.refresh_from_db()
        self.assertEqual(event.status, Event.Status.SCHEDULED)
        self.assertFalse(EventSponsorRecognitionSnapshot.objects.filter(event=event).exists())

    def test_inherited_exclusion_and_suppression_can_be_restored_with_revision_audit(self):
        now = django_timezone.now()
        series = EventSeries.objects.create(title="Mutation series", timezone="UTC", first_start_at=now, generation_until=now + timedelta(days=10), recurrence_rule='{"frequency":"WEEKLY","interval":1}')
        event = Event.objects.create(name="Mutation event", series=series, start_at=now + timedelta(days=1), timezone="UTC")
        arrangement = SponsorshipArrangement.objects.create(sponsor=self.organization, scope=ArrangementScope.EVENT_SERIES, event_series=series, contribution_type=ContributionType.NON_FINANCIAL, status=ArrangementStatus.CONFIRMED, start_date=now.date())
        actor = User.objects.create_superuser(email="recognition-admin@example.invalid", password="testpass123", person_first_name="Recognition", person_last_name="Admin")
        StaffRoleAssignment.objects.assign_role(user=actor, role=StaffRole.objects.get(code=StaffRole.CRM_MANAGER), assigned_by=actor)
        exclusion = set_inheritance_exclusion(event_id=event.pk, arrangement_id=arrangement.pk, actor=actor, expected_revision=1, reason="No recognition at this occurrence")
        self.assertTrue(exclusion.is_active)
        exclusion = set_inheritance_exclusion(event_id=event.pk, arrangement_id=arrangement.pk, actor=actor, expected_revision=exclusion.revision, reason="Restored relationship", active=False)
        self.assertFalse(exclusion.is_active)
        suppression = set_recognition_suppression(event_id=event.pk, arrangement_id=arrangement.pk, actor=actor, expected_revision=1, reason="Suppress public recognition")
        self.assertTrue(suppression.is_active)
        suppression = set_recognition_suppression(event_id=event.pk, arrangement_id=arrangement.pk, actor=actor, expected_revision=suppression.revision, reason="Restore public recognition", active=False)
        self.assertFalse(suppression.is_active)
        self.assertEqual(SponsorshipArrangement.objects.get(pk=arrangement.pk).status, ArrangementStatus.CONFIRMED)

    def test_historical_recognition_correction_requires_admin_revision_and_preserves_provenance(self):
        now = django_timezone.now()
        event = Event.objects.create(name="Correction event", start_at=now - timedelta(days=2), end_at=now - timedelta(days=1), timezone="UTC")
        snapshot = EventSponsorRecognitionSnapshot.objects.create(event=event, historical_cutoff_at=now, source_event_start_at=event.start_at, source_event_end_at=event.end_at, source_event_status=Event.Status.COMPLETED, source_event_updated_at=event.updated_at)
        recognition = HistoricalEventSponsorRecognition.objects.create(snapshot=snapshot, event=event, sponsor=self.organization, historical_display_name="Historical sponsor", effective_at=now - timedelta(days=1))
        actor = User.objects.create_superuser(email="correction-admin@example.invalid", password="testpass123", person_first_name="Correction", person_last_name="Admin")
        StaffRoleAssignment.objects.assign_role(user=actor, role=StaffRole.objects.get(code=StaffRole.CRM_ADMIN), assigned_by=actor)
        HistoricalEventSponsorRecognition.objects.filter(pk=recognition.pk).update(public_recognition_authorized=True)
        corrected = update_historical_recognition(recognition_id=recognition.pk, actor=actor, expected_revision=1, justification="Corrected historical status", public_recognition_authorized=False, recognition_withdrawn=False)
        self.assertFalse(corrected.recognition_withdrawn)
        self.assertFalse(corrected.public_recognition_authorized)
        self.assertEqual(corrected.historical_display_name, "Historical sponsor")
        self.assertEqual(corrected.correction_reason, "Corrected historical status")
        self.assertEqual(corrected.corrected_by_id, actor.pk)

    def test_historical_recognition_correction_rejects_invalid_and_unchanged_states(self):
        now = django_timezone.now()
        event = Event.objects.create(name="Correction state event", start_at=now - timedelta(days=2), end_at=now - timedelta(days=1), timezone="UTC")
        snapshot = EventSponsorRecognitionSnapshot.objects.create(
            event=event, historical_cutoff_at=now - timedelta(days=1), source_event_start_at=event.start_at,
            source_event_end_at=event.end_at, source_event_status=Event.Status.COMPLETED, source_event_updated_at=event.updated_at,
        )
        recognition = HistoricalEventSponsorRecognition.objects.create(
            snapshot=snapshot, event=event, sponsor=self.organization, historical_display_name="Historical sponsor", effective_at=event.end_at,
        )
        actor = User.objects.create_superuser(email="correction-state-admin@example.invalid", password="testpass123", person_first_name="State", person_last_name="Admin")
        StaffRoleAssignment.objects.assign_role(user=actor, role=StaffRole.objects.get(code=StaffRole.CRM_ADMIN), assigned_by=test_actor())

        with self.assertRaises(ValidationError):
            update_historical_recognition(recognition_id=recognition.pk, actor=actor, expected_revision=1, justification="No change", public_recognition_authorized=False, recognition_withdrawn=False)
        with self.assertRaises(ValidationError):
            update_historical_recognition(recognition_id=recognition.pk, actor=actor, expected_revision=1, justification="Dedicated withdrawal required", public_recognition_authorized=False, recognition_withdrawn=True)
        with self.assertRaises(ValidationError):
            update_historical_recognition(recognition_id=recognition.pk, actor=actor, expected_revision=1, justification="Invalid authorisation", public_recognition_authorized=True, recognition_withdrawn=False)
        with self.assertRaises(ValidationError):
            update_historical_recognition(recognition_id=recognition.pk, actor=actor, expected_revision=1, justification="Contradictory state", public_recognition_authorized=True, recognition_withdrawn=True)

        HistoricalEventSponsorRecognition.objects.filter(pk=recognition.pk).update(public_recognition_authorized=True)
        recognition.refresh_from_db()
        with self.assertRaises(ValidationError):
            update_historical_recognition(recognition_id=recognition.pk, actor=actor, expected_revision=1, justification="Dedicated withdrawal required", public_recognition_authorized=False, recognition_withdrawn=True)

        HistoricalEventSponsorRecognition.objects.filter(pk=recognition.pk).update(public_recognition_authorized=False, recognition_withdrawn=True)
        recognition.refresh_from_db()
        with self.assertRaises(ValidationError):
            update_historical_recognition(recognition_id=recognition.pk, actor=actor, expected_revision=1, justification="Dedicated authorisation required", public_recognition_authorized=True, recognition_withdrawn=False)

        corrected = update_historical_recognition(recognition_id=recognition.pk, actor=actor, expected_revision=1, justification="Corrected erroneous withdrawal", public_recognition_authorized=False, recognition_withdrawn=False)
        self.assertFalse(corrected.public_recognition_authorized)
        self.assertFalse(corrected.recognition_withdrawn)
        self.assertEqual(corrected.correction_reason, "Corrected erroneous withdrawal")

    def test_historical_recognition_correction_remains_admin_only(self):
        now = django_timezone.now()
        event = Event.objects.create(name="Correction permission event", start_at=now - timedelta(days=2), end_at=now - timedelta(days=1), timezone="UTC")
        snapshot = EventSponsorRecognitionSnapshot.objects.create(
            event=event, historical_cutoff_at=now - timedelta(days=1), source_event_start_at=event.start_at,
            source_event_end_at=event.end_at, source_event_status=Event.Status.COMPLETED, source_event_updated_at=event.updated_at,
        )
        recognition = HistoricalEventSponsorRecognition.objects.create(
            snapshot=snapshot, event=event, sponsor=self.organization, historical_display_name="Historical sponsor", effective_at=event.end_at,
        )
        viewer = User.objects.create_user(
            email="correction-viewer@example.invalid",
            password="testpass123",
            person_first_name="Correction",
            person_last_name="Viewer",
            person_record_type=Person.RecordType.STAFF,
        )
        with self.assertRaises(PermissionDenied):
            update_historical_recognition(recognition_id=recognition.pk, actor=viewer, expected_revision=1, justification="Unauthorised correction", public_recognition_authorized=False, recognition_withdrawn=True)

    def test_retrospective_publication_requires_existing_facts_and_preserves_sources(self):
        now = django_timezone.now()
        event = Event.objects.create(name="Retrospective event", start_at=now - timedelta(days=2), end_at=now - timedelta(days=1), timezone="UTC")
        snapshot = EventSponsorRecognitionSnapshot.objects.create(event=event, historical_cutoff_at=now, source_event_start_at=event.start_at, source_event_end_at=event.end_at, source_event_status=Event.Status.COMPLETED, source_event_updated_at=event.updated_at, historical_facts={"source": "approved evidence"})
        arrangement = SponsorshipArrangement.objects.create(sponsor=self.organization, scope=ArrangementScope.EVENT, event=event, contribution_type=ContributionType.NON_FINANCIAL, status=ArrangementStatus.CONFIRMED, start_date=(now - timedelta(days=3)).date())
        recognition = HistoricalEventSponsorRecognition.objects.create(snapshot=snapshot, event=event, sponsor=self.organization, historical_display_name="Historical sponsor", historical_branding_storage_object_key="sponsor-branding:historic", effective_at=event.end_at)
        HistoricalEventSponsorshipSource.objects.create(recognition=recognition, arrangement=arrangement, provenance=HistoricalSourceProvenance.DIRECT, source_revision=arrangement.revision)
        actor = User.objects.create_superuser(email="retrospective-manager@example.invalid", password="testpass123", person_first_name="Retro", person_last_name="Manager")
        StaffRoleAssignment.objects.assign_role(user=actor, role=StaffRole.objects.get(code=StaffRole.CRM_MANAGER), assigned_by=actor)
        published = retrospectively_authorize_recognition(recognition_id=recognition.pk, actor=actor, expected_revision=1, justification="Approved historical evidence")
        self.assertTrue(published.public_recognition_authorized)
        self.assertFalse(published.recognition_withdrawn)
        self.assertEqual(published.historical_display_name, "Historical sponsor")
        self.assertEqual(published.source_arrangements.get().arrangement_id, arrangement.pk)
        withdrawn = retrospectively_authorize_recognition(recognition_id=recognition.pk, actor=actor, expected_revision=published.revision, justification="Withdrawal approved", authorize=False)
        self.assertFalse(withdrawn.public_recognition_authorized)
        self.assertTrue(withdrawn.recognition_withdrawn)

    def test_retrospective_publication_rejects_missing_historical_facts(self):
        now = django_timezone.now()
        event = Event.objects.create(name="Unverifiable retrospective event", start_at=now - timedelta(days=2), end_at=now - timedelta(days=1), timezone="UTC")
        snapshot = EventSponsorRecognitionSnapshot.objects.create(event=event, historical_cutoff_at=now, source_event_start_at=event.start_at, source_event_end_at=event.end_at, source_event_status=Event.Status.COMPLETED, source_event_updated_at=event.updated_at)
        recognition = HistoricalEventSponsorRecognition.objects.create(snapshot=snapshot, event=event, sponsor=self.organization, historical_display_name="Unverified name", effective_at=event.end_at)
        actor = User.objects.create_superuser(email="missing-facts-manager@example.invalid", password="testpass123", person_first_name="Missing", person_last_name="Facts")
        StaffRoleAssignment.objects.assign_role(user=actor, role=StaffRole.objects.get(code=StaffRole.CRM_MANAGER), assigned_by=actor)
        with self.assertRaises(ValidationError):
            retrospectively_authorize_recognition(recognition_id=recognition.pk, actor=actor, expected_revision=1, justification="Attempted publication")


class HistoricalRecognitionConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        for code, name in StaffRole.CANONICAL_ROLES:
            StaffRole.objects.get_or_create(
                code=code,
                defaults={"name": name, "family": StaffRole.CRM_ROLE_FAMILY, "is_active": True},
            )
        manager_role = StaffRole.objects.get(code=StaffRole.CRM_MANAGER)
        events_edit, _ = CapabilityDefinition.objects.get_or_create(
            code=CapabilityDefinition.EVENTS_EDIT,
            defaults={
                "name": "Events edit",
                "description": "Edit event content and schedule details.",
                "is_active": True,
            },
        )
        RoleCapabilityDefault.objects.get_or_create(
            role=manager_role,
            capability=events_edit,
            defaults={"is_enabled": True},
        )

    def test_recognition_suppression_and_completion_are_serialized_safely(self):
        cutoff = datetime(2026, 12, 8, 20, tzinfo=timezone.utc)
        sponsor = Sponsor.objects.create(
            sponsor_type=SponsorType.ORGANIZATION,
            organization_name="Concurrent sponsor",
        )
        event = Event.objects.create(
            name="Concurrent recognition event",
            start_at=cutoff - timedelta(hours=2),
            end_at=cutoff,
            timezone="UTC",
        )
        arrangement = SponsorshipArrangement.objects.create(
            sponsor=sponsor,
            scope=ArrangementScope.EVENT,
            event=event,
            contribution_type=ContributionType.NON_FINANCIAL,
            status=ArrangementStatus.CONFIRMED,
            start_date=cutoff.date(),
            publication_authorized=True,
        )
        Sponsor.objects.filter(pk=sponsor.pk).update(
            created_at=cutoff - timedelta(days=2), updated_at=cutoff - timedelta(days=1)
        )
        SponsorshipArrangement.objects.filter(pk=arrangement.pk).update(
            created_at=cutoff - timedelta(days=2), updated_at=cutoff - timedelta(days=1)
        )
        actor = User.objects.create_user(
            email="concurrent-recognition@example.invalid",
            password="testpass123",
            person_first_name="Concurrent",
            person_last_name="Actor",
            person_record_type="STAFF",
        )
        role = StaffRole.objects.get(code=StaffRole.CRM_MANAGER)
        StaffRoleAssignment.objects.create(
            user=actor,
            role=role,
            role_family=role.family,
            assigned_by=actor,
        )

        def run(operation):
            close_old_connections()
            try:
                if operation == "completion":
                    complete_event(
                        event=event,
                        actor=actor,
                        confirm_completion=True,
                        justification="Serialize completion with recognition control",
                    )
                else:
                    set_recognition_suppression(
                        event_id=event.pk,
                        arrangement_id=arrangement.pk,
                        actor=actor,
                        expected_revision=1,
                        reason="Concurrent event-specific privacy decision",
                    )
                return None
            except Exception as exc:  # assert the operation outcome below, not a hidden worker failure
                return exc
            finally:
                close_old_connections()

        # Audit persistence is covered by the focused mutation tests above;
        # isolate this test on the lock ordering itself so test-runner audit
        # sequence state cannot mask a PostgreSQL locking result.
        with patch("sponsors.recognition_services.record_audit_event"), patch("audit.services.record_audit_event"):
            with ThreadPoolExecutor(max_workers=2) as executor:
                outcomes = list(executor.map(run, ("completion", "suppression")))
        self.assertEqual(outcomes, [None, None])
        self.assertEqual(EventSponsorRecognitionSnapshot.objects.filter(event=event).count(), 1)
        self.assertTrue(EventRecognitionSuppression.objects.filter(event=event, arrangement=arrangement, is_active=True).exists())

    def test_concurrent_renewal_creates_one_draft_and_rejects_duplicate(self):
        actor = User.objects.create_user(
            email="concurrent-renewal@example.invalid", password="testpass123",
            person_first_name="Concurrent", person_last_name="Renewal", person_record_type="STAFF",
        )
        role = StaffRole.objects.get(code=StaffRole.CRM_MANAGER)
        StaffRoleAssignment.objects.create(user=actor, role=role, role_family=role.family, assigned_by=actor)
        sponsor = Sponsor.objects.create(
            sponsor_type=SponsorType.ORGANIZATION, organization_name="Concurrent renewal sponsor",
        )
        source = SponsorshipArrangement.objects.create(
            sponsor=sponsor, scope=ArrangementScope.ORGANIZATION_WIDE,
            contribution_type=ContributionType.FINANCIAL, agreed_amount=Decimal("1250.00"),
            start_date=datetime(2026, 12, 1, tzinfo=timezone.utc).date(),
            end_date=datetime(2026, 12, 8, tzinfo=timezone.utc).date(),
            status=ArrangementStatus.CONFIRMED,
        )
        with connection.cursor() as cursor:
            for sql in connection.ops.sequence_reset_sql(no_style(), [AuditEvent]):
                cursor.execute(sql)
        # Advance the audit sequence before worker connections write concurrently.
        record_audit_event(
            action=AuditEvent.Action.EVENT_UPDATED,
            actor_user=actor,
            entity_type="TestFixture",
            entity_id="renewal-concurrency",
            metadata={"operation": "TEST_FIXTURE"},
            changes={},
        )

        barrier = Barrier(2)

        def attempt():
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                renewal = renew_arrangement(
                    arrangement_id=source.pk, actor=actor,
                    expected_revision=source.revision, reason="Concurrent renewal attempt",
                )
                return ("ok", renewal.pk)
            except Exception as exc:
                return ("error", type(exc).__name__, str(exc))
            finally:
                close_old_connections()

        with patch("sponsors.models.timezone.localdate", return_value=datetime(2026, 12, 10, tzinfo=timezone.utc).date()), \
             patch("sponsors.arrangement_services.timezone.localdate", return_value=datetime(2026, 12, 10, tzinfo=timezone.utc).date()):
            with ThreadPoolExecutor(max_workers=2) as executor:
                results = list(executor.map(lambda _: attempt(), range(2)))
        self.assertEqual(sum(result[0] == "ok" for result in results), 1, results)
        self.assertEqual([result[1] for result in results if result[0] == "error"], ["ValidationError"])
        self.assertEqual(
            SponsorshipArrangement.objects.filter(sponsor=sponsor, status=ArrangementStatus.DRAFT).count(), 1,
        )
        self.assertEqual(
            AuditEvent.objects.filter(metadata__operation="SPONSOR_ARRANGEMENT_RENEWED").count(), 1,
        )

    def test_concurrent_archival_and_renewal_preserve_one_valid_lifecycle_outcome(self):
        actor = User.objects.create_user(
            email="concurrent-archive-renewal@example.invalid", password="testpass123",
            person_first_name="Concurrent", person_last_name="Archive", person_record_type="STAFF",
        )
        role = StaffRole.objects.get(code=StaffRole.CRM_ADMIN)
        StaffRoleAssignment.objects.create(user=actor, role=role, role_family=role.family, assigned_by=actor)
        sponsor = Sponsor.objects.create(
            sponsor_type=SponsorType.ORGANIZATION, organization_name="Archive renewal sponsor",
        )
        source = SponsorshipArrangement.objects.create(
            sponsor=sponsor, scope=ArrangementScope.ORGANIZATION_WIDE,
            contribution_type=ContributionType.FINANCIAL, agreed_amount=Decimal("1250.00"),
            start_date=datetime(2026, 12, 1, tzinfo=timezone.utc).date(),
            end_date=datetime(2026, 12, 8, tzinfo=timezone.utc).date(),
            status=ArrangementStatus.CONFIRMED,
        )
        with connection.cursor() as cursor:
            for sql in connection.ops.sequence_reset_sql(no_style(), [AuditEvent]):
                cursor.execute(sql)
        record_audit_event(
            action=AuditEvent.Action.EVENT_UPDATED,
            actor_user=actor,
            entity_type="TestFixture",
            entity_id="archive-renewal-concurrency",
            metadata={"operation": "TEST_FIXTURE"},
            changes={},
        )
        barrier = Barrier(2)

        def attempt(operation):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                if operation == "archive":
                    change_lifecycle(
                        sponsor=sponsor, actor=actor, expected_revision=sponsor.revision,
                        action="archive", justification="Concurrent archive decision",
                    )
                else:
                    renew_arrangement(
                        arrangement_id=source.pk, actor=actor,
                        expected_revision=source.revision, reason="Concurrent renewal decision",
                    )
                return ("ok", operation)
            except Exception as exc:
                return ("error", type(exc).__name__, str(exc))
            finally:
                close_old_connections()

        with patch("sponsors.models.timezone.localdate", return_value=datetime(2026, 12, 10, tzinfo=timezone.utc).date()), \
             patch("sponsors.arrangement_services.timezone.localdate", return_value=datetime(2026, 12, 10, tzinfo=timezone.utc).date()), \
             patch("sponsors.services.timezone.localdate", return_value=datetime(2026, 12, 10, tzinfo=timezone.utc).date()):
            with ThreadPoolExecutor(max_workers=2) as executor:
                results = list(executor.map(attempt, ("archive", "renew")))

        self.assertEqual(sum(result[0] == "ok" for result in results), 1, results)
        self.assertEqual([result[1] for result in results if result[0] == "error"], ["ValidationError"])
        sponsor.refresh_from_db()
        self.assertEqual(
            SponsorshipArrangement.objects.filter(sponsor=sponsor, status=ArrangementStatus.DRAFT).count(),
            0 if sponsor.is_archived else 1,
        )
        self.assertEqual(
            AuditEvent.objects.filter(
                metadata__operation__in=("EVENT_ARCHIVED", "SPONSOR_ARRANGEMENT_RENEWED"),
            ).count(),
            1,
        )

    def test_concurrent_amendment_and_close_preserve_revision_and_audit_integrity(self):
        actor = User.objects.create_user(
            email="concurrent-amend-close@example.invalid", password="testpass123",
            person_first_name="Concurrent", person_last_name="Amendment", person_record_type="STAFF",
        )
        role = StaffRole.objects.get(code=StaffRole.CRM_MANAGER)
        StaffRoleAssignment.objects.create(user=actor, role=role, role_family=role.family, assigned_by=actor)

        with connection.cursor() as cursor:
            for sql in connection.ops.sequence_reset_sql(no_style(), [AuditEvent]):
                cursor.execute(sql)
        record_audit_event(
            action=AuditEvent.Action.EVENT_UPDATED,
            actor_user=actor,
            entity_type="TestFixture",
            entity_id="amend-close-concurrency",
            metadata={"operation": "TEST_FIXTURE"},
            changes={},
        )

        for action in (ArrangementStatus.TERMINATED, ArrangementStatus.CANCELLED):
            sponsor = Sponsor.objects.create(
                sponsor_type=SponsorType.ORGANIZATION, organization_name=f"Amend close {action}",
            )
            source = SponsorshipArrangement.objects.create(
                sponsor=sponsor, scope=ArrangementScope.ORGANIZATION_WIDE,
                contribution_type=ContributionType.FINANCIAL, agreed_amount=Decimal("900.00"),
                start_date=datetime(2026, 1, 1, tzinfo=timezone.utc).date(),
                status=ArrangementStatus.CONFIRMED,
            )
            barrier = Barrier(2)

            def attempt(operation):
                close_old_connections()
                try:
                    barrier.wait(timeout=10)
                    if operation == "amend":
                        amend_arrangement(
                            arrangement_id=source.pk, actor=actor, expected_revision=source.revision,
                            agreement_summary="Updated concurrently", reason="Concurrent amendment decision",
                        )
                    else:
                        close_arrangement(
                            arrangement_id=source.pk, actor=actor, expected_revision=source.revision,
                            action=action, reason=f"Concurrent {action.lower()} decision",
                        )
                    return ("ok", operation)
                except Exception as exc:
                    return ("error", type(exc).__name__, str(exc))
                finally:
                    close_old_connections()

            with ThreadPoolExecutor(max_workers=2) as executor:
                results = list(executor.map(attempt, ("amend", "close")))

            self.assertEqual(sum(result[0] == "ok" for result in results), 1, results)
            self.assertEqual([result[1] for result in results if result[0] == "error"], ["ValidationError"])
            source.refresh_from_db()
            self.assertIn(source.status, {ArrangementStatus.CONFIRMED, action})
            self.assertEqual(source.revision, 2)
            self.assertEqual(
                AuditEvent.objects.filter(
                    entity_type="SponsorshipArrangement", entity_id=str(source.pk),
                    metadata__operation__in=("SPONSOR_ARRANGEMENT_AMENDED", f"SPONSOR_ARRANGEMENT_{action}"),
                ).count(),
                1,
            )
