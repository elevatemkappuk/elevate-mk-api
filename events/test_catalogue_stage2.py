from importlib import import_module

from django.core.exceptions import ValidationError
from django.test import RequestFactory, SimpleTestCase, TestCase

from events.catalogue_serializers import FacilityBulkAssignmentSerializer
from events.catalogue_services import bulk_assign_facilities
from events.models import FacilityCategory, FacilityDefinition, LayoutType, Venue, VenueFacility
from staff_access.models import CapabilityDefinition
from staff_access.permissions import CRM_EFFECTIVE_ACCESS_DISCLOSURE_ALLOWLIST


class CatalogueStage2ContractTests(SimpleTestCase):
    def test_capability_registry_and_disclosure_counts(self):
        self.assertEqual(len(CapabilityDefinition.CANONICAL_CAPABILITIES), 31)
        self.assertEqual(len(CRM_EFFECTIVE_ACCESS_DISCLOSURE_ALLOWLIST), 30)
        self.assertIn(CapabilityDefinition.EVENTS_FACILITY_CATALOGUE_MANAGE, CRM_EFFECTIVE_ACCESS_DISCLOSURE_ALLOWLIST)
        self.assertIn(CapabilityDefinition.EVENTS_LAYOUT_CATALOGUE_MANAGE, CRM_EFFECTIVE_ACCESS_DISCLOSURE_ALLOWLIST)
        self.assertNotIn(CapabilityDefinition.PERSON_RESTRICTED_ACCESS, CRM_EFFECTIVE_ACCESS_DISCLOSURE_ALLOWLIST)

    def test_stage2_migration_dependencies_are_explicit(self):
        capability_migration = import_module("staff_access.migrations.0015_events_catalogue_capabilities")
        audit_migration = import_module("audit.migrations.0032_alter_auditevent_action")
        initialization_migration = import_module("events.migrations.0010_catalogue_initialization_audit")
        self.assertIn(("staff_access", "0014_events_venue_location_capabilities"), capability_migration.Migration.dependencies)
        self.assertIn(("audit", "0031_alter_auditevent_action"), audit_migration.Migration.dependencies)
        self.assertIn(("events", "0009_catalogue_foundation"), initialization_migration.Migration.dependencies)
        self.assertIn(("audit", "0032_alter_auditevent_action"), initialization_migration.Migration.dependencies)

    def test_bulk_serializer_rejects_duplicate_identifiers(self):
        serializer = FacilityBulkAssignmentSerializer(data={"facility_ids": [1, 1]})
        self.assertFalse(serializer.is_valid())


class CatalogueStage2ServiceTests(TestCase):
    def setUp(self):
        self.request = RequestFactory().post("/admin/events/catalogue/")

    def test_category_deactivation_does_not_deactivate_facilities(self):
        category = FacilityCategory.objects.create(name="Stage2 Technology")
        facility = FacilityDefinition.objects.create(name="Projector", slug="projector-stage2", category=category)
        category.is_active = False
        category.save(update_fields=["is_active", "updated_at"])
        facility.refresh_from_db()
        self.assertTrue(facility.is_active)
        self.assertEqual(facility.category_id, category.pk)

    def test_bulk_assignment_is_atomic_when_one_item_is_invalid(self):
        venue = Venue.objects.create(name="Hall")
        active = FacilityDefinition.objects.create(name="Projector", slug="projector-bulk")
        inactive = FacilityDefinition.objects.create(name="Closed facility", slug="closed-facility", is_active=False)

        with self.assertRaises(ValidationError):
            bulk_assign_facilities(
                owner=venue,
                facility_ids=[active.pk, inactive.pk],
                actor=None,
                request=self.request,
            )

        self.assertFalse(VenueFacility.objects.filter(venue=venue).exists())
