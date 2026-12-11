from django.urls import path

from events.consumer_views import (
    ConsumerEventDetailView,
    ConsumerEventListView,
    ConsumerSeriesDetailView,
    ConsumerSpeakerDetailView,
    ConsumerSponsorDetailView,
)


urlpatterns = [
    path("events/", ConsumerEventListView.as_view(), name="consumer-event-list"),
    path("events/<uuid:event_public_id>/", ConsumerEventDetailView.as_view(), name="consumer-event-detail"),
    path("event-series/<uuid:series_public_id>/", ConsumerSeriesDetailView.as_view(), name="consumer-event-series-detail"),
    path("speakers/<int:speaker_id>/", ConsumerSpeakerDetailView.as_view(), name="consumer-speaker-detail"),
    path("sponsors/<int:sponsor_id>/", ConsumerSponsorDetailView.as_view(), name="consumer-sponsor-detail"),
]
