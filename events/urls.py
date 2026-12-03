from django.urls import path

from events.views import EventActivityView, EventDeleteView, EventDetailView, EventListCreateView, EventMediaAccessView, EventMediaDetailView, EventMediaListCreateView, EventMediaPreviewView, EventPublicationScheduleCancelView, EventPublicationScheduleView, EventRecurrenceGenerateView, EventRecurrencePreviewView, EventSeriesActivityView, EventSeriesDetailView, EventSeriesFutureUpdateView, EventSeriesListCreateView, EventSeriesMediaAccessView, EventSeriesMediaDetailView, EventSeriesMediaListCreateView, EventSeriesMediaPreviewView, EventTagView, EventTaxonomyView, EventTransitionView, VenueView

urlpatterns = [
    path("events/", EventListCreateView.as_view(), name="event-list-create"),
    path("events/<int:pk>/", EventDetailView.as_view(), name="event-detail"),
    path("events/<int:pk>/activity/", EventActivityView.as_view(), name="event-activity"),
    path("events/<int:pk>/publication-schedules/", EventPublicationScheduleView.as_view(), name="event-publication-schedule"),
    path("events/<int:pk>/publication-schedules/<int:schedule_id>/cancel/", EventPublicationScheduleCancelView.as_view(), name="event-publication-schedule-cancel"),
    path("events/<int:pk>/media/", EventMediaListCreateView.as_view(), name="event-media-list-create"),
    path("events/<int:pk>/media/<int:media_id>/", EventMediaDetailView.as_view(), name="event-media-detail"),
    path("events/<int:pk>/media/<int:media_id>/preview/", EventMediaPreviewView.as_view(), name="event-media-preview"),
    path("events/<int:pk>/media/<int:media_id>/access/", EventMediaAccessView.as_view(), name="event-media-access"),
    path("events/<int:pk>/delete/", EventDeleteView.as_view(), name="event-delete"),
    path("events/<int:pk>/<str:transition>/", EventTransitionView.as_view(), name="event-transition"),
    path("event-series/", EventSeriesListCreateView.as_view(), name="event-series-list-create"),
    path("event-series/<int:pk>/", EventSeriesDetailView.as_view(), name="event-series-detail"),
    path("event-series/<int:pk>/activity/", EventSeriesActivityView.as_view(), name="event-series-activity"),
    path("event-series/<int:pk>/future-update/", EventSeriesFutureUpdateView.as_view(), name="event-series-future-update"),
    path("event-series/<int:pk>/recurrence-preview/", EventRecurrencePreviewView.as_view(), name="event-series-recurrence-preview"),
    path("event-series/<int:pk>/generate/", EventRecurrenceGenerateView.as_view(), name="event-series-generate"),
    path("event-series/<int:pk>/media/", EventSeriesMediaListCreateView.as_view(), name="event-series-media-list-create"),
    path("event-series/<int:pk>/media/<int:media_id>/", EventSeriesMediaDetailView.as_view(), name="event-series-media-detail"),
    path("event-series/<int:pk>/media/<int:media_id>/preview/", EventSeriesMediaPreviewView.as_view(), name="event-series-media-preview"),
    path("event-series/<int:pk>/media/<int:media_id>/access/", EventSeriesMediaAccessView.as_view(), name="event-series-media-access"),
    path("event-categories/", EventTaxonomyView.as_view(), name="event-category-list-create"),
    path("event-tags/", EventTagView.as_view(), name="event-tag-list-create"),
    path("venues/", VenueView.as_view(), name="venue-list-create"),
]
