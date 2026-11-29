from time import perf_counter

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from accounts.models import User
from people.models import Person
from staff_access.models import StaffRole, StaffRoleAssignment
from staff_access.services import create_staff_invitation


class StaffDirectoryPerformanceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.actor = User.objects.create_superuser(
            email="directory-performance-admin@example.com",
            password="Strong-password-123!",
            person=Person.objects.create(
                first_name="Directory", last_name="Admin", record_type=Person.RecordType.STAFF,
            ),
        )
        StaffRoleAssignment.objects.assign_role(
            user=cls.actor,
            role=StaffRole.objects.get(code=StaffRole.CRM_ADMIN),
            assigned_by=cls.actor,
        )
        role = StaffRole.objects.get(code=StaffRole.CRM_VIEWER)
        users = [
            User(
                email=f"directory-{index}@example.com",
                person=Person.objects.create(
                    first_name=f"Person{index:03d}",
                    last_name="Directory",
                    record_type=Person.RecordType.STAFF,
                ),
                is_active=True,
                account_lifecycle_state=User.AccountLifecycleState.ACTIVE,
            )
            for index in range(60)
        ]
        for user in users:
            user.set_password("Strong-password-123!")
            user.save()
            StaffRoleAssignment.objects.assign_role(user=user, role=role, assigned_by=cls.actor)

    def test_directory_page_is_correct_with_bounded_queries(self):
        client = APIClient()
        client.force_authenticate(user=self.actor)

        started = perf_counter()
        with CaptureQueriesContext(connection) as queries:
            response = client.get("/api/v1/staff/directory/?page=2&page_size=10")
        elapsed = perf_counter() - started

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["count"], 61)
        self.assertEqual(len(response.data["results"]), 10)
        self.assertLessEqual(len(queries), 10)
        print(
            f"STAFF_DIRECTORY_PERF dataset=61 page_size=10 queries={len(queries)} "
            f"elapsed_seconds={elapsed:.6f} results={len(response.data['results'])}"
        )

    def test_directory_query_count_is_bounded_as_matching_users_grow(self):
        role = StaffRole.objects.get(code=StaffRole.CRM_VIEWER)
        for index in range(60, 120):
            user = User.objects.create_user(
                email=f"directory-extra-{index}@example.com",
                password="Strong-password-123!",
                person=Person.objects.create(
                    first_name=f"Person{index:03d}",
                    last_name="Directory",
                    record_type=Person.RecordType.STAFF,
                ),
            )
            StaffRoleAssignment.objects.assign_role(user=user, role=role, assigned_by=self.actor)

        client = APIClient()
        client.force_authenticate(user=self.actor)
        with CaptureQueriesContext(connection) as queries:
            response = client.get("/api/v1/staff/directory/?page=1&page_size=10")

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["count"], 121)
        self.assertLessEqual(len(queries), 10)

    def test_directory_search_filters_pagination_and_empty_results_remain_correct(self):
        client = APIClient()
        client.force_authenticate(user=self.actor)

        search = client.get("/api/v1/staff/directory/?q=Person010&page_size=10")
        self.assertEqual(search.status_code, 200, search.data)
        self.assertEqual(search.data["count"], 1)
        self.assertEqual(search.data["results"][0]["display_name"], "Person010 Directory")

        role = client.get(f"/api/v1/staff/directory/?role={StaffRole.CRM_VIEWER}&page_size=10")
        self.assertEqual(role.status_code, 200, role.data)
        self.assertEqual(role.data["count"], 60)

        first_page = client.get("/api/v1/staff/directory/?page=1&page_size=10")
        second_page = client.get("/api/v1/staff/directory/?page=2&page_size=10")
        first_names = [row["display_name"] for row in first_page.data["results"]]
        second_names = [row["display_name"] for row in second_page.data["results"]]
        self.assertTrue(set(first_names).isdisjoint(second_names))
        self.assertEqual(first_names, sorted(first_names))
        self.assertEqual(second_names, sorted(second_names))

        empty = client.get("/api/v1/staff/directory/?q=does-not-exist")
        self.assertEqual(empty.status_code, 200, empty.data)
        self.assertEqual(empty.data["count"], 0)

    def test_directory_includes_pending_invitation_and_supports_lifecycle_filter(self):
        create_staff_invitation(
            actor_user=self.actor,
            email="pending-directory@example.com",
            first_name="Pending",
            last_name="Directory",
            role_codes=[StaffRole.CRM_VIEWER],
            reason="Directory performance lifecycle coverage.",
        )
        client = APIClient()
        client.force_authenticate(user=self.actor)

        response = client.get("/api/v1/staff/directory/?staff_state=PENDING_INVITATION")

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["display_name"], "Pending Directory")
        self.assertEqual(response.data["results"][0]["login_email"], "pending-directory@example.com")
