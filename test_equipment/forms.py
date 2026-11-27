from django import forms
from django.utils.translation import gettext_lazy as _

from inventory.widgets import LabelCodeInput

from .models import TestDevice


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
