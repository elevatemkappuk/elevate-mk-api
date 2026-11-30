from django.urls import path

from events.views import EventDetailView, EventListCreateView, EventPublicationScheduleView, EventSeriesListCreateView, EventTransitionView

urlpatterns = [
    path("events/", EventListCreateView.as_view(), name="event-list-create"),
    path("events/<int:pk>/", EventDetailView.as_view(), name="event-detail"),
    path("events/<int:pk>/<str:transition>/", EventTransitionView.as_view(), name="event-transition"),
    path("events/<int:pk>/publication-schedules/", EventPublicationScheduleView.as_view(), name="event-publication-schedule"),
    path("event-series/", EventSeriesListCreateView.as_view(), name="event-series-list-create"),
]
