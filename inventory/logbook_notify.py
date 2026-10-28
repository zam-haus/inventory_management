"""
Telling the responsible people about the logbooks (docs/logbook.md), by email to their addresses (logbook.responsible):

- right away about a failure or a defect found (notify_entry, a task started when the entry is made);
- in a digest about every other new entry and about what is due or coming up (send_digest, from Celery beat at
  LOGBOOK_DIGEST_CRONTAB, or manage.py logbook_digest).

An entry counts as told (notified_at) once every address it went to took the mail; otherwise the next digest tries
again. Mails never name who made or did an entry.
"""
import logging
from collections import defaultdict
from dataclasses import dataclass, field

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from . import logbook
from .models import LogbookEntry, UniqueItem

logger = logging.getLogger(__name__)


def is_urgent(entry):
    return entry.kind == LogbookEntry.Kind.FAILURE or entry.result == LogbookEntry.Result.DEFECT


def entry_created(entry):
    """Called for a new entry: a failure or defect is told right away, once the entry is saved."""
    if is_urgent(entry):
        from .tasks import notify_logbook_entry
        transaction.on_commit(lambda: notify_logbook_entry.delay(entry.pk))


def page_url(unique_item):
    return settings.DEFAULT_URL.rstrip("/") + reverse("view_unique_item", args=[unique_item.pk]) + "#logbook"


def _send(subject, template, context, addresses):
    """One mail per address (they do not see each other); the addresses that failed."""
    with translation.override(settings.LANGUAGE_CODE):
        body = render_to_string(template, context)
    failed = []
    for address in addresses:
        try:
            send_mail(subject, body, None, [address])
        except Exception:  # an unreachable server or a refused address must not stop the others
            logger.exception("Logbook: could not send %r to %s", subject, address)
            failed.append(address)
    return failed


def notify_entry(entry_id):
    """The mail about a failure or defect; it falls back to the digest if it could not be sent."""
    entry = (LogbookEntry.objects.select_related("unique_item__item", "unique_item__location",
                                                 "unique_item__responsible_user", "unique_item__responsible_team")
             .filter(pk=entry_id, notified_at__isnull=True).first())
    if entry is None or entry.unique_item.is_disposed:
        return False
    addresses = logbook.responsible(entry.unique_item).addresses
    if not addresses:
        logger.warning("Logbook: nobody to tell about %s of %s", entry, entry.unique_item)
        return False
    with translation.override(settings.LANGUAGE_CODE):
        subject = _("[Inventory] %(entry)s: %(unique_item)s") % {"entry": entry, "unique_item": entry.unique_item}
    entry.unique_item.logbook_url = page_url(entry.unique_item)
    if _send(subject, "inventory/email/logbook_entry.txt", {"entry": entry}, addresses):
        return False
    LogbookEntry.objects.filter(pk=entry.pk).update(notified_at=timezone.now())
    return True


@dataclass
class Digest:
    """What one address is told about."""
    entries: list = field(default_factory=list)
    groups: dict = field(default_factory=lambda: defaultdict(list))


@dataclass
class DigestRun:
    digests: dict  # address -> Digest
    entry_addresses: dict  # new entry -> the addresses it goes to
    unreached: list  # unique items with something to tell but nobody to tell it
    failed: list = field(default_factory=list)  # addresses whose mail could not be sent


def collect_digest():
    """Who is told what: the new entries (not told yet) and what is due or coming up, by address."""
    new = list(LogbookEntry.objects.filter(notified_at__isnull=True, unique_item__disposed_at__isnull=True)
               .order_by("occurred_on", "created_at"))
    unique_items = {unique_item.pk: unique_item for unique_item in logbook.candidates()}
    missing = {entry.unique_item_id for entry in new} - set(unique_items)
    for unique_item in UniqueItem.active.filter(pk__in=missing).select_related(
            "item", "location", "responsible_user", "responsible_team__group"):
        unique_items[unique_item.pk] = unique_item
    for unique_item in unique_items.values():
        unique_item.logbook_url = page_url(unique_item)
    things = defaultdict(lambda: ([], defaultdict(list)))  # unique item ID -> (new entries, {group: points})
    for entry in new:
        entry.unique_item = unique_items[entry.unique_item_id]
        things[entry.unique_item_id][0].append(entry)
    for key, points in logbook.points(unique_items.values(), horizon_days=settings.LOGBOOK_DUE_SOON_DAYS).items():
        for point in points:
            things[point.unique_item.pk][1][key].append(point)
    digests, entry_addresses, unreached, cache = defaultdict(Digest), {}, [], {}
    for pk, (entries, groups) in things.items():
        addresses = logbook.responsible(unique_items[pk], _location_teams=cache).addresses
        if not addresses:
            unreached.append(unique_items[pk])
        for entry in entries:
            entry_addresses[entry] = addresses
        for address in addresses:
            digests[address].entries.extend(entries)
            for key, points in groups.items():
                digests[address].groups[key].extend(points)
    return DigestRun(dict(digests), entry_addresses, unreached)


def send_digest(dry_run=False):
    """Sends the digests; returns the DigestRun. New entries count as told if every address took its mail."""
    run = collect_digest()
    if dry_run:
        return run
    with translation.override(settings.LANGUAGE_CODE):
        subject = _("[Inventory] Logbook: new entries and what is due")
    due_url = settings.DEFAULT_URL.rstrip("/") + reverse("logbook")
    for address, digest in run.digests.items():
        groups = [(label, sorted(digest.groups[key], key=lambda point: (-point.priority, point.date)))
                  for key, label in logbook.GROUPS if digest.groups.get(key)]
        context = {"entries": digest.entries, "groups": groups, "due_url": due_url}
        run.failed += _send(subject, "inventory/email/logbook_digest.txt", context, [address])
    told = [entry.pk for entry, addresses in run.entry_addresses.items() if not set(addresses) & set(run.failed)]
    LogbookEntry.objects.filter(pk__in=told).update(notified_at=timezone.now())
    return run
