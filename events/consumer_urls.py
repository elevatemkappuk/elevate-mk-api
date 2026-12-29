from django.urls import path

from events.consumer_views import (
    CommunityEventParticipationView,
    CommunityEventParticipationCommandView,
    CommunityMyEventsView,
    CommunityEventTicketView,
    CommunityEventTicketQrView,
    CommunityEventTicketDownloadView,
    CommunityEventTicketResendView,
    CommunityEventAttendeePreviewView,
    CommunityEventAttendeeListView,
    CommunityEventAttendeeProfilePhotoView,
    CommunityEventAttendanceVisibilityView,
    ConsumerEventDetailView,
    ConsumerEventListView,
    ConsumerSeriesDetailView,
    ConsumerSpeakerDetailView,
    ConsumerSponsorDetailView,
)
from events.consumer_media import (
    ConsumerMediaView, ConsumerSeriesMediaView, ConsumerSpeakerPhotoView,
    ConsumerSponsorLogoView,
)
from events.consumer_utilities import ConsumerEventCalendarView


urlpatterns = [
    path("my-events/", CommunityMyEventsView.as_view(), name="community-my-events"),
    path("events/<uuid:event_public_id>/attendees/preview/", CommunityEventAttendeePreviewView.as_view(), name="community-event-attendees-preview"),
    path("events/<uuid:event_public_id>/attendees/", CommunityEventAttendeeListView.as_view(), name="community-event-attendees"),
    path("events/<uuid:event_public_id>/attendees/<uuid:directory_id>/photo/", CommunityEventAttendeeProfilePhotoView.as_view(), name="community-event-attendee-photo"),
    path("events/<uuid:event_public_id>/attendance-visibility/", CommunityEventAttendanceVisibilityView.as_view(), name="community-event-attendance-visibility"),
    path("events/<uuid:event_public_id>/ticket/qr/", CommunityEventTicketQrView.as_view(), name="community-event-ticket-qr"),
    path("events/<uuid:event_public_id>/ticket/download/", CommunityEventTicketDownloadView.as_view(), name="community-event-ticket-download"),
    path("events/<uuid:event_public_id>/ticket/resend/", CommunityEventTicketResendView.as_view(), name="community-event-ticket-resend"),
    path("events/<uuid:event_public_id>/ticket/", CommunityEventTicketView.as_view(), name="community-event-ticket"),
    path("events/<uuid:event_public_id>/participation/reconfirm/", CommunityEventParticipationCommandView.as_view(action="reconfirm"), name="community-event-participation-reconfirm"),
    path("events/<uuid:event_public_id>/participation/rejoin/", CommunityEventParticipationCommandView.as_view(action="rejoin"), name="community-event-participation-rejoin"),
    path("events/<uuid:event_public_id>/participation/cancel/", CommunityEventParticipationCommandView.as_view(action="cancel"), name="community-event-participation-cancel"),
    path("events/<uuid:event_public_id>/participation/", CommunityEventParticipationCommandView.as_view(action="join"), name="community-event-participation"),
    path("events/", ConsumerEventListView.as_view(), name="consumer-event-list"),
    path("events/<uuid:event_public_id>/", ConsumerEventDetailView.as_view(), name="consumer-event-detail"),
    path("events/<uuid:event_public_id>/calendar/", ConsumerEventCalendarView.as_view(), name="consumer-event-calendar"),
    path("events/<uuid:event_public_id>/media/<uuid:media_public_id>/preview/", ConsumerMediaView.as_view(), name="consumer-event-media-preview"),
    path("event-series/<uuid:series_public_id>/", ConsumerSeriesDetailView.as_view(), name="consumer-event-series-detail"),
    path("event-series/<uuid:series_public_id>/media/<uuid:media_public_id>/preview/", ConsumerSeriesMediaView.as_view(), name="consumer-series-media-preview"),
    path("speakers/<uuid:speaker_public_id>/", ConsumerSpeakerDetailView.as_view(), name="consumer-speaker-detail"),
    path("speakers/<uuid:speaker_public_id>/photo/preview/", ConsumerSpeakerPhotoView.as_view(), name="consumer-speaker-photo-preview"),
    path("sponsors/<uuid:sponsor_public_id>/", ConsumerSponsorDetailView.as_view(), name="consumer-sponsor-detail"),
    path("sponsors/<uuid:sponsor_public_id>/logo/preview/", ConsumerSponsorLogoView.as_view(), name="consumer-sponsor-logo-preview"),
]
