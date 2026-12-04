
import re

from crispy_forms.helper import FormHelper
from crispy_forms import layout, bootstrap
from crispy_forms.utils import TEMPLATE_PACK
from crispy_bootstrap5.bootstrap5 import FloatingField
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.forms import (
    BooleanField, CharField, CheckboxInput, CheckboxSelectMultiple, ChoiceField, DateInput,
    DecimalField, FileField, FileInput, Form, HiddenInput, IntegerField, ModelChoiceField, ModelForm,
    ModelMultipleChoiceField, MultiValueField, NullBooleanSelect, NumberInput, RadioSelect, Select, SelectMultiple, Textarea, TextInput,
    TypedChoiceField, UUIDField,
)
from django.forms.models import BaseInlineFormSet, inlineformset_factory
from extra_views import InlineFormSetFactory
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _, pgettext_lazy
from dal import autocomplete


from .help_views import help_link
from .keyboard_layouts import layout_corrections
from .codes import scan_prefixes
from .permissions import dissolution_step_denied
from .models import (
    USAGE_LEVEL_DESCRIPTIONS, AmountKind, BarcodeType, Category, Item, ItemBarcode, ItemFile, ItemImage, ItemLocation, Location, LocationType, ChangeLog,
    Asset, UsageLevel, LabelId, LogbookEntry, LogbookFile,
)
from .widgets import (NEW_ITEM_PREFIX, AutocompleteSelect, BarcodeListInput, CategorySelect, ItemOrNewSelect,
                      LabelCodeInput, IntervalInput, LocationSelect, MarkdownEditor, MultipleFileInput)
from .label_ids import core as label_id_core, naming as label_id_naming, parsing as label_id_parsing
from .label_ids.lookup import annotate_label_code


class Section(layout.Fieldset):
    """A fieldset that opens and closes (layout/section.html, a <details>): closed while its fields are empty, open
    once one of them has a value or an error, so that optional parts (responsibility, owner, procurement) do not
    lengthen the form while they are not used."""

    template = "inventory/layout/section.html"

    def render(self, form, context, template_pack=TEMPLATE_PACK, **kwargs):
        names = {pointer.name for pointer in self.get_field_names()}
        bound = [form[name] for name in names if name in form.fields]
        context.update({"section_open": any(field.errors or field.value() not in (None, "", [], False)
                                            for field in bound)})
        return super().render(form, context, template_pack, **kwargs)


def _valid_location_pk(pk):
    try:
        Location._meta.pk.clean(pk, None)
    except ValidationError:
        return False
    return True


class LocationMultiSelect(autocomplete.ModelSelect2Multiple):
    """Locations searched as typed, several at once; only the chosen ones are in the page."""

    def filter_choices_to_render(self, selected_choices):
        # Only valid ids reach the database (a huge number overflowed it); the field reports the others.
        super().filter_choices_to_render([pk for pk in selected_choices if _valid_location_pk(pk)])


class LocationMultipleChoiceField(ModelMultipleChoiceField):
    def clean(self, value):
        # Validate the integer range before the choice field queries the database.
        if isinstance(value, (list, tuple)):
            for pk in value:
                if not _valid_location_pk(pk):
                    raise ValidationError(
                        self.error_messages["invalid_pk_value"],
                        code="invalid_pk_value", params={"pk": pk},
                    )
        return super().clean(value)


class LocationPurposeForm(ModelForm):
    class Meta:
        model = Location
        fields = ["purpose"]
        # data-modal-focus: modals.js focuses it when the dialog opens.
        widgets = {"purpose": TextInput(attrs={"class": "form-control", "maxlength": 50, "data-modal-focus": ""})}


class LocationDescriptionForm(ModelForm):
    """The description of a location that is not part of the building (LocationDescriptionUpdateView)."""
    class Meta:
        model = Location
        fields = ["description"]
        widgets = {"description": Textarea(attrs={"class": "form-control", "rows": 4, "data-modal-focus": ""})}


class LocationDimensionsForm(ModelForm):
    """Width, depth and height of a location, each optional (LocationDimensionsUpdateView)."""
    class Meta:
        model = Location
        fields = ["width_cm", "depth_cm", "height_cm"]
        widgets = {
            "width_cm": NumberInput(attrs={"class": "form-control", "min": 1, "data-modal-focus": ""}),
            "depth_cm": NumberInput(attrs={"class": "form-control", "min": 1}),
            "height_cm": NumberInput(attrs={"class": "form-control", "min": 1}),
        }


class AssetNotesForm(ModelForm):
    """The notes of an asset, edited in a dialog on its page (AssetNotesUpdateView)."""
    class Meta:
        model = Asset
        fields = ["notes"]
        widgets = {"notes": MarkdownEditor(attrs={"class": "form-control", "rows": 6, "data-modal-focus": ""})}


class LocationResponsibilityForm(ModelForm):
    """The responsible teams of a location, edited in a dialog on its page (LocationResponsibilityUpdateView); none:
    those of the location above it (Location.effective_responsible_teams)."""
    class Meta:
        model = Location
        fields = ["responsible_teams"]
        widgets = {"responsible_teams": CheckboxSelectMultiple}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from accounts.models import Team

        self.fields["responsible_teams"].queryset = Team.objects.select_related("group").order_by("group__name")
        self.fields["responsible_teams"].required = False

    def team_choices(self):
        """(team, checked) for each team, as the dialog shows them with their badges."""
        chosen = {str(value) for value in (self["responsible_teams"].value() or [])}
        return [(team, str(team.pk) in chosen) for team in self.fields["responsible_teams"].queryset]


class AssetResponsibilityForm(ModelForm):
    """The responsible team and person of an asset, edited in a dialog on its page
    (AssetResponsibilityUpdateView); without a team, those of its location."""
    class Meta:
        model = Asset
        fields = ["responsible_team", "responsible_user"]
        widgets = {"responsible_user": AutocompleteSelect(url="user_autocomplete", attrs={"data-allow-clear": 1})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        inherited = self.instance.location.effective_responsible_teams if self.instance.location_id else []
        self.fields["responsible_team"].queryset = self.fields["responsible_team"].queryset.select_related("group")
        self.fields["responsible_team"].empty_label = (
            _("As for its location: %(teams)s") % {"teams": ", ".join(str(team) for team in inherited)}
            if inherited else _("As for its location"))
        self.fields["responsible_user"].label_from_instance = user_label
        self.fields["responsible_team"].widget.attrs.update({"class": "form-select", "data-modal-focus": ""})


class LocationOverviewForm(ModelForm):
    """The overview photo of a location; its purpose has LocationPurposeForm."""
    remove_photo = BooleanField(
        required=False, label=_("Remove overview photo"),
    )

    class Meta:
        model = Location
        fields = ["overview_photo"]
        widgets = {
            "overview_photo": FileInput(attrs={"accept": "image/*", "capture": "environment"}),
        }

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("remove_photo") and self.files.get("overview_photo"):
            self.add_error("overview_photo", _("Choose a new photo or remove the current photo, not both."))
        return cleaned

    def save(self, commit=True):
        location = super().save(commit=False)
        if self.cleaned_data.get("remove_photo"):
            location.overview_photo = ""
        if commit:
            location.save()
        return location


class PrintableInventoryForm(Form):
    # Searched as typed (a list of every location grew to 100 MB with a million of them).
    locations = LocationMultipleChoiceField(
        queryset=Location.active.all(),
        label=_("Locations"),
        help_text=_("Select one or more locations."),
        widget=LocationMultiSelect(url="location-autocomplete", attrs={"data-width": "100%"}),
    )


class TextDatalistInput(TextInput):
    template_name = "inventory/widgets/text_datalist.html"

    def __init__(self, options, attrs=None):
        super().__init__(attrs)
        self.options = options

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        context["widget"]["options"] = self.options
        context["widget"]["attrs"]["list"] = (
            context["widget"]["attrs"]["id"] + "_datalist"
        )
        return context


INTERNAL_DETAILS_PERMISSION = "inventory.view_internal_details"


def usage_level_choices(blank_label):
    """The briefing requirement with its explanation, so choosing it needs no extra help."""
    return [("", blank_label), *((level.value, USAGE_LEVEL_DESCRIPTIONS[level]) for level in UsageLevel)]
MARKDOWN_HELP = _("Markdown is supported, e.g. [link text](https://example.org), lists and **bold**.")


class ForSaleSelect(NullBooleanSelect):
    def __init__(self, attrs=None):
        super().__init__(attrs)
        self.choices = [("unknown", _("Not decided yet")), ("true", _("Yes")), ("false", _("No"))]


def hide_internal_fields(form, user, names):
    """Without the permission, internal fields are not rendered at all; their values stay untouched."""
    if user is not None and not user.has_perm(INTERNAL_DETAILS_PERMISSION):
        for name in names:
            form.fields.pop(name, None)


# What is still open of a category's naming (Category.naming) that the name field got as its pattern: an optional
# part […] (with or without a placeholder in it) or a placeholder <…>.
NAMING_OPEN = re.compile(r"\[[^\[\]\n]*\]|<[^<>\n]+>")


def link_naming(form):
    """A new item's name field gets the chosen category's naming as its pattern (category_select.js)."""
    form.fields["category"].widget.attrs["data-naming-fills"] = form["name"].auto_id


def check_no_placeholders(form, name):
    """A new or changed name must not keep a placeholder or an optional part of the naming: nothing is dropped
    unasked. Double spaces become one. Names saved before stay as they are."""
    if form.instance.pk and "name" not in form.changed_data:
        return name
    # As on leaving the field (category_select.js): no double spaces, none at the ends.
    name = re.sub(r"\s{2,}", " ", name or "").strip()
    if parts := NAMING_OPEN.findall(name):
        raise ValidationError(_("Fill in or remove the placeholders and optional parts: %(parts)s"),
                              params={"parts": " ".join(parts)})
    return name


def clean_sale_fields(cleaned):
    # A price makes an undecided item one for sale; serialized items are never sold.
    if cleaned.get("kind") == Item.Kind.SERIALIZED:
        cleaned["for_sale"], cleaned["sale_price"] = None, None
    elif cleaned.get("sale_price") is not None and cleaned.get("for_sale") is None:
        cleaned["for_sale"] = True
    return cleaned


class BaseItemForm(ModelForm):
    """Fields and barcodes shared by bulk items and serialized items."""

    INTERNAL_FIELDS = ("last_purchase_price",)
    # The kind of item this form edits; set by the subclasses.
    item_kind = None

    class Meta:
        model = Item
        # The category before the name: its naming (how its items are named) shows below it (CategorySelect).
        fields = ["kind", "category", "name", "description"]
        widgets = {
            "kind": RadioSelect,
            "category": CategorySelect,
            "description": MarkdownEditor,
            "procurement_source": Textarea(attrs={"rows": 2}),
            "last_purchase_date": DateInput(attrs={"type": "date"}),
        }

    barcode_data = CharField(
        label=_("Barcodes"),
        help_text=_("One barcode per line, optionally followed by its type, e.g. “4006381333931 EAN13”."),
        widget=BarcodeListInput(),
        required=False,
    )

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields["description"].help_text = MARKDOWN_HELP
        if self.instance.pk:
            self.initial['barcode_data'] = ''.join(
                barcode.data + (f" {barcode.type.name}" if barcode.type else "") + '\n'
                for barcode in self.instance.itembarcode_set.select_related("type")
            )
            # The kind can only change while nothing depends on it.
            if self.instance.itemlocation_set.exists() or self.instance.assets.exists():
                self.fields["kind"].disabled = True
                self.fields["kind"].help_text = _("The kind cannot change while the item has stock entries or assets.")
            # Submissions without a kind keep the current one.
            self.fields["kind"].required = False
        else:
            link_naming(self)
            # New items get the kind chosen with the link above the form.
            self.fields["kind"].disabled = True
            self.fields["kind"].widget = HiddenInput()
            self.initial["kind"] = self.item_kind

        if user is not None and not any(user.has_perm(f"inventory.{action}_itembarcode") for action in ("add", "delete")):
            self.fields["barcode_data"].disabled = True
        if "usage_level" in self.fields:
            self.fields["usage_level"].choices = usage_level_choices(_("Not specified"))
        hide_internal_fields(self, user, self.INTERNAL_FIELDS)

        self.helper = FormHelper()
        self.helper.form_tag = False
        self.helper.disable_csrf = True
        # The category search needs jQuery, which the page loads at the end.
        self.helper.include_media = False
        self.helper.layout = layout.Layout(*self.layout_fields())

    def layout_fields(self):
        raise NotImplementedError

    def procurement_layout(self):
        return Section(
            _("Procurement"),
            layout.Div(
                layout.Div("last_purchase_date", css_class="col"),
                layout.Div(bootstrap.AppendedText("last_purchase_price", "€"), css_class="col")
                if "last_purchase_price" in self.fields else layout.Div(css_class="col"),
                css_class="row"),
            "procurement_source",
        )

    def clean_name(self):
        return check_no_placeholders(self, self.cleaned_data.get("name"))

    def clean_barcode_data(self):
        # Any whitespace separates code and type; blank lines are ignored. Normalized to "<code> <type>\n" lines.
        lines = [parts for parts in (line.split() for line in self.cleaned_data["barcode_data"].splitlines()) if parts]
        if any(len(parts) > 2 for parts in lines):
            raise ValidationError(_("Each line holds one barcode and at most one type without spaces, e.g. “4006381333931 EAN13”."))
        value = "".join(" ".join(parts) + "\n" for parts in lines)
        if self.user is None:
            return value
        desired = {(parts[0], parts[1] if len(parts) == 2 else None) for parts in lines}
        existing = set(self.instance.itembarcode_set.values_list("data", "type__name")) if self.instance.pk else set()
        required = set()
        if desired - existing:
            required.add("inventory.add_itembarcode")
        if existing - desired:
            required.add("inventory.delete_itembarcode")
        type_names = {name for _data, name in desired if name is not None}
        if type_names - set(BarcodeType.objects.filter(name__in=type_names).values_list("name", flat=True)):
            required.add("inventory.add_barcodetype")
        if not self.user.has_perms(required):
            raise ValidationError(_("You do not have permission to make these barcode changes."))
        return value

    def clean_kind(self):
        return self.cleaned_data.get("kind") or self.instance.kind or self.item_kind

    def clean(self):
        return clean_sale_fields(super().clean())

    def save(self, commit=True):
        instance = super().save(commit=commit)
        if commit:
            # Add missing barcodes
            bc_list = []
            for barcode in self.cleaned_data["barcode_data"].split("\n"):
                barcode = barcode.split()
                if not barcode:
                    continue
                elif len(barcode) == 2:
                    barcode_type = BarcodeType.objects.get_or_create(name=barcode[1])[0]
                else:
                    barcode_type = None
                ItemBarcode.objects.get_or_create(
                    item=self.instance, data=barcode[0], type=barcode_type
                )
                bc_list.append((barcode[0], barcode_type))
            # Remove any that were not previously processed
            for bc in instance.itembarcode_set.all():
                bc_tuple = (bc.data, bc.type)
                if bc_tuple not in bc_list:
                    bc.delete()
        return instance


class BulkItemForm(BaseItemForm):
    item_kind = Item.Kind.BULK

    class Meta(BaseItemForm.Meta):
        fields = [
            "kind", "category", "name", "description", "measurement_unit", "for_sale", "sale_price",
            "last_purchase_date", "last_purchase_price", "procurement_source",
        ]
        widgets = {**BaseItemForm.Meta.widgets, "for_sale": ForSaleSelect}

    def layout_fields(self):
        return [
            "kind",
            "category",
            "name",
            "description",
            layout.Div(
                layout.Div(
                    "measurement_unit",
                    css_class="col"),
                layout.Div(
                    "for_sale",
                    css_class="col"),
                layout.Div(
                    bootstrap.AppendedText("sale_price", '€'),
                    css_class="col"),
                css_class="row"),
            "barcode_data",
            self.procurement_layout(),
        ]


class SerializedItemForm(BaseItemForm):
    """A serialized item describes them; the single objects are added as assets."""

    item_kind = Item.Kind.SERIALIZED

    class Meta(BaseItemForm.Meta):
        fields = [
            "kind", "category", "name", "description", "usage_level",
            "last_purchase_date", "last_purchase_price", "procurement_source",
        ]

    def layout_fields(self):
        return [
            "kind",
            "category",
            "name",
            "description",
            "usage_level",
            "barcode_data",
            self.procurement_layout(),
        ]


ITEM_FORMS = {Item.Kind.BULK: BulkItemForm, Item.Kind.SERIALIZED: SerializedItemForm}


class NewItemForm(BaseItemForm):
    """
    A new item, bulk or serialized. Both kinds' fields are on the
    page and the chosen kind shows its part (item_kind_switch.js), so switching
    keeps everything entered; only the chosen kind's fields are used.
    """

    class Meta(BaseItemForm.Meta):
        fields = [
            "kind", "category", "name", "description", "measurement_unit", "for_sale", "sale_price", "usage_level",
            "last_purchase_date", "last_purchase_price", "procurement_source",
        ]
        widgets = {**BaseItemForm.Meta.widgets, "for_sale": ForSaleSelect}

    def __init__(self, *args, allow_unique=True, **kwargs):
        chosen = (kwargs.get("initial") or {}).get("kind") or Item.Kind.BULK
        super().__init__(*args, **kwargs)
        self.initial["kind"] = chosen  # BaseItemForm presets the kind of single-kind forms
        kind = self.fields["kind"]
        kind.disabled = False
        kind.required = True
        kind.help_text = ""
        if not allow_unique:
            kind.choices = [(Item.Kind.BULK, Item.Kind.BULK.label)]
        kind.widget = RadioSelect(choices=kind.choices, attrs={"data-kind-switch": True})

    def layout_fields(self):
        return [
            layout.Div(bootstrap.InlineRadios("kind"), css_class="item-kind-switch"),
            layout.HTML(format_html(
                '<p class="text-muted" data-for-kind="bulk">{} {}</p><p class="text-muted" data-for-kind="serialized">{} {}</p>',
                _("A bulk item is counted per location, such as screws or filament."), help_link("sachen"),
                _("A serialized item is tracked as assets: objects one by one, each with its own {name}, such as "
                  "fire extinguishers or machines. This item describes them; enter the first one below and add more "
                  "later.").format(
                    name=label_id_naming.name()), help_link("sachen"),
            )),
            "category",
            "name",
            "description",
            layout.Div(
                layout.Div("measurement_unit", css_class="col"),
                layout.Div("for_sale", css_class="col"),
                layout.Div(bootstrap.AppendedText("sale_price", "€"), css_class="col"),
                css_class="row", data_for_kind="bulk"),
            layout.Div("usage_level", data_for_kind="serialized"),
            "barcode_data",
            self.procurement_layout(),
        ]

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("kind") == Item.Kind.BULK:
            cleaned["usage_level"] = ""  # only for serialized items
        return cleaned


class PhotoForm(ModelForm):
    def _get_validation_exclusions(self):
        # A newly chosen primary photo may meet the old one still saved; PrimaryPhotoFormSet
        # releases it on saving, and the database constraint still holds.
        return super()._get_validation_exclusions() | {"item", "asset"}


LEVEL_ASSET, LEVEL_GENERAL = "asset", "item"


class LevelFormMixin:
    """
    A photo or file row on an asset's form: it belongs to this asset
    or to the item in general. `target` is the asset being edited.
    """

    target = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        general = self.instance.pk and self.instance.asset_id is None
        self.fields["level"] = ChoiceField(
            label=_("Belongs to"), widget=RadioSelect, initial=LEVEL_GENERAL if general else LEVEL_ASSET,
            choices=[(LEVEL_ASSET, _("This asset")), (LEVEL_GENERAL, _("The item in general"))],
        )

    def chosen_asset(self):
        return self.target if self.cleaned_data.get("level") == LEVEL_ASSET else None

    def save(self, commit=True):
        self.instance.asset = self.chosen_asset()
        return super().save(commit)


class LevelPhotoForm(LevelFormMixin, PhotoForm):
    pass


class LevelFileForm(LevelFormMixin, ModelForm):
    pass


def chosen_asset(form):
    """The asset a submitted photo or file row belongs to; None for the item in general."""
    if isinstance(form, LevelFormMixin):
        return form.chosen_asset()
    if "asset" in form.fields:
        return form.cleaned_data.get("asset")
    return form.instance.asset


class PrimaryPhotoFormSet(BaseInlineFormSet):
    """One primary photo for the item in general and one per asset; choosing a new one releases the old."""

    def clean(self):
        super().clean()
        scopes = [id(chosen_asset(form)) for form in self.forms
                  if getattr(form, "cleaned_data", {}).get("is_primary")]
        if len(scopes) != len(set(scopes)):
            raise ValidationError(_("Choose only one primary photo."))

    def save(self, commit=True):
        chosen = [form for form in self.forms if form.has_changed() and form.cleaned_data.get("is_primary")]
        if commit:
            for form in chosen:
                asset = chosen_asset(form)
                primaries = self.model.objects.filter(item=self.instance, is_primary=True)
                primaries = primaries.filter(asset=asset) if asset else primaries.filter(asset__isnull=True)
                primaries.exclude(pk=form.instance.pk).update(is_primary=False)
        return super().save(commit)


# Each photo or file row carries what the gallery shows (media_gallery.js); without
# JavaScript the rows remain a plain form.
PHOTO_INFO = layout.HTML("""
    {% load thumbnail %}
    <span hidden data-media-info data-kind="photo"{% if formset_form.instance.pk %} data-saved
        data-name="{{ formset_form.instance.description }}" data-image="{{ formset_form.instance.image.url }}"
        {% thumbnail formset_form.instance.image "320x320" as im %}data-thumb="{{ im.url }}"{% endthumbnail %}{% endif %}></span>
    {% if formset_form.instance.pk %}{% thumbnail formset_form.instance.image "160x160" as im %}<img class="img-thumbnail mb-2" data-media-fallback src="{{ im.url }}" alt="">{% endthumbnail %}{% endif %}
""")
FILE_INFO = layout.HTML("""
    <span hidden data-media-info data-kind="file"{% if formset_form.instance.pk %} data-saved
        data-name="{{ formset_form.instance.display_name }}" data-href="{{ formset_form.instance.get_absolute_url }}"{% endif %}></span>
    {% if formset_form.instance.pk %}<p class="mb-1" data-media-fallback><a href="{{ formset_form.instance.get_absolute_url }}">{{ formset_form.instance.display_name }}</a></p>{% endif %}
""")
DELETE_CHECKBOX = layout.HTML("""
    {% if formset_form.DELETE and formset_form.instance.pk %}
    <div class="form-check mt-1" data-media-delete-field>
        {{ formset_form.DELETE }}
        <label class="form-check-label" for="{{ formset_form.DELETE.id_for_label }}">{{ formset_form.DELETE.label }}</label>
    </div>
    {% endif %}
""")


PRIMARY_PHOTO_CHECKBOX = layout.HTML("""
    <div class="form-check mt-1">
        {{ formset_form.is_primary }}
        <label class="form-check-label" for="{{ formset_form.is_primary.id_for_label }}">{{ formset_form.is_primary.label|capfirst }}</label>
    </div>
""")


def asset_choice_label(asset):
    code = asset.label_display or f"#{asset.pk}"
    where = asset.location.title_with_code if asset.location else _("removed from the inventory")
    return f"{code} @ {where}"


def offer_assets(formset, item):
    """
    On the item form, a row can be assigned to one of the item's assets.
    Returns whether the choice is offered (serialized items that have some).
    """
    assets = []
    if item is not None and item.pk and item.is_serialized:
        assets = list(annotate_label_code(item.assets.select_related("location")))
    for form in formset.forms:
        if not assets:
            form.fields.pop("asset", None)
            continue
        field = form.fields["asset"]
        field.queryset = item.assets.all()
        field.empty_label = _("The item in general")
        codes = {asset.pk: asset for asset in assets}
        field.label_from_instance = lambda asset, codes=codes: asset_choice_label(codes.get(asset.pk, asset))
    return bool(assets)


class ItemImageInline(InlineFormSetFactory):
    model = ItemImage
    fields = ["description", "image", "is_primary", "asset"]
    description_defaults = ["Price label", "Packaged", "Single item (unpacked)"]
    factory_kwargs = {
        "extra": 1,
        "can_order": False,
        "can_delete": True,
        "form": PhotoForm,
        "formset": PrimaryPhotoFormSet,
        "widgets": {
            "image": FileInput(attrs={"accept": "image/*", "capture": "environment"}),
            "description": TextDatalistInput(options=description_defaults)
        },
    }

    def construct_formset(self):
        formset = super().construct_formset()
        with_level = offer_assets(formset, self.object)
        formset.helper = FormHelper()
        formset.helper.form_tag = False
        formset.helper.disable_csrf = True
        formset.helper.form_title = _("Photos")
        formset.helper.form_show_labels = False
        formset.helper.layout = layout.Layout(
            layout.Div(
                PHOTO_INFO,
                FloatingField("description"),
                layout.Div("image", css_class="input-group"),
                *([FloatingField("asset")] if with_level else []),
                PRIMARY_PHOTO_CHECKBOX,
                DELETE_CHECKBOX,
                css_class="mb-3 formset-row",
            ),
        )
        return formset


PUBLIC_FILE_HELP = _("Files are public unless marked as internal documents. Mark invoices and anything with personal data as internal.")


class FileInline(InlineFormSetFactory):
    """Manuals, data sheets, invoices, test certificates. Internal ones stay hidden without the permission."""

    model = ItemFile
    fields = ["description", "file", "internal"]
    # Files are only offered through the download view, never by their storage path.
    factory_kwargs = {"extra": 1, "can_order": False, "can_delete": True, "widgets": {"file": FileInput}}

    def get_formset_kwargs(self):
        kwargs = super().get_formset_kwargs()
        queryset = kwargs.get("queryset", self.inline_model.objects.all())
        if not self.request.user.has_perm(INTERNAL_DETAILS_PERMISSION):
            kwargs["queryset"] = queryset.filter(internal=False)
        return kwargs

    def file_fields(self, formset, extra=()):
        for form in formset:
            form.fields["file"].help_text = PUBLIC_FILE_HELP
        formset.helper = FormHelper()
        formset.helper.form_tag = False
        formset.helper.disable_csrf = True
        formset.helper.form_title = _("Files")
        formset.helper.layout = layout.Layout(
            layout.Div(
                FILE_INFO,
                FloatingField("description"),
                "file",
                "internal",
                *extra,
                DELETE_CHECKBOX,
                css_class="mb-3 formset-row",
            ),
        )
        return formset


class ItemFileInline(FileInline):
    fields = ["description", "file", "internal", "asset"]

    def construct_formset(self):
        formset = super().construct_formset()
        with_level = offer_assets(formset, self.object)
        return self.file_fields(formset, ["asset"] if with_level else [])


class AssetLevelInline(InlineFormSetFactory):
    """
    Photos or files edited on an asset's form. The rows belong to its item;
    each chooses whether it is about this asset or the item in general,
    and existing ones can change that level.
    """

    def get_formset(self):
        return inlineformset_factory(Item, self.inline_model, **self.get_factory_kwargs())

    def get_formset_kwargs(self):
        kwargs = super().get_formset_kwargs()
        asset = self.object
        # A new item is saved together with the asset; the formset then uses it.
        try:
            kwargs["instance"] = asset.item if asset is not None else Item()
        except Item.DoesNotExist:
            kwargs["instance"] = Item()
        if asset is not None and asset.pk:
            kwargs["queryset"] = self.inline_model.objects.filter(Q(asset=asset) | Q(asset__isnull=True))
        else:
            kwargs["queryset"] = self.inline_model.objects.none()
        return kwargs

    def construct_formset(self):
        formset = super().construct_formset()
        for form in formset.forms:
            form.target = self.object
        return formset


class AssetImageInline(AssetLevelInline):
    model = ItemImage
    prefix = "images"
    fields = ["description", "image", "is_primary"]
    factory_kwargs = {
        "extra": 1,
        "can_order": False,
        "can_delete": True,
        "form": LevelPhotoForm,
        "formset": PrimaryPhotoFormSet,
        "widgets": {"image": FileInput(attrs={"accept": "image/*", "capture": "environment"})},
    }

    def construct_formset(self):
        formset = super().construct_formset()
        formset.helper = FormHelper()
        formset.helper.form_tag = False
        formset.helper.disable_csrf = True
        formset.helper.form_title = _("Photos")
        formset.helper.form_show_labels = False
        formset.helper.layout = layout.Layout(
            layout.Div(
                PHOTO_INFO,
                FloatingField("description"),
                layout.Div("image", css_class="input-group"),
                bootstrap.InlineRadios("level"),
                PRIMARY_PHOTO_CHECKBOX,
                DELETE_CHECKBOX,
                css_class="mb-3 formset-row",
            ),
        )
        return formset


class AssetFileInline(FileInline, AssetLevelInline):
    # FileInline first: it hides internal files from the queryset AssetLevelInline chooses.
    prefix = "files"
    factory_kwargs = {**FileInline.factory_kwargs, "form": LevelFileForm}

    def construct_formset(self):
        formset = super().construct_formset()
        return self.file_fields(formset, [bootstrap.InlineRadios("level")])


class AdminItemLocationForm(ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["location"].queryset = Location.active.all()

    class Meta:
        model = ItemLocation
        fields = "__all__"
        widgets = {
            'location': autocomplete.ModelSelect2(url='location-autocomplete')
        }

class ItemLocationForm(ModelForm):
    class Meta:
        model = ItemLocation
        fields = ['location', 'amount']
        widgets = {
            'location': LocationSelect(url='location-autocomplete')
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["location"].queryset = Location.active.all()
        if "location" in self.initial and "instance" not in kwargs:
            self.fields["location"].disabled = True
        # Only quick-items may keep an unknown amount; entering one makes them
        # regular items, which cannot return to an unknown amount.
        self.fields["amount"].required = not (self.instance.pk and self.instance.is_quick_item)

class ItemLocationInline(InlineFormSetFactory):
    model = ItemLocation
    form_class = ItemLocationForm
    factory_kwargs = {
        "extra": 1,
        "can_order": False,
        "can_delete": False,
    }

    def __init__(self, parent_model, request, instance, view_kwargs=None, view=None):
        super().__init__(parent_model, request, instance, view_kwargs, view)
        if view_kwargs and "initial" in view_kwargs:
            self.initial = view_kwargs["initial"]

    def construct_formset(self):
        formset = super().construct_formset()
        formset.queryset = formset.queryset.filter(location__is_deleted=False)
        formset.helper = FormHelper()
        formset.helper.form_tag = False
        formset.helper.disable_csrf = True
        formset.helper.include_media = False
        formset.helper.form_title = _("Storage locations")
        formset.helper.layout = layout.Layout(
            layout.Div(
                layout.Div(bootstrap.Field("location"), css_class='col-md-6'),
                layout.Div(
                    bootstrap.FieldWithButtons(
                        "amount",
                        layout.HTML('<span class="amount_print_meas_unit ms-2 text-nowrap"></span>'),
                    ),
                    css_class='col-md-6',
                ),
                css_class='row',
            ),
        )
        return formset

class AdminLocationForm(ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Retain the current parent when inspecting an archived hierarchy.
        self.fields["parent_location"].queryset = Location.objects.filter(
            Q(is_deleted=False) | Q(pk=self.instance.parent_location_id)
        )
        if self.instance.pk and "short_name" in self.fields:
            self.fields["short_name"].help_text = _(
                "Codes are meant to stay. Changing the short name keeps the current code (and those of sub-locations "
                "that include it) blocked as a former code, which still finds this location.")

    class Meta:
        model = Location
        fields = "__all__"
        widgets = {
            'parent_location': autocomplete.ModelSelect2(url='parent_location_autocomplete', forward=['id'])
        }

    id = IntegerField(widget=HiddenInput(), required = False)

class DissolveLocationForm(Form):
    def __init__(self, *args, plan, user, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        self.plan = plan
        # A location that is kept may receive entries from its own sub-locations.
        destinations = Location.active.exclude(pk=plan.root.pk) if plan.delete_root else Location.active.all()

        def destination_field(queryset):
            # Clearing a row's destination keeps that entry where it is.
            return ModelChoiceField(
                label=_("Destination"), queryset=queryset, required=False,
                widget=LocationSelect(
                    url="location-autocomplete",
                    attrs={"data-placeholder": _("Search for a location…"), "data-allow-clear": "true"},
                ),
            )

        self.fields["bulk_destination"] = destination_field(destinations)
        self.rows = []
        self.can_move_rows = False
        self.can_delete_rows = False
        for row in plan.rows:
            key = row["key"]
            delete_denied = dissolution_step_denied(user, row["kind"], row["object"], "delete")
            move_denied = dissolution_step_denied(user, row["kind"], row["object"], "move")
            can_delete, can_move = delete_denied is None, move_denied is None
            self.can_move_rows |= can_move
            self.can_delete_rows |= can_delete
            self.fields[key + "_delete"] = BooleanField(label=_("Delete"), required=False, disabled=not can_delete)
            if not can_delete:
                self.fields[key + "_delete"].widget.attrs["title"] = delete_denied
            queryset = destinations
            if row["kind"] == "location":
                queryset = queryset.exclude(pk=row["object"].pk).filter(Location.HOLDS_SUBLOCATIONS)
            self.fields[key + "_destination"] = destination_field(queryset)
            if not can_move:
                self.fields[key + "_destination"].widget.attrs["data-move-forbidden"] = "true"
                self.fields[key + "_destination"].widget.attrs["title"] = move_denied
            if not can_move or (self.is_bound and self[key + "_delete"].value()):
                self.fields[key + "_destination"].disabled = True
            self.rows.append({**row, "delete": self[key + "_delete"], "destination": self[key + "_destination"]})
        self.fields["bulk_destination"].disabled = not self.can_move_rows

    def clean(self):
        cleaned = super().clean()
        operations = []
        for row in self.plan.rows:
            key = row["key"]
            destination = cleaned.get(key + "_destination")
            # Without a destination or deletion an entry stays where it is.
            action = "delete" if cleaned.get(key + "_delete") else "move" if destination else "keep"
            if denied := dissolution_step_denied(self.user, row["kind"], row["object"], action):
                self.add_error(None, denied)
            operations.append([row["kind"], row["object"].pk, action, destination.pk if action == "move" else None])
        deleted = self.plan.deleted_locations(operations)
        for row, (kind, _pk, action, destination) in zip(self.plan.rows, operations):
            current = row["object"].location_id if kind == "item" else row["object"].parent_location_id
            if action == "keep" and current in deleted:
                self.add_error(row["key"] + "_destination", _("Choose a destination."))
            elif action == "move" and destination in deleted:
                self.add_error(row["key"] + "_destination", _("This destination is deleted by the plan. Choose another one."))
        if not self.errors:
            self.plan.validate(operations)
            cleaned["operations"] = operations
        return cleaned


class LocationsMoveHereForm(Form):
    identifiers = CharField(
        label=_("Locations to move here"),
        max_length=20000,
        widget=Textarea(attrs={"rows": 8, "autofocus": True}),
        help_text=_("Enter unique identifiers, locatable identifiers, numeric IDs or location URLs. Separate entries with spaces, newlines, tabs or semicolons."),
    )

    def __init__(self, *args, dialog=False, **kwargs):
        super().__init__(*args, **kwargs)
        if dialog:
            # modals.js focuses the field on opening, for scanners that type. Phones keep their
            # keyboard closed; there the camera scan above the field is the usual way.
            attrs = self.fields["identifiers"].widget.attrs
            del attrs["autofocus"]
            attrs["data-modal-focus"] = "without-keyboard"

    def clean_identifiers(self):
        identifiers = []
        for chunk in self.cleaned_data["identifiers"].split():
            # A scanner with another keyboard layout may type ";" inside a URL.
            if any(any(layout_corrections(chunk, prefix)) for prefix in scan_prefixes()):
                identifiers.append(chunk)
            else:
                identifiers.extend(value for value in chunk.split(";") if value)
        if not identifiers:
            raise ValidationError(_("Enter at least one location."))
        return identifiers


class ContainerActivationForm(ModelForm):
    """Taking a reserved container into use (ContainerActivateView): where it is now (required), what it is for,
    what it looks like and a photo."""

    class Meta:
        model = Location
        fields = ["parent_location", "purpose", "description", "overview_photo"]
        widgets = {
            "purpose": TextInput(attrs={"maxlength": 50}),
            "description": Textarea(attrs={"rows": 3}),
            "overview_photo": FileInput(attrs={"accept": "image/*", "capture": "environment"}),
        }

    parent_location = ModelChoiceField(
        label=_("Where is it now?"),
        help_text=_("Search by location name or code, or scan the label of the location it is in."),
        queryset=Location.active.all(),  # Location.clean: whether it can hold it
        widget=LocationSelect(url="parent_location_autocomplete",
                              attrs={"data-placeholder": _("Search for a location…")}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.is_reserved = False  # validated as activated (Location.clean)


class LocationMoveForm(ModelForm):
    class Meta:
        model = Location
        fields = ["parent_location", "id"]

    parent_location = ModelChoiceField(
        label=_("Destination"),
        help_text=_("Search by location name or identifier and select the new parent location."),
        queryset=Location.active.all(),  # Location.clean: whether it can hold it
        widget=LocationSelect(
            url='parent_location_autocomplete',
            forward=['id'],
            attrs={
                'data-placeholder': _("Search for a location…"),
                'data-allow-clear': 1,
            },
        ),
        blank=True,
        required=False,
    )

    id = IntegerField(widget=HiddenInput(), required = False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Shelves and cabinets go into a level, room or area, or onto a pallet (Location.clean).
        if self.instance.pk and self.instance.type.area_numbering:
            field = self.fields["parent_location"]
            field.queryset = field.queryset.filter(LocationType.holding_storage_units())
            field.required = True


class StockChangeForm(Form):
    """Remove or add stock at one location; `entry` is the stock entry, locked by the view."""

    direction = ChoiceField(
        label=_("Change"), choices=ChangeLog.Direction.choices,
        widget=RadioSelect(attrs={"class": "btn-check"}),
    )
    amount = DecimalField(
        label=_("Amount"), required=False, min_value=0, max_digits=16, decimal_places=3,
        widget=NumberInput(attrs={"class": "form-control", "step": "any", "min": "0", "inputmode": "decimal"}),
    )
    complete = BooleanField(
        label=_("Remove everything stored at this location"), required=False,
        widget=CheckboxInput(attrs={"class": "form-check-input"}),
    )
    reason = ChoiceField(label=_("Reason"), choices=[(reason.value, reason.label) for reasons in ChangeLog.REASONS.values()
                                                    for reason in reasons])
    note = CharField(
        label=_("Note (optional)"), required=False, max_length=500,
        widget=Textarea(attrs={"class": "form-control", "rows": 2, "maxlength": 500}),
    )
    request_id = UUIDField(required=False, widget=HiddenInput)

    def __init__(self, *args, entry=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.entry = entry

    def reasons(self):
        """The reason radio buttons, grouped by direction."""
        value = self["reason"].value()
        return [
            {"direction": direction, "choices": [
                {"value": reason.value, "label": reason.label, "id": f"id_reason_{reason.value}", "checked": value == reason}
                for reason in ChangeLog.REASONS[direction]
            ]}
            for direction in ChangeLog.Direction
        ]

    def clean(self):
        cleaned = super().clean()
        direction, reason = cleaned.get("direction"), cleaned.get("reason")
        if direction and reason and reason not in ChangeLog.REASONS[direction]:
            self.add_error("reason", _("Choose a reason that fits the change."))
        if self.entry is None or not direction or "amount" in self.errors:
            return cleaned
        stock, kind = self.entry.amount, self.entry.amount_kind
        amount = cleaned.get("amount")
        complete = bool(cleaned.get("complete")) and direction == ChangeLog.Direction.DECREASE
        cleaned["estimated"] = False
        if direction == ChangeLog.Direction.DECREASE and kind == AmountKind.PRECISE:
            if complete:
                # "Everything" is unambiguous, even if the stock changed meanwhile.
                amount = stock
            elif amount is None:
                self.add_error("amount", _("Enter the amount."))
            elif amount <= 0:
                self.add_error("amount", _("Enter an amount greater than zero."))
            elif amount > stock:
                self.add_error("amount", _("Only %(amount)s are stored here.") % {"amount": self.entry.amount_text})
            elif amount == stock:
                complete = True
        else:
            # Estimates have no upper bound (see change_stock()); a changed
            # amount is always counted, never estimated.
            if amount is None and not complete:
                self.add_error("amount", _("Enter the amount."))
            elif amount is not None and amount <= 0:
                self.add_error("amount", _("Enter an amount greater than zero."))
            cleaned["estimated"] = bool(complete and kind == AmountKind.ESTIMATE and amount == abs(stock))
        cleaned["amount"], cleaned["complete"] = amount, complete
        return cleaned


class ItemOrNewField(ModelChoiceField):
    """
    A serialized item, or "new:<name>" (offered last by the item
    search) for a new one that is created only together with the asset.
    """

    def to_python(self, value):
        if isinstance(value, str) and value.startswith(NEW_ITEM_PREFIX):
            name = " ".join(value[len(NEW_ITEM_PREFIX):].split())
            max_length = Item._meta.get_field("name").max_length
            if not name or len(name) > max_length:
                raise ValidationError(_("Item names need 1 to %(max)d characters.") % {"max": max_length})
            return Item(name=name, kind=Item.Kind.SERIALIZED)
        return super().to_python(value)

    def prepare_value(self, value):
        if isinstance(value, Item) and value.pk is None:
            return NEW_ITEM_PREFIX + value.name
        return super().prepare_value(value)


class NewItemAlongsideMixin:
    """An asset's form whose item may be new; it is created when the asset is saved."""

    user = None

    def new_item(self):
        item = getattr(self, "cleaned_data", {}).get("item")
        return item if item is not None and item.pk is None else None

    def clean_item(self):
        item = self.cleaned_data.get("item")
        if item is not None and item.pk is None and not (self.user and self.user.has_perm("inventory.add_item")):
            raise ValidationError(_("You do not have permission to create items."))
        return item

    def _get_validation_exclusions(self):
        exclusions = super()._get_validation_exclusions()
        if self.new_item() is not None:
            exclusions.add("item")  # saved just before the asset
        return exclusions

    def save(self, commit=True):
        item = self.new_item()
        if commit and item is not None:
            item.save()
            self.instance.item = item
        return super().save(commit)


def user_label(user):
    return f"{user.get_full_name() or user.username} ({user.username})"


class AssetForm(NewItemAlongsideMixin, ModelForm):
    """Edit an asset; who owns it and who is responsible is internal beyond first names."""

    INTERNAL_FIELDS = ("purchase_price", "responsible_user", "owner_user", "owner_contact")
    OWNER_FIELDS = ("owner_user", "owner_first_name", "owner_contact")
    OWNER_PERMISSION = "inventory.change_asset_owner"

    class Meta:
        model = Asset
        fields = [
            "item", "name", "location", "usage_level", "warranty_until", "notes",
            "responsible_team", "responsible_user", "owner_user", "owner_first_name", "owner_contact",
            "purchase_date", "purchase_price", "procurement_source",
        ]
        field_classes = {"item": ItemOrNewField}
        widgets = {
            "item": ItemOrNewSelect(url="serialized_item_autocomplete",
                                    attrs={"data-placeholder": _("Search for a serialized item…")}),
            "location": LocationSelect(url="location-autocomplete",
                                           attrs={"data-placeholder": _("Search for a location…")}),
            "responsible_user": AutocompleteSelect(url="user_autocomplete", attrs={"data-allow-clear": 1}),
            "owner_user": AutocompleteSelect(url="user_autocomplete", attrs={"data-allow-clear": 1}),
            "warranty_until": DateInput(attrs={"type": "date"}),
            "purchase_date": DateInput(attrs={"type": "date"}),
            "notes": MarkdownEditor,
            "owner_contact": Textarea(attrs={"rows": 2}),
            "procurement_source": Textarea(attrs={"rows": 2}),
        }

    chosen_item = None  # a new asset's item from step 1 (NewAssetForm): existing, or new (unsaved)

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields["item"].queryset = Item.active.filter(kind=Item.Kind.SERIALIZED)
        self.fields["location"].queryset = Location.active.all()
        self.fields["location"].required = True
        if self.instance.pk:
            # An asset stays the kind of thing it is.
            self.fields["item"].disabled = True
        elif self.chosen_item is not None and self.chosen_item.pk:
            self.fields["item"].initial = self.chosen_item
            self.fields["item"].disabled = True
        elif self.chosen_item is not None:
            del self.fields["item"]  # new: created when the asset is saved (NewItemAlongsideMixin)
        self.fields["usage_level"].choices = usage_level_choices(_("As set for the item"))
        # Without a team of its own, the teams of its location are responsible (Asset.effective_responsible_teams).
        inherited = self.instance.location.effective_responsible_teams if self.instance.location_id else []
        self.fields["responsible_team"].empty_label = (
            _("As for its location: %(teams)s") % {"teams": ", ".join(str(team) for team in inherited)}
            if inherited else _("As for its location"))
        hide_internal_fields(self, user, self.INTERNAL_FIELDS)
        for name in ("responsible_user", "owner_user"):
            if name in self.fields:
                self.fields[name].label_from_instance = user_label
        # After creation, only admins or people with the permission change the owner.
        self.owner_locked = bool(self.instance.pk) and not (user is not None and user.has_perm(self.OWNER_PERMISSION))
        if self.owner_locked:
            for name in self.optional(*self.OWNER_FIELDS):
                self.fields[name].disabled = True

        self.helper = FormHelper()
        self.helper.form_tag = False
        self.helper.disable_csrf = True
        # The autocomplete scripts need jQuery, which the page loads at the end.
        self.helper.include_media = False
        self.helper.layout = layout.Layout(*self.layout_fields())

    def optional(self, *names):
        return [name for name in names if name in self.fields]

    def known_item(self):
        """Its item: the asset's, or the one chosen in step 1 for a new one; else None (still to be chosen)."""
        return self.instance.item if self.instance.pk else self.chosen_item

    def from_item(self, part):
        """What its item says, before the field of the asset it goes with, once the item is known
        (asset_from_item.html)."""
        if self.known_item() is None:
            return []
        return [layout.HTML('{% include "inventory/asset_from_item.html" with part="' + part + '" %}')]

    def layout_fields(self):
        return [
            *self.optional("item"),
            *self.from_item("item"),
            "name",
            "location",
            # What the item says first, then what the asset may set for itself.
            *self.from_item("usage"),
            "usage_level",
            *self.from_item("description"),
            "notes",
            # Its photos and files beside its notes (the view's inline formsets, after what the item brings).
            layout.HTML('{% include "inventory/inline_formsets.html" %}'),
            Section(_("Responsibility"), "responsible_team", *self.optional("responsible_user")),
            Section(
                _("Owner"),
                layout.HTML('<p class="text-muted small">{}</p>'.format(
                    _("Only admins or people with the permission can change the owner after the asset was created.")
                    if self.owner_locked else
                    _("Leave empty if the asset belongs to the ZAM. First names are shown publicly."))),
                *self.optional("owner_user"), "owner_first_name", *self.optional("owner_contact"),
            ),
            Section(
                _("Procurement"),
                layout.Div(
                    layout.Div("purchase_date", css_class="col-sm"),
                    layout.Div(bootstrap.AppendedText("purchase_price", "€"), css_class="col-sm")
                    if "purchase_price" in self.fields else layout.Div(css_class="col-sm"),
                    layout.Div("warranty_until", css_class="col-sm"),
                    css_class="row"),
                "procurement_source",
            ),
        ]


class InspectionDutyChoiceForm(Form):
    """Whether a new asset is an electrical device with a mains plug: then it gets the inspection duty of
    LOGBOOK_ELECTRICAL_TOPIC (DGUV V3), due right away, so it is listed as due until its first inspection
    (logbook.start_inspection_duty). Asked without a default wherever an asset is created: it decides whether the
    device is ever inspected. Yes is preselected when assets of its item already have that topic (preset_electrical).
    The view passes is_electrical to new_assets.complete once the asset is saved."""

    YES, NO = "yes", "no"
    electrical = ChoiceField(
        label=_("Electrical device with a mains plug?"), widget=RadioSelect,
        error_messages={"required": _("Say whether it is an electrical device with a mains plug.")},
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from . import logbook
        topic = logbook.electrical_topic()
        field = self.fields["electrical"]
        field.choices = [(self.YES, _("Yes: it gets the inspection duty “%(topic)s”, due now") % {"topic": topic}),
                         (self.NO, _("No"))]
        field.help_text = _("Until its first inspection, the logbook lists it as due.")

    def preset_electrical(self, item):
        """Yes, if assets of the (saved) item already have the electrical topic."""
        from . import logbook
        if item is not None and item.pk and logbook.item_has_topic(item, logbook.electrical_topic()):
            self.fields["electrical"].initial = self.YES

    @property
    def is_electrical(self):
        return self.cleaned_data.get("electrical") == self.YES


class LabelIdChoiceForm(Form):
    """Every asset gets its label ID when it is created: a reserved label or a new one."""

    GENERATE, RESERVED = "generate", "reserved"
    label_choice = ChoiceField(
        label=label_id_naming.NAME, initial=GENERATE, widget=RadioSelect,
        # Nothing is printed here: the new asset's page offers its label.
        choices=[(GENERATE, _("Generate a new ID")),
                 (RESERVED, _("Use a pre-printed label"))],
    )
    label_code = CharField(
        label=_("ID on the label"), required=False, max_length=200,
        help_text=_("Scan the label or type the ID printed on it."),
        widget=LabelCodeInput,
    )

    @staticmethod
    def label_row():
        return layout.Div(
            layout.Div("label_choice", css_class="col-sm-6"),
            layout.Div("label_code", css_class="col-sm-6"),
            css_class="row",
        )

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("label_choice") != self.RESERVED:
            cleaned["label_code"] = None
            return cleaned
        raw = (cleaned.get("label_code") or "").strip()
        if not raw:
            self.add_error("label_code", _("Scan or enter the ID on the label."))
            return cleaned
        try:
            code = label_id_parsing.code_from_scan(raw)
        except label_id_core.InvalidLabelId:
            self.add_error("label_code", _("%(code)s is not a valid %(name)s.") % {
                "name": label_id_naming.name(), "code": raw})
            return cleaned
        lid = LabelId.objects.filter(pk=code).first()
        if lid is None:
            self.add_error("label_code", _("The %(name)s %(code)s does not exist.") % {
                "name": label_id_naming.name(), "code": label_id_core.display(code)})
        elif lid.status != LabelId.Status.RESERVED:
            self.add_error("label_code", _("The %(name)s %(code)s is already in use or retired.") % {
                "name": label_id_naming.name(), "code": lid.display})
        else:
            cleaned["label_code"] = code
        return cleaned


class SerializeItemForm(LabelIdChoiceForm, InspectionDutyChoiceForm):
    """A bulk item becoming a serialized item (asset_views.SerializeItemView): its asset's label ID and whether it is
    an electrical device, as for any new asset."""

    def __init__(self, *args, item=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.preset_electrical(item)


class AssetAdminAddForm(InspectionDutyChoiceForm, ModelForm):
    """Adding an asset in the admin (admin.AssetAdmin) asks whether it is an electrical device, as everywhere."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        item = self.initial.get("item")
        self.preset_electrical(Item.objects.filter(pk=getattr(item, "pk", item)).first() if item else None)


class NewAssetForm(LabelIdChoiceForm, InspectionDutyChoiceForm, AssetForm):
    """Step 2 of a new asset (CreateAssetView): the asset itself, its item chosen in step 1
    (`item`: existing, or new and unsaved, created with it). Without `item` the item field is in the form."""

    def __init__(self, *args, item=None, **kwargs):
        self.chosen_item = item
        super().__init__(*args, **kwargs)
        self.preset_electrical(item)

    def clean(self):
        cleaned = super().clean()
        if self.chosen_item is not None and self.chosen_item.pk is None:
            cleaned["item"] = self.chosen_item
        return cleaned

    def layout_fields(self):
        fields = super().layout_fields()
        # Right after where it is: what optional apps add (e.g. its place on the map), then whether it gets the
        # electrical inspection duty.
        index = fields.index("location") + 1
        fields[index:index] = [layout.HTML('{% load slots %}{% slot "asset_create.extra" %}'), "electrical"]
        return [layout.Fieldset(_("Label"), self.label_row()), *fields]


class AssetItemForm(Form):
    """Step 1 of a new asset (CreateAssetView): its item, found in the search, or a new one ("Create new
    item …" at its end) with what it says for all of its assets. A new item is not saved here: it is created
    together with its first asset in step 2."""

    item = ItemOrNewField(
        label=_("Item"), queryset=Item.active.filter(kind=Item.Kind.SERIALIZED),
        widget=ItemOrNewSelect(url="serialized_item_autocomplete",
                               attrs={"data-placeholder": _("Search for a serialized item…")}),
        help_text=_("A serialized item; for a new one, type its name and choose “Create new item …”."),
    )
    category = ModelChoiceField(label=_("Category"), queryset=Category.objects.all(), required=False,
                                widget=CategorySelect)
    description = CharField(label=_("Description"), required=False, widget=MarkdownEditor)
    usage_level = ChoiceField(label=_("Usage level"), required=False)

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields["usage_level"].choices = usage_level_choices(_("None set"))
        self.new_allowed = bool(user and user.has_perm("inventory.add_item"))
        self.helper = FormHelper()
        self.helper.form_tag = False
        self.helper.disable_csrf = True
        self.helper.include_media = False
        new_part = [layout.Fieldset(
            _("For a new item"),
            layout.HTML('<p class="text-muted small">{}</p>'.format(
                _("Only for a new item: what it says for all of its assets. An existing item keeps what it "
                  "says; change that on the item."))),
            "category", "description", "usage_level")] if self.new_allowed else []
        self.helper.layout = layout.Layout("item", *new_part)

    def clean_item(self):
        item = self.cleaned_data.get("item")
        if item is not None and item.pk is None and not self.new_allowed:
            raise ValidationError(_("You do not have permission to create items."))
        return item

    def draft(self):
        """What step 2 needs of a new item (kept in the session until the asset is saved), or None for an
        existing one."""
        item = self.cleaned_data["item"]
        if item.pk:
            return None
        category = self.cleaned_data.get("category")
        return {"name": item.name, "category": category.pk if category else None,
                "description": self.cleaned_data.get("description", ""),
                "usage_level": self.cleaned_data.get("usage_level", "")}


class FirstAssetForm(LabelIdChoiceForm, InspectionDutyChoiceForm, ModelForm):
    """Creating a serialized item includes its first asset, like stock for a bulk item."""

    class Meta:
        model = Asset
        fields = ["location"]
        widgets = {"location": LocationSelect(url="location-autocomplete",
                                                  attrs={"data-placeholder": _("Search for a location…")})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["location"].queryset = Location.active.all()
        self.fields["location"].required = True

    def has_changed(self):
        # Always saved, even when the preset location and the default ID choice are kept.
        return True


class FirstAssetInline(InlineFormSetFactory):
    model = Asset
    form_class = FirstAssetForm
    fields = ["location"]
    prefix = "first_asset"
    factory_kwargs = {"extra": 0, "min_num": 1, "max_num": 1, "validate_min": True, "validate_max": True,
                      "can_delete": False, "can_order": False}

    def __init__(self, parent_model, request, instance, view_kwargs=None, view=None):
        super().__init__(parent_model, request, instance, view_kwargs, view)
        if view_kwargs and "initial" in view_kwargs:
            self.initial = view_kwargs["initial"]

    def construct_formset(self):
        formset = super().construct_formset()
        formset.helper = FormHelper()
        formset.helper.form_tag = False
        formset.helper.disable_csrf = True
        formset.helper.include_media = False
        formset.helper.form_title = _("First asset")
        formset.helper.layout = layout.Layout("location", LabelIdChoiceForm.label_row(), "electrical")
        return formset


class AssetFilterForm(Form):
    """The filters of the assets page (asset_views.AssetListView); each one may be left out."""
    view = ChoiceField(choices=[("mine", _("Mine")), ("all", _("All"))], required=False)
    location = ModelChoiceField(
        Location.active.all(), required=False, label=_("Location"),
        widget=LocationSelect(url="location-autocomplete", attrs={"data-placeholder": _("All locations")}),
    )
    category = ModelChoiceField(
        Category.objects.all(), required=False, label=_("Category"),
        widget=CategorySelect(attrs={"class": "form-select", "data-placeholder": _("All categories")}, describe=False),
    )
    attention = BooleanField(required=False, label=_("Logbook needs attention"))


class DisposeAssetForm(Form):
    reason = ChoiceField(label=_("Reason"), choices=Asset.DisposalReason.choices, widget=RadioSelect)
    note = CharField(
        label=_("Note (optional)"), required=False, max_length=2000,
        widget=Textarea(attrs={"class": "form-control", "rows": 3}),
    )


class QuickPhotoForm(ModelForm):
    class Meta:
        model = ItemImage
        fields = ["image", "description", "is_primary"]


class QuickFileForm(ModelForm):
    class Meta:
        model = ItemFile
        fields = ["file", "description", "internal"]


class MoveAssetForm(ModelForm):
    class Meta:
        model = Asset
        fields = ["location"]
        widgets = {"location": LocationSelect(url="location-autocomplete",
                                                  attrs={"data-placeholder": _("Search for a location…")})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["location"].queryset = Location.active.all()
        self.fields["location"].required = True


class MultipleFileField(FileField):
    """Any number of files; cleans to a list."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", MultipleFileInput())
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        if isinstance(data, (list, tuple)):
            return [super(MultipleFileField, self).clean(file, initial) for file in data]
        return [super().clean(data, initial)] if data else []


class IntervalField(MultiValueField):
    """An interval entered as a number of days, weeks (7 days), months (30) or years (365); cleans to days."""

    UNITS = [(1, pgettext_lazy("interval unit", "days")), (7, pgettext_lazy("interval unit", "weeks")),
             (30, pgettext_lazy("interval unit", "months")), (365, pgettext_lazy("interval unit", "years"))]

    def __init__(self, **kwargs):
        # From the model field (the parts check these) or the admin (its own widget): this field has its own.
        for key in ("max_length", "min_value", "max_value", "step_size", "widget"):
            kwargs.pop(key, None)
        # Without a number there is no interval, whatever the unit says.
        fields = (IntegerField(min_value=1, required=False),
                  TypedChoiceField(choices=self.UNITS, coerce=int, required=False, empty_value=None))
        super().__init__(fields, widget=IntervalInput(self.UNITS), require_all_fields=False, **kwargs)

    def compress(self, data_list):
        if not data_list or data_list[0] in (None, ""):
            return None
        return data_list[0] * (data_list[1] or 30)


class LogbookEntryForm(ModelForm):
    """
    A new logbook entry of an asset (logbook_views). What a kind has no use for is dropped, so switching the
    kind in the dialog keeps nothing hidden. Who did it is the user, unless another name is entered (e.g. an
    outside company). Inspections, maintenance and inspection duties need inventory.record_inspection.
    """

    CHAIN_FIELDS = ("topic", "result", "interval_days", "next_due", "priority")

    class Meta:
        model = LogbookEntry
        fields = ["kind", "occurred_on", "topic", "result", "interval_days", "next_due", "priority",
                  "follow_up_on", "text", "performed_by_name", "follow_up_of"]
        field_classes = {"interval_days": IntervalField}
        widgets = {
            "kind": Select(attrs={"data-logbook-kind": ""}),
            "occurred_on": DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "topic": TextInput(attrs={"list": "logbook-topics", "autocomplete": "off"}),
            "result": RadioSelect,
            "priority": Select,  # beside the topic, which brings it (logbook.js)
            "next_due": DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "follow_up_on": DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "text": MarkdownEditor,
            "follow_up_of": HiddenInput,
        }

    files = MultipleFileField(label=_("Files"), required=False, help_text=_("E.g. an inspection report."))
    files_internal = BooleanField(
        label=_("Files are internal"), required=False, initial=True,
        help_text=_("Only people allowed to see internal details can open them; others only see their names."),
    )

    def __init__(self, *args, asset, user, **kwargs):
        super().__init__(*args, instance=LogbookEntry(asset=asset), **kwargs)
        self.user = user
        kinds = [(value, label) for value, label in LogbookEntry.Kind.choices
                 if value not in LogbookEntry.INSPECTION_KINDS or user.has_perm("inventory.record_inspection")]
        self.fields["kind"].choices = [("", "–"), *kinds]
        self.fields["result"].choices = LogbookEntry.Result.choices
        # Highest first; below it what each one is for, short enough beside the topic; the longer explanation is a
        # tooltip (and on the help page).
        priority = self.fields["priority"]
        priority.choices = [*reversed(LogbookEntry.Priority.choices), ("", _("No priority"))]
        priority.widget.attrs["title"] = priority.help_text
        priority.help_text = _("Red: prevent injuries. Yellow: prevent damage to property.")
        self.fields["follow_up_of"].queryset = asset.logbook.filter(follow_up_on__isnull=False)
        name = self.fields["performed_by_name"]
        name.label = _("Done by someone else")
        name.help_text = _("Leave empty if it was you; otherwise their name, e.g. of an outside company.")

    def clean_kind(self):
        kind = self.cleaned_data["kind"]
        if kind in LogbookEntry.INSPECTION_KINDS and not self.user.has_perm("inventory.record_inspection"):
            raise ValidationError(_("Only people allowed to enter inspections can choose this."))
        return kind

    def clean(self):
        cleaned = super().clean()
        kind = cleaned.get("kind")
        if kind not in LogbookEntry.DUTY_KINDS:
            cleaned.update(topic="", result="", interval_days=None, next_due=None, priority=None)
        else:
            cleaned["follow_up_on"] = None
        if kind == LogbookEntry.Kind.OBLIGATION:
            cleaned["result"] = ""
        # Who did it: the user, unless someone else is named.
        self.instance.performed_by = None if cleaned.get("performed_by_name") else self.user
        return cleaned

    def save(self, commit=True):
        entry = super().save(commit)
        if commit:
            for file in self.cleaned_data.get("files") or []:
                LogbookFile.objects.create(entry=entry, file=file, internal=self.cleaned_data["files_internal"])
        return entry
