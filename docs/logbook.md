# Logbook

Every unique item has a logbook (`inventory.LogbookEntry`): what people enter by hand about it, such as
inspections, maintenance, failures, repairs, incidents and notes. From the logbook follow when the next
inspection is due, which failures are still open and what is to be followed up; the people responsible
for the unique item are told by email. The [change log](change-log.md) records changes of the inventory
by itself; the logbook is what people report.

## Entries

| Kind | For | Has |
|---|---|---|
| Inspection (*Prüfung*) | e.g. a DGUV V3 test of an electric tool | topic, result, interval, next due date, priority |
| Maintenance (*Wartung*) | e.g. oiling a chain, changing a filter | the same |
| Inspection duty (*Prüfpflicht*) | starting (or ending) a duty without an inspection, e.g. when a machine is put into service, or with the next date from an inspection sticker | topic, interval, next due date, priority |
| Failure (*Ausfall*) | something does not work (any more) | an optional follow-up date |
| Repair (*Reparatur*) | something was repaired | the same |
| Incident (*Besonderes Vorkommnis*) | anything else worth knowing | the same |
| Note (*Notiz*) | | the same |

Every entry has a date (not in the future), a text with the [Markdown editor](markdown.md) (images
included), files (e.g. an inspection report; internal by default) and who did it: the user who enters it,
unless they name someone else, e.g. an outside company.

The website only adds entries; it cannot change or delete them. Mistakes are corrected by a new entry, or
deleted in the admin by someone with `inventory.delete_logbookentry`; the change log keeps what the
deleted entry said.

## Inspection duties

Inspections, maintenance and inspection duties of the same **topic** (e.g. „DGUV V3“, compared without
case) continue each other. The latest of them by date (then by when it was entered, so an old report
entered later changes nothing) says what is due:

- result *OK* or an inspection duty: due on its next due date, which is the date plus the interval unless
  given;
- result *Defect found*: due right away, until a later inspection or maintenance of the topic is OK
  (shown as *re-inspection*);
- no next due date and no interval: no duty any more (an inspection duty entry without both ends a duty).

A unique item can have several topics; there is nothing to set up on the item. The dialog suggests the
topics of the unique item and of the other unique items of the same item, and takes over their interval and
priority. Duties due within `LOGBOOK_DUE_SOON_DAYS` count as coming up.

The **priority** of a duty is optional, marked by a shield in its colour:

- *red* (high): anything that concerns the safety of people;
- *yellow* (medium): at least anything that protects the machine;
- none: everything else, the lowest; there is no explicit low priority.

Lists put the higher priority first; a failure takes the highest priority of the unique item's duties.

## Failures and follow-ups

A failure stays open until a later repair, or an inspection or maintenance without a defect. Any entry that
is not part of a duty can ask to be **followed up** once (*Wiedervorlage*), on a date after its own: from
then on it is pending until an entry settles it (*Settle* opens the dialog for it, `follow_up_of`).

## On the pages

- **Unique item page**: the *Logbook* panel lists the open failure, the duties (with *Enter* for the next
  inspection) and the follow-ups, then all entries; *+* adds one in a dialog (its own page without
  JavaScript). While a failure or defect is open or a duty is due, a notice above the details says so
  (no lock: the unique item stays usable).
- **Item page**: unique items whose logbook needs attention are marked, with their number.
- **Unique items** (`/item/unique/`, [unique items](unique-items.md)): each one's logbook in brief, filtered by
  location and category, also to those whose logbook needs attention.
- **Logbook** (`/logbook/`, *Logbook* in the navbar's *Items* menu), the logbooks of all unique items:
  - *To do*: failures and defects, what is due or overdue, follow-ups and what is coming up, the higher priority
    first, filtered to yellow or red, or red only; it never shows who did something.
  - *History*: all entries with their unique item and its location, newest first (also of unique items removed
    from the inventory), filtered by kind, 50 a page: what has been going on. Who did something is shown as on the unique item's page.

  *Mine*, the default for anyone responsible for something, narrows both to the unique items one is
  responsible for (directly, or through a team at the unique item or its location) and shows everything
  coming up; *All* shows what comes up within a number of days. The item page links to both, narrowed to
  its unique items.

## Who is responsible, and notifications

Responsible for a unique item is, on the first level that names anyone:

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
  `manage.py logbook_digest` sends it now; `--dry-run` lists who would get what and the unique items
  nobody would be told about.

Mails name the unique items and what is to be done, with links, but never who entered or did something.

## Permissions and personal data

| Who | Can |
|---|---|
| Everyone | see the logbook of a unique item, without who did what |
| Local group (`add_logbookentry`, from migration `inventory.0058`) | enter failures, repairs, incidents and notes |
| `inventory.record_inspection` (granted one by one) | also enter inspections, maintenance and inspection duties |
| `CHANGE_LOG_ACTOR_GROUP` (`view_logbooks`, from the migration; also `view_changelog_actor`) | see the logbooks of all unique items (to do and history) and who did what |
| `inventory.view_internal_details` | open internal files |
| `inventory.delete_logbookentry` (granted one by one) | delete entries in the admin |

Who did something is personal data of members: it is shown only with `inventory.view_changelog_actor`, like
who made a change in the change log, and never in mails. The name is kept with the entry; when the account
is deleted, it stays on inspections, maintenance and inspection duties (as proof of who inspected) and is
removed from all other entries.

## Settings

| Setting | Default | |
|---|---|---|
| `LOGBOOK_FALLBACK_EMAIL` | (none) | addresses told about unique items nobody is responsible for, separated by commas |
| `LOGBOOK_DIGEST_CRONTAB` | `0 7 * * 1` | when the digest goes out: minute hour day month weekday, local time |
| `LOGBOOK_DUE_SOON_DAYS` | 30 | how many days ahead duties count as coming up (pages, digest, *All*) |
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS`, `DEFAULT_FROM_EMAIL` | | the SMTP server and sender |

The tasks run on Celery's `default` queue, which the `worker` service of `docker-compose.yml` takes besides
label printing; its `--beat` starts the digest. Without a broker (development), the mail about a failure is
sent within the request and the digest only by the command.

Code: `inventory/models/logbook.py` (entries), `inventory/logbook.py` (what is due, who is responsible),
`inventory/logbook_notify.py` (mails), `inventory/logbook_views.py` (panel, dialog, the logbooks of all unique items).
