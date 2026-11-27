"""Importing results into the logbooks: matching, never overwriting, the report, settling, the page, fetching."""
import csv
import datetime
import io
import shutil
import sqlite3
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from inventory import logbook, new_assets
from inventory.keyboard_layouts import retype
from inventory.label_ids import services as label_services
from inventory.label_ids.testing import SETTINGS, InventoryFixture, make_id
from inventory.models import Asset, ChangeLog, Item, LabelId, LogbookEntry
from inventory.public_export import EXCLUDED_MODELS

from .. import adapters, services
from ..adapters.base import Adapter, Fault, FormatError, Result
from ..models import ImportedResult, ImportRun, TestDevice
from ..transports.base import TransportError, Unreachable
from ..transports.sftp import SFTP
from .test_benning import FIXTURE


class CsvAdapter(Adapter):
    """A made-up device that writes `key;ident;date;passed;tester` lines: the import does not depend on BENNING."""
    slug = "test_csv"
    label = "CSV test device"

    def detect(self, path):
        return str(path).endswith(".csv")

    def read(self, path):
        if not self.detect(path):
            raise FormatError("not CSV")
        for number, row in enumerate(csv.reader(open(path, encoding="utf-8"), delimiter=";"), 1):
            try:
                key, ident, date, passed, tester = row
                yield Result(key=key, ident=ident, occurred_at=datetime.datetime.fromisoformat(date),
                             passed={"1": True, "0": False}.get(passed), tester=tester, interval_months=24)
            except ValueError:
                yield Fault(f"line {number}", "not five fields")


adapters.register(CsvAdapter())


def grant(user, *names):
    for name in names:
        app, codename = name.split(".")
        user.user_permissions.add(Permission.objects.get(content_type__app_label=app, codename=codename))


@override_settings(**SETTINGS)
class ImportTests(InventoryFixture, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_inventory()
        cls.grinder = Item.objects.create(name="Grinder", kind=Item.Kind.SERIALIZED, measurement_unit=cls.unit)
        cls.asset = Asset.objects.create(item=cls.grinder, location=cls.location)
        cls.lid = label_services.claim(make_id("K7R4X").code, cls.asset, None)
        cls.benning = TestDevice.objects.create(name="ST 760+", adapter="benning_st7xx")
        cls.csv = TestDevice.objects.create(name="CSV", adapter="test_csv")
        cls.tester = get_user_model().objects.create_user(username="tester", first_name="Prüfer", last_name="A",
                                                          email="pruefer@example.org")

    def setUp(self):
        super().setUp()
        self.directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.directory)

    def benning_file(self, *statements, ident="HTTPS://I.ZAM.HAUS/K7R4XD"):
        path = Path(self.directory) / f"ZAM Test {len(list(Path(self.directory).iterdir()))}.db"
        shutil.copyfile(FIXTURE, path)
        connection = sqlite3.connect(path)
        connection.execute("UPDATE Geraete SET Geraete_ID = ?", (ident,))
        for statement in statements:
            connection.execute(statement)
        connection.commit()
        connection.close()
        return path

    def csv_file(self, *rows):
        path = Path(self.directory) / f"results{len(list(Path(self.directory).iterdir()))}.csv"
        path.write_text("\n".join(";".join(row) for row in rows), encoding="utf-8")
        return path

    def run_import(self, device, path, user=None):
        return services.import_file(device, path, source=ImportRun.Source.UPLOAD, user=user)

    def test_a_scanned_label_puts_it_into_the_logbook(self):
        run = self.run_import(self.benning, self.benning_file())
        self.assertEqual((run.counts["new"], run.counts["imported"]), (1, 1))
        result = ImportedResult.objects.get()
        entry = result.entry
        self.assertEqual((result.state, result.asset, result.tester_name), (ImportedResult.State.IMPORTED, self.asset, ""))
        self.assertEqual((entry.asset, entry.kind, entry.topic, entry.result, entry.occurred_on, entry.interval_days),
                         (self.asset, LogbookEntry.Kind.INSPECTION, "DGUV V3", LogbookEntry.Result.OK,
                          datetime.date(2026, 8, 6), 365))
        self.assertEqual(entry.next_due, datetime.date(2027, 8, 6))
        # The name as the file says; never compared with accounts, even if one has it.
        self.assertEqual((entry.performed_by, entry.performed_by_name), (None, "Prüfer A"))
        self.assertIn("**RPE**: RPE Widerstand 0.070 Ω (≤ 0.3 Ω)", entry.text)
        self.assertIn("- [x] Sichtkontrolle an Gehäuse, Kabel und Stecker durchführen", entry.text)
        created = ChangeLog.objects.get(subject_type="logbookentry", subject_id=entry.pk, action=ChangeLog.Action.CREATED)
        self.assertEqual(created.source, ChangeLog.Source.IMPORT)
        # The test device calls it private property; in the inventory it is ZAM's.
        self.assertIn("private property", result.problem)

    def test_label_ids_as_typed_or_garbled_by_the_scanner(self):
        # A scanner set to a US keyboard on a German one (as the test device may have it).
        garbled = retype("HTTPS://I.ZAM.HAUS/K7R4XD", "us", "de")
        self.assertEqual(garbled, "HTTPSÖ--I.YAM.HAUS-K7R4XD")
        for ident in ("K7R-4XD", "k7r4xd", garbled):
            ImportedResult.objects.all().delete()
            LogbookEntry.objects.all().delete()
            self.run_import(self.benning, self.benning_file(ident=ident))
            self.assertEqual(ImportedResult.objects.get().asset, self.asset, ident)

    def test_nothing_is_overwritten(self):
        self.run_import(self.benning, self.benning_file())
        again = self.run_import(self.benning, self.benning_file())  # e.g. the next fetch, or a backup
        self.assertEqual((again.counts["known"], again.counts["new"]), (1, 0))
        changed = self.run_import(self.benning, self.benning_file("UPDATE Sequences SET success = 0"))
        self.assertEqual(changed.counts["differing"], 1)
        self.assertEqual(changed.differing[0]["fields"], ["passed"])
        self.assertEqual(LogbookEntry.objects.get().result, LogbookEntry.Result.OK)  # unchanged
        self.assertEqual(ImportedResult.objects.get().passed, True)

    def test_unmatched_waits_until_the_object_is_captured(self):
        reserved = make_id("M3P2R")
        run = self.run_import(self.benning, self.benning_file(ident=f"HTTPS://I.ZAM.HAUS/{reserved.code}"))
        result = ImportedResult.objects.get()
        self.assertEqual((run.counts["unmatched"], result.state), (1, ImportedResult.State.UNMATCHED))
        self.assertIn("not captured yet", result.problem)
        self.assertEqual(result.tester_name, "Prüfer A")  # kept while open
        # Captured later (claim page); the next import of anything takes it over.
        other = Asset.objects.create(item=self.grinder, location=self.location)
        label_services.claim(reserved.code, other, None)
        self.run_import(self.csv, self.csv_file(["c1", "", "2026-08-07T10:00:00", "1", "x"]))
        result.refresh_from_db()
        self.assertEqual((result.state, result.asset, result.tester_name), (ImportedResult.State.IMPORTED, other, ""))

    def test_why_it_was_not_matched(self):
        cases = {"Test1": "is not a label", "K7R4XF": "", "": "no identification"}
        for ident, reason in cases.items():
            asset, problem = services.find_asset(ident)
            self.assertIsNone(asset)
            self.assertIn(reason, problem)
        self.asset.dispose("broken")
        self.assertIn("removed", services.find_asset("K7R4XD")[1])

    def test_a_defect_is_told_right_away(self):
        with mock.patch("inventory.tasks.notify_logbook_entry.delay") as notify, \
                self.captureOnCommitCallbacks(execute=True):
            self.run_import(self.benning, self.benning_file("UPDATE Sequences SET success = 0"))
        entry = LogbookEntry.objects.get()
        self.assertEqual((entry.result, entry.next_due), (LogbookEntry.Result.DEFECT, None))
        notify.assert_called_once_with(entry.pk)

    def test_unclear_results_and_missing_testers_are_to_be_checked(self):
        self.run_import(self.benning, self.benning_file("UPDATE Sequences SET success = NULL"))
        self.run_import(self.csv, self.csv_file(["c1", "K7R4XD", "2026-08-01T09:00:00", "1", ""],
                                                ["c2", "K7R4XD", "2026-08-01T09:00:00"]))
        unclear, = ImportedResult.objects.filter(passed__isnull=True)
        nobody, = ImportedResult.objects.filter(key="c1")
        self.assertEqual((unclear.state, nobody.state), (ImportedResult.State.FAULTY,) * 2)
        self.assertIn("whether it passed", unclear.problem)
        self.assertIn("who tested", nobody.problem)
        run = ImportRun.objects.filter(device=self.csv).get()
        self.assertEqual((run.counts["faulty"], run.counts["unreadable"]), (1, 1))
        self.assertEqual(run.faults.get().where, "line 2")
        self.assertFalse(LogbookEntry.objects.exists())

    def test_testers_by_unique_identifiers_only(self):
        self.run_import(self.csv, self.csv_file(["e1", "K7R4XD", "2026-08-01T09:00:00", "1", "PRUEFER@example.org"],
                                                ["e2", "K7R4XD", "2026-08-02T09:00:00", "1", "nobody@example.org"],
                                                ["e3", "K7R4XD", "2026-08-03T09:00:00", "1", "Prüfer A"]))
        by_key = {result.key: result.entry for result in ImportedResult.objects.select_related("entry")}
        self.assertEqual((by_key["e1"].performed_by, by_key["e1"].performed_by_name), (self.tester, "Prüfer A"))
        self.assertEqual((by_key["e2"].performed_by, by_key["e2"].performed_by_name), (None, "nobody@example.org"))
        self.assertEqual((by_key["e3"].performed_by, by_key["e3"].performed_by_name), (None, "Prüfer A"))
        self.assertEqual(by_key["e1"].interval_days, 730)  # 24 months: two years

    def test_an_ambiguous_email_stays_text(self):
        get_user_model().objects.create_user(username="twin", email="PRUEFER@example.org")
        self.assertIsNone(services.tester_account("pruefer@example.org"))

    def test_a_file_of_another_format(self):
        run = self.run_import(self.benning, Path(__file__))
        self.assertIn("not a database", run.error)
        self.assertFalse(ImportedResult.objects.exists())

    def test_taken_over_when_the_label_is_captured_and_it_fulfils_the_new_duty(self):
        """Tested first (2026-08-06), captured afterwards with "electrical: yes": the result goes in right away, and
        the duty "to be inspected before use" counts as fulfilled by it."""
        reserved = make_id("M3P2R")
        self.run_import(self.benning, self.benning_file(ident=f"HTTPS://I.ZAM.HAUS/{reserved.code}"))
        other = Asset.objects.create(item=self.grinder, location=self.location)
        with self.captureOnCommitCallbacks(execute=True):
            with transaction.atomic():  # as every way to create an asset does
                new_assets.complete(other, self.tester, electrical=True, label_code=reserved.code)
        result = ImportedResult.objects.get()
        self.assertEqual((result.state, result.asset), (ImportedResult.State.IMPORTED, other))
        self.assertEqual(result.entry.performed_by_name, "Prüfer A")
        self.assertEqual(ChangeLog.objects.get(subject_type="logbookentry", subject_id=result.entry.pk).actor,
                         self.tester)
        duty, = logbook.statuses([other], today=datetime.date(2026, 11, 27))[other.pk].duties
        self.assertEqual((duty.state, duty.due_on), ("ok", datetime.date(2027, 8, 6)))

    def test_capturing_another_label_leaves_a_waiting_result_open(self):
        reserved = make_id("M3P2R")
        self.run_import(self.benning, self.benning_file(ident=f"HTTPS://I.ZAM.HAUS/{reserved.code}"))
        with self.captureOnCommitCallbacks(execute=True):
            label_services.claim(make_id("W9N4T").code, Asset.objects.create(item=self.grinder,
                                                                             location=self.location), None)
        self.assertEqual(ImportedResult.objects.get().state, ImportedResult.State.UNMATCHED)

    def test_a_result_settled_meanwhile_gives_no_second_entry(self):
        """An import's look at open results and someone settling it on the page at the same time, or a second
        click: the result is read anew under a lock, and one settled meanwhile stays as it is."""
        reserved = make_id("M3P2R")
        self.run_import(self.benning, self.benning_file(ident=f"HTTPS://I.ZAM.HAUS/{reserved.code}"))
        stale = ImportedResult.objects.get()  # as the page loaded it: open
        label_services.claim(reserved.code, Asset.objects.create(item=self.grinder, location=self.location), None)
        services.settle(ImportedResult.objects.get(pk=stale.pk))  # the other one settles it first
        services.settle(stale, user=self.tester)
        self.assertEqual(LogbookEntry.objects.count(), 1)
        self.assertEqual(stale.state, ImportedResult.State.IMPORTED)  # updated in place

    def test_an_adapter_that_fails_on_a_file_is_recorded(self):
        with mock.patch.object(services, "read", side_effect=ValueError("could not convert string to float")):
            run = self.run_import(self.benning, self.benning_file())
        self.assertIn("ValueError", run.error)
        self.assertIsNotNone(run.finished_at)
        self.assertFalse(ImportedResult.objects.exists())

    def test_an_import_that_fails_changes_nothing(self):
        with mock.patch.object(services, "_entry", side_effect=RuntimeError("broken")):
            run = self.run_import(self.benning, self.benning_file())
        self.assertIn("changed nothing", run.error)
        self.assertFalse(ImportedResult.objects.exists())
        self.assertFalse(LogbookEntry.objects.exists())
        run = self.run_import(self.benning, self.benning_file())  # and can be done again
        self.assertEqual(run.counts["imported"], 1)

    def test_never_in_the_public_export(self):
        for model in ("testdevice", "importrun", "importedresult", "importfault"):
            self.assertIn(f"test_equipment.{model}", EXCLUDED_MODELS)


@override_settings(**SETTINGS)
class PageTests(InventoryFixture, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_inventory()
        grinder = Item.objects.create(name="Grinder", kind=Item.Kind.SERIALIZED, measurement_unit=cls.unit)
        cls.asset = Asset.objects.create(item=grinder, location=cls.location)
        label_services.claim(make_id("K7R4X").code, cls.asset, None)
        cls.device = TestDevice.objects.create(name="ST 760+", adapter="benning_st7xx")
        cls.member = get_user_model().objects.create_user(username="member")
        grant(cls.member, "test_equipment.import_results", "inventory.record_inspection",
              "inventory.view_logbookentry", "inventory.view_logbooks")

    def upload(self, statements=()):
        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory)
        path = Path(directory) / "x.db"
        shutil.copyfile(FIXTURE, path)
        connection = sqlite3.connect(path)
        for statement in statements:
            connection.execute(statement)
        connection.commit()
        connection.close()
        return self.client.post(reverse("test_equipment:upload"), {
            "device": self.device.pk, "file": SimpleUploadedFile("ZAM Test.db", path.read_bytes())})

    def test_needs_both_permissions(self):
        other = get_user_model().objects.create_user(username="other")
        grant(other, "test_equipment.import_results")
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse("test_equipment:index")).status_code, 403)
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(reverse("test_equipment:index")).status_code, 200)
        # The logbook page links to it, with how many wait.
        self.assertContains(self.client.get(reverse("logbook")), reverse("test_equipment:index"))

    def test_upload_report_and_settling(self):
        self.client.force_login(self.member)
        response = self.upload()  # ident "Test1": no label
        run = ImportRun.objects.get()
        self.assertRedirects(response, reverse("test_equipment:run", args=[run.pk]))
        page = self.client.get(reverse("test_equipment:run", args=[run.pk]))
        self.assertContains(page, "is not a label of the inventory")
        self.assertContains(page, "RPE Widerstand 0.070 Ω")
        self.assertNotContains(page, "Prüfer A")  # who tested is not shown on the page
        result = ImportedResult.objects.get()
        index = self.client.get(reverse("test_equipment:index"))
        self.assertContains(index, f'id="result-{result.pk}"')
        # Scanning the asset's label settles it.
        self.client.post(reverse("test_equipment:settle", args=[result.pk]),
                         {f"r{result.pk}-label": "https://i.zam.haus/K7R4XD", "action": "settle"})
        result.refresh_from_db()
        self.assertEqual((result.state, result.asset, result.settled_by), (ImportedResult.State.IMPORTED, self.asset,
                                                                           self.member))
        self.assertEqual(result.entry.performed_by_name, "Prüfer A")

    def test_choosing_the_result_and_ignoring(self):
        self.client.force_login(self.member)
        self.upload(["UPDATE Geraete SET Geraete_ID = 'K7R4XD'", "UPDATE Sequences SET success = NULL"])
        result = ImportedResult.objects.get()
        self.assertEqual(result.state, ImportedResult.State.FAULTY)
        url = reverse("test_equipment:settle", args=[result.pk])
        self.client.post(url, {f"r{result.pk}-action": "x", "action": "ignore"})  # without a reason
        result.refresh_from_db()
        self.assertEqual(result.state, ImportedResult.State.FAULTY)
        self.client.post(url, {f"r{result.pk}-passed": "no", "action": "settle"})
        result.refresh_from_db()
        self.assertEqual((result.state, result.entry.result), (ImportedResult.State.IMPORTED, LogbookEntry.Result.DEFECT))
        self.assertIn("does not say clearly whether it passed", result.entry.text)
        self.assertIn("Chosen when importing: defect found.", result.entry.text)
        # Another one, ignored with a reason.
        self.upload(["UPDATE Ergebnisse SET Ergebnisse_Datum = '2026-08-07 10:00:00'"])
        other = ImportedResult.objects.exclude(pk=result.pk).get()
        self.client.post(reverse("test_equipment:settle", args=[other.pk]),
                         {f"r{other.pk}-note": "trial run", "action": "ignore"})
        other.refresh_from_db()
        self.assertEqual((other.state, other.settled_note, other.tester_name), (ImportedResult.State.IGNORED,
                                                                                "trial run", ""))

    def test_no_open_redirect(self):
        self.client.force_login(self.member)
        self.upload()
        result = ImportedResult.objects.get()
        response = self.client.post(reverse("test_equipment:settle", args=[result.pk]),
                                    {"next": "https://evil.example/", "action": "settle"})
        self.assertEqual(response["Location"], reverse("test_equipment:index"))


def attributes(name, size, mtime, directory=False):
    import stat
    return SimpleNamespace(filename=name, st_size=size, st_mtime=mtime,
                           st_mode=stat.S_IFDIR if directory else stat.S_IFREG)


class FakeSFTP:
    """The device's files: {path: (size, mtime, is_dir)}; `locked` names files it refuses as open, as the BENNING
    does."""

    def __init__(self, files, locked=()):
        self.files, self.locked, self.got = files, locked, []

    def get_channel(self):
        return SimpleNamespace(settimeout=lambda seconds: None)

    def stat(self, path):
        if path not in self.files:
            raise FileNotFoundError(2, "No such file")
        return attributes(path, *self.files[path])

    def get(self, remote, local):
        open(local, "wb").close()  # as paramiko does before asking for the file
        if remote in self.locked:
            raise OSError("File is already exclusively open.")
        self.got.append(remote)
        shutil.copyfile(FIXTURE, local)


@override_settings(**SETTINGS)
class FetchTests(InventoryFixture, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_inventory()
        cls.device = TestDevice.objects.create(name="ST 760+", adapter="benning_st7xx", transport="sftp",
                                               host="10.0.0.2", username="inventar", password="secret",
                                               host_key="ssh-rsa AAAA", file="ZAM Test.db")

    def fake(self, files, **kwargs):
        self.sftp = FakeSFTP(files, **kwargs)
        client = SimpleNamespace(open_sftp=lambda: self.sftp, close=lambda: None)
        return mock.patch.object(SFTP, "connect", return_value=client)

    def test_only_the_chosen_file_and_only_when_it_changed(self):
        files = {"ZAM Test.db": (80896, 1, False), "Other.db": (1, 1, False), "Backups": (0, 1, True),
                 "Backups/ZAM Test_Backup.004": (80896, 4, False)}
        with self.fake(files):
            runs = services.fetch(self.device)
        self.assertEqual(([run.file_name for run in runs], self.sftp.got), (["ZAM Test.db"], ["ZAM Test.db"]))
        self.device.refresh_from_db()
        self.assertEqual(self.device.fetched_files, {"ZAM Test.db": "80896:1"})
        self.assertIsNotNone(self.device.last_reached_at)
        self.assertEqual(len(mail.outbox), 0)  # fetched when asked: the page shows what waits, no mail
        with self.fake(files):
            self.assertEqual(services.fetch(self.device), [])  # unchanged: not fetched again
        self.assertEqual(self.sftp.got, [])
        with self.fake({**files, "ZAM Test.db": (80896, 2, False)}):
            run, = services.fetch(self.device)
        self.assertEqual(run.counts["known"], 1)

    def test_an_open_database_is_an_error_to_fix_never_read_from_a_backup(self):
        files = {"ZAM Test.db": (92160, 5, False), "Backups/ZAM Test_Backup.004": (92160, 4, False)}
        with self.fake(files, locked=("ZAM Test.db",)):
            with self.assertRaises(TransportError):
                services.fetch(self.device)
        self.assertEqual(self.sftp.got, [])
        self.device.refresh_from_db()
        self.assertIn("close the database", self.device.last_fetch_error)
        self.assertEqual((self.device.fetched_files, ImportRun.objects.count()), ({}, 0))

    def test_a_file_the_device_does_not_have_is_an_error_to_fix(self):
        with self.fake({"Other.db": (1, 1, False)}):
            with self.assertRaises(TransportError):
                services.fetch(self.device)
        self.device.refresh_from_db()
        self.assertIn("ZAM Test.db", self.device.last_fetch_error)

    def test_a_fetched_device_needs_its_file(self):
        self.device.file = ""
        with self.assertRaises(ValidationError) as caught:
            self.device.full_clean()
        self.assertIn("file", caught.exception.message_dict)
        TestDevice(name="Uploaded", adapter="benning_st7xx").full_clean()  # only uploaded: no file

    def test_a_switched_off_device_is_normal(self):
        with mock.patch.object(SFTP, "connect", side_effect=Unreachable("timed out")):
            self.assertIsNone(services.fetch(self.device))
        self.device.refresh_from_db()
        self.assertEqual((self.device.last_fetch_error, self.device.last_reached_at), ("", None))
        self.assertIsNotNone(self.device.last_fetch_at)

    def test_unexpected_errors_are_kept_with_the_device_too(self):
        with mock.patch.object(SFTP, "connect", side_effect=KeyError("tree")):
            with self.assertRaises(TransportError):
                services.fetch(self.device)
        self.device.refresh_from_db()
        self.assertIn("KeyError", self.device.last_fetch_error)

    def test_errors_are_kept_with_the_device(self):
        with mock.patch.object(SFTP, "connect", side_effect=TransportError("refused the password")):
            with self.assertRaises(TransportError):
                services.fetch(self.device)
        self.device.refresh_from_db()
        self.assertEqual(self.device.last_fetch_error, "refused the password")

    def test_no_password_no_connection(self):
        self.device.password = ""
        with self.assertRaises(TransportError):
            SFTP().connect(self.device)
