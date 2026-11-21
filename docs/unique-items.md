# Unique items

Terms: an **item** (*Sache*) is either a **bulk item** (*Mengenartikel*),
counted per location, or a **serialized item** (*Einzelartikel*), tracked as
**unique items** (*Einzelobjekte*): single physical objects such as fire
extinguishers, machines, IT hardware, anything with a power cord, or special and
expensive tools. The serialized item holds what its unique items share
(description, photos, files, default usage level); each unique item has exactly
one location and its own [label ID](label-ids.md). An item never has both stock
entries and unique items; its kind can only change while it has neither.

In code the kind is `Item.Kind.SERIALIZED` (`"serialized"`, `Item.is_serialized`);
`UniqueItem` and everything named `unique_item` is the single object. Before
migration `inventory.0051` the kind was called `"unique"`, which shared its
name (and its German label *Einzelobjekte*) with the objects.

* **From a bulk item:** a bulk item with exactly one piece at exactly one location (not an estimate), or a
  quick-item (unknown amount at its one location), can become a serialized item: "Convert into a unique item" on
  its page or in the quick-item's row on the location page ([quick-items](quick-items.md)) (`serialize_item`,
  `unique_item_views.serialize`; needs `change_item`, `change_stock`, `add_uniqueitem` and `claim_labelid`, else
  the button is disabled and says why). The stock entry goes (change log: reason "Other", note "Became a unique
  item"), the item is no longer for sale, and one unique item comes at that location, with the item's purchase
  date, price and source, its photos and files, and a label ID chosen as for a new unique item. A label ID the item
  itself has (from printing a price label) stays with the item. There is no way back.
* **Creating:** a new serialized item is created together with its
  first unique item (location and label ID), just as a bulk item needs its first
  stock entry; the first unique item's page then shows the label to print.
  A unique item always gets its label ID when it is created, either
  a pre-printed label (scan it: the claim page offers *New unique item*, or enter
  it in the form) or a newly generated ID whose label is then shown on the unique
  item's page for printing. If the item does not exist yet, the item search
  offers *Create new item* as its last entry (requires `inventory.add_item`),
  both in the unique item form and on the claim page; the new item is only
  created when the unique item is saved.
  *New unique item* takes two steps: first its item (`/item/unique/create/item`: one found in the search, or a new
  one with its category, description and briefing requirement), then the unique item itself, with what its item
  says shown before the fields it goes with. A new item from step 1 is kept in the session until step 2 saves it
  together with the unique item; nothing is created before. Opening `/item/unique/create` without an item leads to
  step 1 (keeping `?location=`); a form sent there without `?item=`/`?new=` still names its item itself.
  Creating requires `inventory.add_uniqueitem` and
  `inventory.claim_labelid`; migration `inventory.0023` grants `add`/`change` on
  unique items to the local group (photos and files use the item permissions they
  already have). The admin generates an ID when a
  unique item is added without `?label_id=`.
* **Name:** optional, to tell unique items of one item apart ("blue", "spare for the workshop").
  A unique item is always shown as the item's name, its own name if it has one, and its label ID:
  "Akkuschrauber blau K7R-4XD" (`UniqueItem.__str__`), in every list too, also under the item itself
  (`UniqueItem.name_html`): item and own name as one name, the label ID after it in bold monospace (without one its
  number, "#12", grey). A link to it holds the name only, the label ID follows outside it; the heading of its page is
  no link, the breadcrumb leads to the item ([design rules](design-rules.md#the-zamid)).
* **Details:** briefing requirement (*Einweisungspflicht*; empty uses the item's):
  green (check mark) free to use, no briefing required; yellow (exclamation mark) use with care, ask if in
  doubt; red (cross) use only after a briefing. Lists show the coloured icon with
  the explanation on hover, detail pages the explanation itself,
  warranty, notes, responsible team and person, owner, purchase date, price and
  source, files. Team and person can also be changed in a dialog on its page (pencil beside *Responsible*, for who may
  change unique items and see contact details). Without a team of its own the teams of its location are responsible, as a location takes those of
  the one it is in (`UniqueItem.effective_responsible_teams`): its page and the item's list show them with "from
  <location>", and the form's empty choice names them ("As for its location: …"). The form of a unique item also
  shows what its item says for all of its unique items (category, name, briefing requirement, barcodes, the number of
  its photos and files, description), read only, with "Edit item" opening the item's form in a new tab. Without an owner a unique item belongs to the ZAM and no
  ownership is shown. The owner is set when the unique item is created; after
  that only admins or users with `inventory.change_uniqueitem_owner` can change
  it (frontend and admin). Teams (**Admin → Accounts → Teams**) are account groups
  marked as teams; since directory group membership is only ever added, a team
  is a public label, not a permission.
* **Visibility:** pages are public. The team and the *first names* of the owner
  and responsible person are public. Full names, e-mail addresses, the owner's
  contact details and purchase prices (of unique items, and the last purchase
  price of items) are shown, and editable, only with
  `inventory.view_internal_details`; without it those fields are not part of the
  forms. The user search used by these fields requires the same permission.
  Pages still show that such information exists: the hidden part is replaced
  by an *internal* chip. Link previews in chats show even less: the item's
  description, never notes, teams or names ([link previews](link-previews.md)).
* **Files and photos** belong to an item, either to the item in general (e.g. a
  manual) or to one of its unique items (e.g. that object's invoice). Both forms
  let you choose: the item form offers its unique items per row, the unique item
  form offers "this unique item" or "the item in general", also for existing
  rows. The item page shows the general ones; a unique item's page shows its own
  first, then the general ones marked *general*. One photo per level can be
  primary; it is shown first. New items start with one photo row; *Add another
  photo/file* adds rows before saving.
* **Internal documents:** files are public unless flagged as *internal
  document*. Internal documents need `inventory.view_internal_details`: without
  it, pages list their name without a link, the download answers 403 (or asks to
  log in), and edit forms leave them out. Files are stored as
  `media/documents/<random UUID>/<file name>` and only served through
  `/item/file/<pk>`; `nginx.conf` denies `/media/documents/` so they cannot be
  fetched directly. Formats that could run in the browser (e.g. HTML, SVG) are
  always downloaded. Migration `inventory.0023` moved existing files there.
* **Logbook:** inspections, maintenance, failures, repairs and notes, with what is due and who is told,
  are entered in the unique item's [logbook](logbook.md).
* **History:** creation, moves, changes (owner included), label IDs, printed labels and removal
  are recorded in the [change log](change-log.md), which the page shows to those allowed to see
  it. Owner accounts and contact details are internal there as on the unique item; first names
  are not. An account that owns a unique item cannot be deleted (`PROTECT`); change the owner
  first, so the hand-over is recorded.
* `manage.py label_id_check --missing` lists unique items whose ID was retired and
  that need a replacement label.
* **All unique items** (`/item/unique/`, *Unique items* in the navbar's *Items* menu; public): those in the
  inventory by item, as result rows like the search's (`results/list.html`: name and ZAMid, category, location,
  photo), each with its responsible team and its logbook in brief (an open failure, each inspection duty with its
  state, follow-ups due; `logbook_brief.html`); 50 at first, the next ones loaded while scrolling (`?offset=`).
  Filters: a location (with everything in it, also by scanning its label) and a category (with its
  subcategories), then chips like the search's kinds: *Logbook needs attention*; logged in also *Mine* (the
  default for anyone responsible for some: those one is responsible for, as in the [logbook](logbook.md),
  directly or through a team at the unique item or its location; `logbook.responsible_filter`) or *All*. The
  results follow as the filters change (`unique_item_list.js`, `?partial=1`), and so does the address.
* **Item search:** for serialized items, the locations column lists
  each unique item's name, label ID and location; searching for a unique item's name, or for a
  location name or identifier, also finds them.
* **URLs:** `/item/unique/` (all), `/item/unique/<pk>` (with `/update`, `/notes` and `/dispose`),
  `/item/unique/create/item` (step 1) and `/item/unique/create?item=<pk>&location=<pk>` (step 2); new items take `?kind=bulk` or
  `?kind=serialized` on `/item/create` (the former `?kind=unique` still works).
