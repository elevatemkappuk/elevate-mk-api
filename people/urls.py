from django.urls import path

from people.views import (
    PeopleListView,
    PersonExportView,
    PersonArchiveView,
    PersonAuditHistoryView,
    PersonAttendanceRestrictionRemovalView,
    PersonAttendanceRestrictionView,
    PersonDetailView,
    PersonMemberCreateView,
    PersonOverviewDetailView,
    PersonBrevoIntegrationView,
    PersonClassificationCorrectionView,
    PersonRestoreView,
)


urlpatterns = [
    path("people/", PeopleListView.as_view(), name="people-list"),
    path("people/export/", PersonExportView.as_view(), name="people-export"),
    path("people/members/", PersonMemberCreateView.as_view(), name="people-member-create"),
    path("people/<int:person_id>/archive/", PersonArchiveView.as_view(), name="people-archive"),
    path("people/<int:person_id>/classification/", PersonClassificationCorrectionView.as_view(), name="people-classification-correction"),
    path("people/<int:person_id>/restore/", PersonRestoreView.as_view(), name="people-restore"),
    path("people/<int:person_id>/", PersonDetailView.as_view(), name="people-detail"),
    path("people/<int:person_id>/overview/", PersonOverviewDetailView.as_view(), name="people-overview-detail"),
    path("people/<int:person_id>/brevo-integration/", PersonBrevoIntegrationView.as_view(), name="people-brevo-integration"),
    path("people/<int:person_id>/audit-history/", PersonAuditHistoryView.as_view(), name="people-audit-history"),
    path("people/<int:person_id>/attendance-restrictions/", PersonAttendanceRestrictionView.as_view(), name="people-attendance-restrictions"),
    path("people/<int:person_id>/attendance-restrictions/<int:restriction_id>/remove/", PersonAttendanceRestrictionRemovalView.as_view(), name="people-attendance-restriction-remove"),
]
