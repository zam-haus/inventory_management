# Logbook

Every asset has a logbook (`inventory.LogbookEntry`): what people enter by hand about it, such as
inspections or maintenance, failures, repairs and notes. From the logbook follow when the next
inspection is due, which failures are still open and what is to be followed up; the people responsible
for the asset are told by email. The [change log](change-log.md) records changes of the inventory
by itself; the logbook is what people report.

## Entries

| Kind | For | Has | Does |
|---|---|---|---|
| Inspection or maintenance (*Prüfung/Wartung*) | e.g. a DGUV V3 test, checking the guards, an oil change; the topic says which | topic, result, interval, next due date, priority | continues its topic; *Defect found* makes it due right away and tells the people responsible; *OK* closes a failure |
| Inspection duty (*Prüfpflicht*) | starting (or ending) a duty without an inspection, e.g. when a machine is put into service, or with the next date from an inspection sticker | topic, interval, next due date, priority (no result) | starts or ends the duty of its topic; closes no failure |
| Failure (*Ausfall*) | something does not work (any more) or is not safe to use | an optional follow-up date | stays open, tells the people responsible right away, takes the asset's highest priority |
| Repair (*Reparatur*) | something was repaired | the same | closes an open failure |
| Note (*Notiz*) | anything else worth knowing, e.g. a near miss | the same | nothing of its own |

Only what needs its own data, logic or display is a kind of its own: inspections and maintenance were one kind
from the start of the logbook, as the topic already says what was done; a near miss or an accident is a note,
whose text says what happened (it would become a kind of its own once it should do something, e.g. tell
the people responsible right away).

When to use which kind (`models/logbook.py`, `KIND_HELP`) is told in the dialog: the chosen kind's line below the
field, all of them under *Which kind fits?*; and on the [help page](help-page.md) (section *Logbuch*, linked
at the end of the logbook panel), with topics, intervals, priorities and follow-ups.

Every entry has a date (not in the future), a text with the [Markdown editor](markdown.md) (images
included), files (e.g. an inspection report; internal by default) and who did it: the user who enters it,
unless they name someone else, e.g. an outside company. Files can be chosen several at a time and one choice
after another, e.g. from different folders: each choice adds to the list below the field, where each file can
be removed again (`multiple_files.js`, for every `MultipleFileInput`).

The website only adds entries; it cannot change or delete them. Mistakes are corrected by a new entry, or
deleted in the admin by someone with `inventory.delete_logbookentry`; the change log keeps what the
deleted entry said.

## Inspection duties

Inspections, maintenance and inspection duties of the same **topic** (e.g. „DGUV V3“, compared without
case) continue each other. The latest of them by date (then by when it was entered, so an old report
entered later changes nothing) says what is due, with one exception below (an inspection duty due on its own date):

- result *OK* or an inspection duty: due on its next due date, which is the date plus the interval unless
  given. The interval is kept in days and entered as days, weeks (7 days), months (30) or years (365); it is
  shown in the largest of these that fits evenly (730 days: every 2 years). Without one, the topic is done
  irregularly;
- result *Defect found*: due right away, until a later inspection or maintenance of the topic is OK
  (shown as *re-inspection*);
- no next due date and no interval: no duty any more (an inspection duty entry without both ends a duty).

An inspection duty may be due on its own date (other entries' next dates come after theirs): a new asset that is
**an electrical device with a mains plug** gets the duty *DGUV V3* (`LOGBOOK_ELECTRICAL_TOPIC`), due right away, so it is
listed as due until its first test. Such a duty, due on its own date, is also fulfilled by an inspection
**entered after it but dated earlier**: a device tested before it was captured, whose result came in afterwards (from a
[test device](test-equipment.md) or typed in). Then that inspection's date and interval say when it is due next
(`logbook.statuses`); one entered before the duty does not fulfil it.

The question is asked, without a default, wherever an asset is created (the new asset's form, a new serialized
item's first asset, capturing with a pre-printed label, a bulk item that becomes a serialized item, the admin; all
through `new_assets.complete`, which also gives the label ID); yes is preselected when assets of its item have the
topic already. The duty takes interval and priority from the topic's template, else red without an interval (`logbook.start_inspection_duty`). As part of creating the asset it needs no `inventory.record_inspection`.
The results of test devices come in as inspections by themselves ([test devices](test-equipment.md)).

An asset can have several topics; there is nothing to set up on the item. Below the topic, a new entry without a
topic given (not by *Enter* of a due duty, nor `?topic=`) offers chips to tap: first the topics used for the item
(on this asset or another one of the item), whose interval and priority it takes over; then, while the asset has
fewer than 5 entries (`TYPICAL_WHILE_ENTRIES_BELOW`), three typical topics: those used on the most assets of
the inventory (inspections, maintenance and inspection duties), filled up from the topics with a template, then
`logbook.TYPICAL_TOPICS`, while few are used (`logbook_views.typical_topics`). A typical topic suggests the highest priority it was given, or
the built-in one (red for the safety of people, yellow for the machine), and no interval, which depends on the
asset. Any other topic can be typed. Duties due within `LOGBOOK_DUE_SOON_DAYS` count as coming up.

**Topic templates** (*Logbuch-Themenvorlagen*, `LogbookTemplate`, kept in the admin beside the logbook entries) say what a new entry of a topic
starts with: a text, typically a [checklist](markdown.md) of what to check, and optionally an interval and a
priority; and *how it is done* (Markdown, e.g. who may do it and a link to the information of the accident
insurance), which the dialog shows below the topic while it is chosen, with links opening in a new tab; it is
never kept with the entry. Choosing the topic in the dialog (by its chip or by typing it) takes the text over while the entry's
text is empty; a text that is still exactly the template of the topic before is replaced by the new topic's
template, or emptied if that topic has none; a text someone changed stays. The priority is a choice beside the topic,
which brings it (from the topic's previous entry; if that has none or there is none, from its template), with
what the colours are for below it (red: prevent injuries, yellow: prevent damage to property); the result comes after the text, the
interval and next due date at the end, after who did it and the files. The interval and
priority are suggested where the asset's own entries of the topic suggest none, and topics with a template come
first among the typical topics while few are used. One template per topic (without case; on SQLite only ASCII
letters are compared without case). Migration `inventory.0060` brings *Leiterprüfung* (yearly, red; DGUV
Information 208-016) and *DGUV V3* (red, no interval: it depends on the device and where it is used; DGUV
Information 203-070 and 203-071). Their checklists name what to check, not limit values: those are in the linked
information.

The **priority** of a duty is optional, marked by a shield in its colour:

- *red* (high): anything that concerns the safety of people;
- *yellow* (medium): at least anything that protects the machine;
- none: everything else, the lowest; there is no explicit low priority.

Lists put the higher priority first; a failure takes the highest priority of the asset's duties.

## Failures and follow-ups

A failure stays open until a later repair, or an inspection or maintenance without a defect. Any entry that
is not part of a duty can ask to be **followed up** once (*Wiedervorlage*), on a date after its own: from
then on it is pending until an entry settles it (*Settle* opens the dialog for it, `follow_up_of`).

## On the pages

- **Asset page**: the *Logbook* panel lists the open failure, the duties (with *Enter* for the next
  inspection) and the follow-ups, then all entries; *+* adds one in a dialog (its own page without
  JavaScript). While a failure or defect is open or a duty is due, a notice above the details says so
  (no lock: the asset stays usable).
- **Item page**: assets whose logbook needs attention are marked, with their number.
- **Assets** (`/asset/`, [assets](assets.md)): each one's logbook in brief, filtered by
  location and category, also to those whose logbook needs attention.
- **Logbook** (`/logbook/`, *Logbook* in the navbar's *Items* menu), the logbooks of all assets:
  - *To do*: failures and defects, what is due or overdue, follow-ups and what is coming up, the higher priority
    first, filtered to yellow or red, or red only; it never shows who did something.
  - *History*: all entries with their asset and its location, newest first (also of assets removed
    from the inventory), filtered by kind, 50 a page: what has been going on. Who did something is shown as on the asset's page.

  *Mine*, the default for anyone responsible for something, narrows both to the assets one is
  responsible for (directly, or through a team at the asset or its location) and shows everything
  coming up; *All* shows what comes up within a number of days. The item page links to both, narrowed to
  its assets.

## Who is responsible, and notifications

Responsible for an asset is, on the first level that names anyone:

1. its responsible person and responsible team;
2. the responsible teams of its location, inherited from the locations above it
   ([Building structure](location-structure.md));
3. for notifications only: `LOGBOOK_FALLBACK_EMAIL`.

Teams are told through their own addresses (`Team.emails`, e.g. a mailing list, several allowed), never
through their members: memberships only ever grow. A person is told at their account's address if the
account is active and the address verified. A level whose people and teams have no address counts as
none, so the next one is told.

- **Right away**: a failure, or an inspection or maintenance with a defect (a Celery task started when the
  entry is saved).
- **Digest** (Celery beat at `LOGBOOK_DIGEST_CRONTAB`, by default Monday 7:00): every other new entry, and
  what is due or coming up, one mail per address. An entry counts as told once every address took its mail;
  otherwise the next digest tries again (also for a failure whose immediate mail could not be sent).
  `manage.py logbook_digest` sends it now; `--dry-run` lists who would get what and the assets
  nobody would be told about.

Mails name the assets and what is to be done, with links, but never who entered or did something.

## Permissions and personal data

| Who | Can |
|---|---|
| Everyone | nothing: logbooks are not public |
| Local group (`view_logbookentry`, `add_logbookentry`, from migration `inventory.0060`) | see the logbook of an asset (what is due, entries, files, its entries in the change log), without who did what; enter failures, repairs and notes |
| `inventory.record_inspection` (granted one by one) | also enter inspections, maintenance and inspection duties |
| `CHANGE_LOG_ACTOR_GROUP` (`view_logbooks`, from the migration; also `view_changelog_actor`) | see the logbooks of all assets (to do and history; also each asset's) and who did what |
| `inventory.view_internal_details` | open internal files |
| `inventory.delete_logbookentry` (granted one by one) | delete entries in the admin |
| Whoever creates an asset (`inventory.add_asset`) | start the electrical inspection duty of it, by answering the question with yes |
| `test_equipment.import_results` with `inventory.record_inspection` | import the results of [test devices](test-equipment.md) as inspections |

Without the permission to see logbooks (`logbook_views.can_view`), the asset's page, the item's page and the
assets page show nothing of them (no panel, no notice before use, no marks, no *Logbook needs attention* filter),
their files are refused and the change log leaves their entries out. The [public data export](data-export.md)
leaves logbooks out as well.

Who did something is personal data of members: it is shown only with `inventory.view_changelog_actor`, like
who made a change in the change log, and never in mails. The name is kept with the entry; when the account
is deleted, it stays on inspections, maintenance and inspection duties (as proof of who inspected) and is
removed from all other entries.

## Settings

| Setting | Default | |
|---|---|---|
| `LOGBOOK_ELECTRICAL_TOPIC` | `DGUV V3` | the topic of the duty a new electrical device gets |
| `LOGBOOK_FALLBACK_EMAIL` | (none) | addresses told about assets nobody is responsible for, separated by commas |
| `LOGBOOK_DIGEST_CRONTAB` | `0 7 * * 1` | when the digest goes out: minute hour day month weekday, local time |
| `LOGBOOK_DUE_SOON_DAYS` | 30 | how many days ahead duties count as coming up (pages, digest, *All*) |
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS`, `DEFAULT_FROM_EMAIL` | | the SMTP server and sender |

The tasks run on Celery's `default` queue, which the `worker` service of `docker-compose.yml` takes besides
label printing; its `--beat` starts the digest. Without a broker (development), the mail about a failure is
sent within the request and the digest only by the command.

Code: `inventory/models/logbook.py` (entries), `inventory/logbook.py` (what is due, who is responsible),
`inventory/logbook_notify.py` (mails), `inventory/logbook_views.py` (panel, dialog, the logbooks of all assets).
