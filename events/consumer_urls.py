from django.urls import path

from events.consumer_views import ConsumerEventDetailView, ConsumerEventListView


urlpatterns = [
    path("events/", ConsumerEventListView.as_view(), name="consumer-event-list"),
    path("events/<uuid:event_public_id>/", ConsumerEventDetailView.as_view(), name="consumer-event-detail"),
]
