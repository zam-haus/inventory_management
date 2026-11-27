# Documentation

How the ZAM inventory works, feature by feature. Setup is covered in the
[project README](../README.md), running the production server in [ops/README.md](../ops/README.md).

* [Concepts](concepts.md): bulk items vs. assets, locations, initial data collection
* [Help page](help-page.md): the help for users at `/help/`, one template per language, location types from the database; “More about this” links
* [Location purpose and photo](locations.md): how locations are shown (purpose or name first, code chip after it), overview photo
* [Building structure](location-structure.md): levels, rooms and areas, axes, fire load, responsible teams, categories, number ranges; overview command
* [Standortregeln](standortregeln.md) (deutsch): wie das ZAM Häuser, Ebenen, Räume und Bereiche codiert und benennt
* [Quick-items](quick-items.md): items known only by name, edited in the location list
* [Stock changes](stock-changes.md): the stock change (cart) dialog
* [Change log](change-log.md): every change of items, assets, stock and locations, and printed labels; who sees what
* [Assets](assets.md): serialized items (*Einzelartikel*) and their single objects (*Einzelobjekte*) with their own label ID and owner
* [Logbook](logbook.md): inspections, maintenance, failures and follow-ups of assets; what is due, who is responsible, email notifications
* [Test devices](test-equipment.md): results of test devices (BENNING ST 760+, electrical tests) into the logbooks, fetched over SFTP or uploaded; adapters for other devices
* [Markdown texts](markdown.md): the WYSIWYG editor of descriptions, notes and logbook texts, embedded images
* [Label IDs](label-ids.md): permanent IDs on labels (shown as *ZAMid*), resolver, lifecycle and label PNGs
* [Link previews](link-previews.md): what a shared link shows in a chat (OpenGraph tags), map links with a picture of the map
* [Search](search.md): one search over locations, items and assets, results while typing; never internal information
* [Text recognition on photos](ocr.md): text lines found by a detection model and read by Tesseract, EAN barcodes; for the search
* [Maps](maps.md) (optional): floor plans of the levels, positions of building parts, storage units, containers and assets; placing with a click
* [Item and location trees](trees.md): items by category and the location tree, to browse
* [Cleaning up items and categories](item-cleanup.md): export for outside processing, proposals reviewed change by change and applied
* [Camera scanning](camera-scanning.md): QR and barcode scanning in the browser
* [Permissions](permissions.md): model permissions, the local group and network detection
* [Label printing](label-printing.md): printers, label material and ribbons, the print queue, print agent and simulator;
  a Raspberry Pi as print agent: [ops/raspberry-pi/](../ops/raspberry-pi/README.md)
* [Installable app](installable-app.md): manifest, offline page and its service worker
* [Error pages](error-pages.md): 404, 403, the failed form check, 400 and 500; which stand alone
* [Logo and icons](branding/README.md): source design and how the served icons and the ZAMid web font are derived
* [Design rules](design-rules.md): when text is blue, underlined or bold; how a ZAMid looks on the web and on labels
* [Icons and action buttons](icons.md): Bootstrap Icons instead of emojis, the agreed meaning of each icon, filled vs. outlined actions and the actions menu
* [Data export](data-export.md): a copy of the inventory without personal data for development databases
* [Reporting problems](problem-reports.md): users report technical problems by mail to the admins, with screenshot,
  address and what went wrong in the browser
