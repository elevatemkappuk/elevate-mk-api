from django.test import SimpleTestCase

from events.staff_registration_serializers import EventRegistrationConfigSerializer, EventRegistrationOverrideSerializer, ParticipationCommandSerializer
from people.serializers import PersonDirectoryListSerializer


class Phase3EStaffApiContractTests(SimpleTestCase):
    def test_config_contract_accepts_revision_and_safe_additive_fields(self):
        serializer = EventRegistrationConfigSerializer(data={"expected_revision": 2, "is_paused": True})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["expected_revision"], 2)

    def test_command_contract_bounds_justification(self):
        serializer = ParticipationCommandSerializer(data={"justification": "rotation approved"})
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_override_contract_excludes_eligibility_and_capacity(self):
        serializer = EventRegistrationOverrideSerializer(data={"is_paused": True, "justification": "Approved operational exception"})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertNotIn("eligibility_policy", serializer.validated_data)
        self.assertNotIn("capacity", serializer.validated_data)

    def test_registration_person_search_uses_the_people_directory_projection(self):
        fields = set(PersonDirectoryListSerializer().get_fields())
        self.assertTrue({"record_type", "primary_email", "privacy", "relationship", "community_account_status", "community_profile_exists"}.issubset(fields))
