import logging
import mimetypes
from collections import defaultdict
from pathlib import PurePath
from urllib.parse import urlencode

import extra_views
from dal import autocomplete
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import permission_required
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.forms import all_valid
from django.db.models import Case, Prefetch, Q, Value, When, prefetch_related_objects
from django.db.models.functions import Coalesce, Lower
from django.http import FileResponse, Http404, HttpResponseForbidden, HttpResponsePermanentRedirect, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone, translation
from django.utils.html import format_html, format_html_join
from django.utils.translation import gettext_lazy as _
from django.views import View
from django.views.generic import DetailView, RedirectView, TemplateView, UpdateView

from . import codes, forms, link_preview, location_display, logbook, models, search, trees
from .logbook_views import can_view as can_view_logbooks
from .location_lookup import resolve_location_reference
from .permissions import (
    QUICK_ITEM_PERMISSIONS, ASSET_CREATE_PERMISSIONS, ItemEditorPermissionMixin, location_deletion_denied,
    item_conversion_denied, item_conversion_denied_by_permission, location_edit_denied, location_purpose_denied,
    location_responsibility_denied, content_move_denied, location_move_denied, locations_move_here_denied,
)
from .models.asset import inherit_responsible_teams
from .stock_change_views import mark_last_stock
from .structure_overview import physical_order, structure_overview
from .label_ids import services
from .label_ids.lookup import annotate_label_code
from .label_ids.search import url_for_query
from .location_lookup import location_from_reference


logger = logging.getLogger(__name__)


def request_offset(request):
    """Where a list starts (?offset=, for further rows of it); 0 if not a number."""
    try:
        return max(0, int(request.GET.get("offset", 0)))
    except ValueError:
        return 0


def page_url(path, **params):
    """The path with these parameters, empty ones left out."""
    query = urlencode({key: value for key, value in params.items() if value not in (None, "")}, safe=",")
    return f"{path}?{query}" if query else path


def chosen_kinds(request, offered):
    """The kinds of hits chosen to show (?kinds=item,asset); none chosen means all, and so does all."""
    return normal_kinds({kind for kind in request.GET.get("kinds", "").split(",") if kind in offered}, offered)


def normal_kinds(chosen, offered):
    return chosen if chosen != set(offered) else set()


def kinds_param(chosen, offered):
    return ",".join(kind for kind in offered if kind in chosen)


def kind_filters(path, query, result, chosen, offered):
    """The summary of the hits by kind (results/kinds.html): how many of each, whether it is chosen, and the link
    that chooses it or not. With none chosen all are shown, so that a first click shows only that kind. Kinds
    without hits are left out unless chosen."""
    filters = []
    for kind in offered:
        count = result.counts.get(kind, 0)
        if not count and kind not in chosen:
            continue
        url = page_url(path, q=query, kinds=kinds_param(normal_kinds(chosen ^ {kind}, offered), offered))
        filters.append({"kind": kind, "icon": search.render.KINDS[kind][0], "chosen": kind in chosen, "url": url,
                        "text": search.render.count_text(kind, min(count, search.MAX_RESULTS),
                                                         more=count > search.MAX_RESULTS)})
    return filters


class SearchView(TemplateView):
    """The home page: one search over locations, categories, items and assets (docs/search.md). A scanned or typed
    code (label ID, label URL, a location's code, also a former one) leads to what it belongs to. ?offset= starts
    at a later page. With ?partial=1 only the results, for searching as you
    type (a code is offered as a link there instead) and, with an offset, only the further entries."""
    template_name = "inventory/search.html"

    def get(self, request, *args, **kwargs):
        query = request.GET.get("q", "").strip()
        partial = bool(request.GET.get("partial"))
        offset = request_offset(request)
        code_url = url_for_query(request, query) if not offset else None
        if code_url and not partial:
            return redirect(code_url)
        offered = list(search.KIND_ORDER)
        chosen = chosen_kinds(request, offered)
        result = search.search(query, offset, kinds=chosen or None)
        next_url = None
        if result.next_offset is not None:
            next_url = page_url(reverse("index"), q=query, kinds=kinds_param(chosen, offered),
                                offset=result.next_offset)
        context = self.get_context_data(query=query, code_url=code_url, words=result.words, offset=offset,
                                        entries=search.render.entries(result.hits), next_url=next_url,
                                        capped=result.capped, kinds=kinds_param(chosen, offered),
                                        kind_filters=kind_filters(reverse("index"), query, result, chosen, offered))
        if partial:
            template = "inventory/results/more.html" if offset else "inventory/search_results.html"
            return render(request, template, context)
        return self.render_to_response(context)


def filter_locations(qs, query):
    """Locations matching a search; a pasted or scanned label URL or label ID finds its location, too."""
    if not query:
        return qs
    matches = (Q(name__icontains=query) | Q(unique_identifier__icontains=query) |
               Q(purpose__icontains=query) | Q(description__icontains=query) |
               Q(former_codes__code__icontains=query))
    if (referenced := location_from_reference(query.strip())) is not None:
        matches |= Q(pk=referenced.pk)
    return qs.filter(matches).distinct()


class LocationResults:
    """Locations as suggestions: HTML for the frontend's fields (widgets.LocationSelect asks with ?html=1: title,
    name, code chip, and where it is), else text with the path (the admin's fields)."""

    def html(self):
        return bool(self.request.GET.get("html"))

    def get_results(self, context):
        # The paths above the suggestions, with their icons: in one query for the page of them.
        if self.html():
            self.above = location_display.paths(list(context["object_list"]))
        return super().get_results(context)

    def get_result_label(self, result):
        if self.html():
            return location_display.option_html(result, above=getattr(self, "above", {}).get(result.pk))
        return result.path_with_purpose

    def get_selected_result_label(self, result):
        return location_display.label_html(result) if self.html() else result.path_with_purpose


class LocationAutocomplete(LocationResults, autocomplete.Select2QuerySetView):
    def get_queryset(self):
        qs = models.Location.active.select_related("type", "parent_location__type")  # their icons

        # `self.q` is the search term from the user, provided by DAL.
        return filter_locations(qs, self.q)

class PrintableInventoryView(PermissionRequiredMixin, View):
    """Internal: lists everything stored at the selected locations."""

    permission_required = "inventory.print_inventory"

    def get(self, request):
        include_children = request.GET.get("include_children") == "1"
        query = request.GET.get("q", "").strip()
        if "locations" in request.GET:
            form = forms.PrintableInventoryForm(request.GET)
        elif query:
            # A search for locations: preselect them.
            form = forms.PrintableInventoryForm(initial={"locations": list(matching_locations(query).values_list("pk", flat=True))})
        else:
            form = forms.PrintableInventoryForm()
        context = {"form": form, "include_children": include_children, "query": query}
        if form.is_valid():
            selected_locations = list(form.cleaned_data["locations"].select_related("type"))  # their icons
            location_ids = {location.pk for location in selected_locations}
            if include_children:
                location_ids = models.Location.active_ids_within(location_ids)

            context.update(
                selected_locations=selected_locations,
                generated_at=timezone.now(),
                # The path above each location, with their icons: in one query (location_display.paths).
                paths=location_display.paths(models.Location.objects.filter(pk__in=location_ids)),
                entries=models.ItemLocation.objects.filter(location_id__in=location_ids, item__is_deleted=False)
                .select_related("location__type", "item", "item__measurement_unit")
                .prefetch_related("item__itemimage_set")
                .order_by("location__locatable_identifier", "item__name", "item_id"),
                assets=annotate_label_code(models.Asset.active.filter(location_id__in=location_ids))
                .select_related("location__type", "item")
                .order_by("location__locatable_identifier", "item__name", "pk"),
            )
        return render(request, "inventory/inventory_print.html", context)


# The lists of a location's page, by part: as result rows, with what each row shows beside and below it.
LOCATION_LISTS = {
    "items": ("item", "inventory/results/rows/stock.html", "inventory/results/rows/item_details.html"),
    "assets": ("asset", "inventory/results/rows/usage_level.html", "inventory/results/rows/notes.html"),
    "children": ("location", "", ""),
}
# How far below a location its items and assets reach (?depth=): all locations below it (the default, the checkbox
# "Include all sub-locations") or only right there (?depth=0).
LOCATION_DEPTHS = {"0": 0, "all": None}
# The first rows of each list on a location's page; more after a click on "Load more", then while scrolling. A search
# there loads while scrolling at once.
LOCATION_FIRST_ROWS = 10
ACTIVE_PLACE = search.render.ACTIVE_PLACE


class LocationLists:
    """The lists of a location's page (docs/locations.md) as result rows, a page at a time: its items (stock entries,
    by category), its assets and its sub-locations (one list per category of them). With ?depth=, the items and
    assets of the locations below it, too; with ?q=, what the search finds there (in its order, the
    sub-locations below it in one list). The page shows the first rows of each (LOCATION_FIRST_ROWS, then a row
    "Load more"; with ?q= a page of results), location_rows the next ones (?offset=), loaded while scrolling."""

    def __init__(self, request, location):
        self.request, self.location = request, location
        # The last value: the form sends depth=0 from a hidden field, then depth=all while the box is checked.
        self.depth_param = "0" if request.GET.get("depth") == "0" else "all"
        self.depth = LOCATION_DEPTHS[self.depth_param]
        self.query = request.GET.get("q", "").strip()
        self.words = self.query.split()[:search.MAX_WORDS]
        # Places within it are left out of an item's other places: the list shows them.
        self.scope = location.in_tree("location", self.depth) if self.depth != 0 else None

    def stock(self):
        """The stock entries of its items list, in its order: by category (those without one last), then by name.
        Its own quick-items not: the page lists them apart; those of the locations below it, yes."""
        return (models.ItemLocation.objects
                .filter(self.location.in_tree("location", self.depth), Q(amount__isnull=False) | ~Q(location=self.location),
                        item__is_deleted=False, **ACTIVE_PLACE)
                .select_related("item__measurement_unit", "item__category", "location__type")
                .order_by(Lower("item__category__full_name").asc(nulls_last=True), Lower(Coalesce("item__name", Value(""))),
                          "pk"))

    def assets(self):
        return (annotate_label_code(models.Asset.active.filter(self.location.in_tree("location", self.depth),
                                                                    **ACTIVE_PLACE)
                                    .select_related("item", "location")).order_by("item__name", "pk"))

    def children(self):
        return models.Location.active.filter(parent_location=self.location).select_related("type")

    def sub_locations(self):
        """The sub-locations its lists show, in their order (location_children_groups puts them in a list per kind):
        with ?q= those the search finds below it, the best first (with ?depth=0 those right below it); with ?depth=0
        those right below it as they are arranged (physical_order); else all below it in the order of the tree, each
        after its parent, siblings as they are arranged."""
        if self.query:
            result = search.search(self.query, 0, limit=search.MAX_RESULTS, location=self.location,
                                   depth=1 if self.depth == 0 else self.depth, kinds={"location"})
            pks = [hit.pk for hit in result.hits]
            found = models.Location.active.select_related("type").in_bulk(pks)
            return [found[pk] for pk in pks if pk in found]
        if self.depth == 0:
            return physical_order(self.location, self.children())
        children = defaultdict(list)
        for location in (models.Location.active.filter(self.location.in_tree("", None, itself=False))
                         .select_related("type")):
            children[location.parent_location_id].append(location)
        ordered = []

        def add(parent):
            for child in physical_order(parent, children[parent.pk]):
                ordered.append(child)
                add(child)
        add(self.location)
        return ordered

    def part(self, part, offset=0, objects=None):
        """(entries, the link to the next rows or None, how many there are in all, whether there are more than that)
        of one list; `objects`: a list of sub-locations, from the groups of them (location_children_groups)."""
        kind = LOCATION_LISTS[part.partition("-")[0]][0]
        if self.query and objects is None:
            return self.found(part, kind, offset)
        if objects is None:
            objects = self.stock() if kind == "item" else self.assets()
        size = search.PAGE if offset else LOCATION_FIRST_ROWS
        # One row more on both sides: the one before for its category, the one after for whether there are more.
        rows = list(objects[max(offset - 1, 0):offset + size + 1])
        previous = rows.pop(0) if offset and rows else None
        more = len(rows) > size
        rows = rows[:size]
        if kind == "item":
            entries = self.stock_entries(rows)
            search.render.group_by_category(entries, previous=previous.item.category if previous else False)
        else:
            entries = search.render.listed(kind, rows, here=self.location)
        count = len(objects) if isinstance(objects, list) else objects.count()
        return entries, self.next_url(part, offset + size) if more else None, count, False

    def found(self, part, kind, offset):
        """A page of what the search finds below it, of one kind; an item with its stock entries there."""
        result = search.search(self.query, offset, location=self.location, depth=self.depth, kinds={kind})
        if kind == "item":
            hits = {hit.pk: hit for hit in result.hits}
            order = {pk: position for position, pk in enumerate(hits)}
            rows = sorted(models.ItemLocation.objects.filter(self.location.in_tree("location", self.depth),
                                                             item__in=list(hits), **ACTIVE_PLACE)
                          .select_related("item__measurement_unit", "item__category", "location__type"),
                          key=lambda row: (order[row.item_id], row.location.locatable_identifier, row.pk))
            entries = self.stock_entries(rows, hits)
        else:
            entries = search.render.entries(result.hits, here=self.location)
        count = result.counts.get(kind, 0)
        more = count > search.MAX_RESULTS
        return (entries, self.next_url(part, result.next_offset) if result.next_offset else None,
                min(count, search.MAX_RESULTS), more)

    def stock_entries(self, rows, hits=None):
        """Result rows of stock entries: the item with its amount there and the stock button; a place below the
        location named in the row."""
        if self.request.user.has_perm("inventory.change_stock"):
            mark_last_stock(rows)
        entries = search.render.listed("item", [row.item for row in rows], here=self.location, scope=self.scope,
                                       hits=hits)
        for row, entry in zip(rows, entries):
            entry.row = row
            if row.location_id != self.location.pk:
                entry.at = row.location
        return entries

    def next_url(self, part, offset):
        """The link to a list's rows from `offset` on."""
        return page_url(reverse("location_rows", args=[self.location.pk, part]), q=self.query,
                        depth="" if self.depth_param == "all" else self.depth_param, offset=offset)


def location_children_groups(sub_locations):
    """[(part, category, title, sub-locations)]: one list per category of sub-locations (LocationLists.sub_locations,
    in its order), or one of them all."""
    groups = models.LocationType.group_by_category(sub_locations)
    if not any(category for category, _title, _children in groups):
        return [("children-all", None, "", list(sub_locations))]
    return [(f"children-{category or 'other'}", category, title, nodes) for category, title, nodes in groups]


def location_rows(request, pk, part):
    """Further rows of one of a location's lists (?offset=, with its ?depth= and ?q=), as its page shows them
    (LocationLists)."""
    location = get_object_or_404(models.Location.active, pk=pk)
    lists = LocationLists(request, location)
    name = part.partition("-")[0]
    if name not in LOCATION_LISTS:
        raise Http404
    objects = None
    if name == "children":
        objects = next((nodes for key, _category, _title, nodes in location_children_groups(lists.sub_locations())
                        if key == part), None)
        if objects is None:
            raise Http404
    entries, next_url, _count, _more = lists.part(part, request_offset(request), objects)
    _kind, aside, details = LOCATION_LISTS[name]
    return render(request, "inventory/results/more.html", {
        "entries": entries, "next_url": next_url, "here": location, "row_aside": aside, "row_details": details,
        "words": lists.words,
        "stock_change_form": forms.StockChangeForm() if request.user.has_perm("inventory.change_stock") else None})


class DetailLocationView(DetailView):
    model = models.Location

    queryset = models.Location.active.prefetch_related(
        Prefetch("children", queryset=models.Location.active.select_related("type")),
    )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["link_preview"] = link_preview.for_location(self.object)
        lists = context["lists"] = LocationLists(self.request, self.object)
        # The first rows end in a row "Load more" (results/next.html); a search loads while scrolling at once.
        context["load_more_button"] = not lists.query
        context["words"] = lists.words
        # Its quick-items, edited in place: only those right here, and not while searching.
        context["quick_entries"] = [] if lists.query else list(
            models.ItemLocation.objects.filter(location=self.object, amount__isnull=True, item__is_deleted=False)
            .select_related("item__measurement_unit", "item__category").prefetch_related("item__itemimage_set")
            .order_by("pk"))
        # Each quick-item may become an asset ("Make it a serialized item"), while it has no other place.
        prefetch_related_objects([entry.item for entry in context["quick_entries"]],
                                 Prefetch("itemlocation_set", queryset=models.ItemLocation.objects.select_related("location")))
        for entry in context["quick_entries"]:
            entry.serialize_denied = item_conversion_denied(self.request.user, entry.item)
        context["quick_serialize_denied"] = item_conversion_denied_by_permission(self.request.user)
        context["can_manage_quick_items"] = self.request.user.has_perms(QUICK_ITEM_PERMISSIONS)
        context["dissolve_denied"] = location_deletion_denied(self.request.user, self.object)
        context["move_denied"] = location_move_denied(self.request.user, self.object)
        context["move_here_denied"] = locations_move_here_denied(self.request.user, self.object)
        context["content_move_denied"] = content_move_denied(self.request.user)
        # What is done most with it stays among the actions on narrow screens (actions.js): a box is moved, a shelf
        # filled.
        Category = models.LocationType.Category
        context["move_is_primary"] = self.object.type.category == Category.CONTAINER
        context["move_here_is_primary"] = self.object.type.category == Category.STORAGE_UNIT
        context["edit_denied"] = location_edit_denied(self.request.user, self.object)
        context["purpose_denied"] = location_purpose_denied(self.request.user, self.object)
        # Who is responsible, in a dialog (location_responsibility_editor.html): by its category.
        context["responsibility_denied"] = location_responsibility_denied(self.request.user, self.object)
        if not self.object.sublocations_denied():
            context["numbering_types"] = [kind.name for kind, _source in self.object.numbering_types()]
            context["container_types"] = [kind.name for kind in self.object.container_types()]
        # One panel per category of sub-locations (LocationLists.sub_locations: all below it, those right below it, or
        # those the search finds), also while searching; without any category a single one, as before. Where storage
        # units or containers can be added, their panel (with its + shortcut) shows even while empty, but only to
        # logged-in users, who see the shortcut at least disabled.
        sub_locations = lists.sub_locations()
        groups = models.LocationType.group_by_category(sub_locations)
        if self.request.user.is_authenticated and not lists.query:
            for category, addable, before in ((Category.STORAGE_UNIT, "numbering_types", {Category.SPACE}),
                                              (Category.CONTAINER, "container_types", {Category.SPACE, Category.STORAGE_UNIT})):
                if context.get(addable) and category not in [group[0] for group in groups]:
                    groups.insert(sum(group[0] in before for group in groups),
                                  (category, models.LocationType.CATEGORY_PLURALS[category], []))
        # The first rows of each list (results/entries.html), further ones while scrolling (location_rows).
        context["child_groups"] = [
            {"category": category, "anchor": f"location-children-{(category or 'other').replace('_', '-')}",
             "title": title, "children": children,
             **dict(zip(("entries", "next_url", "count", "more"), lists.part(
                 f"children-{category or 'other'}", objects=children)))}
            for category, title, children in groups
        ] if any(category for category, _title, _children in groups) else None
        if context["child_groups"] is None:
            context["child_entries"], context["child_next_url"], context["child_count"], context["child_more"] = \
                lists.part("children-all", objects=sub_locations)
        context["can_add_quick_photos"] = self.request.user.has_perms((*QUICK_ITEM_PERMISSIONS, "inventory.add_itemimage"))
        if self.request.user.has_perm("inventory.change_stock"):
            context["stock_change_form"] = forms.StockChangeForm()
        # An item with its amount there, its places in the list left out.
        context["item_entries"], context["items_next_url"], context["detailed_count"], context["items_more"] = \
            lists.part("items")
        # Quick-items are listed with the items and counted with them.
        context["items_count"] = context["detailed_count"] + len(context["quick_entries"])
        context["asset_entries"], context["asset_next_url"], context["asset_count"], context["asset_more"] = \
            lists.part("assets")
        if not context["edit_denied"]:
            context.setdefault("overview_form", forms.LocationOverviewForm(instance=self.object))
            context.setdefault("description_form", forms.LocationDescriptionForm(instance=self.object))
            context.setdefault("dimensions_form", forms.LocationDimensionsForm(instance=self.object))
        if not context["purpose_denied"]:
            context.setdefault("purpose_form", forms.LocationPurposeForm(instance=self.object))
        if not context["responsibility_denied"]:
            context.setdefault("responsibility_form", forms.LocationResponsibilityForm(instance=self.object))
        if not context["move_denied"]:
            context["move_form"] = forms.LocationMoveForm(instance=self.object, initial={"id": self.object.pk})
        if not context["move_here_denied"]:
            context["move_here_form"] = forms.LocationsMoveHereForm(dialog=True)
        return context

    def get(self, request, *args, **kwargs):
        """/location/<code> (docs/locations.md): the page under its code as it is written; another spelling of it or
        a former code goes on to it (a former one with a notice), a reserved container to its activation, a deleted
        location to a page saying so."""
        code = kwargs["code"]
        self.object = self.get_queryset().filter(unique_identifier=code).first()
        if self.object is None:
            found = codes.locations_by_code(code)
            if len(found) == 1:
                location = found[0]
                if location.unique_identifier.upper() != code.upper():
                    former_code_notice(request, code, location)
                return permanent_redirect(request, location.get_absolute_url())
            if (reserved := codes.reserved_by_code(code)) is not None:
                return redirect("container_activate", pk=reserved.pk)
            return location_gone(request, code)
        context = self.get_context_data(object=self.object)
        if request.GET.get("partial"):
            # Only its lists, for searching as you type and choosing the depth (live_search.js).
            return render(request, "inventory/location_contents.html", {**context, "partial": True})
        return self.render_to_response(context)


def permanent_redirect(request, url):
    """A 301 to url, keeping the query (e.g. ?loc= of an item label)."""
    query = request.META.get("QUERY_STRING", "")
    return HttpResponsePermanentRedirect(f"{url}?{query}" if query else url)


def former_code_notice(request, code, location):
    """The notice that a link names a former code of the location: its label may need printing anew."""
    messages.info(request, format_html(
        _("This link names the former code {old}; the location's code is now {new}. A label with the former code "
          "should be printed anew."), old=code, new=location.unique_identifier))


def location_gone(request, code, location=None):
    """404: no location here, saying what is known: deleted (still archived, or for good with its date), or never
    there."""
    location = location or models.Location.objects.filter(
        is_deleted=True, unique_identifier__iexact=code).select_related("parent_location").first()
    former = None
    if location is None:
        former = models.LocationFormerCode.objects.filter(code__iexact=code).select_related(
            "location__parent_location").first()
        if former and former.location:  # a former code of an archived location
            location, former = (former.location, None) if former.location.is_deleted else (None, None)
    parent = location.parent_location if location else None
    # Its date is when it was deleted only if deleting made the entry (block_code_of_deleted_location notes so, in
    # the language of then); an older former code of it was kept when its code changed.
    deleted_on = None
    if former is not None:
        notes = set()
        for language, _name in settings.LANGUAGES:
            with translation.override(language):
                notes.add(translation.gettext("deleted"))
        deleted_on = former.created_at if former.note in notes else None
    return render(request, "inventory/location_gone.html", {
        "code": location.unique_identifier if location else (former.code if former else code),
        "location": location, "former": former, "deleted_on": deleted_on,
        "parent": parent if parent and not parent.is_deleted and not parent.is_reserved else None,
    }, status=404)


def legacy_location(request, pk, code=None):
    """/loc/<pk>/<code>: the address in the QR code of every label printed before /location/<code>. It goes on to
    the location by its number, which never changes; the code only tells whether the label is outdated. /loc/<pk>
    without a code goes on alike."""
    location = models.Location.objects.filter(pk=pk).first()
    if location is None:
        if code is None:
            raise Http404
        return location_gone(request, code)
    if location.is_deleted:
        return location_gone(request, location.unique_identifier, location)
    if location.is_reserved:
        return redirect("container_activate", pk=pk)
    if code is not None and location.unique_identifier.upper() != code.upper():
        former_code_notice(request, code, location)
    return permanent_redirect(request, location.get_absolute_url())


class LegacyRedirectView(RedirectView):
    """An earlier address under /loc/ (bookmarks): for good to the new one, with the query."""
    permanent = True
    query_string = True

class LocationMoveView(PermissionRequiredMixin, UpdateView):
    permission_required = "inventory.change_location"
    template_name = 'inventory/location_move.html'
    form_class = forms.LocationMoveForm
    model = models.Location
    queryset = models.Location.active.all()

    def get(self, request, *args, **kwargs):
        if denied := location_move_denied(request.user, self.get_object()):
            return HttpResponseForbidden(denied)
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        if denied := location_move_denied(request.user, self.get_object()):
            return HttpResponseForbidden(denied)
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        # What optional apps added to the dialog (e.g. a position on the map) goes with the move (signals.moved).
        form.instance.move_context = self.request.POST
        return super().form_valid(form)

class LocationsMoveHereView(PermissionRequiredMixin, View):
    permission_required = "inventory.change_location"

    def get_parent(self, pk):
        parent = get_object_or_404(models.Location.active.select_related("type"), pk=pk)
        if denied := locations_move_here_denied(self.request.user, parent):
            raise PermissionDenied(denied)
        return parent

    def get(self, request, pk):
        parent = self.get_parent(pk)
        form = forms.LocationsMoveHereForm(initial={"identifiers": request.GET.get("identifiers", "")})
        return render(request, "inventory/locations_move_here.html", {"object": parent, "form": form})

    def post(self, request, pk):
        parent = self.get_parent(pk)
        form = forms.LocationsMoveHereForm(request.POST)
        if not form.is_valid():
            return render(request, "inventory/locations_move_here.html", {"object": parent, "form": form})

        pending, failures, seen = [], [], set()
        # Resolve the entire batch before moving anything changes identifiers.
        for value in form.cleaned_data["identifiers"]:
            try:
                location = resolve_location_reference(value)
            except ValidationError as error:
                failures.append((value, " ".join(error.messages)))
            else:
                if location.pk not in seen:
                    pending.append((value, location.pk))
                    seen.add(location.pk)

        successes = 0
        for value, location_pk in pending:
            try:
                with transaction.atomic():
                    location = models.Location.active.select_for_update().get(pk=location_pk)
                    if denied := location_move_denied(request.user, location):
                        raise ValidationError(denied)
                    location.parent_location = parent
                    # Computed identifiers are refreshed by save(), including descendants.
                    location.full_clean(exclude=[
                        "unique_identifier", "locatable_identifier", "descriptive_identifier",
                    ])
                    location.save()
            except ValidationError as error:
                failures.append((value, " ".join(error.messages)))
            except models.Location.DoesNotExist:
                failures.append((value, _("Location not found.")))
            except IntegrityError:
                failures.append((value, _("Moving would create conflicting location identifiers.")))
            else:
                successes += 1

        summary = _("Locations moved: %(successes)d. Errors: %(errors)d.") % {
            "successes": successes, "errors": len(failures),
        }
        if failures:
            move_url = reverse("locations_move_here", kwargs={"pk": parent.pk})

            def retry_url(values):
                return move_url + "?" + urlencode({"identifiers": "\n".join(values)})

            failed_entries = format_html_join(
                "", '<li><a href="{}">{}</a>: {}</li>',
                ((retry_url([value]), value, reason) for value, reason in failures),
            )
            messages.warning(request, format_html(
                '{}<ul class="mb-2">{}</ul><a href="{}">{}</a>',
                summary, failed_entries, retry_url([value for value, _reason in failures]),
                _("Edit and retry failed entries"),
            ))
        else:
            messages.success(request, summary)
        return redirect(parent)


class DocumentView(View):
    """Serves an attached file; internal documents need inventory.view_internal_details."""

    model = None
    # Shown in the browser; anything else, e.g. HTML or SVG, is downloaded so it cannot run here.
    INLINE_TYPES = {"application/pdf", "image/png", "image/jpeg", "image/gif", "image/webp", "text/plain"}

    def get(self, request, pk):
        document = get_object_or_404(self.model, pk=pk)
        if document.internal and not request.user.has_perm(forms.INTERNAL_DETAILS_PERMISSION):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            raise PermissionDenied
        try:
            handle = document.file.open("rb")
        except FileNotFoundError:
            raise Http404
        name = PurePath(document.file.name).name
        content_type, _encoding = mimetypes.guess_type(name)
        response = FileResponse(handle, filename=name, as_attachment=content_type not in self.INLINE_TYPES)
        response["Content-Security-Policy"] = "sandbox"
        response["Cache-Control"] = "private, no-store" if document.internal else "public, max-age=3600"
        return response


class ItemDocumentView(DocumentView):
    model = models.ItemFile


class LogbookDocumentView(DocumentView):
    """Logbooks are not public (logbook_views.can_view), their files neither."""
    model = models.LogbookFile

    def get(self, request, pk):
        if not can_view_logbooks(request.user):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            raise PermissionDenied
        return super().get(request, pk)


class DetailItemView(DetailView):
    model = models.Item
    queryset = models.Item.active.prefetch_related(Prefetch(
        "itemlocation_set", queryset=models.ItemLocation.objects.filter(location__is_deleted=False).select_related(
            "location__type", "location__parent_location"),
    ))

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["link_preview"] = link_preview.for_item(self.object)
        # The item page shows what applies to the item in general.
        context["files"] = self.object.itemfile_set.filter(asset__isnull=True)
        if self.object.is_serialized:
            context["assets"] = list(annotate_label_code(
                self.object.assets(manager="active").select_related("location", "responsible_team__group")
            ).order_by("location__locatable_identifier", "pk"))
            inherit_responsible_teams(context["assets"])
            context["disposed_count"] = self.object.assets.filter(disposed_at__isnull=False).count()
            # What their logbooks say is to be done (logbook_panel.html on their pages; a mark on each row), for
            # those who may see logbooks.
            if can_view_logbooks(self.request.user):
                statuses = logbook.statuses(context["assets"])
                for asset in context["assets"]:
                    asset.logbook_status = statuses[asset.pk]
                context["logbook_attention"] = sum(status.needs_attention for status in statuses.values())
            # As result rows (results/entries.html); the item's own photos are on this page already.
            context["asset_entries"] = search.render.listed("asset", context["assets"], item_photos=False)
            return context
        context["entries"] = list(self.object.itemlocation_set.all())
        if self.request.user.is_authenticated:
            context["serialize_denied"] = item_conversion_denied(self.request.user, self.object)
        if self.request.user.has_perm("inventory.change_stock"):
            mark_last_stock(context["entries"])
            context["stock_change_form"] = forms.StockChangeForm()
        # Its places as result rows, with the amount there and the stock button.
        context["location_entries"] = search.render.listed("location", [entry.location for entry in context["entries"]])
        for row, entry in zip(context["entries"], context["location_entries"]):
            entry.row = row
        # Item labels lead here with ?loc=<location>: that location comes first and is marked.
        take = [entry for entry in context["entries"] if not entry.is_quick_item]
        location = self.request.GET.get("loc", "")
        current = next((entry for entry in take if str(entry.location_id) == location), None)
        if current is not None:
            take.remove(current)
            take.insert(0, current)
            context["take_location"] = current.location
            for entry in context["location_entries"]:
                if entry.row is current:
                    entry.current = "location"
        context["take_entries"] = take
        # The stock change dialog of "Take out" and "Add stock" offers the item's locations (stock_change.js).
        next_url = self.request.get_full_path()
        context["take_choices"] = [{
            "url": f"{reverse('stock_change', args=[entry.pk])}?{urlencode({'next': next_url})}",
            "item": str(entry.item), "itemIcon": location_display.item_icon(entry.item),
            "location": entry.location.unique_identifier, "locationTitle": entry.location.title,
            "locationIcon": location_display.icon_name(entry.location),
            "label": entry.location.title_with_code, "amount": "" if entry.amount is None else str(entry.amount),
            "kind": entry.amount_kind, "amountText": entry.amount_text, "unit": entry.item.measurement_unit.short,
            "price": "" if entry.item.sale_price is None else str(entry.item.sale_price),
            "lastStock": "true" if getattr(entry, "is_last_stock", False) else "false",
        } for entry in take]
        return context


class CategoryView(DetailView):
    """A category with all its items (docs/trees.md): those right in it first, then those of its subcategories,
    under a heading for each, more while scrolling. ?q= searches within it: its items, their assets and the
    categories below it. ?partial=1 only the results, for searching as you type (live_search.js), with ?offset= only
    further rows (results.js)."""
    model = models.Category
    template_name = "inventory/category_detail.html"
    PAGE = search.PAGE

    def get(self, request, *args, **kwargs):
        self.object = category = self.get_object()
        query = request.GET.get("q", "").strip()
        offset = request_offset(request)
        words, capped, filters = [], False, []
        offered = ["category", "item", "asset"]  # no locations in a category
        chosen = chosen_kinds(request, offered)
        collapsible = False
        if query:
            result = search.search(query, offset, category=category, kinds=chosen or None)
            entries, next_offset = search.render.entries(result.hits), result.next_offset
            words, capped = result.words, result.capped
            filters = kind_filters(category.get_absolute_url(), query, result, chosen, offered)
        else:
            entries, next_offset = self.listing(category, offset, continued=bool(request.GET.get("partial")))
            collapsible = True  # its subcategories' items fold away (results.js)
        next_url = page_url(category.get_absolute_url(), q=query, kinds=kinds_param(chosen, offered) if query else "",
                            offset=next_offset) if next_offset else None
        context = self.get_context_data(
            query=query, words=words, entries=entries, next_url=next_url, capped=capped,
            kinds=kinds_param(chosen, offered), kind_filters=filters, link_preview=link_preview.for_category(category),
            collapsible_groups=collapsible,
            subcategories=models.Category.objects.filter(parent_category=category))
        if request.GET.get("partial"):
            template = "inventory/results/more.html" if offset else "inventory/category_results.html"
            return render(request, template, context)
        return self.render_to_response(context)

    def listing(self, category, offset, continued=False):
        """A page of its items as result rows, a heading where the category changes (its own items under its name,
        which does not stay at the top: the breadcrumbs show it there; those of a subcategory under its path from
        this one, which does), and where the next page
        starts (None at the end). Rows continuing the list on the page (results.js) get a heading at first only if
        the item before them is of another category; a page of its own always starts with one."""
        items = list(models.Item.active.filter(category.in_tree())
                     .annotate(nested=Case(When(category=category, then=Value(0)), default=Value(1)))
                     .select_related("category")
                     .order_by("nested", "category__full_name", Lower(Coalesce("name", Value(""))), "pk")
                     [max(offset - 1, 0):offset + self.PAGE + 1])
        previous = items.pop(0) if offset and items else None
        if not continued:
            previous = None
        more = len(items) > self.PAGE
        items = items[:self.PAGE]
        entries = search.render.listed("item", items)
        for item, entry in zip(items, entries):
            entry.category = None  # the headings name it
            entry.group_key = str(item.category_id)
            if previous is None or item.category_id != previous.category_id:
                if item.category_id != category.pk:
                    path = item.category.full_name[len(category.full_name) + 1:].replace("/", " › ")
                    entry.group = (path, item.category.get_absolute_url())
                else:
                    entry.group, entry.group_sticky = (category.name, ""), False
            previous = item
        return entries, offset + self.PAGE if more else None


def category_json(request, pk):
    c = models.Category.objects.get(pk=pk)
    return JsonResponse({
        'name': c.name,
        'full_name': c.full_name,
        'description': c.description,
        'parent_category': c.parent_category.pk if c.parent_category else None,
    })

class ItemKindMixin:
    """Bulk items and serialized items have their own form and inlines."""

    INLINES = {
        # Photos and files together, then where the item is.
        models.Item.Kind.BULK: [forms.ItemImageInline, forms.ItemFileInline, forms.ItemLocationInline],
        models.Item.Kind.SERIALIZED: [forms.ItemImageInline, forms.ItemFileInline],
    }

    def get_kind(self):
        return self.object.kind

    def get_form_class(self):
        return forms.ITEM_FORMS[self.get_kind()]

    def get_inlines(self):
        return self.INLINES[self.get_kind()]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs, kind=self.get_kind())
        # Scripts and styles of the form and all sections, each included once.
        context["page_media"] = sum((inline.media for inline in context.get("inlines", [])), context["form"].media)
        return context


class CreateItemView(ItemEditorPermissionMixin, ItemKindMixin, extra_views.CreateWithInlinesView):
    permission_required = "inventory.add_item"
    model = models.Item
    template_name = "inventory/item_formset.html"
    extra_context = {"title": _("Create Item")}
    # A new item comes with its first stock entry or its first asset. Both are on
    # the page so switching the kind keeps what was entered; only the chosen one is saved.
    KIND_INLINES = {
        models.Item.Kind.BULK: forms.ItemLocationInline,
        models.Item.Kind.SERIALIZED: forms.FirstAssetInline,
    }
    INLINES = dict.fromkeys(models.Item.Kind.values, [forms.ItemImageInline, forms.ItemFileInline, *KIND_INLINES.values()])

    def get_kind(self):
        # The choice in the form, else the one the page was opened with.
        kind = self.request.POST.get("kind") or self.request.GET.get("kind")
        if kind == "unique":  # links from before the kind was renamed
            kind = models.Item.Kind.SERIALIZED
        return kind if kind in models.Item.Kind.values else models.Item.Kind.BULK

    def allow_unique(self):
        return self.request.user.has_perms(ASSET_CREATE_PERMISSIONS)

    def get_permission_required(self):
        if self.request.method == "POST" and self.get_kind() == models.Item.Kind.SERIALIZED:
            return (self.permission_required, *ASSET_CREATE_PERMISSIONS)
        return (self.permission_required,)

    def get_form_class(self):
        return forms.NewItemForm

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), "allow_unique": self.allow_unique()}

    def get_initial(self):
        kind = self.get_kind() if self.allow_unique() else models.Item.Kind.BULK
        return {**super().get_initial(), "kind": kind}

    def post(self, request, *args, **kwargs):
        try:
            return self.process(request)
        except services.LabelIdError as error:
            # Someone claimed the label in the meantime; nothing was saved.
            messages.error(request, str(error))
            return redirect(request.get_full_path())

    def process(self, request):
        """Like extra_views' post, but only the chosen kind's part is validated and saved."""
        self.object = None
        form = self.get_form(self.get_form_class())
        form_validated = form.is_valid()
        if form_validated:
            self.object = form.save(commit=False)
        inlines = self.construct_inlines()
        other = self.KIND_INLINES[models.Item.Kind.SERIALIZED if self.get_kind() == models.Item.Kind.BULK else models.Item.Kind.BULK]
        chosen = [formset for formset in inlines if formset.model is not other.model]
        if form_validated and all_valid(chosen):
            return self.forms_valid(form, chosen)
        self.object = None
        return self.forms_invalid(form, inlines)

    @transaction.atomic
    def forms_valid(self, form, inlines):
        response = super().forms_valid(form, inlines)
        # The first asset and its ID are saved together with the item, or nothing is.
        for formset in inlines:
            if formset.model is models.Asset:
                for unique_form in formset.forms:
                    code = unique_form.cleaned_data.get("label_code")
                    if code:
                        services.claim(code, unique_form.instance, self.request.user)
                    else:
                        services.generate_and_claim(unique_form.instance, self.request.user)
                    unique_form.start_inspection_duty_if_wanted(unique_form.instance, self.request.user)
        # extra_views chose the redirect before the inlines were saved.
        return redirect(self.get_success_url()) if self.object.is_serialized else response

    def get_success_url(self):
        if self.object.is_serialized:
            # The first asset's page shows the label to print.
            first = self.object.assets.order_by("pk").first()
            return first.get_absolute_url() if first else self.object.get_absolute_url()
        # Back to the location the item was added from, else to the new item.
        location = self._get_location()
        return (location or self.object).get_absolute_url()

    def _get_location(self):
        if "location_id" in self.request.GET:
            location_id = self.request.GET.get("location_id")
            try:
                location_id = int(location_id)
                return models.Location.active.get(pk=location_id)
            except (ValueError, models.Location.DoesNotExist):
                pass
        return None

    def get_context_data(self, **kwargs):
        ctxt = super().get_context_data(**kwargs)
        location = self._get_location()
        if location is not None:
            ctxt['location'] = location
        return ctxt

    def construct_inlines(self):
        location = self._get_location()
        if location is not None:
            self.kwargs["initial"] = [{"location": location}]
        return super().construct_inlines()


class UpdateItemView(ItemEditorPermissionMixin, ItemKindMixin, extra_views.UpdateWithInlinesView):
    permission_required = "inventory.change_item"
    model = models.Item
    queryset = models.Item.active.all()
    template_name = "inventory/item_formset.html"
    extra_context = {"title": _("Update Item")}

    def get_success_url(self):
        return self.object.get_absolute_url()


def matching_locations(query):
    """Locations matching every word of a query in a code, name, path, purpose, description or former code
    (the printable inventory's ?q=)."""
    fields = ("unique_identifier", "name", "descriptive_identifier", "purpose", "description",
              "former_codes__code")
    locations = models.Location.active.all()
    for word in query.split():
        condition = Q()
        for name in fields:
            condition |= Q(**{f"{name}__icontains": word})
        locations = locations.filter(condition)
    return locations.distinct()


class LocationInfoView(DetailView):
    """A location in brief, for the window links to locations open (location_info.js): its path, title and code,
    overview photo and description, and the way to its page."""
    queryset = models.Location.active.select_related("type", "parent_location")
    template_name = "inventory/location_info.html"


class TreeView(TemplateView):
    """A tree to browse (docs/trees.md). A search typed into an old link (?q=) goes to the search."""

    def get(self, request, *args, **kwargs):
        query = request.GET.get("q", "").strip()
        if query:
            return redirect(f"{reverse('index')}?{urlencode({'q': query})}")
        return super().get(request, *args, **kwargs)


class ItemTreeView(TreeView):
    """/item/: the items by category, those without one at the end."""
    template_name = "inventory/item_tree.html"

    def get_context_data(self, **kwargs):
        sprite, tree = trees.item_tree()
        return super().get_context_data(sprite=sprite, tree=tree, **kwargs)


def item_tree_rows(request):
    """The items right in a category (?category=<pk>, or "none" for those without one) as result rows, for the item
    tree once that category is opened (tree.js), 50 at a time; ?offset= the next ones (results.js)."""
    key = request.GET.get("category", "")
    items = models.Item.active.all()
    if key == "none":
        items = items.filter(category__isnull=True)
    elif key.isdigit():
        items = items.filter(category_id=key)
    else:
        raise Http404
    offset = request_offset(request)
    page = list(items.order_by(Lower(Coalesce("name", Value(""))), "pk")[offset:offset + search.PAGE + 1])
    entries = search.render.listed("item", page[:search.PAGE])
    for entry in entries:
        entry.category = None  # the tree names it
    more = len(page) > search.PAGE
    next_url = page_url(reverse("item_tree_rows"), category=key, offset=offset + search.PAGE) if more else None
    template = "inventory/results/more.html" if offset else "inventory/results/list.html"
    return render(request, template, {"entries": entries, "next_url": next_url})


class LocationTreeView(TreeView):
    """/location/: all locations as a tree, the top level open."""
    template_name = "inventory/location_tree.html"

    def get_context_data(self, **kwargs):
        sprite, tree = trees.location_tree()
        return super().get_context_data(sprite=sprite, tree=tree, **kwargs)


class StructureOverviewView(TemplateView):
    """Levels and axes: the building structure on one page, from the inventory (docs/location-structure.md)."""
    template_name = "inventory/structure_overview.html"

    def get_context_data(self, **kwargs):
        return super().get_context_data(overview=structure_overview(), **kwargs)


class ParentLocationAutocompleteView(LocationResults, autocomplete.Select2QuerySetView):
    def get_queryset(self):
        queryset = models.Location.active.filter(models.Location.HOLDS_SUBLOCATIONS).select_related(
            "type", "parent_location__type")  # their icons
        try:
            moved = models.Location.objects.select_related("type").get(pk=int(self.forwarded.get("id")))
        except (TypeError, ValueError, models.Location.DoesNotExist):
            moved = None
        # Shelves and cabinets go into a level, room or area, or onto a pallet (Location.clean).
        if moved is not None and moved.type.area_numbering:
            queryset = queryset.filter(models.LocationType.holding_storage_units())
        return filter_locations(queryset, self.q)

    def get_results(self, context):
        try:
            self_id = int(self.forwarded.get('id'))
        except (TypeError, ValueError):
            return super().get_results(context)
        if self_id == 0:
            return super().get_results(context)
        sorted_out = {self_id}
        while True:
            old_count = len(sorted_out)
            sorted_out.update(
                location.pk for location in context['object_list']
                if location.parent_location_id in sorted_out
            )
            if len(sorted_out) == old_count:
                break
        context['object_list'] = [x for x in context['object_list'] if x.pk not in sorted_out]
        return super().get_results(context)
