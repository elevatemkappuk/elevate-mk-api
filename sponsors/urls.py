from django.urls import path

from sponsors.arrangement_views import (
    ArrangementAmendView,
    ArrangementCancelView,
    ArrangementCommitmentDetailView,
    ArrangementCommitmentListView,
    ArrangementConfirmView,
    ArrangementContributionDetailView,
    ArrangementContributionListView,
    ArrangementDetailView,
    ArrangementDirectoryView,
    ArrangementLifecycleView,
    ArrangementRenewView,
    ArrangementTerminateView,
)
from sponsors.views import SponsorActivityView, SponsorDetailView, SponsorDirectoryView, SponsorLifecycleView

urlpatterns = [
    path("sponsors/", SponsorDirectoryView.as_view(), name="sponsor-list-create"),
    path("sponsors/<int:pk>/", SponsorDetailView.as_view(), name="sponsor-detail"),
    path("sponsors/<int:pk>/lifecycle/", SponsorLifecycleView.as_view(), name="sponsor-lifecycle"),
    path("sponsors/<int:pk>/activity/", SponsorActivityView.as_view(), name="sponsor-activity"),
    path("sponsors/arrangements/", ArrangementDirectoryView.as_view(), name="sponsor-arrangement-list-create"),
    path("sponsors/arrangements/<int:pk>/", ArrangementDetailView.as_view(), name="sponsor-arrangement-detail"),
    path("sponsors/arrangements/<int:pk>/confirm/", ArrangementConfirmView.as_view(), name="sponsor-arrangement-confirm"),
    path("sponsors/arrangements/<int:pk>/amend/", ArrangementAmendView.as_view(), name="sponsor-arrangement-amend"),
    path("sponsors/arrangements/<int:pk>/lifecycle/", ArrangementLifecycleView.as_view(), name="sponsor-arrangement-lifecycle"),
    path("sponsors/arrangements/<int:pk>/terminate/", ArrangementTerminateView.as_view(), name="sponsor-arrangement-terminate"),
    path("sponsors/arrangements/<int:pk>/cancel/", ArrangementCancelView.as_view(), name="sponsor-arrangement-cancel"),
    path("sponsors/arrangements/<int:pk>/renew/", ArrangementRenewView.as_view(), name="sponsor-arrangement-renew"),
    path("sponsors/arrangements/<int:pk>/contributions/", ArrangementContributionListView.as_view(), name="sponsor-arrangement-contributions"),
    path("sponsors/arrangements/<int:pk>/contributions/<int:child_id>/", ArrangementContributionDetailView.as_view(), name="sponsor-arrangement-contribution-detail"),
    path("sponsors/arrangements/<int:pk>/elevate-commitments/", ArrangementCommitmentListView.as_view(), name="sponsor-arrangement-commitments"),
    path("sponsors/arrangements/<int:pk>/elevate-commitments/<int:child_id>/", ArrangementCommitmentDetailView.as_view(), name="sponsor-arrangement-commitment-detail"),
    # Compatibility alias for clients that use the shorter nested resource name.
    path("sponsors/arrangements/<int:pk>/commitments/", ArrangementCommitmentListView.as_view(), name="sponsor-arrangement-commitments-alias"),
    path("sponsors/arrangements/<int:pk>/commitments/<int:child_id>/", ArrangementCommitmentDetailView.as_view(), name="sponsor-arrangement-commitment-detail-alias"),
    path("sponsorship-arrangements/", ArrangementDirectoryView.as_view(), name="sponsorship-arrangement-list-create"),
    path("sponsorship-arrangements/<int:pk>/", ArrangementDetailView.as_view(), name="sponsorship-arrangement-detail"),
]
