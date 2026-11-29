from django.contrib import admin
from django import forms
from django.core.exceptions import PermissionDenied

from people.services import correct_person_classification
from people.models import Person


class PersonAdminForm(forms.ModelForm):
    classification_reason = forms.CharField(
        label="Reason for classification change",
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Required when changing the identity classification.",
    )

    class Meta:
        model = Person
        fields = "__all__"

    def clean(self):
        cleaned_data = super().clean()
        if (
            self.instance.pk
            and cleaned_data.get("record_type") != self.instance.record_type
            and not str(cleaned_data.get("classification_reason") or "").strip()
        ):
            self.add_error("classification_reason", "A reason is required when changing classification.")
        return cleaned_data


@admin.register(Person)
class PersonAdmin(admin.ModelAdmin):
    form = PersonAdminForm
    list_display = ("id", "record_type", "first_name", "last_name", "primary_email", "mobile", "archived_at")
    search_fields = ("first_name", "last_name", "primary_email", "mobile", "location")
    list_filter = ("record_type", "archived_at", "created_at", "updated_at")
    readonly_fields = ()

    def get_readonly_fields(self, request, obj=None):
        return () if request.user.is_superuser else (("record_type",) if obj is not None else ())

    def save_model(self, request, obj, form, change):
        if not request.user.is_active or not request.user.is_superuser:
            if obj.record_type != Person.RecordType.COMMUNITY:
                raise PermissionDenied("Only an active Django superuser may set Person classification.")
        if change and obj.pk:
            previous_type = type(obj).objects.filter(pk=obj.pk).values_list("record_type", flat=True).first()
            if previous_type is not None and previous_type != obj.record_type:
                if not request.user.is_active or not request.user.is_superuser:
                    raise PermissionDenied("Only an active Django superuser may change Person classification.")
                corrected = correct_person_classification(
                    person_id=obj.pk,
                    target_record_type=obj.record_type,
                    actor_user=request.user,
                    reason=getattr(form, "cleaned_data", {}).get("classification_reason", ""),
                    request=request,
                )
                obj.record_type = corrected.record_type
                return super().save_model(request, obj, form, change)
        return super().save_model(request, obj, form, change)
