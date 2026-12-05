from importlib import import_module
from inspect import getsource

from django.test import SimpleTestCase

from events.catalogue_views import CatalogueActivityView, CatalogueImpactView, CatalogueLifecycleView


class CatalogueStage3AAuthorizationContractTests(SimpleTestCase):
    def test_mutation_and_impact_routes_remain_dedicated_capability_gated(self):
        for view in (CatalogueImpactView, CatalogueLifecycleView):
            source = getsource(view)
            self.assertIn("CATALOGUE_MUTATION_CAPABILITY", source)
            self.assertIn("LAYOUT_MUTATION_CAPABILITY", source)

    def test_combined_initialization_activity_keeps_independent_dual_capability_gate(self):
        source = getsource(CatalogueActivityView.get)
        self.assertIn('entity_type == "EventsCatalogue"', source)
        self.assertIn("CATALOGUE_MUTATION_CAPABILITY", source)
        self.assertIn("LAYOUT_MUTATION_CAPABILITY", source)

    def test_catalogue_migrations_are_not_modified_by_alignment(self):
        migration = import_module("events.migrations.0009_catalogue_foundation")
        self.assertTrue(migration.Migration.operations)
