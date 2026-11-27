"""Form widgets for the frontend."""
from dal import autocomplete
from django.contrib.admin.widgets import get_select2_language
from django.forms import ClearableFileInput, Media, MultiWidget, NumberInput, Select, Textarea, TextInput
from django.urls import reverse
from django.utils.html import escape, format_html
from django.utils.safestring import mark_safe
from django.utils.translation import gettext

from . import location_display
from .icons import icon
from .templatetags.actions import script_button


class AutocompleteSelect(autocomplete.ModelSelect2):
    """
    Autocomplete (Select2) that looks and sizes like a Bootstrap 5 form-select.

    Select2 copies the <select>'s classes onto the box it draws, so the
    "form-select" class lets Bootstrap style that box; autocomplete.css, shipped
    with this widget's media, removes the conflicting Select2 defaults. Use it for
    every autocomplete outside the admin; the admin keeps dal's ModelSelect2.
    """

    @property
    def media(self):
        # observer_guard.js before dal's scripts: dal watches the whole page from the moment its script runs, and
        # must not see the Markdown editor's own changes (Firefox hangs in that loop).
        return Media(js=["inventory/observer_guard.js"]) + super().media + \
            Media(css={"all": ["inventory/autocomplete.css"]})

    def __init__(self, url=None, forward=None, *args, attrs=None, **kwargs):
        attrs = {"data-width": "100%", **(attrs or {})}
        classes = attrs.get("class", "").split()
        if "form-select" not in classes:
            attrs["class"] = " ".join([*classes, "form-select"])
        super().__init__(url, forward, *args, attrs=attrs, **kwargs)


class LabelCodeInput(TextInput):
    """
    The ID on a label, typed or scanned: a QR scan button on its right (label_scan.js) puts what the scanned label
    holds (its URL or ID) into the field, which reads the ID from it (label_ids.parsing.code_from_scan), and chooses
    the pre-printed label. Without a camera the button stays disabled and says why; disabled fields get no button.
    """

    class Media:
        js = ["inventory/label_scan.js"]

    def __init__(self, attrs=None):
        super().__init__({"autocomplete": "off", "autocapitalize": "characters", **(attrs or {})})

    def render(self, name, value, attrs=None, renderer=None):
        html = super().render(name, value, attrs, renderer)
        if (attrs or {}).get("disabled") or self.attrs.get("disabled"):
            return html
        label = gettext("Scan label")
        return format_html('<div class="input-group label-scan-group">{}{}</div>', html, script_button(
            icon("qr-code-scan"), label, "btn btn-secondary scan-field-button", data_label_scan=True, data_title=label,
            data_hint=gettext("Hold the QR code of the label in front of the camera."),
            data_added=gettext("Scanned: {code}"), data_duplicate=gettext("Already scanned: {code}")))


class BarcodeListInput(Textarea):
    """
    An item's barcodes, one per line: a scan button beside it (item_barcode_scanner.js) adds each EAN code read
    with its type. Without a camera the button stays disabled and says why; disabled fields get no button.
    """

    class Media:
        js = ["inventory/item_barcode_scanner.js"]

    def __init__(self, attrs=None):
        super().__init__({"rows": 2, **(attrs or {})})

    def render(self, name, value, attrs=None, renderer=None):
        html = super().render(name, value, attrs, renderer)
        if (attrs or {}).get("disabled") or self.attrs.get("disabled"):
            return html
        title = gettext("Scan EAN barcodes")
        return format_html('<div class="input-group barcode-scan-group">{}{}</div>', html, script_button(
            format_html('{} {}', icon("upc-scan"), gettext("Scan barcode")), gettext("Scan barcode"),
            data_barcode_scan=True, data_title=title,
            data_hint=gettext("Hold the EAN barcode of the product in front of the camera. Every scanned code is "
                              "added to the barcode field."),
            data_added=gettext("Added: {code}"), data_duplicate=gettext("Already in the list: {code}")))


class LocationSelect(AutocompleteSelect):
    """
    Location autocomplete with a QR scan button on its right (location_scan.js): scanning a
    location label or a label ID label selects that location. The search also finds a pasted
    label URL or label ID (views.filter_locations). Use it for every location field outside
    the admin; disabled fields get no button.
    """

    class Media:
        js = ["inventory/location_scan.js"]

    def build_attrs(self, *args, **kwargs):
        """Suggestions and the chosen location as HTML (location_display: title, name, code chip); the views give
        HTML only to these fields (?html=1), the admin's fields get text."""
        attrs = super().build_attrs(*args, **kwargs)
        if url := attrs.get("data-autocomplete-light-url"):
            attrs["data-autocomplete-light-url"] = f"{url}{'&' if '?' in url else '?'}html=1"
        attrs["data-html"] = ""
        return attrs

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        # The chosen location's HTML as the option's text, escaped like any text (a plain str, not safe): Select2
        # shows it as HTML.
        if (location := getattr(value, "instance", None)) is not None:
            label = "".join([location_display.label_html(location)])
        return super().create_option(name, value, label, selected, index, subindex, attrs)

    def render(self, name, value, attrs=None, renderer=None, **kwargs):
        html = super().render(name, value, attrs, renderer, **kwargs)
        if (attrs or {}).get("disabled") or self.attrs.get("disabled"):
            return html
        label = gettext("Scan location label")
        return format_html(
            '<div class="input-group location-scan-group">{}{}</div>'
            '<div class="form-text" role="status" data-location-scan-status></div>', html, script_button(
                icon("qr-code-scan"), label, "btn btn-secondary location-field-scan", data_location_scan=True,
                data_lookup_url=reverse("location_lookup"), data_title=label,
                data_hint=gettext("Hold the QR code of a location label in front of the camera."),
                data_added=gettext("Scanned: {code}"), data_duplicate=gettext("Already scanned: {code}"),
                data_found=gettext("Selected: {location}")))


class CategorySelect(Select):
    """
    Item category: with JavaScript (and jQuery on the page) a Select2 field that searches name, path,
    description and keywords and lists the tree indented, each entry with the first line of its description
    (category_select.js); without, a list grouped by top category. The chosen category's description shows
    below the field, so that it is clear what belongs there, and its naming (how its items are named), if it has
    one; describe=False leaves both out (filters). Use it for every category field outside the admin.
    """

    chosen_description = chosen_naming = ""

    @property
    def media(self):
        i18n = [f"admin/js/vendor/select2/i18n/{language}.js"] if (language := get_select2_language()) else []
        return Media(
            css={"all": ["admin/css/vendor/select2/select2.css", "inventory/autocomplete.css",
                         "inventory/category_select.css"]},
            js=["admin/js/vendor/select2/select2.full.js", *i18n, "inventory/category_select.js"],
        )

    def __init__(self, attrs=None, describe=True):
        super().__init__(attrs)
        self.describe = describe

    def build_attrs(self, *args, **kwargs):
        return {"data-placeholder": gettext("Search or choose a category…"),
                **super().build_attrs(*args, **kwargs), "data-category-select": ""}

    def optgroups(self, name, value, attrs=None):
        selected = {str(v) for v in value if v is not None}
        groups, by_top = [], {}
        self.chosen_description = self.chosen_naming = ""  # for render(), which would otherwise query again
        for index, (option_value, label) in enumerate(self.choices):
            category = getattr(option_value, "instance", None)
            if category is None:  # the empty choice
                groups.append((None, [self.create_option(name, option_value, label, str(option_value) in selected,
                                                         index)], index))
                continue
            top, *path = category.full_name.split("/")
            if top not in by_top:
                by_top[top] = []
                groups.append((top, by_top[top], index))
            if str(option_value) in selected:
                self.chosen_description, self.chosen_naming = category.description, category.naming
            option = self.create_option(name, option_value, " › ".join(path) or top, str(option_value) in selected,
                                        index, subindex=len(by_top[top]))
            # Select drops attrs given to create_option.
            option["attrs"].update({"data-name": category.name, "data-path": " › ".join([top, *path]),
                                    "data-depth": len(path), "data-description": category.description,
                                    "data-keywords": category.keywords, "data-naming": category.naming})
            by_top[top].append(option)
        return groups

    def render(self, name, value, attrs=None, renderer=None):
        html = super().render(name, value, attrs, renderer)
        if not self.describe:
            return html
        return format_html('{}<div class="form-text category-description" data-category-description>{}</div>'
                           '<div class="form-text category-naming" data-category-naming{}><strong>{}:</strong> '
                           '<span>{}</span></div>', html, self.chosen_description,
                           "" if self.chosen_naming else mark_safe(" hidden"), gettext("Naming"), self.chosen_naming)


NEW_ITEM_PREFIX = "new:"


class ItemOrNewSelect(AutocompleteSelect):
    """
    Item autocomplete whose value may also be "new:<name>": an item that is only
    created when the form is saved (see forms.ItemOrNewField).
    """

    def filter_choices_to_render(self, selected_choices):
        super().filter_choices_to_render([c for c in selected_choices if not c.startswith(NEW_ITEM_PREFIX)])

    def optgroups(self, name, value, attrs=None):
        groups = super().optgroups(name, value, attrs)
        for new in [str(v) for v in value if v and str(v).startswith(NEW_ITEM_PREFIX)]:
            label = gettext("New item “%(name)s”") % {"name": new[len(NEW_ITEM_PREFIX):]}
            groups.append((None, [self.create_option(name, new, label, True, len(groups))], len(groups)))
        return groups


class MarkdownEditor(Textarea):
    """
    A Markdown text edited with a WYSIWYG editor (markdown_editor.js, TOAST UI Editor), which writes the
    Markdown back into this textarea; without JavaScript, the textarea stays. Images pasted, dropped or
    chosen in it are uploaded (markdown_views) and embedded. Use it for every field in
    markdown.MARKDOWN_FIELDS.
    """

    class Media:
        css = {"all": ["inventory/vendor/toastui-editor/toastui-editor.min.css", "inventory/markdown_editor.css"]}
        js = ["inventory/vendor/toastui-editor/toastui-editor-all.min.js",
              "inventory/vendor/toastui-editor/toastui-editor-de-de.min.js", "inventory/requests.js",
              "inventory/markdown_editor.js"]

    def __init__(self, attrs=None):
        super().__init__({"rows": 3, **(attrs or {})})

    def build_attrs(self, *args, **kwargs):
        attrs = super().build_attrs(*args, **kwargs)
        attrs["data-markdown-editor"] = reverse("markdown_image_upload")
        attrs["data-upload-error"] = gettext("The image could not be uploaded.")
        attrs["data-uploading"] = gettext("Uploading the image…")
        attrs["data-image-label"] = gettext("Add image")
        return attrs


class MultipleFileInput(ClearableFileInput):
    """
    Any number of files (forms.MultipleFileField). With JavaScript (multiple_files.js), each choice adds its files to
    those chosen before, so files from different folders can be chosen one after another; the chosen files are listed
    below the field, each with a button to remove it. Without it, each choice replaces the last.
    """

    allow_multiple_selected = True

    class Media:
        js = ["inventory/multiple_files.js"]

    def build_attrs(self, *args, **kwargs):
        attrs = super().build_attrs(*args, **kwargs)
        attrs["data-multiple-files"] = ""
        attrs["data-remove-label"] = gettext("Remove %(name)s")
        attrs["data-remove-icon"] = escape(icon("x-lg"))  # escaped: safe markup would be put into the attribute as is
        return attrs


class IntervalInput(MultiWidget):
    """A number and its unit side by side (forms.IntervalField); the value is in days, shown in the largest unit that
    fits evenly (models.logbook.split_interval)."""

    template_name = "inventory/widgets/interval.html"

    def __init__(self, units, attrs=None):
        super().__init__([NumberInput(attrs={"min": 1, "inputmode": "numeric", "class": "form-control"}),
                          Select(choices=units, attrs={"class": "form-select"})], attrs)

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        # A class given to the whole (e.g. by django-bootstrap5) would reach both: the number is a field, the unit a select.
        number, unit = context["widget"]["subwidgets"]
        number["attrs"]["class"] = "form-control"
        unit["attrs"]["class"] = "form-select interval-unit"
        unit["attrs"]["aria-label"] = gettext("Unit")
        return context

    def id_for_label(self, id_):
        return f"{id_}_0" if id_ else id_

    def decompress(self, value):
        from .models.logbook import split_interval
        return list(split_interval(int(value))) if value else [None, 30]
