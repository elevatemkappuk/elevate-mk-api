"""Focused Event Category and Tag regression coverage.

Execution is deferred to final hardening; these tests are intentionally added
alongside the backend implementation and are not run during this change.
"""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib import admin
from django.core.exceptions import ValidationError
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from django.http import QueryDict
from rest_framework.test import APIClient

from audit.models import AuditEvent
from config.test_utils import test_actor
from events.admin import EventCategoryAdmin, EventTagAdmin
from events.models import Event, EventCategory, EventSeries, EventTag
from events.serializers import EventCategorySerializer, EventSeriesSerializer, EventSerializer
from events.services import create_event, create_event_series, create_event_taxonomy, update_event
from events.views import EventMediaDetailView, _apply_event_taxonomy_filters, _positive_query_ids, _taxonomy_allowed
from rest_framework.exceptions import ValidationError as DRFValidationError
from people.models import Person
from accounts.models import User
from staff_access.models import StaffRole, StaffRoleAssignment
from staff_access.models import CapabilityDefinition


class EventTaxonomyCapabilityCompatibilityTests(SimpleTestCase):
    def test_category_and_tag_capabilities_are_independent_with_combined_fallback(self):
        request = object()
        user = object()
        with patch("staff_access.permissions.user_has_capability") as has_capability:
            has_capability.side_effect = lambda _user, capability, request=None: capability == CapabilityDefinition.EVENTS_CATEGORY_MANAGE
            self.assertTrue(_taxonomy_allowed(user, EventCategory, request))
            self.assertFalse(_taxonomy_allowed(user, EventTag, request))

            has_capability.side_effect = lambda _user, capability, request=None: capability == CapabilityDefinition.EVENTS_TAXONOMY_MANAGE
            self.assertTrue(_taxonomy_allowed(user, EventCategory, request))
            self.assertTrue(_taxonomy_allowed(user, EventTag, request))


class EventMediaDenialLoggingTests(SimpleTestCase):
    def test_delete_denial_is_logged_without_request_payload(self):
        request = RequestFactory().delete("/api/v1/events/22/media/31/")
        request.user = SimpleNamespace(pk=17)
        with patch("events.views.permitted", return_value=False), self.assertLogs("events.views", level="WARNING") as captured:
            response = EventMediaDetailView().delete(request, pk=22, media_id=31)

        self.assertEqual(response.status_code, 403)
        self.assertIn("Event media delete denied", captured.output[0])
        self.assertNotIn("request.data", captured.output[0])


class EventTaxonomyQueryParsingTests(SimpleTestCase):
    def test_omitted_and_empty_classification_filters_mean_no_filter(self):
        self.assertEqual(_positive_query_ids(QueryDict(""), "categories", "tags"), [])
        empty = QueryDict("categories=&tags=")
        self.assertEqual(_positive_query_ids(empty, "categories", "tags"), [])

    def test_classification_filters_accept_comma_lists_and_reject_malformed_ids(self):
        params = QueryDict("categories=2,5&categories=5&tags=7")
        self.assertEqual(_positive_query_ids(params, "categories"), [2, 5])
        with self.assertRaises(DRFValidationError):
            _positive_query_ids(QueryDict("categories=2,,5"), "categories")
        with self.assertRaises(DRFValidationError):
            _positive_query_ids(QueryDict("tags=not-an-id"), "tags")


@override_settings(ROOT_URLCONF="config.urls")
class EventTaxonomyEndpointTests(TestCase):
    password = "event-taxonomy-test-pass"

    @classmethod
    def setUpTestData(cls):
        cls.actor = test_actor()
        cls.admin_user = cls._staff("event-taxonomy-admin@example.invalid")
        cls.manager_user = cls._staff("event-taxonomy-manager@example.invalid")
        cls.viewer_user = cls._staff("event-taxonomy-viewer@example.invalid")
        StaffRoleAssignment.objects.assign_role(user=cls.admin_user, role=StaffRole.CRM_ADMIN, assigned_by=cls.actor)
        StaffRoleAssignment.objects.assign_role(user=cls.manager_user, role=StaffRole.CRM_MANAGER, assigned_by=cls.actor)
        StaffRoleAssignment.objects.assign_role(user=cls.viewer_user, role=StaffRole.CRM_VIEWER, assigned_by=cls.actor)
        cls.active_category = EventCategory.objects.create(name="Community", slug="community")
        cls.inactive_category = EventCategory.objects.create(name="Retired", slug="retired", is_active=False)
        cls.active_tag = EventTag.objects.create(name="Current audience", slug="current-audience")
        cls.inactive_tag = EventTag.objects.create(name="Legacy", slug="legacy", is_active=False)

    @classmethod
    def _staff(cls, email):
        return User.objects.create_user(
            email=email,
            password=cls.password,
            person_first_name="Event",
            person_last_name="Taxonomy Tester",
            person_record_type=Person.RecordType.STAFF,
        )

    def _client(self, user):
        client = APIClient()
        response = client.post("/api/v1/auth/login/", {"email": user.email, "password": self.password}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        return client

    def test_read_returns_active_categories_and_tags_only(self):
        category_response = self._client(self.viewer_user).get("/api/v1/event-categories/")
        tag_response = self._client(self.viewer_user).get("/api/v1/event-tags/")

        self.assertEqual(category_response.status_code, 200)
        self.assertEqual(tag_response.status_code, 200)
        self.assertIn(self.active_category.pk, [row["id"] for row in category_response.data])
        self.assertNotIn(self.inactive_category.pk, [row["id"] for row in category_response.data])
        self.assertIn(self.active_tag.pk, [row["id"] for row in tag_response.data])
        self.assertNotIn(self.inactive_tag.pk, [row["id"] for row in tag_response.data])

    def test_taxonomy_creation_requires_management_capability_and_stays_active(self):
        denied = self._client(self.manager_user).post(
            "/api/v1/event-categories/",
            {"name": "Denied", "slug": "denied"},
            format="json",
        )
        self.assertEqual(denied.status_code, 403)

        created = self._client(self.admin_user).post(
            "/api/v1/event-categories/",
            {"name": "Leadership", "slug": "Leadership-Series", "is_active": False},
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(created.data["slug"], "leadership-series")
        self.assertTrue(created.data["is_active"])
        self.assertTrue(
            AuditEvent.objects.filter(
                action=AuditEvent.Action.CATALOGUE_CREATED,
                entity_type="EventCategory",
                entity_id=created.data["id"],
            ).exists()
        )

    def test_tag_description_is_supported_by_api_and_management_listing(self):
        client = self._client(self.admin_user)
        created = client.post(
            "/api/v1/event-tags/",
            {"name": "Taxonomy unique audience", "slug": "taxonomy-unique-audience", "description": "Unique taxonomy audience description."},
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(created.data["description"], "Unique taxonomy audience description.")

        listed = client.get("/api/v1/event-tags/?is_active=all&search=taxonomy-unique-audience&ordering=-name")
        self.assertEqual(listed.status_code, 200, listed.data)
        self.assertEqual(listed.data[0]["description"], "Unique taxonomy audience description.")

        paged = client.get("/api/v1/event-tags/?is_active=all&page=1&page_size=1")
        self.assertEqual(paged.status_code, 200, paged.data)
        self.assertIn("results", paged.data)

        viewer_denied = self._client(self.viewer_user).get(
            "/api/v1/event-tags/?is_active=false"
        )
        self.assertEqual(viewer_denied.status_code, 403, viewer_denied.data)

    def test_taxonomy_slug_normalization_preserves_database_uniqueness(self):
        create_event_taxonomy(model=EventTag, actor=self.admin_user, name="Workshop", slug="Workshop-Series")
        with self.assertRaises(ValidationError):
            create_event_taxonomy(model=EventTag, actor=self.admin_user, name="Other workshop", slug="workshop series")

    def test_taxonomy_management_endpoints_support_impact_lifecycle_patch_and_activity(self):
        client = self._client(self.admin_user)
        impact = client.get(f"/api/v1/event-categories/{self.active_category.pk}/impact/")
        self.assertEqual(impact.status_code, 200, impact.data)
        self.assertIn("impact_token", impact.data["impact"])

        patched = client.patch(
            f"/api/v1/event-categories/{self.active_category.pk}/",
            {"name": "Community events custom"},
            format="json",
        )
        self.assertEqual(patched.status_code, 200, patched.data)
        self.assertEqual(patched.data["name"], "Community events custom")

        lifecycle = client.post(
            f"/api/v1/event-categories/{self.active_category.pk}/lifecycle/",
            {
                "action": "deactivate",
                "reason": "No longer offered",
                "confirm": True,
                "expected_updated_at": impact.data["updated_at"],
                "impact_token": impact.data["impact"]["impact_token"],
            },
            format="json",
        )
        self.assertEqual(lifecycle.status_code, 400, lifecycle.data)
        self.assertIn("expected_updated_at", lifecycle.data)

        refreshed_impact = client.get(f"/api/v1/event-categories/{self.active_category.pk}/impact/")
        lifecycle = client.post(
            f"/api/v1/event-categories/{self.active_category.pk}/lifecycle/",
            {
                "action": "deactivate",
                "reason": "No longer offered",
                "confirm": True,
                "expected_updated_at": refreshed_impact.data["updated_at"],
                "impact_token": refreshed_impact.data["impact"]["impact_token"],
            },
            format="json",
        )
        self.assertEqual(lifecycle.status_code, 200, lifecycle.data)
        self.assertFalse(lifecycle.data["is_active"])

        activity = client.get(f"/api/v1/event-categories/{self.active_category.pk}/activity/")
        self.assertEqual(activity.status_code, 200, activity.data)
        deactivation = next(row for row in activity.data if row["action"] == "CATALOGUE_DEACTIVATED")
        self.assertEqual(deactivation["metadata"]["outcome"], "SUCCEEDED")
        self.assertNotIn("impact_token", str(activity.data))

    def test_taxonomy_model_normalizes_names_and_soft_deletes(self):
        category = EventCategory.objects.create(name="  Wi-Fi  ", slug="wifi")
        self.assertEqual(category.normalized_name, "wi-fi".replace("-", ""))
        category.delete()
        category.refresh_from_db()
        self.assertFalse(category.is_active)
        EventCategory.objects.filter(pk=category.pk).delete()
        category.refresh_from_db()
        self.assertFalse(category.is_active)
        with self.assertRaises(ValidationError):
            EventCategory.objects.create(name="wifi", slug="wifi-again")

    def test_taxonomy_routes_are_separate_for_categories_and_tags(self):
        from events import urls

        routes = [str(pattern.pattern) for pattern in urls.urlpatterns]
        self.assertIn("event-categories/<int:pk>/lifecycle/", routes)
        self.assertIn("event-tags/<int:pk>/impact/", routes)


class EventTaxonomyAssignmentTests(TestCase):
    def test_multi_category_and_tag_filters_are_or_within_groups_and_and_between_groups(self):
        categories = [
            EventCategory.objects.create(name="Category One", slug="category-one"),
            EventCategory.objects.create(name="Category Two", slug="category-two"),
            EventCategory.objects.create(name="Category Three", slug="category-three"),
        ]
        tags = [
            EventTag.objects.create(name="Tag One", slug="tag-one"),
            EventTag.objects.create(name="Tag Two", slug="tag-two"),
        ]
        first = Event.objects.create(
            name="First filtered event",
            start_at=timezone.now() + timedelta(days=1),
            timezone="Europe/London",
            category=categories[0],
        )
        first.tags.set([tags[0]])
        second = Event.objects.create(
            name="Second filtered event",
            start_at=timezone.now() + timedelta(days=2),
            timezone="Europe/London",
            category=categories[1],
        )
        second.tags.set([tags[0], tags[1]])
        third = Event.objects.create(
            name="Third filtered event",
            start_at=timezone.now() + timedelta(days=3),
            timezone="Europe/London",
            category=categories[2],
        )
        third.tags.set([tags[0]])

        params = QueryDict("category=%s&category=%s&tag=%s&tag=%s" % (
            categories[0].pk,
            categories[1].pk,
            tags[0].pk,
            tags[1].pk,
        ))
        filtered = _apply_event_taxonomy_filters(Event.objects.all(), params)
        self.assertEqual(set(filtered.values_list("pk", flat=True)), {first.pk, second.pk})
        self.assertEqual(filtered.count(), 2, "tag joins must not duplicate paginated rows")

    def test_serializer_rejects_duplicate_tag_ids_and_inactive_category(self):
        active_tag = EventTag.objects.create(name="Active", slug="active")
        inactive_category = EventCategory.objects.create(name="Inactive", slug="inactive", is_active=False)
        serializer = EventSerializer(
            data={
                "name": "Classified event",
                "start_at": timezone.now().isoformat(),
                "timezone": "Europe/London",
                "category": inactive_category.pk,
                "tags": [active_tag.pk, active_tag.pk],
            }
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("category", serializer.errors)
        self.assertIn("tags", serializer.errors)

    def test_service_rejects_inactive_taxonomy_and_duplicate_tags(self):
        inactive_category = EventCategory.objects.create(name="Inactive", slug="inactive", is_active=False)
        active_tag = EventTag.objects.create(name="Active", slug="active")
        inactive_tag = EventTag.objects.create(name="Inactive tag", slug="inactive-tag", is_active=False)

        with self.assertRaises(ValidationError):
            create_event(
                actor=None,
                name="Blocked event",
                start_at=timezone.now() + timedelta(days=1),
                timezone="Europe/London",
                category=inactive_category,
            )
        with self.assertRaises(ValidationError):
            create_event(
                actor=None,
                name="Duplicate tags",
                start_at=timezone.now() + timedelta(days=1),
                timezone="Europe/London",
                tags=[active_tag, active_tag],
            )
        with self.assertRaises(ValidationError):
            create_event_series(
                actor=None,
                title="Blocked series",
                first_start_at=timezone.now() + timedelta(days=1),
                timezone="Europe/London",
                recurrence_rule='{"frequency":"WEEKLY"}',
                generation_mode=EventSeries.GenerationMode.ROLLING,
                tags=[inactive_tag],
            )

    def test_tag_only_update_preserves_historical_inactive_category(self):
        inactive_category = EventCategory.objects.create(name="Historical", slug="historical", is_active=False)
        active_tag = EventTag.objects.create(name="Current", slug="current")
        event = Event.objects.create(
            name="Historical classification",
            start_at=timezone.now() + timedelta(days=1),
            timezone="Europe/London",
            category=inactive_category,
        )

        update_event(event=event, actor=None, tags=[active_tag])
        event.refresh_from_db()
        self.assertEqual(event.category_id, inactive_category.pk)
        self.assertEqual(list(event.tags.values_list("pk", flat=True)), [active_tag.pk])

    def test_inactive_classification_remains_present_in_event_and_series_projections(self):
        inactive_category = EventCategory.objects.create(name="Historical category", slug="historical-category", is_active=False)
        inactive_tag = EventTag.objects.create(name="Historical tag", slug="historical-tag", is_active=False)
        event = Event.objects.create(
            name="Historical event",
            start_at=timezone.now() + timedelta(days=1),
            timezone="Europe/London",
            category=inactive_category,
        )
        event.tags.set([inactive_tag])
        series = EventSeries.objects.create(
            title="Historical series",
            first_start_at=timezone.now() + timedelta(days=2),
            timezone="Europe/London",
            recurrence_rule='{"frequency":"WEEKLY"}',
            generation_mode=EventSeries.GenerationMode.ROLLING,
            category=inactive_category,
        )
        series.tags.set([inactive_tag])

        event_data = EventSerializer(event).data
        series_data = EventSeriesSerializer(series).data
        self.assertEqual(event_data["category"], inactive_category.pk)
        self.assertEqual(event_data["category_name"], "Historical category")
        self.assertEqual(event_data["tag_names"], ["Historical tag"])
        self.assertEqual(series_data["category"], inactive_category.pk)
        self.assertEqual(series_data["category_name"], "Historical category")
        self.assertEqual(series_data["tag_names"], ["Historical tag"])


class EventTaxonomyAdminTests(TestCase):
    def test_taxonomy_models_are_registered_and_not_permanently_deletable(self):
        self.assertIsInstance(admin.site._registry[EventCategory], EventCategoryAdmin)
        self.assertIsInstance(admin.site._registry[EventTag], EventTagAdmin)
        self.assertFalse(admin.site._registry[EventCategory].has_delete_permission(None))
        self.assertFalse(admin.site._registry[EventTag].has_delete_permission(None))

    def test_category_serializer_does_not_accept_client_lifecycle_state(self):
        serializer = EventCategorySerializer(
            data={"name": "Active by default", "slug": "active-by-default", "is_active": False}
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertNotIn("is_active", serializer.validated_data)
