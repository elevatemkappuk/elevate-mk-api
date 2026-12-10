from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import User
from config.test_utils import test_actor
from people.models import Person
from staff_access.models import StaffRole, StaffRoleAssignment
from sponsors.models import ArrangementScope, ArrangementStatus, ContributionType, Sponsor, SponsorType, SponsorshipArrangement
from audit.models import AuditEvent


class ArrangementRenewalAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()
        assigner = test_actor()
        self.manager = User.objects.create_user(
            email="renewal-manager@example.invalid", password="pass",
            person_first_name="Renewal", person_last_name="Manager",
            person_record_type=Person.RecordType.STAFF,
        )
        self.viewer = User.objects.create_user(
            email="renewal-viewer@example.invalid", password="pass",
            person_first_name="Renewal", person_last_name="Viewer",
            person_record_type=Person.RecordType.STAFF,
        )
        StaffRoleAssignment.objects.assign_role(
            user=self.manager, role=StaffRole.objects.get(code=StaffRole.CRM_MANAGER), assigned_by=assigner,
        )
        StaffRoleAssignment.objects.assign_role(
            user=self.viewer, role=StaffRole.objects.get(code=StaffRole.CRM_VIEWER), assigned_by=assigner,
        )
        self.sponsor = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Renewal Sponsor")

    def arrangement(self, *, start, end=None, status=ArrangementStatus.CONFIRMED, sponsor=None):
        return SponsorshipArrangement.objects.create(
            sponsor=sponsor or self.sponsor, scope=ArrangementScope.ORGANIZATION_WIDE,
            contribution_type=ContributionType.FINANCIAL, agreed_amount=Decimal("1250.00"),
            received_amount=Decimal("400.00"), start_date=start, end_date=end, status=status,
        )

    def detail(self, arrangement):
        return self.client.get(f"/api/v1/sponsors/arrangements/{arrangement.pk}/")

    def renew(self, arrangement):
        return self.client.post(
            f"/api/v1/sponsors/arrangements/{arrangement.pk}/renew/",
            {"expected_revision": arrangement.revision, "reason": "Prepare the next sponsorship period."},
            format="json",
        )

    def test_active_and_ended_confirmed_arrangements_are_renewable_without_mutating_source(self):
        today = date.today()
        active = self.arrangement(start=today - timedelta(days=2), end=today + timedelta(days=10))
        ended = self.arrangement(start=today - timedelta(days=20), end=today - timedelta(days=2))
        self.client.force_authenticate(self.manager)

        self.assertEqual(self.detail(active).data["available_actions"], ["renew"])
        self.assertEqual(self.detail(ended).data["available_actions"], ["renew"])
        source_revision = active.revision
        response = self.renew(active)

        self.assertEqual(response.status_code, 201)
        renewal = SponsorshipArrangement.objects.get(pk=response.data["id"])
        self.assertEqual(renewal.status, ArrangementStatus.DRAFT)
        self.assertEqual(renewal.received_amount, Decimal("0.00"))
        self.assertFalse(renewal.publication_authorized)
        self.assertEqual(active.__class__.objects.get(pk=active.pk).revision, source_revision)
        self.assertEqual(response.data["available_actions"], [])
        duplicate = self.renew(active)
        self.assertEqual(duplicate.status_code, 400)
        renewal_audit = AuditEvent.objects.get(
            entity_type="SponsorshipArrangement", entity_id=str(renewal.pk),
            metadata__operation="SPONSOR_ARRANGEMENT_RENEWED",
        )
        self.assertEqual(renewal_audit.metadata["reason"], "Prepare the next sponsorship period.")
        self.assertEqual(renewal_audit.metadata["renewed_from_arrangement_id"], active.pk)

    def test_draft_scheduled_closed_and_archived_arrangements_are_not_renewable(self):
        today = date.today()
        arrangements = [
            self.arrangement(start=None, status=ArrangementStatus.DRAFT),
            self.arrangement(start=today + timedelta(days=2)),
            self.arrangement(start=today - timedelta(days=10), status=ArrangementStatus.TERMINATED),
            self.arrangement(start=today - timedelta(days=10), status=ArrangementStatus.CANCELLED),
        ]
        self.client.force_authenticate(self.manager)
        for arrangement in arrangements:
            self.assertEqual(self.detail(arrangement).data["available_actions"], [])
        archived = self.arrangement(start=today - timedelta(days=1))
        Sponsor.objects.filter(pk=self.sponsor.pk).update(is_archived=True)
        self.assertEqual(self.detail(archived).data["available_actions"], [])
        self.assertEqual(self.renew(archived).status_code, 400)

    def test_viewer_cannot_see_or_execute_renewal(self):
        arrangement = self.arrangement(start=date.today() - timedelta(days=1))
        self.client.force_authenticate(self.viewer)
        self.assertEqual(self.detail(arrangement).data["available_actions"], [])
        self.assertEqual(self.renew(arrangement).status_code, 403)

    def test_renewal_lineage_is_isolated_between_sponsors(self):
        source = self.arrangement(start=date.today() - timedelta(days=5), end=date.today() - timedelta(days=1))
        other_sponsor = Sponsor.objects.create(
            sponsor_type=SponsorType.ORGANIZATION, organization_name="Other Renewal Sponsor",
        )
        other_source = self.arrangement(
            start=date.today() - timedelta(days=5), end=date.today() - timedelta(days=1), sponsor=other_sponsor,
        )
        self.client.force_authenticate(self.manager)
        response = self.renew(source)
        self.assertEqual(response.status_code, 201, response.data)
        other_detail = self.detail(other_source)
        self.assertEqual(other_detail.status_code, 200)
        self.assertIsNone(other_detail.data["renewal_lineage"]["predecessor"])
        self.assertEqual(other_detail.data["renewal_lineage"]["successors"], [])

    def test_renewal_requires_reason(self):
        arrangement = self.arrangement(start=date.today() - timedelta(days=1))
        self.client.force_authenticate(self.manager)
        response = self.client.post(
            f"/api/v1/sponsors/arrangements/{arrangement.pk}/renew/",
            {"expected_revision": arrangement.revision, "reason": "   "}, format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("reason", response.data)

    def test_renewal_lineage_is_projected_bidirectionally_without_chasing_unbounded_chain(self):
        source = self.arrangement(start=date.today() - timedelta(days=5), end=date.today() - timedelta(days=1))
        self.client.force_authenticate(self.manager)
        renewal_response = self.renew(source)
        self.assertEqual(renewal_response.status_code, 201)
        renewal = SponsorshipArrangement.objects.get(pk=renewal_response.data["id"])

        source_lineage = self.detail(source).data["renewal_lineage"]
        renewal_lineage = self.detail(renewal).data["renewal_lineage"]
        self.assertEqual([item["id"] for item in source_lineage["successors"]], [renewal.pk])
        self.assertEqual(renewal_lineage["predecessor"]["id"], source.pk)
        self.assertEqual(source_lineage["successors"][0]["agreed_amount"], "1250.00")

        self.client.force_authenticate(self.viewer)
        viewer_lineage = self.detail(renewal).data["renewal_lineage"]
        self.assertIsNone(viewer_lineage["predecessor"]["agreed_amount"])
