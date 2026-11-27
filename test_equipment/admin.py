from django import forms
from django.contrib import admin
from django.utils.translation import gettext_lazy as _

from . import adapters, transports
from .models import ImportedResult, ImportFault, ImportRun, TestDevice


class TestDeviceForm(forms.ModelForm):
    class Meta:
        model = TestDevice
        fields = "__all__"
        # Plain text in the database (docs/test-equipment.md), but not on the screen.
        widgets = {"password": forms.PasswordInput(render_value=True)}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["adapter"] = forms.ChoiceField(label=_("Kind of device"), choices=adapters.choices(),
                                                   help_text=self.fields["adapter"].help_text)
        self.fields["transport"] = forms.ChoiceField(
            label=_("Fetched by"), required=False, choices=[("", _("Only uploaded")), *transports.choices()],
            help_text=self.fields["transport"].help_text)


@admin.register(TestDevice)
class TestDeviceAdmin(admin.ModelAdmin):
    form = TestDeviceForm
    list_display = ("name", "adapter", "transport", "last_reached_at", "last_fetch_error")
    readonly_fields = ("last_reached_at", "last_fetch_at", "last_fetch_error")
    autocomplete_fields = ("asset",)
    fieldsets = (
        (None, {"fields": ("name", "adapter", "serial", "asset", "topic")}),
        (_("Fetching"), {
            "description": _("The host key comes from “manage.py test_equipment_fetch --show-host-key”; compare it "
                             "with the device before entering it. “--list” shows the files the device offers."),
            "fields": ("transport", "host", "port", "username", "password", "host_key", "file",
                       "last_reached_at", "last_fetch_at", "last_fetch_error")}),
    )


class ImportFaultInline(admin.TabularInline):
    model = ImportFault
    extra = 0
    can_delete = False
    readonly_fields = ("where", "reason")

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(ImportRun)
class ImportRunAdmin(admin.ModelAdmin):
    """What was imported when: read only; results are settled on the page of the test devices."""
    list_display = ("started_at", "device", "source", "file_name", "counts", "error")
    list_filter = ("device", "source")
    inlines = [ImportFaultInline]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(ImportedResult)
class ImportedResultAdmin(admin.ModelAdmin):
    list_display = ("occurred_at", "device", "ident", "description", "passed", "state", "asset")
    list_filter = ("device", "state", "passed")
    search_fields = ("ident", "description", "key")
    def get_fields(self, request, obj=None):
        # Who tested is shown like who did something in the logbook: only with view_changelog_actor.
        fields = [field.name for field in ImportedResult._meta.fields if field.name != "id"]
        if not request.user.has_perm("inventory.view_changelog_actor"):
            fields.remove("tester_name")
        return fields

    def get_readonly_fields(self, request, obj=None):
        return self.get_fields(request, obj)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
