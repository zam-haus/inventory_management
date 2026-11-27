# Permissions

Frontend lists, details, searches and autocomplete are public. The printable
inventory (`/inventory/print/`, `?locations=<pk>` or `?q=<search>` preselects locations) is a rough
internal tool: no page links to it, and it requires `inventory.print_inventory`, which migration
`inventory.0023` grants to the local group.
Printing labels from location and item pages requires `label_printing.print_label`, which
migration `label_printing.0002` grants to the local group (see [Label printing](label-printing.md)).
Editing requires login and Django's `add`, `change` or `delete` permission for the
relevant model. Assign permissions to groups in **Admin → Authentication and
Authorization → Groups**, then assign users to those groups. Superusers retain
full access; being logged in or being staff alone does not grant inventory editing.

For logged-in users, buttons for actions they may not perform stay visible but
disabled, shown only as an outline (usable actions are filled, see
[Icons and action buttons](icons.md#action-buttons)). Hovering, focusing or tapping one says why ("ask an inventory admin"
for a missing permission). Guests do not see actions they lack the permission for; technical reasons (no
JavaScript, no camera) are explained to them like to everyone else. Templates
render these buttons with `{% disabled_action %}`
(`inventory/templatetags/actions.py`), which also takes other reasons, such as a
location type that cannot be moved, and renders nothing for guests. Buttons that a script makes usable (scanning,
printing the page) use `{% script_action %}` (in Python `script_button`, e.g. the scan buttons of form fields): disabled
for everyone until the script enables them or explains another reason, such as a missing camera.

The [cleanup](item-cleanup.md) of items and categories in the admin checks the permissions of each
change it applies.

Logbooks are not public: the [logbook](logbook.md#permissions-and-personal-data) of an asset is seen by the
local group (`view_logbookentry`), which also enters failures, repairs and notes (`add_logbookentry`); inspections, maintenance and inspection duties need
`inventory.record_inspection`, deleting entries (admin only) `inventory.delete_logbookentry`, both granted one
by one; whoever creates an asset starts its electrical inspection duty by answering the question. Importing the
results of [test devices](test-equipment.md) needs `test_equipment.import_results` besides `record_inspection`. The logbooks of all assets (`/logbook/`) need `inventory.view_logbooks`, which migration `inventory.0060` grants to
`CHANGE_LOG_ACTOR_GROUP`. Embedding images in Markdown texts needs `inventory.add_markdownimage` (local group,
see [Markdown texts](markdown.md)).

[Maps](maps.md#permissions), when turned on: placing storage units, containers and assets needs the
permission to change them; drawing levels, rooms and areas needs `maps.change_building_shape`, floor plans
`maps.add_floorplan` and `maps.change_floorplan`. The local group gets none of the maps permissions.

Item metadata, photos, barcodes and stock entries have separate model permissions.
For example, creating an item at a location requires `add_item` and
`add_itemlocation`. Assets are covered in [Assets](assets.md), including
`view_internal_details` and `dispose_asset`. Moving locations requires `change_location`. Moving a
location's contents (all or some of them) requires `change_location` / `change_itemlocation`
for the moved sub-locations and stock entries and `delete_location` / `delete_itemlocation`
for deleted ones; entries kept in place need nothing. Dissolving the location, i.e. also
deleting it once empty, additionally requires `delete_location`. Permissions are checked
again when confirming the plan. Changing the deleted flag in admin also
requires the corresponding delete permission.

On the inventory pages, `delete_location` covers only locations whose location type
is **deletable outside the admin** (`LocationType.deletable_in_frontend`, set in admin);
this applies to staff too. Locations of other types can only be deleted in the admin.
Migration `inventory.0034` allows it for *Regal*, *Fach/Schub*, *Karton*, *Palette* and
*Schrank*; *Kiste*, *Haus+Etage*, *Raum/Bereich* and new types are admin-only. The
delete options stay visible but disabled, saying why
(`inventory.permissions.location_deletion_denied`); the location details list the
property with the other location type properties.

**Responsibility** is set in dialogs on the pages (pencil beside *Responsible*, shown only to who may change it;
`inventory.permissions.location_responsibility_denied`, `asset_responsibility_denied`): the teams of the
building structure and of storage furniture (spaces and storage units) need `change_location`, also for admin-only
types; those of containers and other locations need `view_internal_details` (whoever may see contact details); the
team and person of an asset need `change_asset` and `view_internal_details`. The change log records them.

Location types marked **admin only** (`LocationType.admin_only`, used for the building
structure, see [Building structure](location-structure.md)) go further: their locations are
created, changed and deleted only in the admin, which requires staff status, their purpose
included. On the inventory pages the overview photo's button stays visible but locked, saying why
(`inventory.permissions.location_edit_denied`); the pencils for purpose and description are
left out whenever they cannot be changed, for this reason or for lack of permission. Their endpoints
answer 403. Such a type
can be neither moveable nor deletable outside the admin. What these locations contain (shelves,
boxes, stock) can still be moved as before.

Locations of types with *number ranges per area* (shelves, cabinets) are created on the location
page of the room or area they stand in, or of a pallet there, which requires `add_location`. So are
boxes, cartons and pallets, on any location that takes sub-locations; they get the next number of
their type. Only the free numbers of
the number range that applies there are offered. The first one of a type in an area reserves the
numbers for it, so `add_location` also lets members reserve numbers that way; changing ranges
otherwise is for admins. See [Building structure](location-structure.md).

Of a location's own details, the inventory pages change the purpose, the description and the
overview photo (`change_location`, each in its own dialog), except for admin-only types (the building
structure); changes of all three are recorded in the [change log](change-log.md), which the local
group sees without who made them (`view_changelog`). Name and short name are
changed in the admin. Short names stay fixed: a changed one is kept as a **former code**
(`LocationFormerCode`), which only admins add or remove; the local group gets no permissions for
them.

Migration `accounts.0002_zam_local_group` creates the reserved **local group**
(`LOCAL_GROUP_NAME`, by default `ZAM-local`) with add and change permissions for
inventory models, but no delete permissions. Its permissions can subsequently be
adjusted in admin. A logged-in user joins this group after detection on the local
network (`imzam/local_network.py`) or when carrying a pending local visit in the
session; that flag is then consumed. Anonymous local visits can be remembered through
the login redirect, but do not permit anonymous editing. Membership belongs to the
user and persists across logins and network changes. SSO claims cannot assign this
reserved group, and SSO updates never remove it. The indicator next to the user name,
`(LOCAL_NETWORK_NAME)` (by default `(ZAM)`), reads group membership rather than
session state.

Local detection matches the client IP against all DNS A records of `das.zam.haus`
by default. The client IP is the first address in `X-Forwarded-For` from the right that is not one of the trusted
proxies (`TRUSTED_PROXIES`, default: loopback and private networks, i.e. nginx and HAProxy in front of it;
`imzam/client_ip.py`), so what a client writes into the header itself is never believed. A proxy with a public
address has to be added to `TRUSTED_PROXIES`, else every request seems to come from it. The same address is used
for the rate limits of problem reports and unknown label IDs and for the print agents' addresses. Configure `LOCAL_NETWORK_SOURCES` as a list in local settings, for example:

```python
LOCAL_NETWORK_SOURCES = ["das.zam.haus", "another.example.org", "192.0.2.5", "198.51.100.0/24", "2001:db8::/32"]
```

Alternatively, set the `LOCAL_NETWORK_SOURCES` environment variable to a comma-separated
list (the former name `ZAM_LOCAL_SOURCES` still works). Literal addresses and CIDR
ranges support IPv4 and IPv6; hostname lookups use IPv4 A records. An empty list
disables new network-based grants. DNS results are cached per worker for
`LOCAL_NETWORK_DNS_CACHE_SECONDS` (default: 60 seconds; 0 disables caching; formerly
`ZAM_LOCAL_DNS_CACHE_SECONDS`). Failed lookups do not match clients or retain expired
addresses; other configured sources still work. Every request is checked, also for
existing members, because label ID accesses record whether they came from the local
network.
