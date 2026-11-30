from django.contrib import admin

from events.models import Event, EventCategory, EventMedia, EventParticipation, EventPublicationSchedule, EventSeries, EventTag, ExternalEventReference, Venue


@admin.register(Event)
class EventAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "start_at", "end_at", "timezone", "location_name", "status")
    list_filter = ("status", "publication_status", "is_archived", "format", "timezone")
    search_fields = ("name", "location_name")
    readonly_fields = ("created_at", "updated_at")


@admin.register(EventSeries)
class EventSeriesAdmin(admin.ModelAdmin):
    list_display = ("id", "title", "first_start_at", "generation_mode", "is_active")
    list_filter = ("generation_mode", "format", "visibility", "is_active")
    search_fields = ("title",)
    readonly_fields = ("public_id", "created_at", "updated_at")


@admin.register(EventCategory)
class EventCategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "is_active")
    search_fields = ("name", "slug")


@admin.register(EventTag)
class EventTagAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "is_active")
    search_fields = ("name", "slug")


@admin.register(Venue)
class VenueAdmin(admin.ModelAdmin):
    list_display = ("name", "town", "postcode", "is_active")
    list_filter = ("is_active", "country_code")
    search_fields = ("name", "town", "postcode")


@admin.register(EventMedia)
class EventMediaAdmin(admin.ModelAdmin):
    list_display = ("id", "purpose", "media_kind", "source_type", "event", "series", "is_active")
    list_filter = ("purpose", "media_kind", "source_type", "access_mode", "is_active")
    search_fields = ("title", "original_filename", "external_video_id")
    readonly_fields = ("public_id", "created_at", "updated_at")


@admin.register(EventPublicationSchedule)
class EventPublicationScheduleAdmin(admin.ModelAdmin):
    list_display = ("id", "event", "action", "execute_at", "status", "attempts")
    list_filter = ("action", "status")
    readonly_fields = ("created_at", "updated_at", "processed_at")


@admin.register(EventParticipation)
class EventParticipationAdmin(admin.ModelAdmin):
    list_display = ("id", "event", "person", "status", "ticket_quantity", "registered_at")
    list_filter = ("status", "event")
    search_fields = ("event__name", "person__first_name", "person__last_name", "person__primary_email")
    autocomplete_fields = ("event", "person")
    readonly_fields = ("created_at", "updated_at")


@admin.register(ExternalEventReference)
class ExternalEventReferenceAdmin(admin.ModelAdmin):
    list_display = ("id", "provider", "reference_type", "external_id", "event", "participation", "import_record", "created_at")
    list_filter = ("provider", "reference_type")
    search_fields = ("provider", "external_id", "event__name")
    autocomplete_fields = ("event", "participation", "import_record")
    readonly_fields = ("created_at",)
