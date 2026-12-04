from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError

from events.models import Event, EventCategory, EventDeletionEvidence, EventMedia, EventParticipation, EventPublicationSchedule, EventSeries, EventSeriesExcludedOccurrence, EventTag, ExternalEventReference, Venue
from events.services import create_event_series, create_media, delete_event, remove_media, transition_event, update_event, update_event_series, update_media, validate_external_video, validate_media_upload


class EventAdminActionForm(forms.Form):
    admin_reason = forms.CharField(
        required=False,
        max_length=4000,
        label="Administrative reason",
        help_text="Required for superuser-only override actions.",
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    admin_confirm = forms.BooleanField(
        required=False,
        label="Confirm exceptional administrative operation",
    )


class EventMediaAdminForm(forms.ModelForm):
    upload = forms.FileField(required=False, help_text="Required for uploaded media. Files remain in protected storage.")

    class Meta:
        model = EventMedia
        fields = (
            "event", "series", "purpose", "media_kind", "source_type",
            "external_provider", "external_video_id", "title", "caption",
            "alt_text", "access_mode", "display_order",
        )

    def _post_clean(self):
        pending_upload = (
            not self.instance.pk
            and self.cleaned_data.get("source_type") == EventMedia.SourceType.UPLOAD
            and not self.instance.storage_object_key
        )
        if pending_upload:
            self.instance.storage_object_key = "pending-admin-upload"
        try:
            super()._post_clean()
        finally:
            if pending_upload:
                self.instance.storage_object_key = ""

    def clean(self):
        cleaned = super().clean()
        event = cleaned.get("event")
        series = cleaned.get("series")
        source = cleaned.get("source_type")
        kind = cleaned.get("media_kind")
        purpose = cleaned.get("purpose")
        upload = cleaned.get("upload")
        if bool(event) == bool(series):
            raise forms.ValidationError("Select exactly one owning Event or Event Series.")
        if self.instance.pk:
            if upload:
                self.add_error("upload", "Replacing a stored file is not available from this metadata form.")
            return cleaned
        if source == EventMedia.SourceType.UPLOAD:
            if not upload:
                self.add_error("upload", "Choose a file to upload.")
            elif kind:
                try:
                    validate_media_upload(uploaded_file=upload, media_kind=kind)
                except ValidationError as exc:
                    if hasattr(exc, "message_dict"):
                        for field, errors in exc.message_dict.items():
                            target = "upload" if field == "file" else field
                            for error in errors:
                                self.add_error(target, error)
                    else:
                        self.add_error("upload", exc.messages[0])
            if purpose == EventMedia.Purpose.COVER and kind != EventMedia.Kind.IMAGE:
                self.add_error("media_kind", "A cover must be an uploaded image.")
        elif source == EventMedia.SourceType.EXTERNAL:
            if upload:
                self.add_error("upload", "External videos do not use an uploaded file.")
            try:
                validate_external_video(provider=cleaned.get("external_provider"), video_id=cleaned.get("external_video_id"))
            except ValidationError as exc:
                if hasattr(exc, "message_dict"):
                    for field, errors in exc.message_dict.items():
                        for error in errors:
                            self.add_error(field, error)
                else:
                    raise forms.ValidationError(exc.messages[0])
            if kind != EventMedia.Kind.VIDEO:
                self.add_error("media_kind", "External media must be a video.")
        return cleaned
class EventsCapabilityAdminMixin:
    def has_module_permission(self, request):
        return super().has_module_permission(request)

    def has_view_permission(self, request, obj=None):
        return super().has_view_permission(request, obj=obj)

    def has_add_permission(self, request):
        return super().has_add_permission(request)

    def has_change_permission(self, request, obj=None):
        return super().has_change_permission(request, obj=obj)

    def has_delete_permission(self, request, obj=None):
        return super().has_delete_permission(request, obj=obj)


@admin.register(Event)
class EventAdmin(EventsCapabilityAdminMixin, admin.ModelAdmin):
    action_form = EventAdminActionForm
    actions = (
        "admin_publish_override", "admin_unpublish_override", "admin_cancel_override",
        "admin_postpone_override", "admin_archive_override", "admin_restore_override",
        "admin_delete_override",
    )
    list_display = ("id", "name", "start_at", "end_at", "timezone", "location_name", "status")
    list_filter = ("status", "publication_status", "is_archived", "format", "timezone")
    search_fields = ("name", "location_name")
    readonly_fields = ("created_at", "updated_at", "created_by", "updated_by", "series", "series_occurrence_key", "is_customized_occurrence", "venue_snapshot", "status", "publication_status", "publication_at", "first_published_at", "is_archived", "cancelled_at", "cancellation_reason")

    def get_actions(self, request):
        actions = super().get_actions(request)
        if not request.user.is_superuser:
            return {}
        return actions

    def get_readonly_fields(self, request, obj=None):
        fields = list(super().get_readonly_fields(request, obj))
        from staff_access.models import CapabilityDefinition
        from staff_access.permissions import user_has_capability
        if not request.user.is_superuser and not user_has_capability(request.user, CapabilityDefinition.EVENTS_ONLINE_ACCESS_READ, request=request):
            fields.extend(["online_platform", "online_join_url", "online_access_instructions"])
        return tuple(dict.fromkeys(fields))

    def save_model(self, request, obj, form, change):
        if change:
            update_event(event=obj, actor=request.user, request=request, **{field: getattr(obj, field) for field in form.changed_data if field not in self.readonly_fields and field != "tags"})
        else:
            values = {field: getattr(obj, field) for field in form.fields if field not in self.readonly_fields and field != "tags"}
            created = __import__("events.services", fromlist=["create_event"]).create_event(actor=request.user, request=request, **values)
            obj.pk = created.pk

    def delete_model(self, request, obj):
        delete_event(event=obj, actor=request.user, confirmation_text="DELETE EVENT")

    def delete_queryset(self, request, queryset):
        for obj in queryset:
            self.delete_model(request, obj)

    def _override_transition(self, request, queryset, transition):
        reason = request.POST.get("admin_reason", "").strip()
        if not request.user.is_superuser:
            self.message_user(request, "Only Django superusers may use administrative overrides.", messages.ERROR)
            return
        for event in queryset:
            try:
                transition_event(event=event, actor=request.user, transition=transition, reason=reason, administrative_override=True)
            except (ValidationError, PermissionDenied) as exc:
                self.message_user(request, f"{event}: {exc}", messages.ERROR)

    def admin_publish_override(self, request, queryset):
        self._override_transition(request, queryset, "publish")
    admin_publish_override.short_description = "Publish selected events (superuser override)"

    def admin_unpublish_override(self, request, queryset):
        self._override_transition(request, queryset, "unpublish")
    admin_unpublish_override.short_description = "Unpublish selected events (superuser override)"

    def admin_cancel_override(self, request, queryset):
        self._override_transition(request, queryset, "cancel")
    admin_cancel_override.short_description = "Cancel selected events (superuser override)"

    def admin_postpone_override(self, request, queryset):
        self._override_transition(request, queryset, "postpone")
    admin_postpone_override.short_description = "Postpone selected events (superuser override)"

    def admin_archive_override(self, request, queryset):
        self._override_transition(request, queryset, "archive")
    admin_archive_override.short_description = "Archive selected events (superuser override)"

    def admin_restore_override(self, request, queryset):
        self._override_transition(request, queryset, "restore")
    admin_restore_override.short_description = "Restore selected events (superuser override)"

    def admin_delete_override(self, request, queryset):
        reason = request.POST.get("admin_reason", "").strip()
        if not request.user.is_superuser:
            self.message_user(request, "Only Django superusers may use administrative overrides.", messages.ERROR)
            return
        if request.POST.get("admin_confirm") not in {"on", "1", "true", "True"}:
            self.message_user(request, "Explicit confirmation is required for administrative deletion.", messages.ERROR)
            return
        for event in queryset:
            try:
                delete_event(event=event, actor=request.user, confirmation_text="DELETE EVENT", administrative_override=True, reason=reason)
            except (ValidationError, PermissionDenied) as exc:
                self.message_user(request, f"{event}: {exc}", messages.ERROR)
    admin_delete_override.short_description = "Delete selected events (superuser override)"


@admin.register(EventSeries)
class EventSeriesAdmin(EventsCapabilityAdminMixin, admin.ModelAdmin):
    list_display = ("id", "title", "first_start_at", "generation_mode", "is_active")
    list_filter = ("generation_mode", "format", "visibility", "is_active")
    search_fields = ("title",)
    readonly_fields = ("public_id", "created_at", "updated_at", "created_by", "updated_by", "venue_snapshot")

    def get_readonly_fields(self, request, obj=None):
        fields = list(super().get_readonly_fields(request, obj))
        from staff_access.models import CapabilityDefinition
        from staff_access.permissions import user_has_capability
        if not request.user.is_superuser and not user_has_capability(request.user, CapabilityDefinition.EVENTS_ONLINE_ACCESS_READ, request=request):
            fields.extend(["online_platform", "online_join_url", "online_access_instructions"])
        return tuple(dict.fromkeys(fields))

    def save_model(self, request, obj, form, change):
        writable = {field: getattr(obj, field) for field in form.changed_data if field not in self.get_readonly_fields(request, obj) and field != "tags"}
        if change:
            updated = update_event_series(series=obj, actor=request.user, request=request, **writable)
            obj.pk = updated.pk
        else:
            created = create_event_series(actor=request.user, request=request, **writable)
            obj.pk = created.pk

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(EventCategory)
class EventCategoryAdmin(EventsCapabilityAdminMixin, admin.ModelAdmin):
    list_display = ("name", "slug", "is_active")
    search_fields = ("name", "slug")


@admin.register(EventTag)
class EventTagAdmin(EventsCapabilityAdminMixin, admin.ModelAdmin):
    list_display = ("name", "slug", "is_active")
    search_fields = ("name", "slug")


@admin.register(Venue)
class VenueAdmin(EventsCapabilityAdminMixin, admin.ModelAdmin):
    list_display = ("name", "town", "postcode", "is_active")
    list_filter = ("is_active", "country_code")
    search_fields = ("name", "town", "postcode")

    def has_delete_permission(self, request, obj=None):
        return False

    def delete_model(self, request, obj):
        raise PermissionDenied("Venues cannot be permanently deleted; archive support is provided in a later stage.")

    def delete_queryset(self, request, queryset):
        raise PermissionDenied("Venues cannot be permanently deleted; archive support is provided in a later stage.")


@admin.register(EventMedia)
class EventMediaAdmin(EventsCapabilityAdminMixin, admin.ModelAdmin):
    form = EventMediaAdminForm
    list_display = ("id", "purpose", "media_kind", "source_type", "event", "series", "is_active")
    list_filter = ("purpose", "media_kind", "source_type", "access_mode", "is_active")
    search_fields = ("title", "original_filename", "external_video_id")
    readonly_fields = (
        "public_id", "created_at", "updated_at", "storage_object_key", "thumbnail_object_key",
        "checksum", "original_filename", "mime_type", "file_size", "duration_seconds", "width",
        "height", "uploaded_by", "is_active",
    )

    def get_readonly_fields(self, request, obj=None):
        fields = list(super().get_readonly_fields(request, obj))
        if obj is not None:
            fields.extend(("event", "series", "purpose", "media_kind", "source_type", "external_provider", "external_video_id"))
        else:
            fields.append("display_order")
        return tuple(dict.fromkeys(fields))

    def save_model(self, request, obj, form, change):
        if change:
            allowed = {"title", "caption", "alt_text", "access_mode", "display_order"}
            values = {
                field: getattr(obj, field)
                for field in form.changed_data
                if field in allowed
            }
            persisted = EventMedia.objects.get(pk=obj.pk)
            updated = update_media(media=persisted, actor=request.user, **values)
            obj.pk = updated.pk
            for field in allowed:
                setattr(obj, field, getattr(updated, field))
            return
        created = create_media(
            actor=request.user,
            event=obj.event,
            series=obj.series,
            purpose=obj.purpose,
            media_kind=obj.media_kind,
            uploaded_file=form.cleaned_data.get("upload") if obj.source_type == EventMedia.SourceType.UPLOAD else None,
            provider=obj.external_provider,
            video_id=obj.external_video_id,
            title=obj.title,
            caption=obj.caption,
            alt_text=obj.alt_text,
            access_mode=obj.access_mode,
        )
        obj.pk = created.pk
        obj.public_id = created.public_id
        obj.storage_object_key = created.storage_object_key
        obj.original_filename = created.original_filename
        obj.mime_type = created.mime_type
        obj.file_size = created.file_size
        obj.display_order = created.display_order
        obj.uploaded_by_id = created.uploaded_by_id
        obj.created_at = created.created_at
        obj.updated_at = created.updated_at

    def delete_model(self, request, obj):
        remove_media(media=obj, actor=request.user)

    def delete_queryset(self, request, queryset):
        for obj in queryset:
            self.delete_model(request, obj)


@admin.register(EventPublicationSchedule)
class EventPublicationScheduleAdmin(EventsCapabilityAdminMixin, admin.ModelAdmin):
    list_display = ("id", "event", "action", "execute_at", "status", "attempts")
    list_filter = ("action", "status")
    readonly_fields = ("event", "action", "execute_at", "status", "idempotency_key", "attempts", "processed_at", "last_error_code", "created_at", "updated_at")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        obj.full_clean()
        super().save_model(request, obj, form, change)


@admin.register(EventSeriesExcludedOccurrence)
class EventSeriesExcludedOccurrenceAdmin(EventsCapabilityAdminMixin, admin.ModelAdmin):
    list_display = ("series", "occurrence_key", "created_by", "created_at")
    search_fields = ("series__title", "occurrence_key")
    readonly_fields = ("created_at",)


@admin.register(EventDeletionEvidence)
class EventDeletionEvidenceAdmin(admin.ModelAdmin):
    list_display = ("event_public_id", "event_name", "actor", "deleted_at")
    readonly_fields = ("event_public_id", "event_name", "actor", "confirmation_text", "eligibility", "deleted_at")
    def has_add_permission(self, request):
        return False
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

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ExternalEventReference)
class ExternalEventReferenceAdmin(EventsCapabilityAdminMixin, admin.ModelAdmin):
    list_display = ("id", "provider", "reference_type", "external_id", "event", "participation", "import_record", "created_at")
    list_filter = ("provider", "reference_type")
    search_fields = ("provider", "external_id", "event__name")
    autocomplete_fields = ("event", "participation", "import_record")
    readonly_fields = ("created_at",)

    def has_delete_permission(self, request, obj=None):
        return False
