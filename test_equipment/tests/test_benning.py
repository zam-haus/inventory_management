"""The BENNING ST 755+/760+ adapter, on an anonymized copy of a real database (fixtures/benning/zam-test.db, made by
anonymize.py) and on variants of it."""
import datetime
import shutil
import sqlite3
import tempfile
from pathlib import Path

from django.test import SimpleTestCase, override_settings

from ..adapters.base import Fault, FormatError, Result
from ..adapters.benning_st7xx import BenningST7xx

FIXTURE = Path(__file__).parent / "fixtures" / "benning" / "zam-test.db"


class Variant:
    """A copy of the fixture to change, removed after the test."""

    def variant(self, *statements, name="ZAM Test.db"):
        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory)
        path = Path(directory) / name
        shutil.copyfile(FIXTURE, path)
        connection = sqlite3.connect(path)
        for statement in statements:
            connection.execute(statement)
        connection.commit()
        connection.close()
        return path


@override_settings(LANGUAGE_CODE="en")
class BenningTests(Variant, SimpleTestCase):
    adapter = BenningST7xx()

    def results(self, path=FIXTURE):
        return list(self.adapter.read(path))

    def test_the_real_database(self):
        result, = self.results()
        self.assertIsInstance(result, Result)
        self.assertEqual(result.key, "benning:500003791057:2026-08-06 12:39:32")
        self.assertEqual((result.ident, result.description, result.manufacturer), ("Test1", "SuperGrind", "Tormek"))
        self.assertEqual(result.occurred_at, datetime.datetime(2026, 8, 6, 12, 39, 32))
        self.assertEqual((result.passed, result.checks_passed, result.protection_class, result.interval_months),
                         (True, True, "I", 12))
        self.assertEqual((result.procedure, result.device_model, result.software),
                         ("1 Geräte SK I", "BENNING ST 760+", "1.19.00 / 1.11"))
        self.assertEqual(result.tester, "Prüfer A")
        self.assertTrue(result.private_property)
        self.assertEqual([(step.name, step.passed, len(step.measurements)) for step in result.steps],
                         [("RPE", True, 4), ("RISO-1", True, 3), ("Funkt.", True, 6)])
        rpe, riso, function = (step.measurements for step in result.steps)
        self.assertEqual((rpe[0].name, rpe[0].display, rpe[0].unit, rpe[0].limit),
                         ("RPE Widerstand", "0.070 Ω", "Ω", "≤ 0.3 Ω"))
        self.assertEqual((riso[0].display, riso[0].limit), (">100.0 MΩ", "≥ 1 MΩ"))
        self.assertEqual([(m.name, m.limit) for m in function if m.limit], [("IPE", "≤ 3.5 mA")])
        self.assertEqual([(check.question[:20], check.passed) for check in result.checks],
                         [("Sichtkontrolle an Ge", True), ("Ist das Typschild in", True)])
        self.assertNotIn("tester", result.as_data())

    def test_detects_its_files_only(self):
        self.assertTrue(self.adapter.detect(FIXTURE))
        self.assertFalse(self.adapter.detect(Path(__file__)))
        with self.assertRaises(FormatError):
            self.adapter.read(Path(__file__))

    def test_a_backup_has_the_same_key(self):
        backup = self.variant(name="ZAM Test_Backup.002")
        self.assertEqual([result.key for result in self.results(backup)], [result.key for result in self.results()])

    def test_failed_and_unclear(self):
        self.assertIs(self.results(self.variant("UPDATE Sequences SET success = 0"))[0].passed, False)
        self.assertIsNone(self.results(self.variant("UPDATE Sequences SET success = NULL"))[0].passed)
        # Passed as a whole, but the visual inspection not: unclear rather than passed.
        self.assertIsNone(self.results(self.variant("UPDATE Sequences SET viewTestOk = 0"))[0].passed)
        # Without a sequence (older firmware), nothing says whether it passed.
        result, = self.results(self.variant("DELETE FROM Sequences"))
        self.assertEqual((result.passed, result.steps), (None, []))

    def test_columns_come_and_go_with_the_firmware(self):
        result, = self.results(self.variant("ALTER TABLE Ergebnisse DROP COLUMN Ergebnisse_RSL_gw_rsl",
                                            "ALTER TABLE Ergebnisse DROP COLUMN Ergebnisse_EV_Pruefablauf",
                                            "ALTER TABLE Ergebnisse ADD COLUMN Ergebnisse_Kommt_Noch REAL"))
        self.assertEqual(result.steps[0].measurements[0].limit, "")  # its limit is gone, the rest is there
        self.assertTrue(result.passed)

    def test_an_unknown_step_has_no_limit(self):
        result, = self.results(self.variant("UPDATE SqProcedures SET procName = 'Neu' WHERE procName = 'RPE'"))
        self.assertEqual((result.steps[0].name, result.steps[0].measurements[0].limit), ("Neu", ""))

    def test_a_result_without_a_date_is_unreadable(self):
        fault, = self.results(self.variant("UPDATE Ergebnisse SET Ergebnisse_Datum = 'gestern'"))
        self.assertIsInstance(fault, Fault)
        self.assertIn("date", str(fault.reason))
