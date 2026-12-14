from importlib import import_module
from inspect import getsource
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.test import RequestFactory, SimpleTestCase, TestCase
from unittest.mock import patch

from events.catalogue_serializers import FacilityBulkAssignmentSerializer, FacilityDefinitionCatalogueSerializer
from events.catalogue_services import _impact_token, bulk_assign_facilities, bulk_facility_impact
from events.catalogue_views import CatalogueActivityView, CatalogueBaseView, CatalogueLifecycleView
from events.models import FacilityCategory, FacilityDefinition, LayoutType, Venue, VenueFacility
from staff_access.models import CapabilityDefinition
from staff_access.permissions import CRM_EFFECTIVE_ACCESS_DISCLOSURE_ALLOWLIST


class CatalogueStage2ContractTests(SimpleTestCase):
    def test_catalogue_read_authorization_accepts_either_operational_or_catalogue_capability(self):
        request = RequestFactory().get("/api/v1/catalogue/facilities/")
        request.user = object()
        with patch("events.catalogue_views.user_has_capability", side_effect=[False, True]):
            self.assertIsNone(CatalogueBaseView().require_any(request, ("operations", "catalogue"), "facility_list"))

        with patch("events.catalogue_views.user_has_capability", return_value=False), patch("events.catalogue_views._denial", return_value="denied"):
            self.assertEqual(CatalogueBaseView().require_any(request, ("operations", "catalogue"), "facility_list"), "denied")

    def test_catalogue_reads_use_independent_alternative_authorization(self):
        for view, operation in (
            ("FacilityCategoryCatalogueView", "facility_category_list"),
            ("FacilityDefinitionCatalogueView", "facility_list"),
            ("LayoutTypeCatalogueView", "layout_type_list"),
        ):
            source = getsource(__import__("events.catalogue_views", fromlist=[view]).__dict__[view].get)
            self.assertIn("require_any", source, operation)

    def test_capability_registry_and_disclosure_counts(self):
        self.assertEqual(len(CapabilityDefinition.CANONICAL_CAPABILITIES), 40)
        expected_disclosure_capabilities = frozenset({
            CapabilityDefinition.STAFF_CAPABILITY_ADMIN,
            CapabilityDefinition.PRIVACY_AUDIT_READ,
            CapabilityDefinition.SPEAKER_PRIVACY_MANAGE,
            CapabilityDefinition.LEGAL_HOLD_ADMIN,
            CapabilityDefinition.PERSON_CONTACT_READ,
            CapabilityDefinition.PERSON_DEMOGRAPHIC_READ,
            CapabilityDefinition.PERSON_EXPORT,
            CapabilityDefinition.EVENTS_READ,
            CapabilityDefinition.EVENTS_CREATE,
            CapabilityDefinition.EVENTS_EDIT,
            CapabilityDefinition.EVENTS_SERIES_MANAGE,
            CapabilityDefinition.EVENTS_MEDIA_MANAGE,
            CapabilityDefinition.EVENTS_CONSUMER_CONTENT_MANAGE,
            CapabilityDefinition.EVENTS_VENUE_MANAGE,
            CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ,
            CapabilityDefinition.EVENTS_VENUE_OPERATIONS_MANAGE,
            CapabilityDefinition.EVENTS_VENUE_CONTACT_READ,
            CapabilityDefinition.EVENTS_VENUE_CONTACT_MANAGE,
            CapabilityDefinition.EVENTS_LOCATION_RESTRICTED_READ,
            CapabilityDefinition.EVENTS_LOCATION_RESTRICTED_MANAGE,
            CapabilityDefinition.EVENTS_LOCATION_SNAPSHOT_REFRESH,
            CapabilityDefinition.EVENTS_VENUE_ARCHIVE,
            CapabilityDefinition.EVENTS_VENUE_RESTORE,
            CapabilityDefinition.EVENTS_ONLINE_ACCESS_READ,
            CapabilityDefinition.EVENTS_TAXONOMY_MANAGE,
            CapabilityDefinition.EVENTS_CATEGORY_MANAGE,
            CapabilityDefinition.EVENTS_TAG_MANAGE,
            CapabilityDefinition.EVENTS_PUBLISH,
            CapabilityDefinition.EVENTS_CANCEL,
            CapabilityDefinition.EVENTS_ARCHIVE,
            CapabilityDefinition.EVENTS_RESTORE,
            CapabilityDefinition.EVENTS_DELETE,
            CapabilityDefinition.EVENTS_FACILITY_CATALOGUE_MANAGE,
            CapabilityDefinition.EVENTS_LAYOUT_CATALOGUE_MANAGE,
            CapabilityDefinition.EVENTS_PARTICIPATION_READ,
            CapabilityDefinition.EVENTS_PARTICIPATION_MANAGE,
            CapabilityDefinition.EVENTS_TICKET_RESEND,
            CapabilityDefinition.EVENTS_TICKET_REPLACE,
            CapabilityDefinition.EVENTS_PARTICIPATION_OVERRIDE,
        })
        self.assertEqual(CRM_EFFECTIVE_ACCESS_DISCLOSURE_ALLOWLIST, expected_disclosure_capabilities)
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

    def test_catalogue_routes_use_string_identifiers_for_public_uuid_entities(self):
        from events import urls

        routes = [str(pattern.pattern) for pattern in urls.urlpatterns]
        self.assertIn("catalogue/lifecycle/<str:entity_type>/<str:pk>/", routes)
        self.assertIn("catalogue/categories/<str:pk>/", routes)
        self.assertIn("catalogue/layout-types/<str:pk>/", routes)

    def test_impact_tokens_bind_to_the_operation(self):
        rows = [("assignment", 1, True, None)]
        self.assertNotEqual(
            _impact_token(entity_type="FacilityDefinition", entity_id=1, operation="catalogue_facility_mutation", rows=rows),
            _impact_token(entity_type="FacilityDefinition", entity_id=1, operation="bulk_facility_assignment", rows=rows),
        )

    def test_lifecycle_forwards_impact_metadata_and_initialization_activity_has_explicit_gate(self):
        lifecycle_source = getsource(CatalogueLifecycleView.post)
        activity_source = getsource(CatalogueActivityView.get)
        self.assertIn("CatalogueMutationSerializer", lifecycle_source)
        self.assertIn("**metadata", lifecycle_source)
        self.assertIn('entity_type == "EventsCatalogue"', activity_source)
        self.assertIn("LAYOUT_MUTATION_CAPABILITY", activity_source)


class CatalogueStage2BSerializerTests(TestCase):
    def test_facility_category_accepts_public_uuid_and_can_be_cleared(self):
        category = FacilityCategory.objects.create(name="Stage2B Technology")
        serializer = FacilityDefinitionCatalogueSerializer(data={"name": "Stage2B Projector", "category": str(category.public_id)})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["category"], category)

        clear_serializer = FacilityDefinitionCatalogueSerializer(data={"name": "Stage2B Projector clear", "category": None})
        self.assertTrue(clear_serializer.is_valid(), clear_serializer.errors)
        self.assertIsNone(clear_serializer.validated_data["category"])

    def test_facility_category_rejects_unknown_or_inactive_public_uuid(self):
        unknown = FacilityDefinitionCatalogueSerializer(data={"name": "Stage2B Projector unknown", "category": str(uuid4())})
        self.assertFalse(unknown.is_valid())

        category = FacilityCategory.objects.create(name="Stage2B Inactive", is_active=False)
        inactive = FacilityDefinitionCatalogueSerializer(data={"name": "Stage2B Projector inactive", "category": str(category.public_id)})
        self.assertFalse(inactive.is_valid())

    def test_unrelated_patch_preserves_existing_inactive_category(self):
        category = FacilityCategory.objects.create(name="Stage2B Historical", is_active=False)
        facility = FacilityDefinition.objects.create(name="Historical projector", category=category)
        serializer = FacilityDefinitionCatalogueSerializer(facility, data={"name": "Renamed projector"}, partial=True)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertNotIn("category", serializer.validated_data)

    def test_workflow_metadata_is_not_treated_as_catalogue_fields(self):
        from events.catalogue_views import _split_command_data

        fields, metadata = _split_command_data({"name": "Stage2B Projector metadata", "impact_token": "token", "confirm": True, "reason": "review"})
        self.assertEqual(fields, {"name": "Stage2B Projector metadata"})
        self.assertEqual(metadata["impact_token"], "token")

    def test_unknown_catalogue_fields_are_rejected(self):
        serializer = FacilityDefinitionCatalogueSerializer(data={"name": "Stage2B Projector unknown field", "unexpected": "value"})
        self.assertFalse(serializer.is_valid())


class CatalogueStage2ServiceTests(TestCase):
    def setUp(self):
        self.request = RequestFactory().post("/admin/events/catalogue/")

    def test_category_deactivation_does_not_deactivate_facilities(self):
        category = FacilityCategory.objects.create(name="Stage2 Technology")
        facility = FacilityDefinition.objects.create(name="Stage2 Technology Projector", slug="projector-stage2", category=category)
        category.is_active = False
        category.save(update_fields=["is_active", "updated_at"])
        facility.refresh_from_db()
        self.assertTrue(facility.is_active)
        self.assertEqual(facility.category_id, category.pk)

    def test_bulk_assignment_is_atomic_when_one_item_is_invalid(self):
        venue = Venue.objects.create(name="Hall")
        active = FacilityDefinition.objects.create(name="Stage2 Bulk Projector", slug="projector-bulk")
        inactive = FacilityDefinition.objects.create(name="Closed facility", slug="closed-facility", is_active=False)

        with self.assertRaises(ValidationError):
            bulk_assign_facilities(
                owner=venue,
                facility_ids=[active.pk, inactive.pk],
                actor=None,
                request=self.request,
            )

        self.assertFalse(VenueFacility.objects.filter(venue=venue).exists())

    def test_bulk_assignment_of_new_facilities_does_not_require_confirmation_reason(self):
        venue = Venue.objects.create(name="Routine assignment venue")
        facility = FacilityDefinition.objects.create(name="Stage2 Routine Projector", slug="projector-routine")
        impact = bulk_facility_impact(owner=venue, facility_ids=[facility.pk])

        result = bulk_assign_facilities(
            owner=venue,
            facility_ids=[facility.pk],
            actor=None,
            request=self.request,
            impact_token=impact["impact_token"],
        )

        self.assertEqual([row.facility_id for row in result], [facility.pk])
        self.assertTrue(VenueFacility.objects.filter(venue=venue, facility=facility, is_active=True).exists())
