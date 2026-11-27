"""Telling a test device what to test (docs/test-equipment.md, Syncing): when someone asks (Sync, with the database
let go of on the device: Adapter.release_hint), its file is fetched and imported first, then the inventory learns from it and writes its
electrical assets into it, and puts it back.

- Learned: the procedures the device offers (TestDevice.catalog), and for each item what the device tested one of
  its assets with (TestProfile, unless set by hand), and whether its label is scanned as the QR code's URL or as the
  bare label ID (cable wrap labels).
- Written, for each active asset with entries of the device's topic (e.g. DGUV V3): its name, its room as the
  department, private property, and the logbook's interval and dates where the logbook knows a later test than the
  device; what to test (the item's profile) only where the device has not tested it yet; out of service once it is
  removed from the inventory. A device under test is found by its identification (any form of its label); one with
  none gets a new row, identified as its label is scanned.
- Rows inserted here that the device has not used are removed again when they no longer name their asset (another
  label, another label URL) or the device made its own for the same asset.
- Never written: what the device chose when testing, its remarks, its results. Nothing is written when the import
  failed, the file changed meanwhile, or nothing changes; the fetched file is kept on the server (KEEP).
"""
import datetime
import logging
import shutil
import tempfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from django.conf import settings
from django.db.models import Max
from django.utils import timezone
from django.utils.translation import gettext as _

from inventory import codes, logbook
from inventory.label_ids import qr
from inventory.models import Asset, LabelId, LocationType, LogbookEntry
from inventory.models.logbook import normalize_topic

from . import services
from .adapters.base import Change, DeviceBusy, FormatError, ObjectData
from .models import ImportRun, SyncRun, TestObjectRow, TestProfile
from .transports.base import TransportError, Unreachable

logger = logging.getLogger(__name__)
KEEP = 10  # fetched files kept per device (TEST_EQUIPMENT_SYNC_DIR)


class SyncError(Exception):
    pass


def sync_dir():
    return Path(getattr(settings, "TEST_EQUIPMENT_SYNC_DIR", Path(settings.BASE_DIR) / "data" / "test-equipment"))


def months(days):
    """The logbook's interval in days as the device's months: years as 12 months each, else months of 30 days."""
    if not days:
        return None
    return days // 365 * 12 if days % 365 == 0 else max(1, round(days / 30))


def asset_of(ident):
    """The asset pk an identification names (its label in any form), also a removed one; else None."""
    found = codes.resolve_code(ident) if ident else None
    if found is not None and found.kind == codes.LABEL_ID and found.lid.asset_id:
        return found.lid.asset_id
    return None


def is_bare(ident):
    """Scanned as the bare label ID (a cable wrap label), not as a URL."""
    return "/" not in ident


ROOMS = (LocationType.Structure.ROOM, LocationType.Structure.AREA)


class Departments:
    """The department of an asset on the device: the room (or area) it is in, else the building part, else its own
    location, with its code (Atrium 1 Nordseite [ATR1.1]); by location, so each is worked out once."""

    def __init__(self):
        self.known = {}

    def __call__(self, location):
        if location is None:
            return ""
        if location.pk not in self.known:
            nodes = [location, *reversed(location.ancestors)]
            node = (next((node for node in nodes if node.type.structure in ROOMS), None)
                    or next((node for node in nodes if node.type.structure), None) or location)
            code = node.unique_identifier
            self.known[location.pk] = f"{node.name} [{code}]" if code and code != node.name else node.name
        return self.known[location.pk]


def label_of(asset):
    item = (asset.item.name or "").strip()
    return f"{item} – {asset.name}" if asset.name and item else (asset.name or item or str(asset))


@dataclass
class Plan:
    changes: list = field(default_factory=list)
    learned: list = field(default_factory=list)  # [(item pk, profile label)]
    without_profile: set = field(default_factory=set)  # item pks
    conflicts: list = field(default_factory=list)  # [(asset pk, [idents])]
    without_label: list = field(default_factory=list)  # asset pks
    deleted: list = field(default_factory=list)  # refs of own rows removed


def electrical_assets(device):
    """Assets with entries of the device's topic (inspection duties, inspections), removed ones too."""
    topic = normalize_topic(device.topic)
    ids = LogbookEntry.objects.filter(kind__in=LogbookEntry.DUTY_KINDS, topic__iexact=topic).values("asset_id")
    return list(Asset.objects.filter(pk__in=ids).select_related("item", "location__type")
                .order_by("pk"))


def used(obj, own_refs):
    """Whether the device has tested this device under test: results refer to it; or, for a row the device made
    itself, it has a test date (the dates in rows inserted here may come from the logbook)."""
    return obj.has_results or (obj.last_tested is not None and obj.ref not in own_refs)


def learn(device, adapter, objects, assets, own_refs, user=None):
    """Profiles from what the device tested (the latest test of an item's assets), and the bare label form from rows
    the device made itself; never over a profile set by hand. Returns [(item pk, label)] of what changed."""
    by_item = defaultdict(list)
    for obj, asset_pk in objects:
        asset = assets.get(asset_pk)
        if asset is not None:
            by_item[asset.item_id].append((obj, asset))
    learned = []
    profiles = {profile.item_id: profile for profile in TestProfile.objects.filter(
        adapter=device.adapter, item_id__in=by_item)}
    for item_pk, rows in by_item.items():
        profile = profiles.get(item_pk)
        if profile is not None and profile.source == TestProfile.Source.SET:
            continue
        own = [(obj, asset) for obj, asset in rows if obj.ref not in own_refs]
        tested = sorted(((obj, asset) for obj, asset in rows if obj.profile and used(obj, own_refs)),
                        key=lambda pair: (pair[0].last_tested or datetime.date.min, pair[0].ref))
        form = (TestProfile.IdentForm.CODE if any(is_bare(obj.ident) for obj, _asset in own)
                else TestProfile.IdentForm.URL if own else None)
        profile = profile or TestProfile(item_id=item_pk, adapter=device.adapter, source=TestProfile.Source.LEARNED)
        before = (profile.data, profile.ident_form)
        if tested:
            obj, asset = tested[-1]
            profile.data, profile.label, profile.learned_from = obj.profile, obj.profile_label, asset
        if form:
            profile.ident_form = form
        if profile.pk is None and not tested and form != TestProfile.IdentForm.CODE:
            continue  # nothing worth keeping yet
        if profile.pk is None or (profile.data, profile.ident_form) != before:
            profile.updated_by = user
            profile.save()
            learned.append((item_pk, profile.label))
    return learned


def plan(device, adapter, path, user=None):
    """What to write into the file at `path` (fetched and imported), after learning from it."""
    result = Plan()
    topic = normalize_topic(device.topic).casefold()
    assets = {asset.pk: asset for asset in electrical_assets(device)}
    own = dict(TestObjectRow.objects.filter(device=device).values_list("ref", "asset_id"))
    own_refs = set(own)
    objects = [(obj, asset_of(obj.ident)) for obj in adapter.objects(path)]
    for obj, asset_pk in objects:
        # Inserted here, but its identification no longer names its asset (the label URL changed, the label was
        # replaced): removed while the device has not used it; the asset gets a new row below.
        if obj.ref in own and asset_pk != own[obj.ref] and not used(obj, own_refs):
            result.changes.append(Change("delete", key=own[obj.ref], ref=obj.ref))
            result.deleted.append(obj.ref)
    rows = defaultdict(list)
    for obj, asset_pk in objects:
        if asset_pk is not None:
            rows[asset_pk].append(obj)
    resolved = Asset.objects.select_related("item").in_bulk(list(rows))
    result.learned = learn(device, adapter, [(obj, pk) for obj, pk in objects if pk], resolved, own_refs, user)
    profiles = {profile.item_id: profile for profile in TestProfile.objects.filter(adapter=device.adapter)}
    active = [asset for asset in assets.values() if not asset.is_disposed]
    statuses = logbook.statuses(active)
    last_tests = dict(LogbookEntry.objects.filter(asset__in=active, kind=LogbookEntry.Kind.INSPECTION,
                                                  topic__iexact=topic).values("asset_id")
                      .annotate(last=Max("occurred_on")).values_list("asset_id", "last"))
    labels = {lid.asset_id: lid for lid in LabelId.objects.assigned().filter(asset__in=active)}
    department = Departments()
    for asset in assets.values():
        found = rows.get(asset.pk, [])
        if asset.is_disposed:
            for obj in found:
                result.changes.append(Change("update", key=asset.pk, ref=obj.ref,
                                             data=ObjectData(label=label_of(asset), out_of_service=True)))
            continue
        if len(found) > 1:  # e.g. inserted as the URL, but the device made its own when the cable label was scanned
            removable = [obj for obj in found if obj.ref in own_refs and not used(obj, own_refs)]
            keep = [obj for obj in found if obj not in removable]
            if keep:
                for obj in removable:
                    result.changes.append(Change("delete", key=asset.pk, ref=obj.ref))
                    result.deleted.append(obj.ref)
                found = keep
            if len(found) > 1:
                result.conflicts.append((asset.pk, [obj.ident for obj in found]))
                continue
        profile = profiles.get(asset.item_id)
        status = statuses[asset.pk]
        entry = status.topics.get(topic)
        duty = next((duty for duty in status.duties if duty.topic.casefold() == topic), None)
        data = ObjectData(label=label_of(asset), department=department(asset.location),
                          private=bool(asset.owner_user_id or asset.owner_first_name))
        last = last_tests.get(asset.pk)
        if found:
            obj = found[0]
            if last and (obj.last_tested is None or last > obj.last_tested):
                data.last_tested, data.next_due = last, duty.due_on if duty else None
                data.interval_months = months(entry.interval_days) if entry else None
            if not used(obj, own_refs):
                if profile and profile.data:
                    data.profile = profile.data
                else:
                    result.without_profile.add(asset.item_id)
            result.changes.append(Change("update", key=asset.pk, ref=obj.ref, data=data))
            continue
        lid = labels.get(asset.pk)
        if lid is None:
            result.without_label.append(asset.pk)
            continue
        bare = profile is not None and profile.ident_form == TestProfile.IdentForm.CODE
        data.interval_months = months(entry.interval_days) if entry else None
        data.last_tested, data.next_due = last, duty.due_on if duty else None
        if profile and profile.data:
            data.profile = profile.data
        else:
            result.without_profile.add(asset.item_id)
        result.changes.append(Change("insert", key=asset.pk, ident=lid.code if bare else qr.url_prefix() + lid.code,
                                     data=data))
    return result


def keep(device, path, name):
    """Keeps the fetched file on the server (the last KEEP per device)."""
    folder = sync_dir() / str(device.pk)
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path, folder / f"{timezone.localtime():%Y%m%d-%H%M%S}-{Path(name).name}")
    for old in sorted(folder.iterdir())[:-KEEP]:
        old.unlink()


def sync(device, user=None, output=None):
    """Fetch, import, learn, write and put back (see the module). With `output` (a path), the written file goes there
    instead of onto the device. Returns the SyncRun; its error says why nothing was written."""
    adapter, transport = device.get_adapter(), device.get_transport()
    run = SyncRun.objects.create(device=device, started_by=user)
    try:
        if not (transport and adapter.syncs and (transport.writes or output)):
            raise SyncError(_("%(device)s cannot be synced: its kind or the way it is fetched cannot write.")
                            % {"device": device})
        if not (device.write_back or output):
            raise SyncError(_("Writing to %(device)s is switched off (admin → Test devices): it is only fetched.")
                            % {"device": device})
        with tempfile.TemporaryDirectory() as directory:
            files = services.fetch_files(device, directory, {})
            if files is None:
                raise SyncError(_("%(device)s cannot be reached: is it switched on and in the network?")
                                % {"device": device})
            fetched, = files
            run.file_name = fetched.name
            try:
                run.import_run = services.import_file(device, fetched.path, source=ImportRun.Source.FETCH,
                                                      file_name=fetched.name, user=user)
            except DeviceBusy as error:
                raise SyncError(_("The file was caught while the device wrote it. To sync, %(how)s; then sync "
                                  "again.") % {"how": device.release_hint}) from error
            if run.import_run.error:
                raise SyncError(_("Nothing was written, as the import failed: %(error)s")
                                % {"error": run.import_run.error})
            device.catalog = adapter.catalog(fetched.path)
            device.save(update_fields=["catalog"])
            planned = plan(device, adapter, fetched.path, user)
            work = Path(directory) / "work"
            shutil.copyfile(fetched.path, work)
            report = adapter.write(work, planned.changes, customer=device.customer)
            run.counts = {"inserted": len(report["inserted"]), "updated": report["updated"],
                          "deleted": report["deleted"], "departments": len(report["departments"]),
                          "learned": len(planned.learned), "without_profile": len(planned.without_profile),
                          "conflicts": len(planned.conflicts), "without_label": len(planned.without_label)}
            run.details = {"customer": report["customer"], "departments": report["departments"],
                           "inserted": sorted(report["inserted"]), "learned": [pk for pk, _label in planned.learned],
                           "without_profile": sorted(planned.without_profile),
                           "conflicts": [{"asset": pk, "idents": idents} for pk, idents in planned.conflicts],
                           "without_label": planned.without_label}
            if not (report["inserted"] or report["updated"] or report["deleted"]):
                pass  # nothing to write: the device's file stays as it is
            elif output:
                shutil.copyfile(work, output)
            else:
                keep(device, fetched.path, fetched.name)
                fingerprint = transport.put(device, work, fetched.name, fetched.fingerprint)
                run.written = True
                device.fetched_files = {**(device.fetched_files or {}), fetched.name: fingerprint}
                device.save(update_fields=["fetched_files"])
                TestObjectRow.objects.filter(device=device, ref__in=planned.deleted).delete()
                TestObjectRow.objects.bulk_create([TestObjectRow(device=device, ref=ref, asset_id=asset_pk, sync=run)
                                                   for asset_pk, ref in report["inserted"].items()])
    except (SyncError, TransportError, FormatError) as error:
        run.error = str(error)
    except Unreachable as error:
        run.error = _("The connection to %(device)s broke (%(error)s): nothing was written.") % {
            "device": device, "error": error}
    except Exception as error:  # unexpected: kept with the run, like a transport error
        logger.exception("%s: syncing failed", device)
        run.error = _("Syncing failed (%(error)s).") % {"error": f"{type(error).__name__}: {error}"}
    run.finished_at = timezone.now()
    run.save()
    device.last_sync_at, device.last_sync_error = run.finished_at, run.error
    device.save(update_fields=["last_sync_at", "last_sync_error"])
    return run
