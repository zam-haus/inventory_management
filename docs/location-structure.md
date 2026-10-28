# Building structure

Locations of the fixed building structure (levels, rooms, areas) carry a few details that
furniture and containers do not: an axis, a fire-load flag, an outdoor flag and responsible
teams. The page *Levels and axes* shows them all at once. The rules ZAM applies to codes and names
are in [Standortregeln](standortregeln.md) (German).

## Model

* **Admin only** (`LocationType.admin_only`): locations of the type are created, changed and
  deleted only in the admin by staff, purpose and description included; on the inventory pages they
  are locked.
  See [Permissions](permissions.md). All building
  structure types use it.
* **Location type → category** (`LocationType.category`): *space* (levels, rooms, areas),
  *storage unit* (furniture for storing things: shelves, cabinets, workbenches with drawers, tool
  trolleys, and their compartments) or *container* (moves with its contents: boxes, cartons,
  pallets); empty for anything else (*Mobil*). Validation fills a missing category from the type
  (building structure → space, number ranges per area → storage unit) and rejects a contradicting
  one. Migration `inventory.0037` made the then moveable types containers; since `inventory.0039` shelves
  and cabinets are moveable, too, so *moveable* no longer tells containers apart. Moveable types have
  building-wide codes (*unique*, enforced by validation): moving must not change a code, the location's address
  ([addresses](locations.md#addresses)).
  The location page lists
  sub-locations in one panel per category (`LocationType.group_by_category`), below the
  full-width “At this location” panel with the items on the left; a page whose sub-locations
  have no category keeps the single panel. Where storage units are numbered, their panel shows
  while empty for logged-in users; its **+** adds one, the containers' panel opens *Move here*.
* **Location type → building structure** (`LocationType.structure`): `level` (building and
  level), `room` or `area`; empty for shelves, boxes and other containers. Together with the
  type's *unique* flag it decides the kind of code: unique types have a building-wide code
  (`TGA3`); non-unique ones are numbered parts of their parent (`SK.2`).
  `LocationType.is_coded_structure` is true for the former.
* **Axis** (`LocationAxis`, *number* and *name*): a vertical column of the site, ordered left to
  right. Set `Location.axis` on locations directly below a level; their parts inherit it
  (`Location.effective_axis`). On a level, the axis says where its main area is drawn.
  Axes are maintained by admins: the local group gets no permissions for them.
* **Free of fire load** (`Location.fire_load_free`): no combustible materials may be stored
  there. It applies to everything inside (`Location.is_fire_load_free`).
* **Outdoors** (`Location.outdoor`): courtyards, roofs, outside stairs.
* **Responsible teams** (`Location.responsible_teams`, one or more `accounts.Team`), also changed in a dialog on the
  location's page (pencil beside *Responsible*; who may: [permissions](permissions.md)); without any, those of the
  location above apply.
* **Number ranges per area** (`LocationType.area_numbering`): locations of the type get their
  number from a range of the room or area they stand in (`Location.numbering_area()`, also for one
  on a pallet there). Only for storage units with building-wide codes (*unique*), a short name
  prefix and the numeric sequence. They are moveable (migration `inventory.0039`) and keep their
  number when they move, but only into a level, room or area or onto a pallet, never to the top level
  (`LocationType.holds_storage_units`, checked in `Location.clean` and offered by the move
  dialog's search).
* **Number ranges** (`LocationNumberRange`: *from*, *to* and the one *location type* it is for,
  edited inline on the location in the admin). Ranges are hierarchical: a range applies to
  everything below its location (`Location.number_range_source(type)`), and a location below may
  reserve a part of it with a range of its own, which its neighbours then no longer get
  (`Location.free_numbers(type)`). Ranges of one type never overlap otherwise; ranges of
  different types may (`R300` and `S300` both in the wood workshop). A new range in the admin
  starts as `LocationNumberRange.suggest(type, location)`: 20 numbers in the middle of the largest
  free gap, rounded to tens, within the range above if there is one, counting numbers used outside
  of ranges as taken.
* **Creating numbered locations** (`inventory/numbered_location_views.py`, permission
  `add_location`, on levels, rooms and areas and on pallets in them, `Location.numbering_types()`;
  ranges are always reserved for the numbering area, never for the pallet): the location page shows
  a button named after
  the area-numbered types (“Regal / Schrank / Tisch”; the type *Tisch*, code `Ti` + number with compartments, comes
  from migration `inventory.0056`). **Add storage furniture** is one page: first the type (radio buttons with its
  icon, from the types that can be added here, the first one chosen); what depends on it follows and changes with it
  without losing purpose and description (`numbered_location_fields.html`, `?partial=1`, `numbered_location.js`;
  without JavaScript a *Continue* button): how they are numbered here, the type's **drawing** and **text** (set per
  type in the admin: `LocationType.numbering_drawing`, *shelf* for shelves and cabinets, side by side and compartments
  from the bottom up with the top as the last one, or *table*, a floor plan of tables along a wall with a chair
  pushed in at each, counted from the left, and a table from the front as its icon, lettered from the bottom up:
  below it, the drawers, its top, above it if there is something; `numbering_info` in Markdown, e.g. what to keep in mind here; `numbered_location_order.html`,
  `numbering/`), then the number:
  a free *reserved* number of the range that applies (`Location.free_numbers(type)`, the next one
  first); a *wished-for* number that no range of the type covers and no code uses
  (`LocationNumberRange.unavailable`); or a *new* number (`LocationNumberRange.reserve`: behind a used-up range if
  free, else `suggest`). **How many, from this number on?** (1 at first) creates that many at once, each with the
  next free number: a reserved number the next free reserved ones, beyond the reservation the numbers right after
  its range, which then grows by them, if no location uses them and no range covers them (else the form says so); a
  wished-for or new number that many consecutive numbers, recorded as a range for the area, so the next one goes
  behind it. With **Only reserve the following numbers** (wished-for or new number) only the first one is created
  and the others are reserved for the area, for later (up to 200). Several at once each get as many compartments
  and the same description, but no purpose (the field hides; purposes differ, they are set on the pages later), at
  most 50 (`MAX_ALL`); then the location's page opens with the label print dialog for all of them and their
  compartments, without asking for the compartments'
  purposes. Name and code come from the type's automatic
  naming (`Regal 301`, `R301`). The count field of compartments says that the top of a shelf or cabinet counts as
  one too (for tables: below it the first, its top and above it the last ones). Only the fields of the chosen way count
  (`NumberedLocationForm.FIELDS_FOR`; `numbered_location.js` hides and disables the others), and
  the wish field shows the type's prefix in front.
* **Reserved containers** (preprinted labels): in the admin, **Reserve containers** on the location
  list (`ReserveContainersAdminView`, staff with `add_location`) creates up to 200 containers of a type
  with the next numbers and prints their labels as the admin prints labels (a label or each its preselected
  one; the printer follows from it, see [label printing](label-printing.md)). They are
  reserved (`Location.is_reserved`, no parent location) and hidden like deleted locations
  (`Location.active` leaves them out): no list, search, choice, overview or page shows them, but their
  numbers are taken. Scanning the label (also with the navbar scanner), entering the code in the
  resolver lookup (`/id/?q=`) or the location search, or opening its page leads to **Activate container**
  (`ContainerActivateView`, `/location/<pk>/activate/`): who may add locations says where it is now
  (required) and may add the purpose, description and overview photo; guests are asked to log
  in. A location field that scans or looks up a reserved code says it is not activated yet and links
  the activation (new tab). The change log records **Activated**, also on the page of the location it
  went into. The admin's location list filters by *reserved*; deleting a reservation keeps its code
  blocked like any other.
* **Creating containers** (`ContainerCreateView` in `inventory/numbered_location_views.py`, permission
  `add_location`, on every location that takes sub-locations, `Location.container_types()`): boxes,
  cartons and pallets (`LocationType.numbered_containers`: containers with building-wide codes, a
  short name prefix and the numeric sequence, not admin-only) get the next number of their type, after
  the highest one (`LocationType.next_free_number`, counting former codes, skipping taken codes;
  codes of other sequences such as `K034c` do not count). There is no number to choose. Up to 50 are
  created at once (`MAX_CONTAINERS`), all or none, each with the next free number and the same
  purpose and description. The location
  page shows a button named after the types (“Karton / Kiste / Palette”) and a **+** at the containers'
  panel, which then shows while empty for logged-in users. Creating them and numbered locations also
  asks for the purpose and the description. The description of everything but the
  building structure can be changed later on the location page like the purpose
  (`LocationDescriptionUpdateView`, `location_field_editor.js`).
* **Breadcrumbs** (`base.html`, block `breadcrumbs`; `breadcrumbs.css`): the full path down to the page, each
  crumb with the icon of its kind, and the page itself last (dark and bold, still underlined where it is a link).
  They stay at the top below the navbar, at the very top while it is hidden, and what else stays at the top
  (the search field of a category, headings of lists, open categories of the tree) goes below them
  (`--sticky-top`; `navbar.js` measures them). On narrow screens each path stays on one line, which scrolls
  sideways and shows its end.
  * Location pages: the location's path from its top-level location, without a “Locations” root
    (`inventory/location_breadcrumb.html`); on its sub-pages (move, dissolve, adding shelves, containers or
    compartments) the page's name follows the location.
  * Categories, items and unique items: *Items* (the tree, opened at the category), each category down to its
    own, then the item, then the unique item (`inventory/category_breadcrumb.html`). A unique item has a second
    row, the path of where it is, ending in the unique item as well. A unique item's heading links to its item.
  * The trees (`/item/`, `/location/`): the path to the open node at the top of the view while scrolling, each
    crumb leading to its node in the tree (`tree.js`).
* **Sub-locations** (`LocationType.sublocation_type`, e.g. *Fach* for shelves and cabinets, *Schub* for tables;
  migration `inventory.0057` split the former *Fach/Schub* into these two, the compartments of tables becoming
  drawers, so their labels differ: shelf levels with arrows to colour in, drawers without): creating such a
  location asks how many to add inside it and creates them with the sub type's naming, with the shelf's or
  cabinet's name first (`Regal 301 Fach a`, `a`; `LocationType.sublocation_name`, “Fach a” if that would be too
  long). Renaming the shelf renames
  the compartments that still have their default name; migration `inventory.0040` gave existing
  ones with the old default name (“Fach a”) the new one. Its page has a button to add more later
  (`SublocationAddView`, permission `add_location`): they get the next free characters of the
  sequence (`LocationType.free_sublocation_names`, skipping former codes); letters run on like
  spreadsheet columns
  (`z`, `aa`, `ab`), at most 100 at a time. The admin's mass add names sub-locations the same way.
  After adding them, users with `change_location` go on to `SublocationPurposeView`
  (`?codes=a,b`) to give their purposes, listed top down as they sit (`a` at the bottom) next to
  the drawing; skipping it leaves them empty.
* **Sequences** (`LocationType.auto_sequence`) are digits only or letters only. Migration
  `inventory.0037` moved types with a mixed sequence (hexadecimal boxes, alphanumeric pallets) to
  digits; their existing codes stay.
* **Former codes** (`LocationFormerCode`: *code*, *location*, *note*). Codes are meant to stay, so
  that labels and links can name a location by its code for good. Only the admin changes a short
  name. When a location's `unique_identifier` changes (a new short name, or a new parent of a part
  such as `R301.a`), `Location.save` keeps the old code of the location and of every part that
  includes it; deleting a location for good keeps its code without a location. Former codes are
  never given again (`taken_location_codes`, `Location.clean`, free numbers and letters) and still
  find their location (`inventory/codes.py`, see [label IDs](label-ids.md#codes-what-counts-where); the
  location details list them); a
  location that gets one of its own former codes back uses it again. Admins edit them inline on
  the location and in their own list (filter: without location); removing one frees the code. The
  local group gets no permissions for them.
* **Capital and small letters:** codes are found ignoring case (labels hold them in capitals), so
  codes and former codes must differ in more than that: `R301.A` always leads to `R301.a`.
  `Location.clean` refuses a short name whose code (or a code of the parts that change with it)
  differs from another location's code or a former code only in case, and so do sibling and
  unique-type short names; unique indexes on the uppercase codes (`inventory.0044`) make sure in
  the database. Changing only the case of a code keeps no former code. Migration `0044` stops with
  a list if codes differ only in case; rename them first.
* **Team** got a *code* (shown as a badge, never resolved as an ID; unique when set; any
  characters but spaces, e.g. `⌂`), a *colour*
  (`#rrggbb`) and a *parent team*. `Team.badge_color` falls back to the parent's colour,
  `Team.badge_text_color` picks black or white by WCAG contrast. Its *email addresses* (`Team.emails`,
  e.g. a mailing list) are where the [logbook](logbook.md) tells the team about its unique items.

### Inheritance

Purpose and responsible teams are inherited by containers and numbered parts, but not by
another room, area or level with its own code: a shelf in the wood workshop's hall
(`WH-1`) is the wood workshop's, the WC on the same level is not.

* `Location.effective_responsible_teams`
* `Location.purpose_context`: the purpose to show with the location (its own or the inherited
  one), meant for labels and short forms.

Axis and fire load are inherited without that stop. Nothing in the inventory pages uses these
properties yet; the admin shows and filters the new fields.

## Overview

*Levels and axes* (`/location/structure/`, `StructureOverviewView`, linked from the [location tree](trees.md),
public like the other location pages) draws the structure from the database: levels across, axes
down, grouped by house. Each level, room and area shows its purpose (or name), then its code
(linked to its page), description, team badges and the fire-load mark; rooms, areas and outdoor
places are told apart by their frame. Numbered parts are listed with their code relative to their
room (`.1`). A level's main area is drawn in its axis. Containers are left out. The table scrolls
sideways, the level column stays in view.

**Printing** (the **Print** button, or the browser's): landscape pages with the whole table, its
columns as wide as their contents need, a smaller font, colours kept, the axes repeated on every
page; navigation and buttons are left out (`@media print` in `structure_overview.css`). A3 fits
the building on two pages, A4 on about four.

Code: `inventory/structure_overview.py`, `inventory/templates/inventory/structure_overview.html`,
`inventory/static/inventory/structure_overview.css` and `.js`;
tests: `inventory/tests/test_building_structure.py`.
