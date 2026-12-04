from django import forms
from django.utils.translation import gettext_lazy as _


from ..forms import InspectionDutyChoiceForm, ItemOrNewField, NewItemAlongsideMixin, check_no_placeholders, link_naming
from ..models import Item, ItemImage, Location, Asset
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


class CaptureAssetForm(NewItemAlongsideMixin, InspectionDutyChoiceForm, forms.ModelForm):
    """Capturing a new asset with a pre-printed label in one step (the claim page, docs/label-ids.md): what it is
    (an existing serialized item or a new one, created together with the asset), its own name, where it is, whether
    it is an electrical device (the inspection duty, InspectionDutyChoiceForm) and a photo. Optional apps add to it
    (slot asset_create.extra, e.g. its place on the map), sent along with the save (signals.moved)."""

    photo = forms.ImageField(
        label=_("Photo"), required=False,
        widget=forms.ClearableFileInput(attrs={"accept": "image/*", "capture": "environment"}),
    )

    class Meta:
        model = Asset
        fields = ["item", "name", "location"]
        field_classes = {"item": ItemOrNewField}
        widgets = {
            "item": ItemOrNewSelect(url="serialized_item_autocomplete",
                                    attrs={"data-placeholder": _("Search for a serialized item…"), "data-allow-clear": 1}),
            "location": LocationSelect(url="location-autocomplete",
                                       attrs={"data-placeholder": _("Search for a location…"), "data-allow-clear": 1}),
        }
        labels = {"item": _("What is it?")}
        help_texts = {"item": _("Type to search; a new kind of thing: type its name and choose “Create new item …”.")}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields["item"].queryset = Item.active.filter(kind=Item.Kind.SERIALIZED)
        self.fields["location"].queryset = Location.active.all()
        self.fields["location"].required = True
        if user is not None and not user.has_perm("inventory.add_itemimage"):
            self.fields["photo"].disabled = True
            self.fields["photo"].help_text = _("You may not add photos.")

    def save_photo(self, asset):
        """After the asset is saved: its photo, its primary one."""
        photo = self.cleaned_data.get("photo")
        if photo:
            ItemImage.objects.create(item=asset.item, asset=asset, image=photo, is_primary=True)


class ClaimNewItemForm(forms.ModelForm):
    class Meta:
        model = Item
        fields = ["name", "category"]
        widgets = {"category": CategorySelect}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["name"].required = True
        link_naming(self)

    def clean_name(self):
        return check_no_placeholders(self, self.cleaned_data.get("name"))


class GenerateForm(forms.Form):
    count = forms.IntegerField(label=_("Number of IDs"), min_value=1, max_value=MAX_BATCH, initial=10)
    batch = forms.CharField(label=_("Batch"), max_length=64, required=False,
                            help_text=_("Name of the label batch or print run."))


class RetireForm(forms.Form):
    note = forms.CharField(label=_("Note"), required=False, widget=forms.Textarea(attrs={"rows": 2}))
