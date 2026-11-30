import re

from django import forms
from django.utils.translation import gettext_lazy as _

from inventory.widgets import LabelCodeInput

from .models import TestDevice, TestProfile


class UploadForm(forms.Form):
    device = forms.ModelChoiceField(label=_("Test device"), queryset=TestDevice.objects.all(), empty_label=None)
    file = forms.FileField(label=_("File from the test device"),
                           help_text=_("E.g. from its SD card or USB stick; a backup does no harm: known results are "
                                       "skipped."))


class SettleForm(forms.Form):
    """Settling an open result: the label of the asset it belongs to, the result where the file is unclear, the tester
    where the file names none; or ignoring it, with a reason (the button pressed: action=ignore)."""
    PASSED = (("", _("As the test device says")), ("yes", _("Passed")), ("no", _("Failed: defect found")))

    label = forms.CharField(label=_("Label of the asset"), required=False, max_length=200, widget=LabelCodeInput,
                            help_text=_("Scan or type its label; empty: as the test device says."))
    passed = forms.ChoiceField(label=_("Result"), choices=PASSED, required=False)
    tester = forms.CharField(label=_("Tested by"), required=False, max_length=200)
    note = forms.CharField(label=_("Why ignore it?"), required=False, max_length=500,
                           help_text=_("Only for “Ignore”: e.g. a trial run, or a device not in the inventory."))

    def clean(self):
        cleaned = super().clean()
        # Which button was pressed: "Put into the logbook" or "Ignore".
        cleaned["ignore"] = self.data.get("action") == "ignore"
        if cleaned["ignore"] and not cleaned.get("note"):
            self.add_error("note", _("Say why it is ignored."))
        return cleaned


class ProfileForm(forms.Form):
    """What the assets of an item are tested with on a device, chosen from the procedures it offers (its catalog, as
    last synced), and how their label is scanned there."""
    procedure = forms.ChoiceField(label=_("Test procedure"))
    cable_length = forms.DecimalField(label=_("Cable length (m)"), required=False, min_value=0.1, max_value=500,
                                      decimal_places=1, help_text=_("For leads and extension cords."))
    ident_form = forms.ChoiceField(label=_("Its label is scanned as"), choices=TestProfile.IdentForm.choices,
                                   widget=forms.RadioSelect, initial=TestProfile.IdentForm.URL)

    def __init__(self, *args, catalog, **kwargs):
        super().__init__(*args, **kwargs)
        self.catalog = {str(entry["id"]): entry for entry in catalog}
        self.fields["procedure"].choices = [("", "—")] + [
            (key, f"{entry['name']} (SK {entry['protection_class']})" if entry.get("protection_class")
             else entry["name"]) for key, entry in self.catalog.items()]

    def entry(self):
        return self.catalog[self.cleaned_data["procedure"]]


class GroupForm(forms.Form):
    """The labels of the parts of a test group, as scanned (one per line; spaces, commas and semicolons separate too)."""
    codes = forms.CharField(
        label=_("Labels of the parts"), required=False, max_length=5000,
        widget=forms.Textarea(attrs={"rows": 6, "autocomplete": "off", "autocapitalize": "characters",
                                     "spellcheck": "false"}),
        help_text=_("Scan each part with the button, or with a handheld scanner into the field: one label per line."))

    def lines(self):
        return [line for line in re.split(r"[\s;,]+", self.cleaned_data["codes"]) if line]
