"""Setting and clearing positions, with what moves along and the change log.

When something moves on the map, what is on or in it moves along (the boxes on a pallet). When it gets
another parent without a new position, its position and those of the things on or in it are cleared, so they
show the area of the new parent until someone places them. Building parts are left alone when they get another
parent: that is restructuring, and their areas stay where the building is.
"""
import math

from django.contrib import messages
from django.contrib.gis.geos import GEOSException, GEOSGeometry
from django.db import transaction
from django.db.models import Q
from django.utils import formats
from django.utils.translation import gettext as _

from inventory import change_log
from inventory.actor import current_actor, current_request
from inventory.models import ChangeLog

from . import geo, permissions
from .levels import Tree
from .models import LocationShape, Shape, AssetPosition

FIELD = "map_position"


class PlacementError(ValueError):
    pass


def describe(shape):
    """The position as people read it in the change log ("" for none)."""
    if shape is None or shape.geometry is None:
        return ""
    if shape.kind == LocationShape.Kind.AREA:
        # Rounded: number_format cuts the digits off (5.998 would be 5.9).
        return _("area of %(area)s m²") % {"area": formats.number_format(round(geo.area_m2(shape.geometry), 1), 1)}
    lon, lat = geo.anchor(shape.geometry).coords
    where = f"{lat:.6f}, {lon:.6f}"
    if shape.kind == LocationShape.Kind.RECTANGLE:
        size = shape.size_cm()
        return _("rectangle %(width)s × %(depth)s cm, turned %(rotation)s°, at %(where)s") % {
            "width": size[0] if size else "?", "depth": size[1] if size else "?",
            "rotation": formats.number_format(round(shape.rotation) % 360, 0), "where": where}
    return _("point at %(where)s") % {"where": where}


def _log(subject, before, after, *, entry=None, **links):
    """The change in the entry of the same save (e.g. the move), else in an entry of its own: only that it changed
    (inventory.change_log.SUMMARY_FIELDS); before and after (describe) only tell whether it did."""
    if before == after:
        return
    change = {"field": FIELD, "before": "", "after": "", "internal": False}
    if entry is not None:
        entry.changes = [*entry.changes, change]
        entry.save(update_fields=["changes"])
    else:
        change_log.record(ChangeLog.Action.CHANGED, subject, changes=[change], **links)


def last_set(features):
    """The latest change log entry that changed each of these positions (feature ids as on the map: loc:<pk>,
    item:<pk>): {feature id: entry}, without those set before the log began."""
    def changed(entry):
        return any(change.get("field") == FIELD for change in entry.changes)

    # Narrowed down on every database (JSON containment is not on SQLite); `changed` makes sure.
    condition = Q(changes__icontains=f'"{FIELD}"')
    pks = {"loc": set(), "item": set()}
    for feature in features:
        kind, pk = feature.split(":")
        pks[kind].add(int(pk))
    return {**{f"loc:{pk}": entry for pk, entry in
               change_log.latest("location", pks["loc"], condition, changed).items()},
            **{f"item:{pk}": entry for pk, entry in
               change_log.latest("asset", pks["item"], condition, changed).items()}}


def _item_links(asset):
    return {"asset": asset, "location": asset.location}


def parse_geometry(value, kinds=("Point", "Polygon")):
    """A WGS84 geometry from GeoJSON (or WKT) text, or PlacementError."""
    try:
        geometry = GEOSGeometry(value, srid=geo.WGS84) if isinstance(value, str) else value
    except (GEOSException, ValueError, TypeError) as error:
        raise PlacementError(_("The position could not be read.")) from error
    if geometry.srid not in (None, geo.WGS84):
        geometry = geo.wgs84(geometry)
    geometry.srid = geo.WGS84
    if geometry.geom_type not in kinds or geometry.empty or not geometry.valid:
        raise PlacementError(_("The position is not a valid %(kinds)s.") % {"kinds": " / ".join(kinds)})
    xs, ys = zip(*((geometry.coords,) if geometry.geom_type == "Point" else geometry.shell.coords))
    if not all(-180 <= x <= 180 for x in xs) or not all(-90 <= y <= 90 for y in ys):
        raise PlacementError(_("The position is outside the earth's coordinates."))
    return geometry


def shaped(shape, kind, geometry, rotation=0.0):
    """(kind, geometry, rotation) to store for a location's or asset's shape: a rectangle is given by its centre
    and becomes the polygon of its size; without a known size it stays a point."""
    if geometry is None:  # removed: the kind stays what it was (the column needs one)
        return kind or shape.kind or Shape.Kind.POINT, None, 0.0
    if kind == Shape.Kind.AREA:
        return kind, parse_geometry(geometry, ("Polygon",)), 0.0
    point = parse_geometry(geometry, ("Point", "Polygon"))
    if point.geom_type == "Polygon":
        point = geo.anchor(point)
    size = shape.size_cm()
    if kind == Shape.Kind.RECTANGLE or (kind is None and size):
        if size:
            return Shape.Kind.RECTANGLE, geo.rectangle(point, size[0] / 100, size[1] / 100, rotation), \
                float(rotation) % 360
    return Shape.Kind.POINT, point, 0.0


def _own_size(shape, size):
    """Keeps (width, depth) in cm as the shape's own, e.g. from the dialog; the usual size (of the location type or
    item) is not kept as its own: a changed usual size then applies here, too."""
    if size:
        shape.width_cm, shape.depth_cm = (None, None) if tuple(size) == shape.usual_size_cm() else size


def _location_size(location, kind, size):
    """A rectangle's size is the location's width and depth (Location.footprint_cm): one without them gets the
    size it is placed in (the change log's entry of that, or None); one with them keeps them, a different size
    is refused."""
    if not size or kind != Shape.Kind.RECTANGLE:
        return None
    footprint = location.footprint_cm
    if footprint:
        if tuple(size) != tuple(footprint):
            raise PlacementError(
                _("“%(location)s” is %(width)s × %(depth)s cm: change its dimensions on its page.")
                % {"location": location, "width": footprint[0], "depth": footprint[1]})
        return None
    location.width_cm, location.depth_cm = size
    location.save(update_fields=["width_cm", "depth_cm"])
    return getattr(location, "_change_log_entry", None)


def _moved(shape, start, end, turn):
    """Carries the shape along (see _carry); False if it stays (areas of locations: building parts)."""
    if shape.geometry is None:
        return False
    shape.geometry = geo.moved(shape.geometry, start, end, turn)
    shape.rotation = (shape.rotation + turn) % 360 if shape.kind == Shape.Kind.RECTANGLE else 0.0
    shape.save(update_fields=["geometry", "rotation"])
    return True


def _carry(location_pks, item_location_pks, start, end, turn):
    """Moves the positions of the given locations and of the assets at the given locations along (their areas
    too: a machine's outline on a moved pallet)."""
    for shape in LocationShape.objects.select_for_update().filter(location__in=location_pks,
                                                                  geometry__isnull=False):
        if shape.kind == LocationShape.Kind.AREA:
            continue
        before = describe(shape)
        _moved(shape, start, end, turn)
        _log(shape.location, before, describe(shape), location=shape.location)
    # Only its own rows locked: the item's map settings are an outer join (PostgreSQL refuses to lock those).
    for position in AssetPosition.objects.select_for_update(of=("self",)).select_related(
            "asset__item__map_settings", "asset__location").filter(
            asset__location__in=item_location_pks, geometry__isnull=False):
        before = describe(position)
        _moved(position, start, end, turn)
        _log(position.asset, before, describe(position), **_item_links(position.asset))


@transaction.atomic
def set_location_shape(location, kind, geometry, rotation=0.0, *, size=None, entry=None):
    """Places the location (geometry None: removes its position); `size` (width, depth) in cm of a rectangle becomes
    the location's, unless it has its own (_location_size). What is on or in it moves along when it had a position
    before and gets a new one."""
    allowed = permissions.allowed_kinds(location.type)
    if geometry is not None:
        if kind is None and allowed == [LocationShape.Kind.AREA]:
            kind = LocationShape.Kind.AREA
        elif kind == LocationShape.Kind.RECTANGLE and kind not in allowed and LocationShape.Kind.POINT in allowed:
            kind = LocationShape.Kind.POINT
        elif kind is None and LocationShape.Kind.RECTANGLE not in allowed:
            kind = LocationShape.Kind.POINT
        if kind is not None and kind not in allowed:
            raise PlacementError(_("Locations of type “%(type)s” are not placed as %(kind)s.") % {
                "type": location.type, "kind": LocationShape.Kind(kind).label})
    shape, _created = LocationShape.objects.select_for_update().get_or_create(location=location)
    shape.location = location  # with the size it may get here
    if geometry is not None:
        entry = _location_size(location, kind or (Shape.Kind.RECTANGLE if size else None), size) or entry
    kind, geometry, rotation = shaped(shape, kind, geometry, rotation)
    before, old = describe(shape), shape.geometry
    old_rotation = shape.rotation
    shape.kind, shape.geometry, shape.rotation = kind, geometry, rotation
    shape.save()
    _log(location, before, describe(shape), entry=entry, location=location)
    if old is not None and geometry is not None and kind != LocationShape.Kind.AREA:
        below = Tree().descendants(location.pk)
        turn = rotation - old_rotation if kind == LocationShape.Kind.RECTANGLE else 0.0
        _carry(below, [location.pk, *below], geo.anchor(old), geo.anchor(geometry), turn)
    return shape


@transaction.atomic
def clear_moved(location, *, entry=None):
    """Clears the positions of a location that got another parent, and of what is on or in it."""
    if location.type.category == "space":
        return
    pks = [location.pk, *Tree().descendants(location.pk)]
    for shape in LocationShape.objects.select_for_update().select_related("location").filter(
            location__in=pks, geometry__isnull=False).exclude(kind=LocationShape.Kind.AREA):
        before = describe(shape)
        shape.geometry, shape.rotation = None, 0.0
        shape.save(update_fields=["geometry", "rotation"])
        own = shape.location_id == location.pk
        _log(location if own else shape.location, before, "", entry=entry if own else None,
             location=location if own else shape.location)
    for position in AssetPosition.objects.select_related("asset__item__map_settings",
                                                              "asset__location").filter(
            asset__location__in=pks):
        _log(position.asset, describe(position), "", **_item_links(position.asset))
        position.delete()


@transaction.atomic
def set_item_position(asset, kind, geometry, rotation=0.0, *, size=None):
    """Places the asset as a point, rectangle or area, whatever its item usually is (geometry None: removes its
    own position; it then shows its location's). `size` (width, depth) in cm is its own, e.g. from the dialog."""
    position = AssetPosition.objects.select_for_update().filter(asset=asset).first()
    before = describe(position)
    if geometry is None:
        if position:
            position.delete()
        _log(asset, before, "", **_item_links(asset))
        return None
    position = position or AssetPosition(asset=asset)
    _own_size(position, size)
    position.kind, position.geometry, position.rotation = shaped(position, kind, geometry, rotation)
    position.save()
    _log(asset, before, describe(position), **_item_links(asset))
    return position


def size_from(context, prefix="map_"):
    """(width, depth) in cm a dialog sent (map_width_cm, map_depth_cm), None if not both, or PlacementError."""
    values = [(context.get(f"{prefix}{name}_cm") or "").strip() for name in ("width", "depth")]
    if not all(values):
        return None
    try:
        width, depth = (round(float(value.replace(",", "."))) for value in values)
    except (ValueError, OverflowError) as error:  # not a number, NaN; infinite
        raise PlacementError(_("Width and depth are numbers of centimetres.")) from error
    if not (0 < width <= 100000 and 0 < depth <= 100000):
        raise PlacementError(_("Width and depth are numbers of centimetres."))
    return width, depth


def placement_from(context, prefix="map_"):
    """{kind, geometry, rotation, size} a dialog sent along (map_kind, map_geometry, map_rotation, map_width_cm,
    map_depth_cm), else None."""
    value = (context.get(f"{prefix}geometry") or "").strip()
    if not value:
        return None
    try:
        rotation = float(context.get(f"{prefix}rotation") or 0)
    except ValueError:
        rotation = 0.0
    if not math.isfinite(rotation):
        rotation = 0.0
    kind = context.get(f"{prefix}kind") or None
    if kind not in (None, *LocationShape.Kind.values):
        kind = None
    return {"kind": kind, "geometry": value, "rotation": rotation, "size": size_from(context, prefix)}


def item_shape(asset):
    """The asset's own position, or None."""
    return AssetPosition.objects.filter(asset=asset, geometry__isnull=False).select_related(
        "asset__item__map_settings").first()


def placement_allowed(denied, obj):
    """Whether the one who moves or creates `obj` (inventory.actor) may also place it where the dialog's map says:
    as the map's own views decide (`denied`: permissions.shape_denied, item_position_denied). Without anyone
    logged in (a management command): no."""
    user = current_actor()
    return user is not None and denied(user, obj) is None


def _not_placed(error):
    """Moved all the same, but without the place the dialog's map gave: the page says why."""
    request = current_request()
    if request is not None:
        messages.warning(request, _("Moved, but not placed on the map: %(reason)s") % {"reason": error},
                         fail_silently=True)


def location_moved(sender, instance, old_parent, context, **kwargs):
    entry = instance.__dict__.pop("_change_log_entry", None)
    try:
        placement = placement_from(context)
        if placement is not None and instance.type.category != "space" and placement_allowed(
                permissions.shape_denied, instance):
            set_location_shape(instance, placement["kind"], placement["geometry"], placement["rotation"],
                               size=placement["size"], entry=entry)
            return
    except PlacementError as error:
        _not_placed(error)  # its position is cleared as without one
    clear_moved(instance, entry=entry)


def asset_moved(sender, instance, old_parent, context, **kwargs):
    try:
        placement = placement_from(context)
        if placement is not None and instance.location_id is not None and placement_allowed(
                permissions.item_position_denied, instance):
            set_item_position(instance, placement["kind"], placement["geometry"], placement["rotation"],
                              size=placement["size"])
            return
    except PlacementError as error:
        _not_placed(error)  # its position is cleared as without one
    if item_shape(instance) is not None:
        set_item_position(instance, None, None)

