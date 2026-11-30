"""Importing the results of test devices into the logbooks of the assets (docs/test-equipment.md).

- Nothing is overwritten: a result is known by (device, key) once and for all. A file read again (a backup, the next
  fetch) adds only what is new; a known result with other data is reported as differing and changes nothing.
- A result whose identification names exactly one asset in the inventory (by its label ID, also as a label URL or
  garbled by a scanner's keyboard layout) becomes an inspection in that asset's logbook, by itself.
- Everything else is reported and stays open until someone settles it on the page: no asset found (unmatched), or to
  be checked (faulty: unclear result, no tester, a removed asset, …). Open results without an asset are looked up again
  with every import, so one tested before its label was captured goes in by itself later.
- Who tested is entered by name, as the file says; only a unique identifier, an email address of exactly one active
  account, links the account (ACCOUNT_IDENTIFIERS). Names are never compared with accounts.
- A test group (groups.py: an identification `TG<count>.<ZAMid>.…`) puts one passing test into the logbook of each of
  its parts, all or none; a failed group test is not imported at all (ignored with the reason): the defective part is
  found by testing the parts on their own, and its defect goes in with that test.
"""
import datetime
import hashlib
import logging
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from inventory import codes, logbook_notify
from inventory.change_log import change_context
from inventory.label_ids import core as label_core
from inventory.models import ChangeLog, LabelId, LogbookEntry

from . import report
from .adapters.base import DeviceBusy, Fault, FormatError, Result
from .models import ImportedResult, ImportFault, ImportRun, TestDevice

logger = logging.getLogger(__name__)
State = ImportedResult.State

# How a new result is counted in its import, by the state it got (an ignored new one is a failed test group).
COUNTED = {State.IMPORTED: "imported", State.IGNORED: "failed_groups"}
# What is saved of a result that stays open.
OPEN_FIELDS = ["state", "problem", "asset", "passed", "tester_name", "ident"]

# What is compared when a known result is read again: what it says, not how it is spelled in the file.
COMPARED = ("ident", "passed", "procedure", "steps", "checks", "checks_passed", "remark", "interval_months")


def account_by_email(text):
    """The one active account with this email address, or None."""
    try:
        validate_email(text)
    except ValidationError:
        return None
    accounts = list(get_user_model().objects.filter(email__iexact=text, is_active=True)[:2])
    return accounts[0] if len(accounts) == 1 else None


# Unique identifiers that name an account; names are never compared with accounts.
ACCOUNT_IDENTIFIERS = [account_by_email]


def tester_account(tester):
    for identify in ACCOUNT_IDENTIFIERS:
        if (account := identify(tester)) is not None:
            return account
    return None


def interval_days(months):
    """The interval in days as the logbook keeps it: whole years as years (365 days), else months of 30 days."""
    if not months or months < 1:
        return None
    return months // 12 * 365 if months % 12 == 0 else months * 30


def find_asset(ident):
    """(asset, None) for the one asset the identification names, else (None, why not)."""
    lid, problem = find_label(ident)
    return (lid.asset, None) if lid is not None else (None, problem)


def find_label(ident):
    """(label ID, None) for the label of the one asset the identification names, else (None, why not)."""
    if not ident:
        return None, _("The test device has no identification for it.")
    found = codes.resolve_code(ident)
    if found.kind == codes.LABEL_ID:
        lid = found.lid
        if lid.status == LabelId.Status.RESERVED:
            return None, _("The label %(code)s is not captured yet: capture the object, it is taken over then.") % {
                "code": lid.display}
        if lid.status == LabelId.Status.RETIRED:
            return None, _("The label %(code)s is retired.") % {"code": lid.display}
        if lid.asset_id is None:
            return None, _("The label %(code)s belongs to %(target)s, not to a single asset.") % {
                "code": lid.display, "target": lid.item or lid.location or lid.url}
        if lid.asset.is_disposed:
            return None, _("%(asset)s was removed from the inventory.") % {"asset": lid.asset}
        return lid, None
    if found.kind == codes.UNKNOWN:
        return None, _("The label %(code)s does not exist in the inventory.") % {"code": found.code}
    if found.kind in (codes.LOCATION, codes.RESERVED):
        return None, _("“%(ident)s” is a location, not an asset.") % {"ident": ident}
    if found.kind == codes.AMBIGUOUS:
        return None, found.reason
    return None, _("“%(ident)s” is not a label of the inventory.") % {"ident": ident}


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for chunk in iter(lambda: file.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def aware(moment):
    return timezone.make_aware(moment) if timezone.is_naive(moment) else moment


def read(device, path):
    """What the device's adapter reads in the file: [Result | Fault]. Raises FormatError, DeviceBusy."""
    items = list(device.get_adapter().read(path))
    # In the order they happened, so entries of the same day keep it in the logbook.
    return sorted(items, key=lambda item: (isinstance(item, Result), getattr(item, "occurred_at", None)
                                           or datetime.datetime.min))


def failed_run(device, path, *, source, file_name, user, error):
    return ImportRun.objects.create(device=device, source=source, file_name=file_name, sha256=sha256(path),
                                    started_by=user, error=error, finished_at=timezone.now(), counts={})


def import_file(device, path, *, source, file_name=None, user=None):
    """Reads one file of the device and imports what is new (see the module). Returns the ImportRun with its counts.
    A file that cannot be read (another format, or the adapter fails on it) is recorded as a run with its error;
    DeviceBusy (caught half written) is raised, and nothing is recorded. One import of a device at a time (its row is
    locked), so the same file uploaded and fetched at once never gives a result twice; all of it or nothing."""
    file_name = file_name or Path(path).name
    failed = lambda error: failed_run(device, path, source=source, file_name=file_name, user=user, error=error)
    try:
        items = read(device, path)
    except (FormatError, DeviceBusy) as error:
        if isinstance(error, DeviceBusy):
            raise
        return failed(str(error))
    except Exception as error:  # the adapter did not expect something in the file: kept with the run, not lost
        logger.exception("%s: reading %s failed", device, file_name)
        return failed(_("The file could not be read (%(error)s).") % {"error": f"{type(error).__name__}: {error}"})
    try:
        with transaction.atomic():
            TestDevice.objects.select_for_update().filter(pk=device.pk).first()
            return _import_items(device, items, path, source=source, file_name=file_name, user=user)
    except Exception as error:
        logger.exception("%s: importing %s failed", device, file_name)
        return failed(_("The import failed and changed nothing (%(error)s).") % {
            "error": f"{type(error).__name__}: {error}"})


def _import_items(device, items, path, *, source, file_name, user):
    run = ImportRun.objects.create(device=device, source=source, file_name=file_name, sha256=sha256(path),
                                   started_by=user)
    counts = dict.fromkeys(("new", "known", "imported", "unmatched", "faulty", "failed_groups", "differing",
                            "unreadable"), 0)
    for item in items:
        if isinstance(item, Fault):
            ImportFault.objects.create(run=run, where=str(item.where), reason=str(item.reason))
            counts["unreadable"] += 1
            continue
        known = ImportedResult.objects.filter(device=device, key=item.key).first()
        if known is not None:
            changed = [name for name in COMPARED if known.data.get(name) != _json(item.as_data().get(name))]
            if changed:
                counts["differing"] += 1
                run.differing.append({"result": known.pk, "fields": changed})
            else:
                counts["known"] += 1
            continue
        counts["new"] += 1
        result = ImportedResult.objects.create(
            device=device, key=item.key, run=run, ident=item.ident[:255], description=item.description[:255],
            occurred_at=aware(item.occurred_at), passed=item.passed, data=_json(item.as_data()),
            tester_name=item.tester[:200], state=State.UNMATCHED)
        settle(result, user=user)
        counts[COUNTED.get(result.state, result.state)] += 1
    # Open results of earlier imports (of any test device) whose asset may have been captured since.
    for result in ImportedResult.objects.filter(state=State.UNMATCHED).exclude(run=run).select_related("device", "run"):
        settle(result, user=user)
    run.counts = counts
    run.finished_at = timezone.now()
    run.save(update_fields=["counts", "differing", "finished_at"])
    return run


def _json(value):
    """As it comes back from a JSONField (tuples become lists)."""
    import json
    return json.loads(json.dumps(value, default=str))


def settle(result, *, asset=None, group=None, passed=None, tester=None, user=None):
    """Tries to put an open result into its asset's logbook (or its test group's: _settle_group); else leaves it open
    with the reason (state, problem). `asset` (or the full code of a test group, `group`), `passed` and `tester` are
    what someone settling it chose (on the page); otherwise the result's own.
    The result is locked and read anew first: one settled meanwhile (another import, a second click) stays as it is,
    so a result never gives two logbook entries. `result` is updated in place."""
    with transaction.atomic():
        ImportedResult.objects.select_for_update().filter(pk=result.pk).first()
        result.refresh_from_db()
        if not result.is_open:
            return result
        return _settle(result, asset=asset, group=group, passed=passed, tester=tester, user=user)


def take_over(lid):
    """The open results waiting for this label (no asset found), now that it is assigned: into the logbook of its asset
    right away, not only with the next import. Receives inventory.signals.label_assigned (after the commit, so a new
    asset's inspection duty comes first and the result fulfils it: logbook.statuses). Returns the results tried."""
    if lid.asset_id is None:
        return []
    taken = []
    for result in ImportedResult.objects.filter(state=State.UNMATCHED).select_related("device", "run"):
        group = result.group
        if group is not None:
            if lid.code in group.codes:
                taken.append(settle(result, user=lid.assigned_by))
            continue
        asset, problem = find_asset(result.ident)
        if asset is not None and asset.pk == lid.asset_id:
            taken.append(settle(result, user=lid.assigned_by))
    return taken


def label_assigned(sender, label_id, **kwargs):
    take_over(label_id)


def _keep_open(result, state, problem):
    result.state, result.problem = state, problem
    result.save(update_fields=OPEN_FIELDS)
    return result


def _settle(result, *, asset, group, passed, tester, user):
    if asset is not None:
        result.asset = asset
        result.problem = ""
    elif group is not None:  # the full code scanned when settling, e.g. as the test device cut it off
        result.ident, result.asset, result.problem = group.code, None, ""
    if passed is not None:
        result.passed = passed
    if tester:
        result.tester_name = tester
    chosen = asset is not None or group is not None or passed is not None or bool(tester)
    if result.asset is None and result.group is not None:
        return _settle_group(result, result.group, user=user, chosen=chosen)
    if result.asset is None:
        found, problem = find_asset(result.ident)
        if found is None:
            return _keep_open(result, State.UNMATCHED, problem)
        result.asset = found
    problem = _problem(result, [result.asset])
    if problem:
        return _keep_open(result, State.FAULTY, problem)
    try:
        with transaction.atomic(), change_context(source=ChangeLog.Source.IMPORT, actor=user,
                                                  note=_("Test device import #%(run)s") % {"run": result.run_id}):
            entry = _entry(result, result.asset)
            entry.full_clean()
            entry.save()
            logbook_notify.entry_created(entry)
    except ValidationError as error:
        return _keep_open(result, State.FAULTY, _messages(error))
    result.entry, result.state = entry, State.IMPORTED
    result.problem = _hint(result)
    result.tester_name = ""  # in the logbook entry now
    if user is not None and chosen:
        result.settled_by = user
    result.save()
    return result


def _messages(error):
    return " ".join(message for messages in error.message_dict.values() for message in messages)


def group_labels(group):
    """[(label ID code, label ID or None, why not)] of the parts of a test group, in the order of its code."""
    return [(code, *find_label(code)) for code in group.codes]


def _settle_group(result, group, *, user, chosen):
    """All parts of a test group get the passing test in their logbook, or none; a failed group test is not
    imported (ignored, with why): which part is defective is found by testing them on their own."""
    if result.passed is False:
        result.state, result.problem, result.tester_name = State.IGNORED, "", ""
        result.settled_note = failed_group_note()
        if user is not None and chosen:
            result.settled_by = user
        result.save(update_fields=[*OPEN_FIELDS, "settled_note", "settled_by"])
        return result
    if group.problem:
        return _keep_open(result, State.FAULTY, group.problem)
    labels = group_labels(group)
    missing = [_("%(code)s: %(problem)s") % {"code": label_core.display(code), "problem": problem}
               for code, lid, problem in labels if lid is None]
    if missing:
        return _keep_open(result, State.UNMATCHED, _("Not every part of the test group can be found:") + " "
                          + " ".join(missing))
    members = [(code, lid.asset) for code, lid, _why in labels]
    problem = _problem(result, [asset for _code, asset in members])
    if problem:
        return _keep_open(result, State.FAULTY, problem)
    current = None
    try:
        with transaction.atomic(), change_context(source=ChangeLog.Source.IMPORT, actor=user,
                                                  note=_("Test device import #%(run)s") % {"run": result.run_id}):
            entries = []
            for code, asset in members:
                current = asset
                entry = _entry(result, asset, group=(group.code, members))
                entry.full_clean()
                entry.save()
                entries.append(entry)
            for entry in entries:
                logbook_notify.entry_created(entry)
    except ValidationError as error:
        return _keep_open(result, State.FAULTY, f"{current}: {_messages(error)}")
    result.state, result.problem, result.tester_name = State.IMPORTED, "", ""
    if user is not None and chosen:
        result.settled_by = user
    result.save()
    return result


def failed_group_note():
    return _("Failed test group: not imported. Find the defective part by testing the parts on their own; its defect "
             "goes into its logbook with that test.")


def _problem(result, assets):
    if result.passed is None:
        return _("The test device does not say clearly whether it passed: check and choose the result.")
    for asset in assets:
        if asset.is_disposed:
            return _("%(asset)s was removed from the inventory.") % {"asset": asset}
    if timezone.localtime(result.occurred_at).date() > timezone.localdate():
        return _("The test is dated in the future: check the clock of the test device.")
    if not result.tester_name:
        return _("The file does not say who tested: enter the name.")
    return ""


def _hint(result):
    """Something worth a look although it went in, e.g. private property on the test device, ZAM's in the inventory."""
    if result.data.get("private_property") and not result.asset.has_owner:
        return _("The test device says it is private property; in the inventory it belongs to the ZAM.")
    return ""


def _entry(result, asset, group=None):
    """The logbook entry of a result for `asset`; `group`: (code, [(label ID, asset)]) of its test group."""
    data = result.data
    passed = bool(result.passed)
    account = tester_account(result.tester_name)
    return LogbookEntry(
        asset=asset, kind=LogbookEntry.Kind.INSPECTION, topic=result.device.topic,
        result=LogbookEntry.Result.OK if passed else LogbookEntry.Result.DEFECT,
        occurred_on=timezone.localtime(result.occurred_at).date(),
        interval_days=interval_days(data.get("interval_months")),
        text=report.protocol(data, result.run.file_name, result.run,
                             chosen=result.passed if data.get("passed") is None else None,
                             group=(*group, asset) if group else None),
        performed_by=account, performed_by_name="" if account else result.tester_name,
    )


def ignore(result, user, note):
    result.state, result.settled_by, result.settled_note = State.IGNORED, user, note
    result.tester_name = ""
    result.save(update_fields=["state", "settled_by", "settled_note", "tester_name"])


def fetch_files(device, directory, known):
    """The device's result file (TestDevice.file, by its transport) copied into `directory`, unless its fingerprint is
    the one in `known`: [FetchedFile], or None if the device cannot be reached now (normal: only noted). Other errors
    are kept with the device (last_fetch_error) and raised as TransportError. Notes when the device was tried and
    reached (saved)."""
    from .transports.base import TransportError, Unreachable

    transport = device.get_transport()
    device.last_fetch_at = timezone.now()
    if transport is None:
        device.save(update_fields=["last_fetch_at"])
        return None
    try:
        files = transport.fetch(device, known, directory)
    except Unreachable:
        device.save(update_fields=["last_fetch_at"])
        return None
    except TransportError as error:
        device.last_fetch_error = str(error)
        device.save(update_fields=["last_fetch_at", "last_fetch_error"])
        raise
    except Exception as error:  # unexpected: shown like a transport error, with the device and on the page
        logger.exception("%s: fetching failed", device)
        device.last_fetch_error = _("Fetching failed (%(error)s).") % {"error": f"{type(error).__name__}: {error}"}
        device.save(update_fields=["last_fetch_at", "last_fetch_error"])
        raise TransportError(device.last_fetch_error) from error
    device.last_reached_at = timezone.now()
    device.last_fetch_error = ""
    device.save(update_fields=["last_fetch_at", "last_reached_at", "last_fetch_error"])
    return files


def fetch(device):
    """Fetches the device's result file (TestDevice.file, by its transport) and imports it if it changed, when someone
    asks (Fetch now, the management command). Returns the runs, or None if the device cannot be reached now (normal:
    only noted); other errors are kept with the device (last_fetch_error) and raised as TransportError."""
    import tempfile

    runs = []
    with tempfile.TemporaryDirectory() as directory:
        files = fetch_files(device, directory, device.fetched_files or {})
        if files is None:
            return None
        known = dict(device.fetched_files or {})
        for fetched in files:
            try:
                runs.append(import_file(device, fetched.path, source=ImportRun.Source.FETCH, file_name=fetched.name))
            except DeviceBusy:
                logger.info("%s: %s was being written, trying again next time", device, fetched.name)
                continue  # not remembered: fetched again next time
            known[fetched.name] = fetched.fingerprint
        device.fetched_files = known
        device.save(update_fields=["fetched_files"])
    return runs
