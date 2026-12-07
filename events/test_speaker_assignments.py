from datetime import timedelta
from threading import Barrier, Thread
from unittest.mock import patch
from unittest import skipUnless

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, close_old_connections, connection
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from audit.models import AuditEvent
from accounts.models import User
from events.assignment_services import (
    assign_event_series_speaker, assign_event_speaker, assign_event_speaker_inline,
    assignment_ordering, remove_event_speaker, reinstate_event_speaker,
    update_event_speaker_role,
)
from events.models import Event, EventSeries, EventSeriesSpeaker, EventSpeaker, Speaker, SpeakerAssignmentRole
from events.speaker_services import archive_speaker
from staff_access.models import CapabilityDefinition


class SpeakerAssignmentServiceTests(TestCase):
    def setUp(self):
        self.now = timezone.now() + timedelta(days=1)
        self.event = Event.objects.create(name="Annual Forum", start_at=self.now, timezone="Europe/London")
        self.other_event = Event.objects.create(name="Other Forum", start_at=self.now, timezone="Europe/London")
        self.series = EventSeries.objects.create(
            title="Monthly Forum", timezone="Europe/London", first_start_at=self.now,
            recurrence_rule='{"frequency":"MONTHLY"}', generation_mode=EventSeries.GenerationMode.ROLLING,
        )
        self.speaker = Speaker.objects.create(first_name="Ada", last_name="Lovelace")
        self.actor = None

    @patch("events.assignment_services.user_has_capability", return_value=True)
    def test_event_assignment_defaults_role_and_is_unique_even_after_removal(self, _allowed):
        assignment = assign_event_speaker(event_id=self.event.pk, speaker_id=self.speaker.pk, actor=self.actor)
        self.assertEqual(assignment.primary_role, SpeakerAssignmentRole.SPEAKER)
        with self.assertRaises(ValidationError):
            assign_event_speaker(event_id=self.event.pk, speaker_id=self.speaker.pk, actor=self.actor)
        remove_event_speaker(event_id=self.event.pk, assignment_id=assignment.pk, expected_revision=1, actor=self.actor)
        with self.assertRaises(ValidationError):
            assign_event_speaker(event_id=self.event.pk, speaker_id=self.speaker.pk, actor=self.actor)
        with self.assertRaises(IntegrityError):
            EventSpeaker.objects.create(event=self.event, speaker=self.speaker)

    @patch("events.assignment_services.user_has_capability", return_value=True)
    def test_series_assignment_uniqueness_and_invalid_role(self, _allowed):
        assignment = assign_event_series_speaker(series_id=self.series.pk, speaker_id=self.speaker.pk, actor=self.actor)
        self.assertEqual(assignment.primary_role, SpeakerAssignmentRole.SPEAKER)
        with self.assertRaises(ValidationError):
            assign_event_series_speaker(series_id=self.series.pk, speaker_id=self.speaker.pk, role="NOT_A_ROLE", actor=self.actor)
        with self.assertRaises(IntegrityError):
            EventSeriesSpeaker.objects.create(series=self.series, speaker=self.speaker)

    @patch("events.assignment_services.user_has_capability", return_value=True)
    def test_series_assignment_is_independent_from_event_assignment(self, _allowed):
        event_assignment = assign_event_speaker(event_id=self.event.pk, speaker_id=self.speaker.pk, actor=self.actor)
        series_assignment = assign_event_series_speaker(series_id=self.series.pk, speaker_id=self.speaker.pk, role=SpeakerAssignmentRole.HOST, actor=self.actor)
        self.assertNotEqual(event_assignment.pk, series_assignment.pk)
        self.assertEqual(event_assignment.primary_role, SpeakerAssignmentRole.SPEAKER)
        self.assertEqual(series_assignment.primary_role, SpeakerAssignmentRole.HOST)

    @patch("events.assignment_services.user_has_capability", return_value=True)
    def test_role_update_is_revision_protected_and_noop_is_not_audited(self, _allowed):
        assignment = assign_event_speaker(event_id=self.event.pk, speaker_id=self.speaker.pk, actor=self.actor)
        audit_count = AuditEvent.objects.filter(entity_type="EventSpeaker", entity_id=assignment.pk).count()
        unchanged = update_event_speaker_role(
            event_id=self.event.pk, assignment_id=assignment.pk,
            primary_role=SpeakerAssignmentRole.SPEAKER, expected_revision=1, actor=self.actor,
        )
        self.assertEqual(unchanged.revision, 1)
        self.assertEqual(AuditEvent.objects.filter(entity_type="EventSpeaker", entity_id=assignment.pk).count(), audit_count)
        update_event_speaker_role(
            event_id=self.event.pk, assignment_id=assignment.pk,
            primary_role=SpeakerAssignmentRole.KEYNOTE_SPEAKER, expected_revision=1, actor=self.actor,
        )
        with self.assertRaises(ValidationError):
            update_event_speaker_role(
                event_id=self.event.pk, assignment_id=assignment.pk,
                primary_role=SpeakerAssignmentRole.HOST, expected_revision=1, actor=self.actor,
            )

    @patch("events.assignment_services.user_has_capability", return_value=True)
    def test_cross_parent_assignment_identifier_is_rejected(self, _allowed):
        assignment = assign_event_speaker(event_id=self.event.pk, speaker_id=self.speaker.pk, actor=self.actor)
        with self.assertRaises(ValidationError):
            update_event_speaker_role(
                event_id=self.other_event.pk, assignment_id=assignment.pk,
                primary_role=SpeakerAssignmentRole.HOST, expected_revision=1, actor=self.actor,
            )

    @patch("events.assignment_services.user_has_capability", return_value=True)
    def test_removal_and_reinstatement_reuse_assignment_row(self, _allowed):
        assignment = assign_event_speaker(event_id=self.event.pk, speaker_id=self.speaker.pk, actor=self.actor)
        removed = remove_event_speaker(event_id=self.event.pk, assignment_id=assignment.pk, expected_revision=1, actor=self.actor)
        self.assertIsNotNone(removed.removed_at)
        restored = reinstate_event_speaker(event_id=self.event.pk, assignment_id=assignment.pk, expected_revision=2, actor=self.actor)
        self.assertEqual(restored.pk, assignment.pk)
        self.assertIsNone(restored.removed_at)
        self.assertEqual(restored.revision, 3)

    @patch("events.assignment_services.user_has_capability", return_value=True)
    def test_stale_removal_and_reinstatement_do_not_change_assignment(self, _allowed):
        assignment = assign_event_speaker(event_id=self.event.pk, speaker_id=self.speaker.pk, actor=self.actor)
        with self.assertRaises(ValidationError):
            remove_event_speaker(event_id=self.event.pk, assignment_id=assignment.pk, expected_revision=2, actor=self.actor)
        assignment.refresh_from_db()
        self.assertEqual(assignment.revision, 1)
        remove_event_speaker(event_id=self.event.pk, assignment_id=assignment.pk, expected_revision=1, actor=self.actor)
        with self.assertRaises(ValidationError):
            reinstate_event_speaker(event_id=self.event.pk, assignment_id=assignment.pk, expected_revision=1, actor=self.actor)
        assignment.refresh_from_db()
        self.assertEqual(assignment.revision, 2)

    @patch("events.assignment_services.user_has_capability", return_value=True)
    def test_role_and_removal_audit_failures_roll_back_assignment_revision(self, _allowed):
        assignment = assign_event_speaker(event_id=self.event.pk, speaker_id=self.speaker.pk, actor=self.actor)
        with patch("events.assignment_services.record_audit_event", side_effect=RuntimeError("audit unavailable")):
            with self.assertRaises(RuntimeError):
                update_event_speaker_role(
                    event_id=self.event.pk, assignment_id=assignment.pk,
                    primary_role=SpeakerAssignmentRole.HOST, expected_revision=1, actor=self.actor,
                )
        assignment.refresh_from_db()
        self.assertEqual(assignment.primary_role, SpeakerAssignmentRole.SPEAKER)
        self.assertEqual(assignment.revision, 1)
        with patch("events.assignment_services.record_audit_event", side_effect=RuntimeError("audit unavailable")):
            with self.assertRaises(RuntimeError):
                remove_event_speaker(event_id=self.event.pk, assignment_id=assignment.pk, expected_revision=1, actor=self.actor)
        assignment.refresh_from_db()
        self.assertIsNone(assignment.removed_at)
        self.assertEqual(assignment.revision, 1)

    @patch("events.speaker_services.user_has_capability", return_value=True)
    @patch("events.assignment_services.user_has_capability", return_value=True)
    def test_inline_duplicate_confirmation_is_revalidated_inside_atomic_create(self, _assignment_allowed, _speaker_allowed):
        existing = Speaker.objects.create(first_name="Grace", last_name="Hopper")
        from events.speaker_services import find_duplicate_candidates
        candidates, token = find_duplicate_candidates(first_name="Grace", last_name="Hopper")
        self.assertEqual([candidate["id"] for candidate in candidates], [existing.pk])
        existing.last_name = "Murray"
        existing.save(update_fields=["last_name"])

        with self.assertRaises(ValidationError):
            assign_event_speaker_inline(
                event_id=self.event.pk, actor=self.actor,
                speaker_values={
                    "first_name": "Grace", "last_name": "Hopper",
                    "confirm_distinct": True, "duplicate_confirmation": token,
                },
            )
        self.assertFalse(EventSpeaker.objects.filter(event=self.event, speaker__first_name="Grace", speaker__last_name="Hopper").exists())

    @patch("events.assignment_services.user_has_capability", return_value=True)
    def test_inline_creation_rechecks_read_capability_inside_creation_transaction(self, _assignment_allowed):
        def speaker_allowed(_user, capability, request=None):
            return capability == CapabilityDefinition.EVENTS_CREATE

        with patch("events.speaker_services.user_has_capability", side_effect=speaker_allowed):
            with self.assertRaises(PermissionDenied):
                assign_event_speaker_inline(
                    event_id=self.event.pk, actor=self.actor,
                    speaker_values={"first_name": "Grace", "last_name": "Hopper"},
                )
        self.assertFalse(Speaker.objects.filter(first_name="Grace", last_name="Hopper").exists())

    @patch("events.assignment_services.user_has_capability", return_value=True)
    def test_archived_and_privacy_restricted_speakers_cannot_be_assigned(self, _allowed):
        self.speaker.is_archived = True
        self.speaker.save(update_fields=["is_archived"])
        with self.assertRaises(ValidationError):
            assign_event_speaker(event_id=self.event.pk, speaker_id=self.speaker.pk, actor=self.actor)
        self.speaker.is_archived = False
        self.speaker.privacy_restricted = True
        self.speaker.save(update_fields=["is_archived", "privacy_restricted"])
        with self.assertRaises(ValidationError):
            assign_event_speaker(event_id=self.event.pk, speaker_id=self.speaker.pk, actor=self.actor)

    @patch("events.assignment_services.user_has_capability", return_value=True)
    def test_inline_creation_rolls_back_speaker_when_assignment_audit_fails(self, _allowed):
        with patch("events.speaker_services.user_has_capability", return_value=True), patch(
            "events.assignment_services.record_audit_event", side_effect=RuntimeError("audit unavailable")
        ):
            with self.assertRaises(RuntimeError):
                assign_event_speaker_inline(
                    event_id=self.event.pk, actor=self.actor,
                    speaker_values={"first_name": "Grace", "last_name": "Hopper"},
                )
        self.assertFalse(Speaker.objects.filter(first_name="Grace", last_name="Hopper").exists())
        self.assertFalse(EventSpeaker.objects.filter(event=self.event).exists())

    @patch("events.speaker_services.user_has_capability", return_value=True)
    @patch("events.assignment_services.user_has_capability", return_value=True)
    def test_archive_preserves_existing_assignments(self, _assignment_allowed, _speaker_allowed):
        assignment = assign_event_speaker(event_id=self.event.pk, speaker_id=self.speaker.pk, actor=self.actor)
        archive_speaker(speaker=self.speaker, actor=self.actor, expected_revision=1)
        assignment.refresh_from_db()
        self.assertTrue(assignment.event_id == self.event.pk)
        self.assertIsNone(assignment.removed_at)

    @patch("events.assignment_services.user_has_capability", return_value=True)
    def test_role_ordering_uses_approved_priority_then_name(self, _allowed):
        keynote = Speaker.objects.create(first_name="Zoe", last_name="Zed")
        host = Speaker.objects.create(first_name="Amy", last_name="Able")
        assign_event_speaker(event_id=self.event.pk, speaker_id=self.speaker.pk, role=SpeakerAssignmentRole.SPEAKER, actor=self.actor)
        assign_event_speaker(event_id=self.event.pk, speaker_id=keynote.pk, role=SpeakerAssignmentRole.KEYNOTE_SPEAKER, actor=self.actor)
        assign_event_speaker(event_id=self.event.pk, speaker_id=host.pk, role=SpeakerAssignmentRole.HOST, actor=self.actor)
        self.assertEqual(
            list(EventSpeaker.objects.filter(event=self.event).order_by(*assignment_ordering()).values_list("speaker_id", flat=True)),
            [keynote.pk, host.pk, self.speaker.pk],
        )


class SpeakerAssignmentApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.actor = User.objects.create_user(
            email="assignment-api@example.com", password="testpass123",
            person_first_name="Assignment", person_last_name="API",
        )
        self.client.force_authenticate(user=self.actor)
        self.event = Event.objects.create(name="API Forum", start_at=timezone.now() + timedelta(days=2), timezone="Europe/London")
        self.series = EventSeries.objects.create(
            title="API Series", timezone="Europe/London", first_start_at=timezone.now() + timedelta(days=2),
            recurrence_rule='{"frequency":"MONTHLY"}', generation_mode=EventSeries.GenerationMode.ROLLING,
        )
        self.speaker = Speaker.objects.create(first_name="Ada", last_name="Lovelace")

    @patch("events.speaker_views.user_has_any_active_staff_role", return_value=True)
    @patch("events.speaker_views.user_has_capability", return_value=True)
    @patch("events.assignment_services.user_has_capability", return_value=True)
    def test_nested_assignment_api_scopes_parent_and_returns_safe_assignment(self, _assignment_allowed, _view_allowed, _admitted):
        response = self.client.post(
            f"/api/v1/events/{self.event.pk}/speakers/",
            {"speaker_id": self.speaker.pk, "primary_role": SpeakerAssignmentRole.HOST},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["primary_role"], SpeakerAssignmentRole.HOST)
        self.assertNotIn("metadata", response.data)
        history = self.client.get(f"/api/v1/speakers/{self.speaker.pk}/assignments/")
        self.assertEqual(history.status_code, 200)
        self.assertEqual(len(history.data), 1)
        self.assertEqual(history.data[0]["assignment_type"], "EVENT")
        self.assertTrue(history.data[0]["start_at"].endswith("Z"))
        self.assertIsNone(history.data[0]["end_at"])
        self.assertEqual(history.data[0]["timezone"], "Europe/London")
        self.assertEqual(history.data[0]["status"], Event.Status.SCHEDULED)
        self.assertEqual(history.data[0]["publication_status"], Event.PublicationStatus.UNPUBLISHED)

        series_assignment = self.client.post(
            f"/api/v1/event-series/{self.series.pk}/speakers/",
            {"speaker_id": self.speaker.pk, "primary_role": SpeakerAssignmentRole.SPEAKER},
            format="json",
        )
        self.assertEqual(series_assignment.status_code, 201)
        history = self.client.get(f"/api/v1/speakers/{self.speaker.pk}/assignments/")
        self.assertEqual(history.status_code, 200)
        event_row = next(row for row in history.data if row["assignment_type"] == "EVENT")
        series_row = next(row for row in history.data if row["assignment_type"] == "EVENT_SERIES")
        self.assertEqual(event_row["publication_status"], Event.PublicationStatus.UNPUBLISHED)
        self.assertEqual(series_row["timezone"], "Europe/London")
        self.assertIsNone(series_row["end_at"])
        self.assertIsNone(series_row["publication_status"])

    @patch("events.speaker_views.user_has_any_active_staff_role", return_value=True)
    @patch("events.speaker_views.user_has_capability", return_value=True)
    @patch("events.assignment_services.user_has_capability", return_value=True)
    def test_role_update_api_accepts_event_and_series_parent_identifiers(self, _assignment_allowed, _view_allowed, _admitted):
        event_create = self.client.post(
            f"/api/v1/events/{self.event.pk}/speakers/",
            {"speaker_id": self.speaker.pk},
            format="json",
        )
        self.assertEqual(event_create.status_code, 201)
        event_assignment_id = event_create.data["id"]

        event_update = self.client.patch(
            f"/api/v1/events/{self.event.pk}/speakers/{event_assignment_id}/",
            {"primary_role": SpeakerAssignmentRole.HOST, "expected_revision": 1},
            format="json",
        )
        self.assertEqual(event_update.status_code, 200)
        self.assertEqual(event_update.data["primary_role"], SpeakerAssignmentRole.HOST)

        series_create = self.client.post(
            f"/api/v1/event-series/{self.series.pk}/speakers/",
            {"speaker_id": self.speaker.pk},
            format="json",
        )
        self.assertEqual(series_create.status_code, 201)
        series_assignment_id = series_create.data["id"]

        series_update = self.client.patch(
            f"/api/v1/event-series/{self.series.pk}/speakers/{series_assignment_id}/",
            {"primary_role": SpeakerAssignmentRole.KEYNOTE_SPEAKER, "expected_revision": 1},
            format="json",
        )
        self.assertEqual(series_update.status_code, 200)
        self.assertEqual(series_update.data["primary_role"], SpeakerAssignmentRole.KEYNOTE_SPEAKER)

    @patch("events.speaker_views.user_has_any_active_staff_role", return_value=True)
    @patch("events.speaker_views.user_has_capability", return_value=False)
    def test_assignment_read_requires_events_read_capability(self, _allowed, _admitted):
        response = self.client.get(f"/api/v1/events/{self.event.pk}/speakers/")
        self.assertEqual(response.status_code, 403)

    @patch("events.speaker_views.user_has_any_active_staff_role", return_value=True)
    @patch("events.speaker_views.user_has_capability", return_value=False)
    def test_assignment_history_requires_events_read_capability(self, _allowed, _admitted):
        response = self.client.get(f"/api/v1/speakers/{self.speaker.pk}/assignments/")
        self.assertEqual(response.status_code, 403)

    @patch("events.speaker_views.user_has_any_active_staff_role", return_value=True)
    @patch("events.speaker_views.user_has_capability", return_value=True)
    def test_assignment_history_uses_parent_select_related_queries(self, _admitted, _allowed):
        EventSpeaker.objects.create(event=self.event, speaker=self.speaker, primary_role=SpeakerAssignmentRole.SPEAKER)
        EventSeriesSpeaker.objects.create(series=self.series, speaker=self.speaker, primary_role=SpeakerAssignmentRole.SPEAKER)
        with self.assertNumQueries(3):
            response = self.client.get(f"/api/v1/speakers/{self.speaker.pk}/assignments/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual({row["assignment_type"] for row in response.data}, {"EVENT", "EVENT_SERIES"})


@skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL row-level locking semantics.")
class SpeakerAssignmentConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.event = Event.objects.create(
            name="Concurrent assignment event",
            start_at=timezone.now() + timedelta(days=2),
            timezone="Europe/London",
        )
        self.speaker = Speaker.objects.create(first_name="Concurrent", last_name="Speaker")

    @patch("events.assignment_services.user_has_capability", return_value=True)
    def test_concurrent_duplicate_assignments_leave_one_assignment(self, _allowed):
        barrier = Barrier(2)
        successes = []
        errors = []

        def assign():
            close_old_connections()
            try:
                barrier.wait()
                successes.append(assign_event_speaker(event_id=self.event.pk, speaker_id=self.speaker.pk, actor=None))
            except Exception as error:
                errors.append(error)
            finally:
                close_old_connections()

        threads = [Thread(target=assign), Thread(target=assign)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        close_old_connections()
        assignments = list(EventSpeaker.objects.filter(event=self.event, speaker=self.speaker))
        self.assertEqual(len(successes), 1, f"successes={successes!r} errors={errors!r}")
        self.assertEqual(len(errors), 1, f"successes={successes!r} errors={errors!r}")
        self.assertEqual(len(assignments), 1)
