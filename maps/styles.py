"""How the map draws things, once for the map's scripts (sent along with maps_tags.map_config: map.js, map_mark.js)
and for the link pictures (preview.py)."""

# By category of what a position belongs to. Assets in petrol, a colour of their own that does not shout:
# rectangles and polygons lightly filled, as storage units; points solid with a white rim, visible on aerial photos
# too (ITEM_POINT).
STYLES = {
    "space": {"color": "#1f2937", "weight": 2, "fillColor": "#9ca3af", "fillOpacity": 0.12},
    "storage_unit": {"color": "#b35c00", "weight": 1.5, "fillColor": "#fd7e14", "fillOpacity": 0.45},
    "container": {"color": "#0b5ed7", "weight": 1.5, "fillColor": "#6ea8fe", "fillOpacity": 0.45},
    "item": {"color": "#0f766e", "weight": 1.5, "fillColor": "#2dd4bf", "fillOpacity": 0.35},
}
ITEM_POINT = {"color": "#ffffff", "weight": 1.5, "opacity": 1, "fillColor": "#0f766e", "fillOpacity": 0.95, "radius": 5}
# A point or area marked on the map and sent as a link (map_mark.js).
MARK = "#d6336c"


def for_scripts():
    return {"styles": STYLES, "item_point": ITEM_POINT, "mark": MARK}
