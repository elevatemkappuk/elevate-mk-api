from importlib import import_module
from unittest.mock import patch

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase

from events.models import (
    FacilityCategory,
    FacilityDefinition,
    LayoutType,
    Venue,
    VenueFacility,
    VenueLayoutCapacity,
)
from events.venue_services import upsert_venue_layout


class CatalogueFoundationTests(TestCase):
    def test_catalogue_migration_has_an_explicitly_blocked_reverse(self):
        migration = import_module("events.migrations.0009_catalogue_foundation")
        reverse_guard = migration.Migration.operations[-1].reverse_code

        with self.assertRaises(RuntimeError):
            reverse_guard(None, None)

    def test_starter_catalogue_is_complete_and_active(self):
        self.assertEqual(FacilityCategory.objects.filter(is_active=True).count(), 4)
        self.assertEqual(FacilityDefinition.objects.filter(is_active=True).count(), 23)
        self.assertEqual(LayoutType.objects.filter(is_active=True).count(), 9)
        self.assertEqual(
            list(LayoutType.objects.values_list("slug", flat=True)),
            ["theatre", "classroom", "banquet", "cabaret", "boardroom", "u-shape", "hollow-square", "standing-reception", "exhibition"],
        )

    def test_normalized_names_prevent_active_and_inactive_duplicates(self):
        first = FacilityDefinition.objects.create(name="Custom projector", slug="projector-custom")
        first.is_active = False
        first.save(update_fields=["is_active", "updated_at"])

        with self.assertRaises(ValidationError):
            FacilityDefinition.objects.create(name="custom projector", slug="projector-another")

    def test_renaming_preserves_immutable_identifier_and_optional_category(self):
        category = FacilityCategory.objects.create(name="Custom category")
        definition = FacilityDefinition.objects.create(name="Display custom", slug="display-custom", category=category)
        public_id = category.public_id
        definition_id = definition.pk

        category.name = "Renamed category"
        category.save()
        definition.name = "Display screen custom"
        definition.save()

        self.assertEqual(category.public_id, public_id)
        self.assertEqual(definition.pk, definition_id)
        self.assertEqual(definition.category_id, category.pk)
        self.assertEqual(definition.normalized_name, "displayscreencustom")

    def test_layout_icon_identifier_is_allowlisted(self):
        layout = LayoutType(name="Custom layout", slug="custom-layout", icon_identifier="not-supported")
        with self.assertRaises(ValidationError):
            layout.full_clean()

    def test_layout_assignment_is_unique_and_soft_removed(self):
        venue = Venue.objects.create(name="Hall")
        layout_type = LayoutType.objects.get(slug="theatre")
        assignment = VenueLayoutCapacity.objects.create(venue=venue, layout_type=layout_type, capacity=100)

        with transaction.atomic():
            with self.assertRaises(IntegrityError):
                VenueLayoutCapacity.all_objects.create(venue=venue, layout_type=layout_type, capacity=80)

        assignment.delete()
        assignment.refresh_from_db()
        self.assertFalse(assignment.is_active)
        self.assertTrue(VenueLayoutCapacity.all_objects.filter(pk=assignment.pk).exists())
        self.assertFalse(VenueLayoutCapacity.objects.filter(pk=assignment.pk).exists())

        with patch("events.venue_services.user_has_capability", return_value=True):
            restored = upsert_venue_layout(
                venue=venue,
                actor=None,
                layout_code="theatre",
                capacity=90,
                reactivate=True,
            )
        self.assertEqual(restored.pk, assignment.pk)
        self.assertTrue(restored.is_active)
        self.assertEqual(VenueLayoutCapacity.all_objects.filter(venue=venue, layout_type=layout_type).count(), 1)

    def test_inactive_layout_does_not_fail_current_capacity_validation(self):
        venue = Venue.objects.create(name="Hall", maximum_capacity=50)
        assignment = VenueLayoutCapacity(
            venue=venue,
            layout_type=LayoutType.objects.get(slug="theatre"),
            capacity=100,
            is_active=False,
        )
        assignment.full_clean()

    def test_inactive_layout_cannot_receive_new_service_assignment(self):
        from django.core.exceptions import ValidationError as DjangoValidationError

        layout_type = LayoutType.objects.get(slug="theatre")
        layout_type.is_active = False
        layout_type.save(update_fields=["is_active", "updated_at"])

        with self.assertRaises(DjangoValidationError):
            from events.venue_services import _resolve_layout_type

            _resolve_layout_type(layout_type=layout_type)

    def test_catalogue_and_assignment_deletion_are_non_destructive(self):
        category = FacilityCategory.objects.create(name="Protected category")
        definition = FacilityDefinition.objects.create(name="Protected facility", slug="protected-facility", category=category)
        venue = Venue.objects.create(name="Protected venue")
        assignment = VenueFacility.objects.create(venue=venue, facility=definition)

        category.delete()
        definition.delete()
        self.assertFalse(FacilityCategory.objects.get(pk=category.pk).is_active)
        self.assertFalse(FacilityDefinition.objects.get(pk=definition.pk).is_active)
        self.assertTrue(VenueFacility.objects.filter(pk=assignment.pk).exists())

        with self.assertRaises(PermissionDenied):
            FacilityDefinition.objects.filter(pk=definition.pk).delete()

        with self.assertRaises(PermissionDenied):
            VenueLayoutCapacity.all_objects.filter(pk=assignment.pk).delete()
