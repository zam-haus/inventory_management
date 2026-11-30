"""Test groups (groups.py): the code, one passing test into the logbook of every part, failed groups not imported,
the page that assembles a group on the phone."""
import datetime
import shutil
import tempfile
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import transaction
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from inventory import logbook, new_assets
from inventory.label_ids import core
from inventory.label_ids import services as label_services
from inventory.label_ids.testing import SETTINGS, InventoryFixture, code, make_id
from inventory.models import Asset, ChangeLog, Item, LogbookEntry

from .. import groups, services, sync
from ..models import ImportedResult, ImportRun, TestDevice
from .test_import import grant  # also registers the made-up CSV device


@override_settings(**SETTINGS)
class CodeTests(SimpleTestCase):
    A, B, C = code("K7R4X"), code("M3P2R"), code("W9N4T")

    def test_written_sorted_with_the_count(self):
        written = groups.format([self.C, self.A, self.B, self.A])
        self.assertEqual(written, f"TG3.{self.A}.{self.B}.{self.C}")
        self.assertEqual(groups.parse(written).codes, sorted([self.A, self.B, self.C]))
        self.assertEqual(groups.display(written), " · ".join(["TG3", *(core.display(c) for c in sorted(
            [self.A, self.B, self.C]))]))

    def test_read_as_typed_or_written_otherwise(self):
        expected = groups.format([self.A, self.B])
        for ident in (expected, expected.lower(), f"TG2 {core.display(self.A)} {core.display(self.B)}",
                      f"tg2:{self.A}+{self.B}", f"TG2.{self.A}{self.B}", f" TG2-{self.B}_{self.A} ",
                      expected.replace("Y", "Z")):  # Z/Y swapped by a scanner's keyboard layout
            group = groups.parse(ident)
            self.assertEqual((group.code, group.problem), (expected, ""), ident)

    def test_not_a_group(self):
        for ident in ("", "K7R4XD", self.A, f"HTTPS://I.ZAM.HAUS/{self.A}", "Test1", "TG", "TG2",
                      core.display(code("TG3AB"))):  # a single label ID that starts like a group code
            self.assertIsNone(groups.parse(ident), ident)

    def test_a_code_cut_off_never_names_a_smaller_group(self):
        written = groups.format([self.A, self.B, self.C])
        for end in range(len("TG3."), len(written)):
            group = groups.parse(written[:end])
            self.assertTrue(group.problem, written[:end])
        self.assertIn("only part", groups.parse(written[:-3]).problem)

    def test_broken_codes(self):
        self.assertIn("not a valid label ID", groups.parse(f"TG2.{self.A}.{self.B[:-1]}0").problem)
        self.assertIn("at least 2", groups.parse(f"TG1.{self.A}").problem)
        self.assertIn("longer", groups.parse(f"TG2.{self.A}.{self.B}.{self.C}").problem)
        self.assertIn("twice", groups.parse(f"TG2.{self.A}.{self.A}").problem)

    def test_qr_code_stays_alphanumeric(self):
        import segno
        self.assertEqual(segno.make(groups.format([self.A, self.B, self.C]), error="m").mode, "alphanumeric")
        self.assertIn("<svg", groups.qr_svg(groups.format([self.A, self.B])))


@override_settings(**SETTINGS)
class ImportTests(InventoryFixture, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_inventory()
        serialized = dict(kind=Item.Kind.SERIALIZED, measurement_unit=cls.unit)
        cls.desk = Asset.objects.create(item=Item.objects.create(name="Desk", **serialized), location=cls.location,
                                        name="R303")
        cls.strip = Asset.objects.create(item=Item.objects.create(name="Power strip", **serialized),
                                         location=cls.location)
        cls.monitor = Asset.objects.create(item=Item.objects.create(name="Monitor", **serialized),
                                           location=cls.location)
        cls.labels = {asset: label_services.claim(make_id(payload).code, asset, None).code
                      for asset, payload in ((cls.desk, "K7R4X"), (cls.strip, "M3P2R"), (cls.monitor, "W9N4T"))}
        cls.device = TestDevice.objects.create(name="CSV", adapter="test_csv")
        cls.tester = get_user_model().objects.create_user(username="tester")

    def setUp(self):
        super().setUp()
        self.directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.directory)

    def code(self, *assets):
        return groups.format([self.labels[asset] for asset in assets or (self.desk, self.strip, self.monitor)])

    def run_import(self, *rows):
        path = Path(self.directory) / f"results{len(list(Path(self.directory).iterdir()))}.csv"
        path.write_text("\n".join(";".join(row) for row in rows), encoding="utf-8")
        return services.import_file(self.device, path, source=ImportRun.Source.UPLOAD)

    def test_a_passing_group_goes_into_the_logbook_of_every_part(self):
        group = self.code()
        run = self.run_import(["g1", group, "2026-08-06T10:00:00", "1", "Prüfer A"])
        self.assertEqual((run.counts["new"], run.counts["imported"]), (1, 1))
        result = ImportedResult.objects.get()
        self.assertEqual((result.state, result.asset, result.entry, result.tester_name),
                         (ImportedResult.State.IMPORTED, None, None, ""))
        entries = {entry.asset: entry for entry in LogbookEntry.objects.all()}
        self.assertEqual(set(entries), {self.desk, self.strip, self.monitor})
        for asset, entry in entries.items():
            self.assertEqual((entry.kind, entry.topic, entry.result, entry.occurred_on, entry.interval_days,
                              entry.performed_by_name),
                             (LogbookEntry.Kind.INSPECTION, "DGUV V3", LogbookEntry.Result.OK,
                              datetime.date(2026, 8, 6), 730, "Prüfer A"))
            # Said first: one combined test, of which parts; this one marked.
            self.assertTrue(entry.text.startswith("**Combined test of a test group**"), entry.text)
            self.assertIn(f"`{group}`", entry.text)
            for part in (self.desk, self.strip, self.monitor):
                self.assertIn(core.display(self.labels[part]), entry.text)
                self.assertIn(reverse("view_asset", args=[part.pk]) + "#logbook", entry.text)
            line, = [line for line in entry.text.splitlines() if "(this one)" in line]
            self.assertIn(core.display(self.labels[asset]), line)
            self.assertEqual(ChangeLog.objects.get(subject_type="logbookentry", subject_id=entry.pk,
                                                   action=ChangeLog.Action.CREATED).source, ChangeLog.Source.IMPORT)
        self.assertIn("Desk – R303", entries[self.strip].text)
        statuses = logbook.statuses([self.desk, self.strip, self.monitor], today=datetime.date(2026, 11, 30))
        for asset in (self.desk, self.strip, self.monitor):
            duty, = statuses[asset.pk].duties
            self.assertEqual((duty.state, duty.due_on), ("ok", datetime.date(2028, 8, 5)))
        # Read again: known, nothing twice.
        again = self.run_import(["g1", group, "2026-08-06T10:00:00", "1", "Prüfer A"])
        self.assertEqual((again.counts["known"], LogbookEntry.objects.count()), (1, 3))

    def test_a_failed_group_is_not_imported(self):
        with mock.patch("inventory.tasks.notify_logbook_entry.delay") as notify, \
                self.captureOnCommitCallbacks(execute=True):
            run = self.run_import(["g1", self.code(), "2026-08-06T10:00:00", "0", "Prüfer A"])
        result = ImportedResult.objects.get()
        self.assertEqual((result.state, result.tester_name, result.settled_by),
                         (ImportedResult.State.IGNORED, "", None))
        self.assertIn("defective part", result.settled_note)
        self.assertEqual((run.counts["failed_groups"], run.counts["imported"]), (1, 0))
        self.assertFalse(LogbookEntry.objects.exists())
        notify.assert_not_called()

    def test_an_unclear_group_is_settled_by_choosing(self):
        self.run_import(["g1", self.code(), "2026-08-06T10:00:00", "", "Prüfer A"])
        result = ImportedResult.objects.get()
        self.assertEqual(result.state, ImportedResult.State.FAULTY)
        services.settle(result, passed=True, user=self.tester)
        self.assertEqual((result.state, result.settled_by), (ImportedResult.State.IMPORTED, self.tester))
        self.assertEqual(LogbookEntry.objects.count(), 3)
        self.assertIn("Chosen when importing", LogbookEntry.objects.first().text)

    def test_all_parts_or_none(self):
        reserved = make_id("H4D7C")
        group = groups.format([self.labels[self.desk], self.labels[self.strip], reserved.code])
        run = self.run_import(["g1", group, "2026-08-06T10:00:00", "1", "Prüfer A"])
        result = ImportedResult.objects.get()
        self.assertEqual((run.counts["unmatched"], result.state), (1, ImportedResult.State.UNMATCHED))
        self.assertIn("not captured yet", result.problem)
        self.assertIn(reserved.display, result.problem)
        self.assertFalse(LogbookEntry.objects.exists())
        # Captured later: the whole group goes in, and it fulfils the new part's duty.
        lamp = Asset.objects.create(item=self.desk.item, location=self.location)
        with self.captureOnCommitCallbacks(execute=True):
            with transaction.atomic():
                new_assets.complete(lamp, self.tester, electrical=True, label_code=reserved.code)
        result.refresh_from_db()
        self.assertEqual(result.state, ImportedResult.State.IMPORTED)
        self.assertEqual(set(LogbookEntry.objects.filter(kind=LogbookEntry.Kind.INSPECTION)
                             .values_list("asset", flat=True)), {self.desk.pk, self.strip.pk, lamp.pk})
        duty, = logbook.statuses([lamp], today=datetime.date(2026, 11, 30))[lamp.pk].duties
        self.assertEqual(duty.state, "ok")

    def test_sync_leaves_group_rows_alone(self):
        self.assertIsNone(sync.asset_of(self.code()))

    def test_a_removed_part_keeps_the_group_out(self):
        self.monitor.dispose("broken")
        self.run_import(["g1", self.code(), "2026-08-06T10:00:00", "1", "Prüfer A"])
        result = ImportedResult.objects.get()
        self.assertTrue(result.is_open)
        self.assertIn("removed", result.problem)
        self.assertFalse(LogbookEntry.objects.exists())

    def test_a_code_cut_off_by_the_test_device_is_settled_with_the_whole_code(self):
        group = self.code()
        self.run_import(["g1", group[:-3], "2026-08-06T10:00:00", "1", "Prüfer A"])
        result = ImportedResult.objects.get()
        self.assertEqual(result.state, ImportedResult.State.FAULTY)
        self.assertIn("only part", result.problem)
        services.settle(result, group=groups.parse(group), user=self.tester)
        self.assertEqual((result.state, result.ident, result.data["ident"]),
                         (ImportedResult.State.IMPORTED, group, group[:-3]))
        self.assertEqual(LogbookEntry.objects.count(), 3)


@override_settings(**SETTINGS)
class PageTests(InventoryFixture, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_inventory()
        serialized = dict(kind=Item.Kind.SERIALIZED, measurement_unit=cls.unit)
        cls.desk = Asset.objects.create(item=Item.objects.create(name="Desk", **serialized), location=cls.location)
        cls.strip = Asset.objects.create(item=Item.objects.create(name="Power strip", **serialized),
                                         location=cls.location)
        cls.desk_code = label_services.claim(make_id("K7R4X").code, cls.desk, None).code
        cls.strip_code = label_services.claim(make_id("M3P2R").code, cls.strip, None).code
        cls.tester = get_user_model().objects.create_user(username="tester")
        grant(cls.tester, "inventory.record_inspection")
        cls.url = reverse("test_equipment:group")

    def page(self, *lines):
        return self.client.get(self.url, {"codes": "\n".join(lines)} if lines else None)

    def test_needs_the_permission_to_record_inspections(self):
        other = get_user_model().objects.create_user(username="other")
        self.client.force_login(other)
        self.assertEqual(self.page().status_code, 403)
        self.client.force_login(self.tester)
        page = self.page()
        self.assertContains(page, "If the group test fails")
        self.assertNotContains(page, "Code of the test group")

    def test_scanned_parts_give_the_code(self):
        self.client.force_login(self.tester)
        page = self.page(f"HTTPS://I.ZAM.HAUS/{self.desk_code}", self.strip_code.lower(), self.desk_code)
        code = groups.format([self.desk_code, self.strip_code])
        self.assertEqual(page.context["code"], code)
        self.assertEqual(len(page.context["parts"]), 2)  # the desk once
        self.assertContains(page, "<svg")
        self.assertContains(page, "If the group test fails")
        self.assertContains(page, "no DGUV V3 duty yet")

    def test_what_cannot_be_a_part(self):
        self.client.force_login(self.tester)
        reserved = make_id("H4D7C")
        group = groups.format([self.desk_code, self.strip_code])
        page = self.page(self.desk_code, self.strip_code, reserved.code, "Test1", group)
        self.assertEqual(page.context["code"], "")
        self.assertContains(page, "not captured yet")
        self.assertContains(page, "is not a label of the inventory")
        self.assertContains(page, "scan the labels of its parts")
        self.assertContains(self.page(self.desk_code), "at least 2 parts")
        with mock.patch.object(groups, "MAX_MEMBERS", 1):
            self.assertContains(self.page(self.desk_code, self.strip_code), "at most 1 parts")

    def test_linked_from_the_logbook(self):
        grant(self.tester, "inventory.view_logbookentry", "inventory.view_logbooks")
        self.client.force_login(self.tester)
        self.assertContains(self.client.get(reverse("logbook")), self.url)
