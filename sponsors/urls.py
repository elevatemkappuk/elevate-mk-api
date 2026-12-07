from django.urls import path

from sponsors.views import SponsorActivityView, SponsorDetailView, SponsorDirectoryView, SponsorLifecycleView

urlpatterns = [
    path("sponsors/", SponsorDirectoryView.as_view(), name="sponsor-list-create"),
    path("sponsors/<int:pk>/", SponsorDetailView.as_view(), name="sponsor-detail"),
    path("sponsors/<int:pk>/lifecycle/", SponsorLifecycleView.as_view(), name="sponsor-lifecycle"),
    path("sponsors/<int:pk>/activity/", SponsorActivityView.as_view(), name="sponsor-activity"),
]
