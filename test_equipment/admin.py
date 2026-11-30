from django import forms
from django.contrib import admin
from django.utils.translation import gettext_lazy as _

from . import adapters, transports
from .models import ImportedResult, ImportFault, ImportRun, SyncRun, TestDevice, TestProfile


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
    readonly_fields = ("last_reached_at", "last_fetch_at", "last_fetch_error", "last_sync_at", "last_sync_error")
    autocomplete_fields = ("asset",)
    fieldsets = (
        (None, {"fields": ("name", "adapter", "serial", "asset", "topic", "customer")}),
        (_("Fetching"), {
            "description": _("The host key comes from “manage.py test_equipment_fetch --show-host-key”; compare it "
                             "with the device before entering it. “--list” shows the files the device offers."),
            "fields": ("transport", "host", "port", "username", "password", "host_key", "file", "write_back",
                       "last_reached_at", "last_fetch_at", "last_fetch_error", "last_sync_at", "last_sync_error")}),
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
        if obj is not None and obj.group is not None:
            fields.insert(fields.index("ident") + 1, "group_parts")
        return fields

    @admin.display(description=_("parts of the test group"))
    def group_parts(self, obj):
        group = obj.group
        if group is None:
            return "–"
        if group.problem:
            return group.problem
        from .services import group_labels
        return "; ".join(f"{code}: {lid.asset if lid else why}" for code, lid, why in group_labels(group))

    def get_readonly_fields(self, request, obj=None):
        return self.get_fields(request, obj)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(TestProfile)
class TestProfileAdmin(admin.ModelAdmin):
    """What items are tested with: set or learned on the page of the test devices; here to look up and remove."""
    list_display = ("item", "adapter", "label", "ident_form", "source", "learned_from", "updated_at")
    list_filter = ("adapter", "source", "ident_form")
    search_fields = ("item__name", "label")
    readonly_fields = ("item", "adapter", "data", "label", "source", "learned_from", "updated_at", "updated_by")
    fields = ("item", "adapter", "label", "ident_form", "source", "learned_from", "data", "updated_at", "updated_by")

    def has_add_permission(self, request):
        return False


@admin.register(SyncRun)
class SyncRunAdmin(admin.ModelAdmin):
    """The syncs with test devices: read only; the report is on the page of the test devices."""
    list_display = ("started_at", "device", "file_name", "written", "counts", "error")
    list_filter = ("device", "written")

    def get_readonly_fields(self, request, obj=None):
        return [field.name for field in SyncRun._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
