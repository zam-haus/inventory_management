from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


# Where the maps show up in the inventory's pages (inventory/slots.py).
SLOTS = [
    ("navbar.items", "maps/slots/navbar_item.html"),
    ("navbar.menu", "maps/slots/navbar_menu.html"),
    ("location_detail.summary", "maps/slots/location_summary.html"),
    ("location_detail.scripts", "maps/slots/scripts.html"),
    ("location_move.extra", "maps/slots/location_move.html"),
    ("asset_detail.overview", "maps/slots/asset_overview.html"),
    ("asset_detail.scripts", "maps/slots/scripts.html"),
    ("asset_move.extra", "maps/slots/asset_move.html"),
    ("asset_create.extra", "maps/slots/asset_create.html"),
    ("asset_create.scripts", "maps/slots/asset_create_scripts.html"),
    ("result_entries.start", "maps/slots/result_entries.html"),
    ("result_entry.slides", "maps/slots/result_slides.html"),
    ("location_info.links", "maps/slots/location_info.html"),
    ("location_info.body", "maps/slots/location_info_body.html"),
    ("base.scripts", "maps/slots/base_scripts.html"),
    ("structure_overview.level", "maps/slots/structure_level.html"),
]


class MapsConfig(AppConfig):
    """Floor plans and positions of locations and assets (docs/maps.md); optional, see MAPS_ENABLED."""
    default_auto_field = "django.db.models.BigAutoField"
    name = "maps"
    verbose_name = _("Maps")

    def ready(self):
        from inventory import admin_links, slots
        from inventory.change_log import APP_FIELDS, SUMMARY_FIELDS
        from inventory.public_export import EXCLUDED_MODELS, EXPORTED_MODELS, cleared, emptied

        from . import positions, signals
        signals.connect()
        for slot, template in SLOTS:
            slots.register(slot, template)
        # The navbar's Admin link on the map pages: the maps in the admin; the plans, the plan being aligned.
        admin_links.register_page("map", "maps")
        admin_links.register_page("level", "maps")
        admin_links.register_page("plans", "maps.floorplan")
        admin_links.register_object_name("plan")
        # In the public data export (docs/data-export.md): what the map shows everyone (level_data), the settings
        # it is drawn with, and the floor plans as they are shown. A plan's uploaded source is for staff only (a PDF
        # can name people in its metadata), so are its notes; its image and tiles, public but not served from the
        # media folder (nginx.conf), travel in the archive. A development database without maps leaves it all out.
        EXPORTED_MODELS.update({
            "maps.locationshape": {},
            "maps.assetposition": {},
            "maps.locationtypemap": {},
            "maps.itemmap": {},
            "maps.surveyedpoint": {},
            "maps.floorplan": {"replace": {"source": emptied, "notes": emptied, "created_by": cleared},
                               "files": lambda row: [row["image"], *(tile["name"] for tile in row["tiles"] or [])]},
        })
        EXCLUDED_MODELS.update({
            "maps.backgroundlayer": "each installation chooses its tile servers; migrations create ZAM's",
            # The spatial database's own tables, which GeoDjango maps (unmanaged) once its backend is loaded.
            "gis.postgisgeometrycolumns": "PostGIS metadata, not inventory data",
            "gis.postgisspatialrefsys": "PostGIS metadata, not inventory data",
            "gis.spatialitegeometrycolumns": "SpatiaLite metadata, not inventory data",
            "gis.spatialitespatialrefsys": "SpatiaLite metadata, not inventory data",
        })
        APP_FIELDS[("location", positions.FIELD)] = _("Position on the map")
        APP_FIELDS[("asset", positions.FIELD)] = _("Position on the map")
        SUMMARY_FIELDS.update({("location", positions.FIELD), ("asset", positions.FIELD)})
