import json

from django import template
from django.conf import settings
from django.templatetags.static import static
from django.urls import reverse
from django.utils.html import format_html_join, json_script
from django.utils.translation import gettext as _

from inventory.change_log import stamp
from inventory.models import Location, Asset
from inventory.permissions import asset_move_denied, location_move_denied

from .. import permissions, styles
from ..levels import Tree
from ..models import BackgroundLayer, FloorPlan, LocationShape, AssetPosition
from ..positions import last_set

register = template.Library()

# The map's tools (map_scripts), each with what it needs before it.
TOOLS = {
    "measure": ["maps/map_measure.js"],
    "mark": ["maps/map_mark.js"],
    "edit": ["maps/map_shape_edit.js", "maps/map_edit.js"],
    "place": ["maps/map_shape_edit.js", "maps/map_place.js"],
    "align": ["maps/map_align.js"],
}


def map_files(tools="", geoman=False):
    """(stylesheets, scripts) of a map with these tools, in the order they must load: Leaflet, Geoman (for drawing
    areas; before the map is made, so that it gets its editing tools), the floor plans, the map, then the tools."""
    css = ["maps/vendor/leaflet/leaflet.css", *(["maps/vendor/leaflet-geoman/leaflet-geoman.css"] if geoman else []),
           "maps/maps.css"]
    js = ["maps/vendor/leaflet/leaflet.js", *(["maps/vendor/leaflet-geoman/leaflet-geoman.min.js"] if geoman else []),
          "maps/plan_overlay.js", "maps/map.js"]
    for tool in tools.split():
        js += [name for name in TOOLS[tool] if name not in js]
    return css, js


@register.simple_tag
def map_styles(geoman=False):
    """The stylesheets of a map (map_files)."""
    css, _js = map_files("", geoman)
    return format_html_join("\n", '<link rel="stylesheet" href="{}">', ((static(name),) for name in css))


@register.simple_tag
def map_scripts(tools="", geoman=False):
    """The scripts of a map with `tools` (TOOLS, separated by spaces, e.g. "measure mark edit"), in order."""
    _css, js = map_files(tools, geoman)
    return format_html_join("\n", '<script src="{}"></script>', ((static(name),) for name in js))


@register.simple_tag
def map_mini_files():
    """What the small map of the location window loads once it is shown (map_mini.js), as JSON: a map without tools."""
    css, js = map_files()
    return json.dumps([static(name) for name in css + js])


@register.filter
def new_item_position_denied(user):
    """Why the user may not mark where a new asset is (permissions.new_item_position_denied), or ""."""
    return permissions.new_item_position_denied(user) or ""


@register.filter
def map_placeable(obj):
    """Whether this location (by its type's map settings) or asset (always) is placed on the map at all."""
    if isinstance(obj, Asset):
        return True
    return permissions.placeable(obj)


@register.simple_tag
def map_config():
    """The background layers (admin: Background layers), start view and styles (styles.py) for the map scripts
    (map.js), as <script id="map-config">."""
    layers = [{"name": layer.name, "url": layer.url, "attribution": layer.attribution, "max_zoom": layer.max_zoom,
               "default": layer.is_default} for layer in BackgroundLayer.objects.filter(active=True)]
    return json_script({"layers": layers, "start": settings.MAPS_START, "none": _("No background"),
                        **styles.for_scripts()}, "map-config")


class _Index:
    """What is on the map, loaded once per request and only as far as asked: where locations are in the tree, and
    which locations and assets have a position (remembered; a list's rows ask for theirs at once, map_preload)."""

    def __init__(self):
        self.tree = Tree()
        self._shaped = {}  # location pk: whether it has a position
        self._positioned = {}  # asset pk: likewise
        self.places = {}  # (model, pk): map_place's answer

    @staticmethod
    def _ask(known, model, field, pks):
        missing = [pk for pk in dict.fromkeys(pks) if pk is not None and pk not in known]
        for start in range(0, len(missing), Tree.CHUNK):
            chunk = missing[start:start + Tree.CHUNK]
            found = set(model.objects.filter(**{f"{field}__in": chunk, "geometry__isnull": False})
                        .values_list(field, flat=True))
            known.update((pk, pk in found) for pk in chunk)

    def load(self, location_pks=(), asset_pks=()):
        """Finds out at once which of these locations (and those above them) and assets have a position."""
        self.tree.load(location_pks)
        self._ask(self._shaped, LocationShape, "location_id",
                  [node for pk in location_pks for node in self.tree.chain(pk)])
        self._ask(self._positioned, AssetPosition, "asset_id", asset_pks)

    def shaped(self, pk):
        """Whether the location has a position of its own."""
        self._ask(self._shaped, LocationShape, "location_id", [pk])
        return self._shaped[pk]

    def positioned(self, pk):
        """Whether the asset has a position of its own."""
        self._ask(self._positioned, AssetPosition, "asset_id", [pk])
        return self._positioned[pk]

    def located(self, pk):
        """Whether the location or one above it has a position."""
        return self.shown_by(pk) is not None

    def shown_by(self, pk):
        """The location shown for it on the map: itself, else the nearest one above it with a position."""
        chain = list(self.tree.chain(pk))
        self._ask(self._shaped, LocationShape, "location_id", chain)
        return next((node for node in chain if self._shaped[node]), None)

    def level_numbers(self):
        numbers = set(FloorPlan.objects.filter(active=True, corners__isnull=False).values_list("level", flat=True))
        shaped = LocationShape.objects.filter(geometry__isnull=False).values("location_id")
        self.tree.load(shaped)
        for pk in shaped.values_list("location_id", flat=True):
            number = self.tree.level_number(pk)
            if number is not None:
                numbers.add(number)
        return numbers


def _index(context):
    request = context.get("request")
    holder = request if request is not None else context
    index = getattr(holder, "_maps_index", None)
    if index is None:
        index = _Index()
        try:
            holder._maps_index = index
        except AttributeError:
            pass
    return index


def _focus(index, obj):
    """What the map shows for a location, asset or item (where it is first): (level number, feature id,
    location shown for it, or None for an asset's own position), or None if nothing of it is on the map."""

    def found(shown, feature, location):
        number = index.tree.level_number(shown)
        return (number, feature, location) if number is not None else None

    if hasattr(obj, "places") and hasattr(obj, "obj"):  # a result row (inventory/search/render.py Entry)
        obj = obj.obj if isinstance(obj.obj, (Location, Asset)) else [place.location.pk for place in obj.places]
    if isinstance(obj, Location):
        shown = index.shown_by(obj.pk)
        return found(shown, f"loc:{shown}", shown) if shown else None
    if isinstance(obj, Asset):
        if index.positioned(obj.pk):
            return found(obj.location_id, f"item:{obj.pk}", None)
        shown = index.shown_by(obj.location_id) if obj.location_id else None
        return found(shown, f"loc:{shown}", shown) if shown else None
    for location_pk in obj:  # the places of an item
        shown = index.shown_by(location_pk)
        if shown:
            return found(shown, f"loc:{shown}", shown)
    return None


@register.simple_tag(takes_context=True)
def map_focus_url(context, obj):
    """The map of the level, showing (highlighted, its popup open: ?p=…, map.js) a location, asset or item
    (where it is first) or the place it is in, or "" if nothing of it is on the map: links to the map only where there
    is something to show."""
    focus = _focus(_index(context), obj)
    return f"{reverse('maps:level', args=[focus[0]])}?p={focus[1]}" if focus else ""


@register.simple_tag(takes_context=True)
def map_preload(context, entries):
    """Loads where the locations of these result rows are in the tree at once, and what their maps show (map_slides),
    so that the rows need no query each. Renders the map scripts' settings once if a row has a map, else nothing."""
    pks = []
    for entry in entries:
        if isinstance(entry.obj, Location):
            pks.append(entry.obj.pk)
        elif isinstance(entry.obj, Asset):
            pks.append(entry.obj.location_id)
        pks += [place.location.pk for place in entry.places]
    if not pks:
        for entry in entries:
            entry.map_slides = []
        return ""
    index = _index(context)
    index.load(pks, [entry.obj.pk for entry in entries if isinstance(entry.obj, Asset)])
    _slides(index, entries, context["request"].user)
    # Before map.js reads them (map_mini.js loads it once a row's map is shown); once per page.
    if any(entry.map_slides for entry in entries) and not getattr(index, "config_shown", False):
        index.config_shown = True
        return map_config()
    return ""


def _slides(index, entries, user):
    """The maps of result rows after their photos (slots/result_slides.html), as entry.map_slides: one per level, with
    all of the row there highlighted (an asset or location, else the places of an item). Each slide: data_url
    and focus (feature ids, comma separated) for map_mini.js, url (the large map showing the same) and marks, one per
    thing shown: {target, around (the location highlighted instead, without a position of its own), stamp (when the
    position highlighted was set, inventory.change_log.stamp)}. A few queries for all rows."""
    for entry in entries:
        targets = [entry.obj] if isinstance(entry.obj, (Location, Asset)) else \
            [place.location for place in entry.places]
        slides = {}
        for target in targets:
            focus = _focus(index, target)
            if focus is None:
                continue
            number, feature, shown = focus
            slide = slides.setdefault(number, {"number": number, "features": [], "marks": []})
            if feature not in slide["features"]:
                slide["features"].append(feature)
            exact = shown is None or (isinstance(target, Location) and shown == target.pk)
            slide["marks"].append({"target": target, "feature": feature, "around": None if exact else shown})
        entry.map_slides = list(slides.values())
    marks = [mark for entry in entries for slide in entry.map_slides for mark in slide["marks"]]
    if not marks:
        return
    around = Location.objects.select_related("type").in_bulk({mark["around"] for mark in marks if mark["around"]})
    set_at = last_set({mark["feature"] for mark in marks})
    for mark in marks:
        mark["around"] = around.get(mark["around"])
        mark["stamp"] = stamp(set_at.get(mark["feature"]), user)
    for entry in entries:
        for slide in entry.map_slides:
            slide["focus"] = ",".join(slide["features"])
            slide["data_url"] = reverse("maps:level_data", args=[slide["number"]])
            slide["url"] = f"{reverse('maps:level', args=[slide['number']])}?p={slide['focus']}"


@register.simple_tag(takes_context=True)
def map_slides(context, entry):
    """The maps a result row shows after its photos (see _slides; loaded for the list by map_preload)."""
    if not hasattr(entry, "map_slides"):
        _index(context).tree.load([entry.obj.pk] if isinstance(entry.obj, Location) else
                                  [entry.obj.location_id] if isinstance(entry.obj, Asset) else
                                  [place.location.pk for place in entry.places])
        _slides(_index(context), [entry], context["request"].user)
    return entry.map_slides


@register.simple_tag(takes_context=True)
def map_level_shown(context, number):
    """Whether the level has a plan or a position on it."""
    return number in _index(context).level_numbers()


@register.simple_tag(takes_context=True)
def map_place(context, obj):
    """What the position in the grey box of a location or asset offers (place_inline.html): shown when there
    is something to show or the user may place it; the map when it or the place it is in has a position (has_own: its
    own); editing for whoever may place it, else disabled with the reason (not for guests); another level for whoever
    may also move it (move_url). Worked out once per request (a location page asks in three places)."""
    index = _index(context)
    key = (type(obj), obj.pk)
    if key not in index.places:
        index.places[key] = _place(context, index, context["request"].user, obj)
    return index.places[key]


def _place(context, index, user, obj):
    if isinstance(obj, Asset):
        denied = permissions.item_position_denied(user, obj)
        placeable = True
        has_own = index.positioned(obj.pk)
        move_url = "" if asset_move_denied(user, obj) else reverse("move_asset", args=[obj.pk])
    else:
        denied = permissions.shape_denied(user, obj)
        placeable = permissions.placeable(obj)
        has_own = index.shaped(obj.pk)
        move_url = "" if location_move_denied(user, obj) else reverse("location_move", args=[obj.pk])
    focus = _focus(index, obj)
    focus_url = map_focus_url(context, obj)
    # Without its own position: the location shown instead ("it is in …", highlighted).
    around = Location.objects.filter(pk=focus[2]).first() if focus and not has_own and focus[2] else None
    # When the position highlighted was set, and by whom as in the change log.
    set_at = last_set([focus[1]]).get(focus[1]) if focus else None
    editable = placeable and not denied
    # Assets: every shape (their item only gives the usual one).
    kinds = list(AssetPosition.Kind.values) if isinstance(obj, Asset) else \
        permissions.allowed_kinds(obj.type)
    return {"show": bool(focus_url or editable), "focus_url": focus_url, "has_map": bool(focus_url),
            # The map as on the large one with ?p= (map.js focus): the level and what it shows.
            "data_url": reverse("maps:level_data", args=[focus[0]]) if focus else "", "focus": focus[1] if focus else "",
            "around": around, "stamp": stamp(set_at, user),
            "has_own": has_own, "editable": editable, "kinds": kinds, "area": "area" in kinds,
            "move_url": move_url if editable else "",
            "edit_denied": denied if placeable and denied and user.is_authenticated else ""}


@register.simple_tag(takes_context=True)
def map_mini(context, location):
    """What the small map in the location window needs: the level's data and what to highlight (the location, else
    the nearest one above it with a position), or None if nothing of it is on the map."""
    from ..levels import effective_shape
    index = _index(context)
    if not index.located(location.pk):
        return None
    found = effective_shape(location)
    number = index.tree.level_number(location.pk)
    if found is None or number is None:
        return None
    _shape, source, exact = found
    return {"data_url": reverse("maps:level_data", args=[number]), "focus": f"loc:{source.pk}", "exact": exact,
            "source": source}
