from unittest.mock import patch
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory

from events.credentials import CredentialInfrastructureUnavailable
from events.models import Event, EventParticipation, EventRegistrationConfig, Ticket
from events.staff_registration_views import StaffEventParticipantsView, StaffRegistrationPersonSearchView
from accounts.models import User
from people.models import Person
from staff_access.models import CapabilityDefinition


def test_staff_registration_returns_safe_503_when_ticket_credentials_are_unavailable():
    request = APIRequestFactory().post(
        "/api/v1/events/29/participants/",
        {"person_id": 13, "justification": "Approved staff registration."},
        format="json",
    )
    request.user = object()

    with patch("events.staff_registration_views.permitted", return_value=True), patch(
        "events.staff_registration_views.register_staff_participation",
        side_effect=CredentialInfrastructureUnavailable("secret configuration detail"),
    ):
        response = StaffEventParticipantsView().post(request, 29)

    assert response.status_code == 503
    assert response.data == {
        "detail": "Ticket registration is temporarily unavailable. Please try again later.",
        "code": "ticket_credential_infrastructure_unavailable",
    }
    assert "secret configuration detail" not in str(response.data)


class StaffParticipantFilterTests(TestCase):
    def test_cancelled_event_projects_retained_pending_registration_as_cancelled(self):
        event = Event.objects.create(
            name="Cancelled projection event",
            start_at=timezone.now() + timedelta(days=2),
            timezone="UTC",
            status=Event.Status.CANCELLED,
            cancellation_reason="Venue unavailable",
        )
        person = Person.objects.create(first_name="Retained", last_name="Participant", primary_email="retained@example.test")
        EventParticipation.objects.create(
            event=event,
            person=person,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
            registration_method=EventParticipation.RegistrationMethod.STAFF,
            reconfirmation_deadline=timezone.now() + timedelta(hours=24),
            reconfirmation_version=3,
        )
        request = APIRequestFactory().get(f"/api/v1/events/{event.pk}/participants/")
        request.user = object()
        with patch("events.staff_registration_views.permitted", return_value=True):
            response = StaffEventParticipantsView().get(request, event.pk)

        row = response.data["results"][0]
        assert row["registration_lifecycle"] == "CANCELLED"
        assert row["reconfirmation_deadline"] is None
        assert row["action_eligibility"]["staff_reconfirmation"] == {"allowed": False, "message": None}

    def test_rejoin_projection_uses_authoritative_email_when_contact_data_is_redacted(self):
        event = Event.objects.create(
            name="Rejoin projection event",
            start_at=timezone.now() + timedelta(days=2),
            timezone="UTC",
            publication_status=Event.PublicationStatus.PUBLISHED,
        )
        EventRegistrationConfig.objects.create(
            event=event,
            registration_method=EventRegistrationConfig.RegistrationMethod.NATIVE,
            capacity=2,
        )
        person = Person.objects.create(first_name="Cancelled", last_name="Contact", primary_email="cancelled@example.test")
        EventParticipation.objects.create(
            event=event,
            person=person,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CANCELLED,
            registration_method=EventParticipation.RegistrationMethod.STAFF,
        )
        request = APIRequestFactory().get(f"/api/v1/events/{event.pk}/participants/")
        request.user = object()
        with patch(
            "events.staff_registration_views.permitted",
            side_effect=lambda _user, capability, _request: capability != CapabilityDefinition.PERSON_CONTACT_READ,
        ):
            response = StaffEventParticipantsView().get(request, event.pk)

        row = response.data["results"][0]
        assert row["person"]["primary_email"] is None
        assert row["action_eligibility"]["rejoin"] == {"allowed": True, "message": None}

    def test_rejoin_projection_reports_genuine_missing_email_without_exposing_contact_data(self):
        event = Event.objects.create(
            name="Missing email rejoin event",
            start_at=timezone.now() + timedelta(days=2),
            timezone="UTC",
            publication_status=Event.PublicationStatus.PUBLISHED,
        )
        EventRegistrationConfig.objects.create(
            event=event,
            registration_method=EventRegistrationConfig.RegistrationMethod.NATIVE,
            capacity=2,
        )
        person = Person.objects.create(first_name="Missing", last_name="Email", primary_email="")
        EventParticipation.objects.create(
            event=event,
            person=person,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CANCELLED,
            registration_method=EventParticipation.RegistrationMethod.STAFF,
        )
        request = APIRequestFactory().get(f"/api/v1/events/{event.pk}/participants/")
        request.user = object()
        with patch("events.staff_registration_views.permitted", return_value=True):
            response = StaffEventParticipantsView().get(request, event.pk)

        assert response.data["results"][0]["action_eligibility"]["rejoin"] == {
            "allowed": False,
            "message": "A usable email address is required before rejoining this Event.",
        }

    def test_registration_people_projection_blocks_confirmed_person(self):
        event = Event.objects.create(name="Duplicate projection event", start_at=timezone.now() + timedelta(days=2), timezone="UTC")
        person = Person.objects.create(first_name="Already", last_name="Registered", primary_email="already@example.test")
        EventParticipation.objects.create(
            event=event,
            person=person,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
            registration_method=EventParticipation.RegistrationMethod.STAFF,
        )
        request = APIRequestFactory().get(f"/api/v1/events/{event.pk}/registration/people/?q=Already")
        request.user = object()
        with patch("events.staff_registration_views.permitted", return_value=True):
            response = StaffRegistrationPersonSearchView().get(request, event.pk)
        assert response.data["results"][0]["registration_eligibility"] == {
            "allowed": False,
            "lifecycle": "CONFIRMED",
            "message": "Already registered. This person already has a confirmed registration for this Event.",
        }

    def test_staff_reconfirmation_action_eligibility_excludes_community_enabled_participants(self):
        event = Event.objects.create(name="Community reconfirmation event", start_at=timezone.now() + timedelta(days=2), timezone="UTC")
        person = Person.objects.create(first_name="Community", last_name="Participant", primary_email="community@example.test")
        User.objects.create_user("community@example.test", "password", person=person)
        EventParticipation.objects.create(
            event=event,
            person=person,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
            registration_method=EventParticipation.RegistrationMethod.STAFF,
            reconfirmation_deadline=timezone.now() + timedelta(hours=24),
        )
        request = APIRequestFactory().get(f"/api/v1/events/{event.pk}/participants/")
        request.user = object()
        with patch("events.staff_registration_views.permitted", return_value=True):
            response = StaffEventParticipantsView().get(request, event.pk)
        assert response.data["results"][0]["action_eligibility"]["staff_reconfirmation"] == {"allowed": False, "message": "This participant must reconfirm through Community."}

    def test_staff_reconfirmation_action_eligibility_allows_contact_independent_of_staff_source(self):
        event = Event.objects.create(name="Contact reconfirmation event", start_at=timezone.now() + timedelta(days=2), timezone="UTC")
        person = Person.objects.create(first_name="Contact", last_name="Participant", primary_email="contact@example.test")
        EventParticipation.objects.create(
            event=event,
            person=person,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
            registration_method=EventParticipation.RegistrationMethod.STAFF,
            reconfirmation_deadline=timezone.now() + timedelta(hours=24),
        )
        request = APIRequestFactory().get(f"/api/v1/events/{event.pk}/participants/")
        request.user = object()
        with patch("events.staff_registration_views.permitted", return_value=True):
            response = StaffEventParticipantsView().get(request, event.pk)
        assert response.data["results"][0]["action_eligibility"]["staff_reconfirmation"] == {"allowed": True, "message": None}

    def test_filters_are_server_side_and_summary_remains_global(self):
        event = Event.objects.create(name="Filtered Event", start_at=timezone.now() + timedelta(days=2), timezone="UTC")
        EventRegistrationConfig.objects.create(
            event=event,
            registration_method=EventRegistrationConfig.RegistrationMethod.NATIVE,
            capacity=2,
        )
        valid_person = Person.objects.create(first_name="Valid", last_name="Participant", primary_email="valid@example.test")
        pending_person = Person.objects.create(first_name="Pending", last_name="Participant", primary_email="pending@example.test")
        valid = EventParticipation.objects.create(
            event=event,
            person=valid_person,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
            registration_method=EventParticipation.RegistrationMethod.STAFF,
        )
        EventParticipation.objects.create(
            event=event,
            person=pending_person,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
            registration_method=EventParticipation.RegistrationMethod.NATIVE,
            reconfirmation_deadline=timezone.now() + timedelta(hours=24),
        )
        Ticket.objects.create(participation=valid)
        request = APIRequestFactory().get("/api/v1/events/1/participants/?q=Valid&lifecycle=CONFIRMED&registration_method=STAFF&ticket_status=VALID")
        request.user = object()
        with patch("events.staff_registration_views.permitted", return_value=True):
            response = StaffEventParticipantsView().get(request, event.pk)
        assert response.status_code == 200
        assert response.data["count"] == 1
        assert response.data["results"][0]["person"]["first_name"] == "Valid"
        assert response.data["summary"]["total_going"] == 1
        assert response.data["summary"]["occupied_capacity"] == 2
        assert response.data["summary"]["remaining_capacity"] == 0
        assert response.data["summary"]["pending_reconfirmations"] == 1

    def test_passive_projection_shows_overdue_reconfirmation_without_mutating_get(self):
        event = Event.objects.create(name="Expiry Projection Event", start_at=timezone.now() + timedelta(days=2), timezone="UTC")
        EventRegistrationConfig.objects.create(event=event, registration_method=EventRegistrationConfig.RegistrationMethod.NATIVE, capacity=2)
        person = Person.objects.create(first_name="Overdue", last_name="Participant", primary_email="overdue@example.test")
        participation = EventParticipation.objects.create(
            event=event,
            person=person,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
            registration_method=EventParticipation.RegistrationMethod.NATIVE,
            reconfirmation_deadline=timezone.now() - timedelta(minutes=1),
        )
        ticket = Ticket.objects.create(participation=participation)
        request = APIRequestFactory().get(f"/api/v1/events/{event.pk}/participants/")
        request.user = object()
        with patch("events.staff_registration_views.permitted", return_value=True):
            response = StaffEventParticipantsView().get(request, event.pk)

        assert response.status_code == 200
        assert response.data["results"][0]["registration_lifecycle"] == "EXPIRED"
        assert response.data["results"][0]["ticket"]["effective_status"] == "REVOKED"
        participation.refresh_from_db()
        ticket.refresh_from_db()
        assert participation.registration_lifecycle == EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION
        assert ticket.is_current is True

    def test_restricted_contact_search_does_not_disclose_event_participant_by_email(self):
        event = Event.objects.create(name="Privacy search event", start_at=timezone.now() + timedelta(days=2), timezone="UTC")
        person = Person.objects.create(first_name="Lucas", last_name="Restricted", primary_email="lucas.private@example.test")
        EventParticipation.objects.create(
            event=event,
            person=person,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
            registration_method=EventParticipation.RegistrationMethod.NATIVE,
        )
        request = APIRequestFactory().get(f"/api/v1/events/{event.pk}/participants/?q=LUCAS.PRIVATE@EXAMPLE.TEST&page_size=25")
        request.user = object()
        with patch(
            "events.staff_registration_views.permitted",
            side_effect=lambda _user, capability, _request: capability != CapabilityDefinition.PERSON_CONTACT_READ,
        ):
            response = StaffEventParticipantsView().get(request, event.pk)

        assert response.status_code == 200
        assert response.data["count"] == 0
        assert response.data["results"] == []

        partial_request = APIRequestFactory().get(f"/api/v1/events/{event.pk}/participants/?q=private@example")
        partial_request.user = object()
        with patch(
            "events.staff_registration_views.permitted",
            side_effect=lambda _user, capability, _request: capability != CapabilityDefinition.PERSON_CONTACT_READ,
        ):
            partial_response = StaffEventParticipantsView().get(partial_request, event.pk)
        assert partial_response.data["count"] == 0

    def test_restricted_contact_search_preserves_name_search_without_email_disclosure(self):
        event = Event.objects.create(name="Privacy name search event", start_at=timezone.now() + timedelta(days=2), timezone="UTC")
        person = Person.objects.create(first_name="Lucas", last_name="Restricted", primary_email="lucas.private@example.test")
        EventParticipation.objects.create(
            event=event,
            person=person,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
            registration_method=EventParticipation.RegistrationMethod.NATIVE,
        )
        request = APIRequestFactory().get(f"/api/v1/events/{event.pk}/participants/?q=lucas&page_size=25")
        request.user = object()
        with patch(
            "events.staff_registration_views.permitted",
            side_effect=lambda _user, capability, _request: capability != CapabilityDefinition.PERSON_CONTACT_READ,
        ):
            response = StaffEventParticipantsView().get(request, event.pk)

        assert response.data["count"] == 1
        assert response.data["results"][0]["person"]["primary_email"] is None

    def test_restricted_contact_search_is_enforced_in_add_participant_people_search(self):
        event = Event.objects.create(name="Privacy registration search event", start_at=timezone.now() + timedelta(days=2), timezone="UTC")
        person = Person.objects.create(first_name="Lucas", last_name="Restricted", primary_email="lucas.private@example.test")
        request = APIRequestFactory().get(f"/api/v1/events/{event.pk}/registration/people/?q=private@example")
        request.user = object()
        with patch(
            "events.staff_registration_views.permitted",
            side_effect=lambda _user, capability, _request: capability != CapabilityDefinition.PERSON_CONTACT_READ,
        ):
            response = StaffRegistrationPersonSearchView().get(request, event.pk)

        assert response.status_code == 200
        assert response.data["count"] == 0
        assert response.data["results"] == []

    def test_authorized_contact_search_remains_available(self):
        event = Event.objects.create(name="Authorized contact search event", start_at=timezone.now() + timedelta(days=2), timezone="UTC")
        person = Person.objects.create(first_name="Lucas", last_name="Authorized", primary_email="lucas.authorized@example.test")
        EventParticipation.objects.create(
            event=event,
            person=person,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
            registration_method=EventParticipation.RegistrationMethod.NATIVE,
        )
        request = APIRequestFactory().get(f"/api/v1/events/{event.pk}/participants/?q=lucas.authorized@example.test")
        request.user = object()
        with patch("events.staff_registration_views.permitted", return_value=True):
            response = StaffEventParticipantsView().get(request, event.pk)

        assert response.data["count"] == 1
        assert response.data["results"][0]["person"]["primary_email"] == "lucas.authorized@example.test"
