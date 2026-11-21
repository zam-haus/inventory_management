from django import forms
from django.utils.translation import gettext_lazy as _


from ..forms import ItemOrNewField, NewItemAlongsideMixin
from ..models import Item, Location, Asset
from ..widgets import AutocompleteSelect, CategorySelect, ItemOrNewSelect, LocationSelect
from .services import MAX_BATCH


def _select2(url, placeholder):
    return AutocompleteSelect(url=url, attrs={"data-placeholder": placeholder, "data-allow-clear": 1})


class ClaimItemForm(forms.Form):
    item = forms.ModelChoiceField(
        label=_("Existing item"), queryset=Item.active.all(),
        widget=_select2("label_id_item_autocomplete", _("Search for an item…")),
    )


class ClaimLocationForm(forms.Form):
    location = forms.ModelChoiceField(
        label=_("Existing location"), queryset=Location.active.all(),
        widget=LocationSelect(url="location-autocomplete", attrs={"data-placeholder": _("Search for a location…"),
                                                                  "data-allow-clear": 1}),
    )


class ClaimAssetForm(forms.Form):
    """Only assets whose ID was retired can get a new label."""
    asset = forms.ModelChoiceField(
        label=_("Asset without an ID"), queryset=Asset.active.all(),
        widget=_select2("asset_without_id_autocomplete", _("Search for an asset…")),
    )


class NewAssetForm(NewItemAlongsideMixin, forms.ModelForm):
    """The item can also be a new one, created together with the asset."""

    class Meta:
        model = Asset
        fields = ["item", "location"]
        field_classes = {"item": ItemOrNewField}
        widgets = {
            "item": ItemOrNewSelect(url="serialized_item_autocomplete",
                                    attrs={"data-placeholder": _("Search for a serialized item…"), "data-allow-clear": 1}),
            "location": LocationSelect(url="location-autocomplete",
                                       attrs={"data-placeholder": _("Search for a location…"), "data-allow-clear": 1}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["item"].queryset = Item.active.filter(kind=Item.Kind.SERIALIZED)
        self.fields["location"].queryset = Location.active.all()
        self.fields["location"].required = True


class NewItemForm(forms.ModelForm):
    class Meta:
        model = Item
        fields = ["name", "category"]
        widgets = {"category": CategorySelect}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["name"].required = True


class GenerateForm(forms.Form):
    count = forms.IntegerField(label=_("Number of IDs"), min_value=1, max_value=MAX_BATCH, initial=10)
    batch = forms.CharField(label=_("Batch"), max_length=64, required=False,
                            help_text=_("Name of the label batch or print run."))


class RetireForm(forms.Form):
    note = forms.CharField(label=_("Note"), required=False, widget=forms.Textarea(attrs={"rows": 2}))
