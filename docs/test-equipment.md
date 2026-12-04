# Test devices

The results of test devices go into the [logbooks](logbook.md) of the assets, without typing: the electrical tests
(DGUV V3, DIN VDE 0701-0702) of the BENNING ST 760+ for now. The app `test_equipment` does it; the inventory never
imports it (a test checks this), it hooks into the logbook page (slot `logbook.extra`) and writes logbook entries.

## The way of a device

1. **Capture it** ([label IDs](label-ids.md#capturing-with-pre-printed-labels)): stick a pre-printed ZAMid label on it, scan
   it with the phone, choose or name what it is, where it is, take a photo, and answer *Electrical device with a mains
   plug?* with yes: it gets the inspection duty *DGUV V3*, due right away, and is listed as due in the logbook
   (*To do*) until its first test.
2. **Test it** at the test device: create the device under test there with its ZAMid as the identification (*Ident-Nr.*),
   scanned from the label with the tester's QR scanner (the QR code holds `HTTPS://I.ZAM.HAUS/<ID>`; a scanner set to
   another keyboard layout is recognized, see [codes](label-ids.md#codes-what-counts-where)), choose a template or
   procedure and save the result.
3. **The result goes into the logbook** by itself, when someone fetches the device's database (*Fetch now*) or
   uploads the file on the page *Test device results* (link on the logbook page); nothing is fetched by itself: an inspection of the device's topic (*DGUV V3*) with OK or *Defect found*, the
   interval the device has for it, and a text with every step, value and limit, and the visual inspection as a
   checklist. A defect tells the people responsible right away, as any defect does.

The tester is entered **as the device names them**: the BENNING names the user logged in on the device (*Admin* out of
the box). For the logbook to say who tested, each tester needs a user of their own on the device; every device user
gets the same SFTP login, so fetching works whoever is logged in ([setting it up](#fetching-over-sftp)). Names are never
compared with accounts; only a unique identifier links the account: a tester entered as an email address that exactly
one active account has (`services.ACCOUNT_IDENTIFIERS`).

## Never overwritten, everything reported

- Each result is known by its key (BENNING: the device's serial number and the time of the test) once and for all.
  Reading a file again (the next fetch, a backup, an upload) adds only what is new; a known result with other data
  now is reported as *differing* and changes nothing. Logbook entries are append-only anyway.
- Each import has a report: new, into a logbook, known, no asset found, to be checked, differing, unreadable parts
  of the file. *Test device results* lists the imports and everything that waits for someone:
  - **No asset found**: the identification is not the label of an asset (e.g. `Test1`, a label of an item or location,
    or a label not captured yet). A device tested before its label was captured goes in by itself as soon as the
    label is captured (signal `inventory.signals.label_assigned`, after the commit), with the date of the test; the
    duty *to be inspected before use* the capture gave counts as fulfilled by it ([logbook](logbook.md#inspection-duties)).
    Open ones are also looked up again with every import. Settle: scan or type the asset's label.
  - **To be checked**: the device does not say clearly whether it passed (e.g. passed, but the visual inspection
    not), the file names no tester, the asset was removed, the test is dated in the future. Settle: choose the result,
    enter the tester.
  - Either can be **ignored**, with a reason (a trial run, a device not in the inventory).
  - Who fetched or uploaded sees the report right away; nothing is mailed.
- One import of a device at a time (its row is locked: an upload and *Fetch now* at once wait for each other), all of
  it or nothing: an import that fails on the way changes nothing and is listed with its error, as is a file the
  adapter fails on. A result is settled under a lock and read anew first, so one settled meanwhile (an import, a
  second click) never gives a second logbook entry.
- A hint without stopping the import: the test device says the device is private property, the inventory says it is
  ZAM's.

## Test groups

Several devices that belong together can be tested **together in one test**, as agreed with the electrician: e.g. a
desk with an electric lift (SK II), a power strip with USB chargers screwed to it, a 3-way strip in the cable duct, a
monitor with its cable and the cord to the wall socket, tested as one device of protection class I instead of six
times. The one passing test counts for every part: it goes into the logbook of each of them.

1. **Assemble the group** on the phone: *Assemble a test group* (logbook page or *Test device results*; for those
   with `inventory.record_inspection`). Scan the label of every part (camera or handheld scanner); the page shows
   each part with its electrical duty, and refuses what cannot be a part (not an asset, a label not captured yet or
   retired, a removed asset, the code of another group). From two parts on it shows the **code of the group** as a
   QR code.
2. **Test it** at the test device: create the device under test with the group's code as its identification (scan
   the QR code from the phone's screen), choose the procedure the group is tested with (SK I), test.
3. **The import** puts the passing test into the logbook of every part, **all or none**: as an inspection of the
   device's topic, with the same date, interval and protocol, each entry starting with **Combined test of a test
   group** and the parts (with links; its own marked). A part that cannot be found (its label not captured yet, a
   removed asset) keeps the whole group open (*No asset found*): it goes in by itself once the label is captured.

**Only a passing group test is imported.** A failed one tells nothing about which part is defective, so it records no
defect: it is ignored by itself, with the reason, and counted as *Failed test groups* in the import's report. Then:
don't test the group again as it is; test the parts on their own (each with its own label) until the defective one
is found; its failed test goes into its own logbook as *Defect found*, which tells the people responsible, and it is
due until repaired and tested again; take it out of use. The parts that pass go into their logbooks as usual. After
the repair, test the part on its own, or assemble the group anew and test it as a group. The group page says the
same.

**Nothing is stored about a group**: the code is the group, and every test needs every part scanned anew, so the
group tested is always the group as it is now. The code (`groups.py`) is `TG`, the number of parts, and the parts'
label IDs, sorted, each after a `.`: `TG3.ABC123.DEF456.K7R4XD`. Sorted, the same parts give the same code, so the
test device finds its row again next time; any change gives another code. The `.` is the same key on German, US,
Swiss and UK keyboards, so a scanner set to another layout does not garble it; separators typed otherwise, or none,
are read as well. The number makes a code that the test device cut off detectable: it never names fewer parts by
mistake, but waits as *To be checked*; settle it by scanning the whole code from the group page into the label
field. The firmware declares the identification as `nvarchar(50)` (SQLite does not enforce it): how many characters
a scan keeps on the ST 760+ is still to be tried; the page allows up to 20 parts (about 145 characters). The sync
neither writes nor reads group rows on the device; each part's own row gets the date of the group test from the
logbook, as with any test the device does not know.

## BENNING ST 755+ / ST 760+

The device keeps everything in an SQLite database on its SD card or USB stick: `<name>.db` (and copies in
`Backups/<name>_Backup.NNN`, which are never fetched). The adapter (`adapters/benning_st7xx.py`) reads it read only
and was calibrated with a real database (DB version 18, firmware 1.19, GUI 1.11):

- One test is one row of `Sequences`; `success` says whether it passed, `viewTestOk` whether the visual inspection
  did. `Ergebnisse_Pruefablauf_Ok` does not (it was 0 for a passed test).
- Steps (`SqProcedures`: RPE, RISO-1, Funkt., …) with what they measured (`SqProcValues`, as the device shows it,
  with the unit); limits come from `Ergebnisse` (`*_gw_*`) for the steps in `LIMITS`.
- The firmware adds columns over time, so columns are read by name; missing ones count as empty.
- Never read: the customers (`Kunden`, with addresses), the users, the remark on the device (it can name the owner).
- Still to learn from tests of each kind: what failed tests, a failed visual inspection and the codes of
  `Ergebnisse_Pruefung` (kind of test) look like; until then, unclear results wait to be checked, and the kind of test
  is shown as its number.

The MA 4 (CEE adapter for three-phase devices and extension leads) writes no data of its own: its tests are results
of the ST 760+ like any other.

### Fetching over SFTP

The ST 760+ is an SFTP server and offers exactly what is on its SD card. The inventory fetches **only the database
file set with the device** (*database file*, e.g. `ZAM Test.db`; `--list` shows what the device offers), only reading,
and only when it changed. Backups (`Backups/<name>_Backup.NNN`) and other databases are never fetched. **While the
database is open on the device, SFTP refuses it** ("File is already exclusively open"; tried on the real device): the
fetch then stops with that error and says how to let go of it (`Adapter.release_hint`). A file caught half written
is fetched again next time. A device that cannot be reached (switched off) is normal and only noted (*last
reached*); other errors (password, host key, missing file) are shown on the page and in the admin.

**Letting go of the database on the device** (firmware 1.19, found on the real device and in its logs, 2026-11-27):

- Close it in the **Automatikprüfung**: choose the database line, press *Schließen*. The file is free then, and the
  database opens again afterwards as usual.
- Not under *Einstellungen → Datenbank verwalten → Schließen*: the file is free too, but afterwards no database opens
  ("Die Datenbank … konnte nicht gelesen werden", creating one: "Allgemeiner Fehler!") until the device is restarted,
  which opens the last database by itself. The device's log shows an `ObjectDisposedException` in
  `Program.set_AppDb` (reported to BENNING).
- Switching to another database does not free the one before: it stays locked until a restart.
- SFTP takes only the login of the user logged in on the device: its server is started for that user, with the SD
  card as its root. Each device user has an *SFTP username* and *SFTP password* of their own (user management, apart
  from the password for logging in on the device; firmware table `Users` in `user.db` on the internal flash, which SFTP
  cannot reach, so users cannot be set up through a database file). *Einstellungen → Information → Backup
  Logdateien* copies the device's logs to `Logs/` on the SD card.

So: on the device close the database in the Automatikprüfung, then *Fetch now* or *Sync now*, then open it there again.

Setting it up:

1. On the device (*Einstellungen → Benutzerverwaltung*, as Admin): one user per tester, and on **every** device user
   the **same SFTP username and SFTP password**, used nowhere else (with network access), so the inventory fetches
   whoever is logged in; set it on each new user too. Testers with the role *User* never see user management, so
   never see it. Change the password of *Admin* (the factory one is public in the device's update package).
2. Admin → *Test devices* → add: kind *BENNING ST 755+ / ST 760+*, fetched by *SFTP*, host, port 22, that SFTP
   username and password, the database file, and the logbook topic (*DGUV V3*). The password is kept in the database
   as plain text (the device needs it as it is), so it is used nowhere else; the admin shows it as dots.
3. `manage.py test_equipment_fetch --device "ST 760+" --show-host-key`; compare the key with the device and enter it
   in the admin (only that key is accepted afterwards). `--list` shows what the device offers, to choose the file.
4. The server must reach the device's address; *Fetch now* on the page (or `manage.py test_equipment_fetch`) fetches
   what is new.
5. To tell the device what to test, switch on *write devices under test to it*: the page then has **Sync now** instead
   of *Fetch now* (one button: a sync imports first, and writes nothing when nothing changes). Off, the device is only
   read.

Without SFTP, upload the `.db` file from the SD card or USB stick on the page (a backup does no harm).

### Syncing: the device knows what to test

The device has no interface but its database, which it holds exclusively while it is open: telling it about the
assets needs the database closed for a moment. **Sync now** on the page (for a device with *write devices under test
to it*; or `manage.py test_equipment_sync --device NAME`), with the database let go of on the device (see above), then
opened there again:

1. The database is fetched and **imported first**; if the import fails, nothing is written.
2. **Learned** from it: the procedures the device offers (`Pruefung`, to choose from), and for each item what the
   device tested one of its assets with (procedure, protection class, cable length, manufacturer, …: the *test
   profile*, `TestProfile`), unless one was set by hand; and whether its label is scanned as the QR code's URL or as
   the bare ID (a cable wrap label: the scanner sends `HTTPS://I.ZAM.HAUS/K7R4XD` or `K7R4XD`, in capitals). So the
   tester chooses the procedure on the device once, for the first asset of an item, and the next sync gives it to the
   item's other assets. *What the items are tested with* (from the test device on the page) lists them; there it can
   also be set by hand (from the device's procedures, with the cable length) or left to be learned again.
3. **Written** into a copy, for each active asset with entries of the device's topic (the answer *yes* to
   *Electrical device with a mains plug?*, or a test):
   - found by its label in any form (`Geraete_ID`); a new row otherwise, identified as its label is scanned (the
     item's profile says which form). An asset without a label is reported, not written.
   - always from the inventory: its name (item – name), its room as the department (the device's own `Departments`,
     created by name like the device does; filterable on the device), private property (yes/no only), out of service
     once removed from the inventory.
   - the logbook's last test, next due date and interval, only where the logbook knows a later test than the device
     (tested elsewhere, typed in), and for new rows; so the device shows the last state for repeat tests.
   - what to test (the profile) only where the device has not tested the asset yet: what was chosen on the device when
     testing is never changed. A new row without a profile gets what the device gives a new one; the procedure is
     chosen there with the first test.
   - never: remarks (`Geraete_Bemerkung`), results, anything outside `Geraete`, `Departments`, `Manufacturers` and
     `Kunden` (the customer named with the device, else the device's first one). A row the inventory inserted and the
     device has not used is removed again when the device made its own for the same asset (its other label was
     scanned); other doubles are reported.
4. **Put back** only if something changed and the device's file is still as fetched: uploaded beside it
   (`<name>.inventar-tmp`), checked, then renamed over it. The fetched file is kept on the server (the last 10 per
   device, `TEST_EQUIPMENT_SYNC_DIR`); the device keeps its own backups too.

The report says what was imported, learned and written, the new departments, the items without a procedure, doubles
and assets without a label. Found on the real device (2026-11-27): a closed database can be read; a new row of the
device has interval 12 months, VDE 1, visual inspection on, cable 5 m × 1.5 mm² with 3 (SK I) or 2 (SK II) wires,
which a new row of the inventory gets too. Still to try on the device before syncing into the real database: a sync
into a database of its own (e.g. `Inventar-Test.db` as the device's file), whether the rows read well there and
whether its SFTP server can rename over a file (otherwise the file is removed and the new one renamed).

## Other test devices

Other devices, other vendors, other ways and formats fit in as an **adapter** (`adapters/`): a class with a `slug`,
the file patterns, `detect(path)` and `read(path)`, which yields neutral `Result`s (key, identification, time,
passed, steps with measurements and limits, checks, tester, …) and `Fault`s for what it cannot read; registered in
`apps.TestEquipmentConfig.ready()`. An adapter that can be told what to test sets `syncs` and implements `catalog`,
`objects`, `profile_from_catalog`, `profile_label` and `write` (neutral `DeviceObject`, `ObjectData`, `Change`; the
profile is the adapter's own data). A way to get the files other than an upload is a **transport** (`transports/`:
`fetch`, `listing`, `host_key`, and `put` where it can write back), e.g. a shared folder or an HTTP export. The tests use a made-up CSV adapter to keep
the import independent of BENNING.

`manage.py test_equipment_import --device NAME FILE [--dry-run]` imports a file with the report on the console.

## Permissions and personal data

| Who | Can |
|---|---|
| `test_equipment.import_results` and `inventory.record_inspection` (granted one by one) | the page: fetch, upload, settle and ignore results; sync; set what items are tested with |
| `inventory.record_inspection` | assemble a test group (its page stores nothing) |
| Admins | add test devices; see imports and results (read only) |

Who tested is personal data of members. It is kept with a result only while it is open, then only in the logbook
entry (shown there as any performer: with `inventory.view_changelog_actor`); the page never shows it.
Nothing of the app is in the [public data export](data-export.md).

## Settings

| Setting | Default | |
|---|---|---|
| `LOGBOOK_ELECTRICAL_TOPIC` | `DGUV V3` | the topic of the duty the question *Electrical device with a mains plug?* starts |
| `TEST_EQUIPMENT_SYNC_DIR` | `data/test-equipment` | where the files fetched for a sync are kept (the last 10 per device; not in backups) |
