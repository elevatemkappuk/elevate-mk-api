from django.urls import path

from events.views import EventDeleteView, EventDetailView, EventListCreateView, EventMediaDetailView, EventMediaListCreateView, EventPublicationScheduleCancelView, EventPublicationScheduleView, EventRecurrenceGenerateView, EventRecurrencePreviewView, EventSeriesListCreateView, EventTransitionView

urlpatterns = [
    path("events/", EventListCreateView.as_view(), name="event-list-create"),
    path("events/<int:pk>/", EventDetailView.as_view(), name="event-detail"),
    path("events/<int:pk>/<str:transition>/", EventTransitionView.as_view(), name="event-transition"),
    path("events/<int:pk>/publication-schedules/", EventPublicationScheduleView.as_view(), name="event-publication-schedule"),
    path("events/<int:pk>/publication-schedules/<int:schedule_id>/cancel/", EventPublicationScheduleCancelView.as_view(), name="event-publication-schedule-cancel"),
    path("events/<int:pk>/media/", EventMediaListCreateView.as_view(), name="event-media-list-create"),
    path("events/<int:pk>/media/<int:media_id>/", EventMediaDetailView.as_view(), name="event-media-detail"),
    path("events/<int:pk>/delete/", EventDeleteView.as_view(), name="event-delete"),
    path("event-series/", EventSeriesListCreateView.as_view(), name="event-series-list-create"),
    path("event-series/<int:pk>/recurrence-preview/", EventRecurrencePreviewView.as_view(), name="event-series-recurrence-preview"),
    path("event-series/<int:pk>/generate/", EventRecurrenceGenerateView.as_view(), name="event-series-generate"),
]
