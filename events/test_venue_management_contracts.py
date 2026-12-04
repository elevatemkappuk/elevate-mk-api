from django.test import SimpleTestCase
from django.urls import reverse


class VenueManagementContractSpecifications(SimpleTestCase):
    def test_layout_update_and_remove_routes_are_parent_scoped(self):
        self.assertEqual(reverse("venue-layout-detail", kwargs={"venue_pk": 4, "pk": 8}), "/api/v1/venues/4/layouts/8/")
        self.assertEqual(reverse("venue-space-layout-detail", kwargs={"venue_pk": 4, "space_pk": 6, "pk": 8}), "/api/v1/venues/4/spaces/6/layouts/8/")

    def test_facility_assignment_mutation_routes_are_parent_scoped(self):
        self.assertEqual(reverse("venue-facility-detail", kwargs={"venue_pk": 4, "pk": 9}), "/api/v1/venues/4/facilities/9/")
        self.assertEqual(reverse("venue-space-facility-detail", kwargs={"venue_pk": 4, "space_pk": 6, "pk": 9}), "/api/v1/venues/4/spaces/6/facilities/9/")
