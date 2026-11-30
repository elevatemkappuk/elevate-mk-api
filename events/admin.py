from django.contrib import admin

from events.models import Event, EventCategory, EventDeletionEvidence, EventMedia, EventParticipation, EventPublicationSchedule, EventSeries, EventSeriesExcludedOccurrence, EventTag, ExternalEventReference, Venue
from events.services import transition_event, update_event
from staff_access.models import CapabilityDefinition
from staff_access.permissions import user_has_capability


class EventsCapabilityAdminMixin:
    events_view_capability = CapabilityDefinition.EVENTS_READ
    events_change_capability = CapabilityDefinition.EVENTS_EDIT

    def has_module_permission(self, request):
        return user_has_capability(request.user, self.events_view_capability, request=request)

    def has_view_permission(self, request, obj=None):
        return user_has_capability(request.user, self.events_view_capability, request=request)

    def has_add_permission(self, request):
        return user_has_capability(request.user, self.events_change_capability, request=request)

    def has_change_permission(self, request, obj=None):
        return user_has_capability(request.user, self.events_change_capability, request=request)

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Event)
class EventAdmin(EventsCapabilityAdminMixin, admin.ModelAdmin):
    list_display = ("id", "name", "start_at", "end_at", "timezone", "location_name", "status")
    list_filter = ("status", "publication_status", "is_archived", "format", "timezone")
    search_fields = ("name", "location_name")
    readonly_fields = ("created_at", "updated_at", "status", "publication_status", "publication_at", "first_published_at", "is_archived", "cancelled_at", "cancellation_reason")

    def has_delete_permission(self, request, obj=None):
        return False

    def has_add_permission(self, request):
        return user_has_capability(request.user, CapabilityDefinition.EVENTS_CREATE, request=request)

    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        from staff_access.permissions import user_has_capability
        if not user_has_capability(request.user, CapabilityDefinition.EVENTS_ONLINE_ACCESS_READ, request=request):
            for field in ("online_platform", "online_join_url", "online_access_instructions"):
                form.base_fields.pop(field, None)
        return form

    def save_model(self, request, obj, form, change):
        if change:
            update_event(event=obj, actor=request.user, **{field: getattr(obj, field) for field in form.changed_data if field not in self.readonly_fields and field != "tags"})
        else:
            values = {field: getattr(obj, field) for field in form.fields if field not in self.readonly_fields and field != "tags"}
            created = __import__("events.services", fromlist=["create_event"]).create_event(actor=request.user, **values)
            obj.pk = created.pk


@admin.register(EventSeries)
class EventSeriesAdmin(EventsCapabilityAdminMixin, admin.ModelAdmin):
    events_change_capability = CapabilityDefinition.EVENTS_SERIES_MANAGE
    list_display = ("id", "title", "first_start_at", "generation_mode", "is_active")
    list_filter = ("generation_mode", "format", "visibility", "is_active")
    search_fields = ("title",)
    readonly_fields = ("public_id", "created_at", "updated_at")

    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        from staff_access.permissions import user_has_capability
        if not user_has_capability(request.user, CapabilityDefinition.EVENTS_ONLINE_ACCESS_READ, request=request):
            for field in ("online_platform", "online_join_url", "online_access_instructions"):
                form.base_fields.pop(field, None)
        return form


@admin.register(EventCategory)
class EventCategoryAdmin(EventsCapabilityAdminMixin, admin.ModelAdmin):
    events_change_capability = CapabilityDefinition.EVENTS_TAXONOMY_MANAGE
    list_display = ("name", "slug", "is_active")
    search_fields = ("name", "slug")


@admin.register(EventTag)
class EventTagAdmin(EventsCapabilityAdminMixin, admin.ModelAdmin):
    events_change_capability = CapabilityDefinition.EVENTS_TAXONOMY_MANAGE
    list_display = ("name", "slug", "is_active")
    search_fields = ("name", "slug")


@admin.register(Venue)
class VenueAdmin(EventsCapabilityAdminMixin, admin.ModelAdmin):
    events_change_capability = CapabilityDefinition.EVENTS_VENUE_MANAGE
    list_display = ("name", "town", "postcode", "is_active")
    list_filter = ("is_active", "country_code")
    search_fields = ("name", "town", "postcode")


@admin.register(EventMedia)
class EventMediaAdmin(EventsCapabilityAdminMixin, admin.ModelAdmin):
    events_change_capability = CapabilityDefinition.EVENTS_MEDIA_MANAGE
    list_display = ("id", "purpose", "media_kind", "source_type", "event", "series", "is_active")
    list_filter = ("purpose", "media_kind", "source_type", "access_mode", "is_active")
    search_fields = ("title", "original_filename", "external_video_id")
    readonly_fields = ("public_id", "created_at", "updated_at")


@admin.register(EventPublicationSchedule)
class EventPublicationScheduleAdmin(EventsCapabilityAdminMixin, admin.ModelAdmin):
    events_change_capability = CapabilityDefinition.EVENTS_PUBLISH
    list_display = ("id", "event", "action", "execute_at", "status", "attempts")
    list_filter = ("action", "status")
    readonly_fields = ("created_at", "updated_at", "processed_at")


@admin.register(EventSeriesExcludedOccurrence)
class EventSeriesExcludedOccurrenceAdmin(EventsCapabilityAdminMixin, admin.ModelAdmin):
    events_change_capability = CapabilityDefinition.EVENTS_SERIES_MANAGE
    list_display = ("series", "occurrence_key", "created_by", "created_at")
    search_fields = ("series__title", "occurrence_key")
    readonly_fields = ("created_at",)


@admin.register(EventDeletionEvidence)
class EventDeletionEvidenceAdmin(admin.ModelAdmin):
    list_display = ("event_public_id", "event_name", "actor", "deleted_at")
    readonly_fields = ("event_public_id", "event_name", "actor", "confirmation_text", "eligibility", "deleted_at")
    def has_add_permission(self, request):
        return False
    def has_module_permission(self, request):
        return user_has_capability(request.user, CapabilityDefinition.EVENTS_READ, request=request)
    def has_view_permission(self, request, obj=None):
        return user_has_capability(request.user, CapabilityDefinition.EVENTS_READ, request=request)
    def has_change_permission(self, request, obj=None):
        return False
    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(EventParticipation)
class EventParticipationAdmin(EventsCapabilityAdminMixin, admin.ModelAdmin):
    list_display = ("id", "event", "person", "status", "ticket_quantity", "registered_at")
    list_filter = ("status", "event")
    search_fields = ("event__name", "person__first_name", "person__last_name", "person__primary_email")
    autocomplete_fields = ("event", "person")
    readonly_fields = ("created_at", "updated_at")


@admin.register(ExternalEventReference)
class ExternalEventReferenceAdmin(EventsCapabilityAdminMixin, admin.ModelAdmin):
    list_display = ("id", "provider", "reference_type", "external_id", "event", "participation", "import_record", "created_at")
    list_filter = ("provider", "reference_type")
    search_fields = ("provider", "external_id", "event__name")
    autocomplete_fields = ("event", "participation", "import_record")
    readonly_fields = ("created_at",)
