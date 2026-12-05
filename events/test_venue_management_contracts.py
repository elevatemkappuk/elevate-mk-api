from django.test import SimpleTestCase
from django.urls import reverse

from events.venue_services import VenueDependencyValidationError
from events.venue_views import VenueBaseView


class VenueManagementContractSpecifications(SimpleTestCase):
    def test_layout_update_and_remove_routes_are_parent_scoped(self):
        self.assertEqual(reverse("venue-layout-detail", kwargs={"venue_pk": 4, "pk": 8}), "/api/v1/venues/4/layouts/8/")
        self.assertEqual(reverse("venue-space-layout-detail", kwargs={"venue_pk": 4, "space_pk": 6, "pk": 8}), "/api/v1/venues/4/spaces/6/layouts/8/")

    def test_facility_assignment_mutation_routes_are_parent_scoped(self):
        self.assertEqual(reverse("venue-facility-detail", kwargs={"venue_pk": 4, "pk": 9}), "/api/v1/venues/4/facilities/9/")
        self.assertEqual(reverse("venue-space-facility-detail", kwargs={"venue_pk": 4, "space_pk": 6, "pk": 9}), "/api/v1/venues/4/spaces/6/facilities/9/")

    def test_archive_dependency_error_preserves_structured_safe_projection(self):
        dependencies = {
            "upcoming_event_ids": [11],
            "upcoming_event_count": 1,
            "active_series_ids": [],
            "active_series_count": 0,
            "scheduled_publication_event_count": 0,
        }
        response = VenueBaseView().validation_error(
            VenueDependencyValidationError("Venue has unresolved upcoming dependencies.", dependencies)
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["dependencies"], dependencies)
        self.assertEqual(response.data["action"], ["Venue has unresolved upcoming dependencies."])
