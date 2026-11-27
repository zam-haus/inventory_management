"""Telling the BENNING what to test (sync.py): the adapter's catalog, objects and writing on copies of the anonymized
fixture, and the whole sync against a made-up SFTP device."""
import datetime
import hashlib
import shutil
import sqlite3
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from inventory import logbook
from inventory.label_ids import qr
from inventory.label_ids import services as label_services
from inventory.label_ids.testing import SETTINGS, InventoryFixture, make_id
from inventory.models import Asset, Item, LabelId, LogbookEntry

from .. import sync
from ..adapters.base import Change, ObjectData
from ..adapters.benning_st7xx import FRESH, BenningST7xx
from ..models import SyncRun, TestDevice, TestObjectRow, TestProfile
from ..transports.sftp import SFTP
from .test_benning import FIXTURE, Variant
from .test_import import grant

WRITTEN = {"Geraete", "Departments", "Manufacturers", "Kunden", "timestamp", "sqlite_sequence"}


def table_hashes(path):
    """{table: hash of its rows} of every table but those a sync may write."""
    connection = sqlite3.connect(path)
    try:
        tables = [row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        return {table: hashlib.sha256(repr(connection.execute(f'SELECT * FROM "{table}" ORDER BY 1').fetchall())
                                      .encode()).hexdigest() for table in tables if table not in WRITTEN}
    finally:
        connection.close()


def rows(path, sql, *parameters):
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in connection.execute(sql, parameters)]
    finally:
        connection.close()


@override_settings(LANGUAGE_CODE="en")
class BenningWriteTests(Variant, SimpleTestCase):
    adapter = BenningST7xx()

    def test_the_catalog_is_the_devices_procedures(self):
        catalog = self.adapter.catalog(FIXTURE)
        self.assertEqual(len(catalog), 56)
        lead = next(entry for entry in catalog if entry["name"] == "16 Leitung Schuko ohne Sonde")
        self.assertEqual((lead["protection_class"], lead["code"]), ("I", 19398675))

    def test_objects_with_what_they_are_tested_with(self):
        obj, = self.adapter.objects(FIXTURE)
        self.assertEqual((obj.ref, obj.ident, obj.has_results, obj.last_tested),
                         (1, "Test1", True, datetime.date(2026, 8, 6)))
        self.assertEqual((obj.profile["Geraete_Pruefablauf_Name"], obj.profile["Geraete_SK"]), ("1 Geräte SK I", 1))
        self.assertEqual(obj.profile_label, "1 Geräte SK I · protection class I")
        self.assertNotIn("Geraete_Bemerkung", obj.profile)

    def test_writes_only_its_tables_and_never_the_remark(self):
        path = self.variant("UPDATE Geraete SET Geraete_Bemerkung = 'kept as it is'")
        before = table_hashes(path)
        catalog = self.adapter.catalog(path)
        lead = self.adapter.profile_from_catalog(
            next(entry for entry in catalog if entry["name"].startswith("16 Leitung")), cable_length=10)
        report = self.adapter.write(path, [
            Change("insert", key="new", ident="HTTPS://I.ZAM.HAUS/K7R4XD",
                   data=ObjectData("Extension lead – 10 m", department="Workshop [WS]", profile=lead,
                                   next_due=datetime.date(2026, 11, 27))),
            Change("update", key="old", ref=1, data=ObjectData("Grinder", department="Proto", out_of_service=True)),
        ])
        self.assertEqual(table_hashes(path), before)  # results, sequences, answers, …: untouched
        self.assertEqual((report["updated"], report["departments"], report["customer"]),
                         (1, ["Workshop [WS]"], "ZAM"))
        new = rows(path, "SELECT * FROM Geraete WHERE Geraete_Index = ?", report["inserted"]["new"])[0]
        self.assertEqual((new["Geraete_ID"], new["Geraete_Bezeichnung"], new["Geraete_Pruefablauf_Name"],
                          new["Geraete_Leitungslaenge"], new["Geraete_Kunden_Index"], new["Geraete_Pruefintervall"],
                          new["Geraete_Datum_Naechste_Pruefung"], new["Geraete_Pruefdatum"]),
                         ("HTTPS://I.ZAM.HAUS/K7R4XD", "Extension lead – 10 m", "16 Leitung Schuko ohne Sonde", 10.0,
                          1, FRESH["Geraete_Pruefintervall"], "2026-11-27 00:00:00", None))
        department = rows(path, "SELECT * FROM Departments WHERE id = ?", new["departmentId"])[0]
        self.assertEqual((department["name"], department["customerId"]), ("Workshop [WS]", 1))
        old = rows(path, "SELECT * FROM Geraete WHERE Geraete_Index = 1")[0]
        self.assertEqual((old["Geraete_Bezeichnung"], old["AusserBetrieb"], old["Geraete_Bemerkung"],
                          old["Geraete_Pruefablauf_Name"], old["departmentId"]),
                         ("Grinder", 1, "kept as it is", "1 Geräte SK I", 1))  # "Proto" is department 1 already
        self.assertEqual(rows(path, "PRAGMA integrity_check")[0]["integrity_check"], "ok")
        self.assertEqual(len([item for item in self.adapter.read(path) if hasattr(item, "key")]), 1)  # still read

    def test_an_update_that_changes_nothing_is_left_out(self):
        path = self.variant()
        data = ObjectData("SuperGrind", department="Proto", private=True)
        self.assertEqual(self.adapter.write(path, [Change("update", ref=1, data=data)])["updated"], 0)
        self.assertEqual(self.adapter.write(path, [Change("update", ref=1, data=ObjectData(
            "SuperGrind", department="Proto"))])["updated"], 1)  # no longer private property

    def test_a_named_customer_is_found_or_created(self):
        path = self.variant()
        report = self.adapter.write(path, [Change("insert", key=1, ident="X", data=ObjectData("A"))],
                                    customer="Workshop customer")
        self.assertEqual(report["customer"], "Workshop customer")
        self.assertEqual(rows(path, "SELECT Geraete_Kunden_Index FROM Geraete WHERE Geraete_ID = 'X'"),
                         [{"Geraete_Kunden_Index": 2}])


class DeviceSFTP:
    """A made-up device that is an SFTP server: {name: bytes}, `locked` names refused as open, `posix` whether it
    has posix-rename; `touch_before_put` changes the file between fetch and putting back."""

    def __init__(self, path, name="ZAM Test.db"):
        self.content, self.mtime = {name: Path(path).read_bytes()}, {name: 100}
        self.locked, self.posix, self.touch_before_put, self.puts = set(), True, False, []

    def get_channel(self):
        return SimpleNamespace(settimeout=lambda seconds: None)

    def stat(self, name):
        if name not in self.content:
            raise FileNotFoundError(2, "No such file")
        return SimpleNamespace(st_size=len(self.content[name]), st_mtime=self.mtime[name], st_mode=0o100644)

    def get(self, remote, local):
        if remote in self.locked:
            raise OSError("File is already exclusively open.")
        Path(local).write_bytes(self.content[remote])

    def put(self, local, remote, confirm=True):
        if self.touch_before_put:
            for name in self.mtime:
                self.mtime[name] += 1
        self.content[remote], self.mtime[remote] = Path(local).read_bytes(), 200
        self.puts.append(remote)

    def posix_rename(self, old, new):
        if not self.posix:
            raise OSError("Operation unsupported")
        self.content[new], self.mtime[new] = self.content.pop(old), self.mtime.pop(old)

    def rename(self, old, new):
        if new in self.content:
            raise OSError("Failure")
        self.content[new], self.mtime[new] = self.content.pop(old), self.mtime.pop(old)

    def remove(self, name):
        self.content.pop(name, None)
        self.mtime.pop(name, None)

    def file(self, directory, name="ZAM Test.db"):
        path = Path(directory) / "on-device.db"
        path.write_bytes(self.content[name])
        return path


@override_settings(**SETTINGS)
class SyncTests(Variant, InventoryFixture, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_inventory()
        cls.monitor = Item.objects.create(name="Monitor", kind=Item.Kind.SERIALIZED, measurement_unit=cls.unit)
        cls.lead = Item.objects.create(name="Extension lead 10 m", kind=Item.Kind.SERIALIZED,
                                       measurement_unit=cls.unit)
        cls.user = get_user_model().objects.create_user(username="tester")
        cls.tested = cls.asset(cls.monitor, "K7R4X", name="Desk 1")  # tested on the device (the fixture's test)
        cls.new = cls.asset(cls.monitor, "M3P2R", name="Desk 2")  # captured, not on the device yet
        cls.lead_tested = cls.asset(cls.lead, "W9N4T")  # on the device by its cable label
        cls.lead_new = cls.asset(cls.lead, "H8K3V")
        cls.device = TestDevice.objects.create(name="ST 760+", adapter="benning_st7xx", transport="sftp",
                                               host="10.0.0.2", username="inventar", password="secret",
                                               host_key="ssh-rsa AAAA", file="ZAM Test.db", write_back=True)

    @classmethod
    def asset(cls, item, payload, name=""):
        asset = Asset.objects.create(item=item, location=cls.location, name=name)
        label_services.claim(make_id(payload).code, asset, None)
        logbook.start_inspection_duty(asset, cls.user)
        return asset

    def setUp(self):
        super().setUp()
        self.kept = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.kept)
        self.enterContext(override_settings(TEST_EQUIPMENT_SYNC_DIR=self.kept))
        self.directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.directory)

    def device_file(self, *statements):
        """The fixture, its test now of the tested monitor, and the tested lead's row made on the device by scanning
        its cable label (bare ID), tested as a lead."""
        return self.variant(
            f"UPDATE Geraete SET Geraete_ID = '{qr.url_prefix()}K7R4XD', Geraete_Private_Anschaffung = 0",
            "INSERT INTO Geraete (Geraete_ID, Geraete_Kunden_Index, Geraete_Pruefablauf, Geraete_Pruefablauf_Name, "
            "Geraete_Pruefablauf_Index, Geraete_SK, Geraete_Pruefdatum, Geraete_Leitungslaenge) "
            "VALUES ('W9N4TA', 1, 19398675, '16 Leitung Schuko ohne Sonde', 1006, 1, '2026-11-20 10:00:00', 10.0)",
            *statements)

    def connected(self, sftp):
        client = SimpleNamespace(open_sftp=lambda: sftp, close=lambda: None)
        return mock.patch.object(SFTP, "connect", return_value=client)

    def run_sync(self, sftp, **kwargs):
        with self.connected(sftp):
            return sync.sync(self.device, self.user, **kwargs)

    def by_ident(self, sftp):
        return {row["Geraete_ID"]: row for row in rows(sftp.file(self.directory), "SELECT * FROM Geraete")}

    def test_imports_learns_and_writes_the_new_ones(self):
        self.assertEqual(self.label(self.lead_tested), "W9N4TA")  # the cable label in device_file
        sftp = DeviceSFTP(self.device_file())
        run = self.run_sync(sftp)
        self.assertEqual(run.error, "")
        self.assertTrue(run.written)
        self.assertEqual(run.import_run.counts["imported"], 1)  # imported first: the monitor's test
        self.assertTrue(LogbookEntry.objects.filter(asset=self.tested, kind=LogbookEntry.Kind.INSPECTION).exists())
        monitor = TestProfile.objects.get(item=self.monitor)
        self.assertEqual((monitor.source, monitor.ident_form, monitor.learned_from, monitor.label),
                         ("learned", "url", self.tested, "1 Geräte SK I · protection class I"))
        lead = TestProfile.objects.get(item=self.lead)
        self.assertEqual((lead.ident_form, lead.data["Geraete_Leitungslaenge"]), ("code", 10.0))
        written = self.by_ident(sftp)
        new = written[f"{qr.url_prefix()}{self.label(self.new)}"]
        self.assertEqual((new["Geraete_Bezeichnung"], new["Geraete_Pruefablauf_Name"], new["Geraete_SK"],
                          new["Geraete_Abteilung"], new["Geraete_Datum_Naechste_Pruefung"]),
                         ("Monitor – Desk 2", "1 Geräte SK I", 1, "Workshop [WS]",
                          f"{datetime.date.today():%Y-%m-%d} 00:00:00"))
        lead_new = written[self.label(self.lead_new)]  # as its cable label is scanned
        self.assertEqual((lead_new["Geraete_Pruefablauf_Name"], lead_new["Geraete_Leitungslaenge"]),
                         ("16 Leitung Schuko ohne Sonde", 10.0))
        tested = written[f"{qr.url_prefix()}K7R4XD"]
        self.assertEqual((tested["Geraete_Bezeichnung"], tested["Geraete_Pruefablauf_Name"]),
                         ("Monitor – Desk 1", "1 Geräte SK I"))  # named by the inventory, tested as it was
        self.assertEqual(run.counts["inserted"], 2)
        self.assertEqual(set(TestObjectRow.objects.values_list("asset", flat=True)), {self.new.pk, self.lead_new.pk})
        self.assertEqual(sftp.puts, ["ZAM Test.db.inventar-tmp"])
        self.assertEqual(len(list(Path(self.kept, str(self.device.pk)).iterdir())), 1)  # the fetched one kept
        self.device.refresh_from_db()
        self.assertEqual(len(self.device.catalog), 56)
        self.assertEqual(self.device.fetched_files["ZAM Test.db"], f"{len(sftp.content['ZAM Test.db'])}:200")
        # Again, nothing changed meanwhile: nothing to write.
        again = self.run_sync(sftp)
        self.assertEqual((again.error, again.written, again.counts["inserted"], again.counts["updated"]),
                         ("", False, 0, 0))

    @staticmethod
    def label(asset):
        return LabelId.objects.assigned().get(asset=asset).code

    def test_writing_switched_off_writes_nothing(self):
        self.device.write_back = False
        self.device.save()
        sftp = DeviceSFTP(self.device_file())
        run = self.run_sync(sftp)
        self.assertIn("switched off", run.error)
        self.assertEqual((run.written, sftp.puts), (False, []))

    def test_without_posix_rename_it_replaces_the_file(self):
        sftp = DeviceSFTP(self.device_file())
        sftp.posix = False
        run = self.run_sync(sftp)
        self.assertEqual((run.error, run.written, sorted(sftp.content)), ("", True, ["ZAM Test.db"]))

    def test_an_open_database_writes_nothing(self):
        sftp = DeviceSFTP(self.device_file())
        sftp.locked.add("ZAM Test.db")
        run = self.run_sync(sftp)
        self.assertIn("Automatikprüfung", run.error)
        self.assertEqual((run.written, sftp.puts, run.import_run), (False, [], None))
        self.device.refresh_from_db()
        self.assertEqual(self.device.last_sync_error, run.error)

    def test_a_file_changed_meanwhile_is_not_overwritten(self):
        sftp = DeviceSFTP(self.device_file())
        original = sftp.content["ZAM Test.db"]
        with mock.patch.object(DeviceSFTP, "stat", autospec=True, side_effect=[
                SimpleNamespace(st_size=len(original), st_mtime=100, st_mode=0o100644),
                SimpleNamespace(st_size=len(original), st_mtime=150, st_mode=0o100644)]):
            run = self.run_sync(sftp)
        self.assertIn("was changed", run.error)
        self.assertEqual((run.written, sftp.content["ZAM Test.db"], TestObjectRow.objects.count()),
                         (False, original, 0))

    def test_a_failed_import_writes_nothing(self):
        sftp = DeviceSFTP(self.device_file())
        with mock.patch("test_equipment.services.read", side_effect=ValueError("bad")):
            run = self.run_sync(sftp)
        self.assertIn("import failed", run.error)
        self.assertEqual(sftp.puts, [])

    def test_its_own_untested_row_goes_when_the_device_made_one(self):
        """Inserted as the URL, but the cable label was scanned on the device: a second row for the same asset."""
        sftp = DeviceSFTP(self.device_file())
        self.run_sync(sftp)
        own = TestObjectRow.objects.get(asset=self.new)
        on_device = sftp.file(self.directory)
        connection = sqlite3.connect(on_device)
        connection.execute("INSERT INTO Geraete (Geraete_ID, Geraete_Kunden_Index) VALUES (?, 1)",
                           (self.label(self.new),))
        connection.commit()
        connection.close()
        sftp.content["ZAM Test.db"], sftp.mtime["ZAM Test.db"] = on_device.read_bytes(), 300
        run = self.run_sync(sftp)
        self.assertEqual((run.error, run.counts["deleted"], run.counts["conflicts"]), ("", 1, 0))
        self.assertNotIn(f"{qr.url_prefix()}{self.label(self.new)}", self.by_ident(sftp))
        self.assertFalse(TestObjectRow.objects.filter(pk=own.pk).exists())

    def test_its_own_untested_row_goes_when_it_no_longer_names_its_asset(self):
        """Inserted with another label URL (e.g. a test system's): replaced by one the device's scanner finds."""
        sftp = DeviceSFTP(self.device_file())
        with override_settings(LABEL_ID_BASE_URL="https://i.example.org/"):
            self.run_sync(sftp)
        self.assertIn(f"HTTPS://I.EXAMPLE.ORG/{self.label(self.new)}", self.by_ident(sftp))
        run = self.run_sync(sftp)
        self.assertEqual((run.error, run.counts["deleted"], run.counts["inserted"]), ("", 1, 1))
        written = self.by_ident(sftp)
        self.assertNotIn(f"HTTPS://I.EXAMPLE.ORG/{self.label(self.new)}", written)
        self.assertIn(f"{qr.url_prefix()}{self.label(self.new)}", written)
        self.assertEqual(TestObjectRow.objects.filter(asset=self.new).count(), 1)

    def test_dates_it_wrote_itself_do_not_make_its_rows_tested(self):
        """Its rows carry the logbook's test date: still its own, untested ones, given the profile and removable."""
        LogbookEntry.objects.create(asset=self.new, kind=LogbookEntry.Kind.INSPECTION, topic="DGUV V3",
                                    result=LogbookEntry.Result.OK, occurred_on=datetime.date(2026, 11, 25),
                                    interval_days=365)
        sftp = DeviceSFTP(self.device_file())
        with override_settings(LABEL_ID_BASE_URL="https://i.example.org/"):
            self.run_sync(sftp)
        self.assertEqual(self.by_ident(sftp)[f"HTTPS://I.EXAMPLE.ORG/{self.label(self.new)}"]["Geraete_Pruefdatum"],
                         "2026-11-25 00:00:00")
        run = self.run_sync(sftp)
        self.assertEqual((run.counts["deleted"], run.counts["inserted"]), (1, 1))

    def test_a_profile_set_by_hand_is_not_learned_over(self):
        TestProfile.objects.create(item=self.monitor, adapter="benning_st7xx", source=TestProfile.Source.SET,
                                   data={"Geraete_Pruefablauf_Name": "1 Geräte SK II", "Geraete_SK": 2},
                                   label="by hand")
        sftp = DeviceSFTP(self.device_file())
        self.run_sync(sftp)
        self.assertEqual(TestProfile.objects.get(item=self.monitor).label, "by hand")
        new = self.by_ident(sftp)[f"{qr.url_prefix()}{self.label(self.new)}"]
        self.assertEqual((new["Geraete_Pruefablauf_Name"], new["Geraete_SK"]), ("1 Geräte SK II", 2))

    def test_a_later_test_in_the_logbook_goes_to_the_device(self):
        LogbookEntry.objects.create(asset=self.lead_tested, kind=LogbookEntry.Kind.INSPECTION, topic="DGUV V3",
                                    result=LogbookEntry.Result.OK, occurred_on=datetime.date(2026, 11, 25),
                                    interval_days=730, next_due=datetime.date(2028, 11, 25))
        sftp = DeviceSFTP(self.device_file())
        self.run_sync(sftp)
        lead = self.by_ident(sftp)["W9N4TA"]
        self.assertEqual((lead["Geraete_Pruefdatum"], lead["Geraete_Datum_Naechste_Pruefung"],
                          lead["Geraete_Pruefintervall"], lead["Geraete_Pruefablauf_Name"]),
                         ("2026-11-25 00:00:00", "2028-11-25 00:00:00", 24, "16 Leitung Schuko ohne Sonde"))

    def test_a_removed_asset_is_out_of_service_on_the_device(self):
        self.tested.dispose(Asset.DisposalReason.SCRAPPED)
        sftp = DeviceSFTP(self.device_file())
        self.run_sync(sftp)
        self.assertEqual(self.by_ident(sftp)[f"{qr.url_prefix()}K7R4XD"]["AusserBetrieb"], 1)

    def test_output_writes_a_local_file_only(self):
        sftp = DeviceSFTP(self.device_file())
        output = Path(self.directory) / "look.db"
        run = self.run_sync(sftp, output=output)
        self.assertEqual((run.written, sftp.puts), (False, []))
        self.assertIn(f"{qr.url_prefix()}{self.label(self.new)}",
                      {row["Geraete_ID"] for row in rows(output, "SELECT Geraete_ID FROM Geraete")})
        self.assertEqual(TestObjectRow.objects.count(), 0)  # not on the device: nothing to remember


@override_settings(**SETTINGS)
class SyncPageTests(Variant, InventoryFixture, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_inventory()
        cls.member = get_user_model().objects.create_user(username="member")
        grant(cls.member, "test_equipment.import_results", "inventory.record_inspection",
              "inventory.view_logbookentry", "inventory.view_logbooks")
        cls.lead = Item.objects.create(name="Extension lead 10 m", kind=Item.Kind.SERIALIZED,
                                       measurement_unit=cls.unit)
        asset = Asset.objects.create(item=cls.lead, location=cls.location)
        logbook.start_inspection_duty(asset, cls.member)
        cls.device = TestDevice.objects.create(name="ST 760+", adapter="benning_st7xx", transport="sftp",
                                               host="10.0.0.2", username="inventar", password="secret",
                                               host_key="ssh-rsa AAAA", file="ZAM Test.db", write_back=True,
                                               catalog=BenningST7xx().catalog(FIXTURE))
        cls.uploaded = TestDevice.objects.create(name="Old tester", adapter="benning_st7xx")

    def setUp(self):
        super().setUp()
        self.client.force_login(self.member)

    def test_one_button_sync_where_it_writes_else_fetch(self):
        page = self.client.get(reverse("test_equipment:index")).content.decode()
        self.assertIn(reverse("test_equipment:sync", args=[self.device.pk]), page)
        self.assertNotIn(reverse("test_equipment:fetch", args=[self.device.pk]), page)
        self.assertNotIn(reverse("test_equipment:sync", args=[self.uploaded.pk]), page)
        self.device.write_back = False
        self.device.save()
        page = self.client.get(reverse("test_equipment:index")).content.decode()
        self.assertIn(reverse("test_equipment:fetch", args=[self.device.pk]), page)
        self.assertNotIn(reverse("test_equipment:sync", args=[self.device.pk]), page)
        self.assertNotIn(reverse("test_equipment:profiles", args=[self.device.pk]), page)

    def test_sync_shows_its_report(self):
        run = SyncRun.objects.create(device=self.device, error="", written=True,
                                     counts={"inserted": 1}, details={"departments": ["Workshop [WS]"],
                                                                     "without_profile": [self.lead.pk]})
        with mock.patch.object(sync, "sync", return_value=run) as synced:
            response = self.client.post(reverse("test_equipment:sync", args=[self.device.pk]))
        synced.assert_called_once_with(self.device, self.member)
        self.assertRedirects(response, reverse("test_equipment:sync_run", args=[run.pk]))
        page = self.client.get(response["Location"]).content.decode()
        self.assertIn("Workshop [WS]", page)
        self.assertIn(reverse("test_equipment:profile", args=[self.device.pk, self.lead.pk]), page)

    def test_a_test_is_set_by_hand_and_learned_again(self):
        page = self.client.get(reverse("test_equipment:profiles", args=[self.device.pk])).content.decode()
        self.assertIn("Extension lead 10 m", page)
        url = reverse("test_equipment:profile", args=[self.device.pk, self.lead.pk])
        lead = next(entry for entry in self.device.catalog if entry["name"] == "16 Leitung Schuko ohne Sonde")
        response = self.client.post(url, {"action": "set", "procedure": str(lead["id"]), "cable_length": "10",
                                          "ident_form": "code"})
        self.assertRedirects(response, reverse("test_equipment:profiles", args=[self.device.pk]))
        profile = TestProfile.objects.get(item=self.lead)
        self.assertEqual((profile.source, profile.ident_form, profile.label, profile.updated_by),
                         ("set", "code", "16 Leitung Schuko ohne Sonde · protection class I · 10 m", self.member))
        self.assertEqual(profile.data["Geraete_Pruefablauf"], 19398675)
        self.client.post(url, {"action": "learn"})
        self.assertFalse(TestProfile.objects.exists())

    def test_needs_both_permissions(self):
        other = get_user_model().objects.create_user(username="other")
        grant(other, "test_equipment.import_results")
        self.client.force_login(other)
        for url in (reverse("test_equipment:profiles", args=[self.device.pk]),
                    reverse("test_equipment:profile", args=[self.device.pk, self.lead.pk])):
            self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(reverse("test_equipment:sync", args=[self.device.pk])).status_code, 403)
