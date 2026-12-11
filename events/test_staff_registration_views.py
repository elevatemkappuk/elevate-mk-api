from unittest.mock import patch

from rest_framework.test import APIRequestFactory

from events.credentials import CredentialInfrastructureUnavailable
from events.staff_registration_views import StaffEventParticipantsView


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
