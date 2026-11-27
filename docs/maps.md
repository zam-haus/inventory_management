# Maps

Floor plans of the levels on a background map, with the positions of building parts and storage units on them (the
`maps` app). The map gives orientation when searching (the map after a result's photos), in the location window (a
location's code chip: a small map with it, or the place it is in, highlighted; Leaflet is loaded only then) and on
the pages of locations and assets: their grey box shows a small map of where it is (on the left, the other
fields beside it), with "Show on the map" to the large map. Whoever may place it switches to **Change position** (or
**Place on the map**) first, so that nothing is moved by accident; the box then grows to the whole width (on phones:
the whole screen). Those logged in who may not place it see "Place on the map" disabled with the reason; "Change
position" is left out for them, like the pencils of a location's fields. Whoever may also move it can choose another
**level**: saving there moves it into the room or area at its new position, after a confirmation (none there: it
asks for a click inside one).

Maps are optional. Small installations leave them off and run on plain SQLite or PostgreSQL; nothing of the
inventory depends on them.

## Turning them on

`MAPS_ENABLED=1` adds the app and switches the database engine to its spatial variant: SQLite to SpatiaLite,
PostgreSQL to PostGIS (`imzam/settings.py`). GeoDjango needs GDAL, GEOS and PROJ; PDF plans need poppler
(`pdftoppm`).

- **Server:** `MAPS_ENABLED=1` in `.env`. The scripts in `ops/` then also use `docker-compose.maps.yml`: the
  database image becomes `postgis/postgis:18-3.6` (same PostgreSQL version and data directory, so the existing
  database stays), and the app images are built with `MAPS=1` (GDAL and poppler). `migrate` creates the PostGIS
  extension on the next start. After setting it, run `ops/update.sh` so the images are rebuilt; a plain restart
  keeps the images without GDAL, and the app stops with "MAPS_ENABLED is set, but GDAL is missing". By hand,
  without `ops/`: `COMPOSE_FILE=docker-compose.yml:docker-compose.maps.yml`; Docker Compose also reads that line
  from `.env`, so plain `docker compose …` commands then use the maps images too.
- **Development (macOS, MacPorts):** `sudo port install gdal geos proj9 spatialite` (and `pg17-postgis` for the
  PostgreSQL test cluster). In `imzam/local_settings.py`:

  ```python
  MAPS_ENABLED = True
  GDAL_LIBRARY_PATH = "/opt/local/lib/libgdal.dylib"
  GEOS_LIBRARY_PATH = "/opt/local/lib/libgeos_c.dylib"
  SPATIALITE_LIBRARY_PATH = "/opt/local/lib/mod_spatialite.so"  # the loadable module, not libspatialite.dylib
  ```

  The first `migrate` with SpatiaLite adds its metadata tables to the existing `db.sqlite3`.
- **Turning them off again** leaves the `maps_*` tables in the database, unused.

The tests of the app run only when it is on (`maps/tests/__init__.py`); run the suite both ways
(`MAPS_ENABLED=0 manage.py test` when the local settings turn it on).

## Background map

Under the plans lies a background map: by default the aerial photo of Erlangen of 2018, switchable to the Bavarian
aerial photo (DOP20), OpenStreetMap in the osm.de style or none (the layer button; each browser remembers its
choice). The tiles come from the [RRZE tile server](https://osm.rrze.fau.de) of the FAU; their licences ask for the
attribution shown in the corner. This is the only thing the pages load from a third party: visitors of a map send
their IP address to that server.

Which layers are offered, from which tile servers, and which one is shown first is set in the admin: *Maps →
Background layers* (tile URL with `{z}`, `{x}`, `{y}`, over HTTPS; attribution; the highest zoom of the tiles;
included; default; order). Without included layers the maps show the plans only. `MAPS_START` (`imzam/settings.py`)
is where an empty map starts.

The background also helps to place the first plan: click a building corner on the aerial photo instead of typing its
coordinates.

## How positions work

- Positions are stored in WGS84 (longitude, latitude). Sizes, rotations and the alignment of plans are computed in
  metres in `MAPS_LOCAL_SRID` (default EPSG:25832, ETRS89 / UTM 32N) (`maps/geo.py`).
- **Vertically**, a position belongs to the level its location is in, by the location tree; nothing stores the level.
  Levels with the same number in different houses lie at about the same height and share one map
  (`/map/+1/` shows WH+1 and HH+1).
- **Stacked parts:** a room or area whose parts lie on top of each other (the platforms `HBB.1` below and `HBB.2`
  above) gets "parts stacked" (admin: *Location shapes*). The map then offers a switch "HBB: all / .1 / .2".
- **Shapes:** by default levels, rooms and areas are areas (polygons), storage units and containers points or
  rectangles; a type's map settings can allow others (placing then offers a choice). **Storage units** (shelves,
  cabinets) as points or rectangles: the dialog asks for width and depth in cm (filled in with the usual size of
  their type); the middle handle moves it, the outer one turns it. Without a size, the rectangle is drawn by two
  opposite corners (a click on each, or dragging from one to the other; its sides follow the turn set, at first the
  plan's walls), which fills in the size.
- **Sizes:** a location's rectangle has the location's width and depth (`Location.footprint_cm`, edited on its page
  as *Dimensions*; a compartment or drawer without its own has those of its shelf or cabinet). Those are fixed on the
  map: the dialog shows them without fields, and a different size is refused. A location without them gets the size
  its rectangle is placed in, in the same change log entry as the position (`positions._location_size`); so does
  every location of a row. Up to migration `maps.0006` the map kept its own size per location shape; that became the
  location's, where it had none. Assets keep their own size on the map (else their item's usual one).
- **Snapping:** while placing, a corner of the rectangle (or the point) snaps to a corner of the rooms, areas and
  storage units around it within 12 pixels, else onto their edges; turning snaps parallel or at right angles to the
  edges nearby and to the plan's walls, within 4°. Drawing an area snaps its corners to the corners and edges of the
  others (Leaflet-Geoman). Alt while dragging: no snapping; in the edit mode, the first snap on the page says so beside
  the snapped point for a few seconds (not on touch screens, which have no Alt key).
- **Which location types are placeable, and as what** is set in the admin, on each location type's page (section
  *Map*: placeable on the map; as point, as rectangle, as area; usual width and depth), or for all at once under *Maps → Map settings of location types*. For now
  containers (pallets, boxes) are not placed, nor the parts of storage units (compartments and drawers), which are
  where their storage unit is. A type without settings follows that rule: levels, rooms, areas and storage units, but
  no type that is another type's sublocation type.
- **Assets** can have positions of their own whenever maps are on: a point, a rectangle or an area, each of
  them, as storage units and rooms are placed. Their item may give the usual shape and the size of a rectangle (admin:
  the item's page, section *Map (assets)*); placing starts with them, and each asset may differ. Assets that are points have a layer of their own in the layer selection,
  "Assets (points)", off at first, also in the edit mode: many points hide the rest. One a link names (`?p=item:…`,
  a result's map, "Show on the map") is shown all the same, and so are the link previews (`preview.shown`). Rectangles and
  areas of assets are always shown. From zoom 22.5 on they are named: the item (and its own name; a long one
  in two lines), the ZAMid below (`#<pk>` without one). Their labels come first; those of the areas around move aside.
  A click on one opens its popup, as for locations, with its ZAMid as the chip.
- Something without a position of its own is shown by the nearest location above it that has one ("is in HBB.2;
  its own position is not known"). The map in the grey box and a result's map appear only where there is something
  to show; without it, the grey box says "No position yet." to whoever may place it (or is logged in).
- Both tell when the position shown was last set, from the change log (`positions.last_set`; nothing for positions
  set before it began), and by whom for people who see that in the change log ([change log](change-log.md)).
- **In results**, a row's map comes after its photos, as large as one (`slots/result_slides.html`, drawn by
  `map_mini.js` once it is in view, configured as the location window's). It moves only by its zoom buttons (and a
  mouse): swipes and arrow keys go on through the photos and rows. The button in its corner opens the large map
  showing the same. An item has a map per level, with all its places on that level highlighted together.

### Edit mode of the map

Map editors (all staff, and whoever has `maps.edit_map`) switch the map page (`/map/`) to **Edit**: a click selects
a building part, storage unit or asset. Handles are rings (white, blue, white; turning:
pink) under a crosshair cursor, so the exact spot stays visible. Areas: drag the corners (a new one from the small
handle between two), the area as a whole by its inside; rectangles and rows: the middle handle moves, any of the four
outer ones turns (one on each side, at least 28 px outside the edge, as one may lie under something), and the small
squares on its corners size it, the opposite corner staying (not with a location's fixed size, which the bar names
instead); points: the handle. While something is dragged, the box above it fades almost away. Snapping as when
placing. Width, depth and turn of rectangles are in the bar at the bottom. The "Edit" button is plain and only
highlighted while the edit mode is on, as are "Measure" and "Mark". The box lies above the labels of the map (its
pane: z-index 660, the labels' 650, popups 700).

Above the selected position, on the map, a box names what it belongs to: a click on it searches another location of
this level without a position, which then gets the position (`take_from`: the old one's goes in the same step; assets only show theirs). Its X asks, then removes the position at once (saved); the shape stays, to give it to
another location, and is saved only once one is chosen ("Stop editing" then offers to assign it or to discard it). On a shape
that belongs to nothing (new, or after that) the X drops it. A click on the map beside the selection lets it go (with a
change, asked as for "Stop editing"). A tapped corner (pink ring) gets an X above it, not while it is dragged; tapping it again, Delete or a right
click remove it, too; at least three stay. While there is a change that can be saved, "Save" and "Discard" show
indented below "Stop editing" and "Save" in the box, too (`map_edit.js`); saved, it stays selected. With nothing selected, the
**Add a position** button is there instead.

Each step on the selected position (a drag, a removed corner, a size, number or turn entered, another location) can be
undone and redone (not the X's removal, which is saved at once):
with the arrows beside "Stop editing", Ctrl+Z / Ctrl+Y (⌘Z / ⇧⌘Z), or the browser's back and forward, since each step is an
entry of the browser's history (`map_shape_edit.js`; `map.js` keeps that state when it writes the view into the
address). Changing the shapes (handles, corners and their X, dragging an area, snapping), the steps and the keys are
shared with the grey box of a location's or asset's page (`map_shape_edit.js`), so both behave alike.
The steps belong to the selection: once it is saved, discarded or another one is selected, back and forward pass
over its entries.

Leaving the page with a change not saved asks first (in the edit mode, another level is another page, too); "Stop editing"
then offers to save it, discard it or keep editing. Esc drops a new position not saved yet, else it is "Stop editing". A
popup open when the edit mode starts selects what it was opened for, and so does the pencil in the popups (for map
editors: small, below the popup's close button); what is selected when it ends shows its popup. Enter (not on a button or link) or Ctrl+S / ⌘S saves.
Delete or Backspace (not in a field) removes a chosen corner of an area; with none chosen, it does what the box's X
does: asked first, the position is removed, and a new shape not saved yet is dropped.

**Add a position** (below "Stop editing" while nothing is selected) asks first what it is for: the box in the middle of the map
offers the locations of this level that are placeable but have no position yet and the assets of this level
without one (their location as the chip); its search field has the focus at once, to type. Then the bar names it and
offers the shapes it can have (`views.unplaced`: `kinds`; a row for locations whose type has rectangles), the usual
one chosen (`default_kind`: a rectangle when a size is known), only the one being drawn highlighted. A point: a click.
An area: its corners (the cursor a crosshair). A rectangle: with fixed dimensions a click sets its middle; else a
click sets a corner, then width and depth (filled in with the usual size, if any) and Enter, or a click towards where
it lies, place it from there; with the fields emptied, a click on the opposite corner (or dragging from one to the
other; its sides follow the turn set, at first the plan's walls). Saving gives it the position.

**Row** places several storage units of one size side by side, e.g. a run of shelves: a click sets the middle of
the row; the number, width × depth and the turn apply to all of them (a location with dimensions of its own keeps
those), and the row moves, turns and snaps as one.
The location chosen is the first; the next ones of its type without a position follow in the order of their codes
(also across gaps: a shelf in between that has a position already is skipped), shown on each rectangle;
"Reverse order" numbers them from the other end. If too few follow, the bar says how many. Saving places all of them
at once, or none (`maps:location_shape_row`).

Map editors may place everything that is placeable on the map,
building parts too; others logged in see "Edit" disabled with the reason.

### Look and labels

Locations are labelled as everywhere: purpose or name, the code chip (its full code, e.g. `ATR0.2`) in the line
below. Labels do not overlap. Parents come before their parts (by depth in the location tree; the smaller first
among the same depth): a room's label pushes out its parts', not the other way round. Storage units are labelled in
their middle; an area's label stays where it was while that still fits (labels do not jump when zooming), else goes to
the free place nearest its middle that lies wholly inside its outline (better off the areas inside it). One that fits
nowhere stays in the middle if that is free, else it is hidden until one zooms in.

The map page is the map alone, below the navbar (which marks the section of each page: items, locations, map): the
levels at the left below the zoom buttons, below them "Mark", "Measure", "Edit" and "Manage floor plans" (a map with a
pencil), one below the other. On small screens these show their icons only, the text while one is pressed or its
menu open (`maps.css`). The bars of the edit mode and of measuring are at the bottom left.

On a touchpad, a pinch zooms and a two-finger swipe pans. A pinch scales the map at once, as Leaflet's pinch on
touch screens: the background tiles of another zoom level load only when the fingers rest, without fading in; the
address is written at most every 300 ms (browsers limit changes of the history). The map settings of a location type (admin, on the location type's page, in
the sections *Shapes*, *Look* and *Label*) also give the **look** of its locations: line colour, fill colour, fill
opacity and line width (empty: as usual for its category), and **more style options** as JSON with Leaflet's drawing
options, e.g. `{"dashArray": "6 4", "lineJoin": "round", "fill": false}` (only `color`, `fillColor`, `weight`,
`opacity`, `fillOpacity`, `radius`, `dashArray`, `dashOffset`, `lineCap`, `lineJoin`, `fill`, `stroke`; the fields
come first when filled in). The standard look (migration `maps 0004`) is meant for overlaps: only rooms (solid
blue) and areas (dashed amber, as areas have no walls of their own and their boundaries are loosely defined) are
tinted; their parts are outlines only (finer dashes), so at any place at most two tints lie on top of each other;
levels have a thick slate outline, shelves and cabinets an opaque orange and violet. It set only fields that were
empty or still as `maps 0002` had them, so looks changed in the admin stayed. Every area has a white halo under its
outline, so it shows on photos, plans and other areas; the **label's first line**: a template with `{code}` (the full code), `{short}` (its own part),
`{name}`, `{purpose}` and `{title}` (purpose, else name), empty for purpose or name, `-` for no label; and the
**zoom from which labels show** (by default rooms and areas from 18, their parts from 19, shelves and cabinets from
20; empty: always); and the label's **size, colour and boldness** (by default rooms and areas bold).

### Measuring

*Measure* (at the left, for everyone; `map_measure.js`) shows what it measures below it, indented as the shapes below
*Stop editing* in the edit mode, with a distance chosen at first. It measures a **distance** along a line (click its points,
the last one again to finish), an **area** with its perimeter (click its corners, the first one again to finish)
and a **radius** around a point, with the circle's area (click the centre, then a point on the circle). Clicks go
through what is drawn, so no popup opens; the points can be dragged afterwards. Lengths and areas are metres on the
ground, computed on the WGS84 ellipsoid as the server's (on a plane around the points: at a site's size exact to
well under a millimetre). Nothing is saved: *Stop measuring* removes the measurements. The edit mode ends measuring.

Metres and turns mean the same in the browser and on the server: `map.js` (`metresPerDegree`) converts degrees with
the ellipsoid, and the server (`geo.rectangle`) turns rectangles from true north and sizes them in metres on the
ground, although it computes in the grid of `MAPS_LOCAL_SRID` (in Erlangen in UTM zone 32 its north is about 1.5°
off true north, its metre 0.014 % short). So a rectangle is saved as it was drawn, and a row of shelves without
gaps.

### Sharing a view

The links to the map lead to the level with `?p=loc:<pk>` (or `item:`): the map shows that location, or the
place it is in, highlighted with its popup open (`map.js` focus). Several, separated by commas (a result's map of
an item's places), are all highlighted and in view, without a popup (`focusAll`); the link preview shows the first. The small maps in the location window and in the grey box
of a location's or asset's page highlight it the same way, without a popup (it would cover it there). What lies in the highlighted area (its parts, storage units, assets) stays above it, to be clicked.
Highlighted (what a link names, and what is clicked while its popup is open) means a wide white halo around it, only
outside its outline (clipped to it, so it covers nothing inside), and its own outline twice as thick, in its own colours, so one still sees what kind of thing it is (`map.js` select).
One thing at a time on each map: clicking another moves it there. A link's stays when its popup is closed, a clicked
one's goes with its popup; the edit mode and drawing the level anew end it, too.
A popup goes right above what it is about (also when clicked) if it fits there wholly in view without moving the map,
as low as the outline under it allows; else where it was clicked, or over its middle with the map moving to show it.
A location's popup shows its overview photo above its name and code; the thumbnail is made when the popup first
opens (`maps:location_photo`), not for the whole level.

The map page keeps in its address what it shows in the query, and its view after `#`:
`?p=loc:<pk>#z=<zoom>&b=<south>,<west>,<north>,<east>` while a location's popup is open. The query is what a
chat's link preview sees (the part after `#` never reaches the server): such links get a picture of the map
([link previews](link-previews.md)). A link shows the same rectangle (and opens the popup); switching the level
keeps the view and drops the query (popup and marking belong to their level). Links of earlier versions, with `p`,
`m`, `a` and `t` after `#`, still work.
Switching the level does not load the page anew: the map draws the other level's data in place (the background,
the view and measurements stay; the plans shown so far stay until the new ones are loaded), and the address
changes, so the browser's back button returns to the level before. In the edit mode the level buttons load the page.
Without `z` and `b` the map shows what `p` names.

To send a link to a spot or an area, "Mark" (for everyone) offers "Place" and "Area": a click on the map sets a pin
(it can be dragged), or clicks set the corners of a polygon (a click on the first or last corner again finishes it,
Escape gives it up). One marking at a time; a new one replaces it. It belongs to its level: switching to another level hides it
(and leaves it out of the address) until its level is shown again; an area being drawn is given up. A click on "Here" changes that text (`&t=<text>`;
empty: "Here" again); a new marking starts with its "Here" selected in the field, so typing replaces it (Enter keeps
the text, Escape leaves "Here"). Moving the pin keeps the text, a new marking starts with "Here" again. Its popup names the area it is in (`maps:area_at`) and offers the link to copy or share (on
touch screens only sharing: the system's share sheet copies too). `?m=<lat>,<lng>#z=<zoom>` opens the level centred
on the pin, `?a=<lat>,<lng>;…` with the whole area in view (at most at `z`), the popup closed; with a marking, any
address shows it, whatever rectangle (`b`) it has. The page's own address keeps the marking too (`map_mark.js`). A
link of an earlier version pasted into the open page's address applies at once (only the part after `#` changes).

### When things move

- **Placed on the map again:** what is on or in it moves along, turned with it (the boxes on a pallet; assets
  with their rectangles and areas too).
- **Moved to another location** (any move: dialogs, "Move here", the admin): its position, and those of what is on
  or in it, are cleared, unless the move dialog's "Mark the new place on the map" gave a new one. Then the new place
  is set and the things on it move along.
- **Created** (an asset: the new asset's form, capturing with a pre-printed label): "Mark where it is on the map
  (optional)" below the location (slot `asset_create.extra`, needs `inventory.change_asset` or editing maps) marks a
  point in the chosen location, sent along with the save: `Asset.save()` sends `signals.moved` on creation too (from
  no location). `place_context?new_asset=1&target=<location>&for_item=<item>` gives the map, the item its usual shape.
- A place sent along with a move or a new asset is only set if the one who saves may place it, as the map's own
  dialogs decide (`permissions.shape_denied`, `item_position_denied`, for the logged-in user, `inventory.actor`);
  else it is left out (and the old position cleared, as without one). The move or the new asset is saved all the
  same, also when the place cannot be read (sizes or a turn that are no finite numbers); the page then says why it
  was not placed ("Moved, but not placed on the map: …").
- **Building parts** keep their areas when they get another parent; that is restructuring.
- Every change is in the change log of the location or asset ("Position on the map: changed"), without
  coordinates, sizes or areas: they say nothing to people (`inventory.change_log.SUMMARY_FIELDS`).

The inventory does not know the maps app: it sends `inventory.signals.moved` and renders template slots
(`inventory/slots.py`, `{% slot %}`) that the app fills (`maps/apps.py`). The map in
[result rows](search.md#result-rows) (`result_entry.slides`) is left out of a location's own lists; before a
list, `result_entries.start` loads where all its locations are in the tree, the locations highlighted instead and
when the positions were set at once (`map_preload`), so that the rows need no query each, and renders the map
scripts' settings once.

## Floor plans

*Map → Floor plans* (`/map/plans/`, with `maps.manage_floorplans`, which only superusers have until it is
given), or
`manage.py import_floor_plan <file> --level -1 [--page N] [--dpi 300] [--crop l,t,r,b] [--name …] [--notes …] [--inactive]`
(`--location WH-1` gives the level by a level's code, `--location HBB.2` makes it a plan of that stacked part).

1. **Upload** a PDF, PNG, JPEG, WebP or SVG for a level number. A level can have several plans: one per house
   (WH+0 and HH+0 share level 0), or several sheets. A plan that shows only a stacked part (HBB.2) names it and is
   shown when that part is chosen. PDFs are rendered at the
   given resolution (by default 300 dpi: 8.5 mm per pixel at 1:100) **without their annotations** — notes and stamps added in a
   PDF viewer, which can carry names. The rendered plan (at most 16 000 pixels wide or high; an A1 sheet at 300 dpi
   is about 9900) is cut into tiles of 2048 pixels, WebP without metadata, which the map places side by side (they
   overlap by 2 pixels; the opacity applies to the whole plan). Rendering an A1 sheet at 300 dpi takes about
   10 seconds.
2. **Place** it with control points: click a point on the plan, then the same point on the map (the aerial photo,
   or the plans already placed) — or type its coordinates (latitude, longitude), or take a **surveyed point**
   (a place with known coordinates, e.g. a building corner: picked in the list or clicked as a green dot on the map;
   the table names it). Surveyed points are kept in the admin (*Maps → Surveyed points*: name, latitude, longitude,
   offered, order); ZAM's building corners come with the migration. Or **copy** the control points of another
   placed plan (e.g. another sheet of the same survey): they come at the same places on the page (also with another
   crop or resolution) and are then corrected by dragging; nothing is saved before "Place plan". The points show as reticles and
   can be dragged on both sides to correct them. Two points place a plan drawn to scale (shift, turn, one scale);
   more points show the largest deviation. Uneven scaling is only for distorted scans. Once placed, the map on the
   right shows the plan on top, with an opacity slider that is only for looking (the opacity on the map is saved
   below the plan).
3. **Crop** it to the drawing (once it is placed): room tables, title block (names, phone numbers) and dimension
   chains stay off the map. The crop is drawn on the whole page (rendered once at 100 dpi, at most 4000 pixels,
   next to the source and like it for staff only), with the current outline on it: draw a new rectangle (two
   opposite corners) or outline (corner by corner), copy the outline of another plan (e.g. another sheet of the same
   survey), or take the whole page. The corners can be dragged, added between two, and removed with a double click
   (also while drawing); the preview darkens what is cut off; then "Apply crop". Outside an outline the plan is
   transparent. Cropping keeps the plan where it is: the control points stay at their places on the page, including
   points dragged since placing.
   **Remove the background** (below the plan) makes the white paper transparent, so that the aerial photo shows
   through; lines keep their colour.

**Replace the source file** (below the plan, or in the admin), e.g. for a revised drawing: the new file is rendered
with the plan's settings, and its control points and crop carry over to the same places on the page (as fractions of
its width and height, also at another resolution), so the plan stays placed. If the drawing sits elsewhere on the
new page, correct the points and place it again. Another page of the same file is another drawing and starts without
control points; a new SVG drops the crop (SVGs are not cropped here).

A plan keeps the name of its uploaded file (shown and used when downloading it) and has internal notes, e.g. where
the file came from; neither is shown on the map. The source file is visible to staff only; everyone sees the cropped image (served with `Content-Security-Policy:
sandbox`, so an uploaded SVG cannot run scripts). Each plan is a layer of its own in the layer selection:
**shown at first**, or only available there (e.g. an older survey, switched on when needed). Plans that are no longer
wanted are made inactive and stay for reference. Positions do not depend on plans: a new plan of the same level shows them where they were.

### DWG files

The app does not read DWG. Convert them first, e.g. with the ODA File Converter (free, closed source) to DXF or PDF,
or with LibreDWG (`dwg2dxf`), then print the DXF to PDF or SVG. If a survey's drawings are in real coordinates
(eastings around 6xx xxx and northings around 5 4xx xxx in UTM 32N), all its plans can be placed without manual
control points; this is not built yet.

### Survey "Bauaufnahme 02.2023"

The plans of the 2022/2023 building survey (project 2022-042, 1:100) are kept outside the repository. Haus Nord is
the Werkhaus (WH), Haus Süd und West the Haupthaus (HH). The ground floor of Haus Nord is cut at 275.40 m, that of
Haus Süd at 278.90 m: one level apart, as WH−1 and HH+0.

## Editing with QGIS

PostGIS and SpatiaLite are both readable and writable by QGIS: the tables `maps_locationshape` (areas of building
parts, in EPSG:4326) and `maps_floorplan` can be edited there, e.g. to trace many rooms at once. Changes made that
way bypass the change log.

## Permissions

| What | Needs |
|---|---|
| See the map and plans | nothing (public, as location pages) |
| Place storage units (and other types placed on the map) | `inventory.change_location` |
| Place assets | `inventory.change_asset` |
| Draw levels, rooms and areas | `maps.change_building_shape` |
| Edit mode of the map: edit and move everything placed | `maps.edit_map`, or being staff |
| Floor plans: upload, crop, place, download source files (`/map/plans/`) | `maps.manage_floorplans` (for now only superusers) |

Members on the local network (ZAM-local) can place storage units; plans and building shapes are for staff.
