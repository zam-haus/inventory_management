"""BENNING ST 755+ / ST 760+ (and ST 755 / ST 760): the SQLite database the device keeps on its SD card or USB stick,
`<name>.db` with copies in `Backups/<name>_Backup.NNN` (docs/test-equipment.md).

Calibrated with a real database (DB-Version 18, firmware 1.19, GUI 1.11):

- One test is one row of `Sequences` (`testResultId` → `Ergebnisse`, `deviceId` → `Geraete`). Its `success` says
  whether it passed, `viewTestOk` whether the visual inspection did. `Ergebnisse_Pruefablauf_Ok` does not: it was 0
  for a passed test.
- Its steps are the rows of `SqProcedures` (RPE, RISO-1, Funkt., … with `success`), what they measured the rows of
  `SqProcValues`, with the value as the device shows it (`valueStr`, with its unit). Limits are only in
  `Ergebnisse` (`*_gw_*`), for the steps in LIMITS.
- The firmware adds columns over time (ALTER TABLE): columns are read by name, missing ones count as empty.
- Times are local, without a time zone.

Never read: `Kunden` (addresses), `Users`, and `Geraete_Bemerkung` (it can hold a name, e.g. of the owner).
"""
import datetime
import re
import sqlite3
from pathlib import Path

from django.utils.translation import gettext_lazy as _

from .base import Adapter, Check, DeviceBusy, Fault, FormatError, Measurement, Result, Step

# The limit of a step's main value (only in Ergebnisse): step name → (value name prefix, column, unit, comparison).
LIMITS = {
    "RPE": ("RPE", "Ergebnisse_RSL_gw_rsl", "Ω", "≤"),
    "RISO-1": ("RISO-1", "Ergebnisse_RISO_gw_riso_prim_pe", "MΩ", "≥"),
    "Funkt.": ("IPE", "Ergebnisse_FM_gw_ifehler", "mA", "≤"),
}
PROTECTION_CLASSES = {1: "I", 2: "II", 3: "III"}
UNIT = re.compile(r"^[<>≤≥]?\s*-?[\d.,]+\s*(?P<unit>\S.*)?$")


def _rows(connection, sql, *parameters):
    connection.row_factory = sqlite3.Row
    return [dict(row) for row in connection.execute(sql, parameters)]


def _tables(connection):
    return {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def _flag(value):
    return None if value is None or value == "" else bool(int(value))


def _text(value):
    return " ".join(str(value).split()) if value not in (None, "") else ""


def _time(value):
    """Local time, as the device writes it ("2026-08-06 12:39:32", sometimes with fractions or a T)."""
    text = str(value or "").strip().replace("T", " ")
    for pattern in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.datetime.strptime(text, pattern)
        except ValueError:
            continue
    return None


def _unit(display):
    match = UNIT.match(display or "")
    return (match.group("unit") or "").strip() if match else ""


class BenningST7xx(Adapter):
    slug = "benning_st7xx"
    label = "BENNING ST 755+ / ST 760+"
    file_patterns = ("*.db",)
    exclude_patterns = ("admin.db", "user.db", "*_Backup.*")
    # While a database is open on the device, SFTP refuses it ("File is already exclusively open"); the device's
    # backups of it are complete copies, written every few tests.
    copy_patterns = ("Backups/{stem}_Backup.*",)
    transports = ("sftp",)

    @staticmethod
    def connect(path):
        # Read-only, and as an immutable snapshot: the file is a copy (download, upload) nobody writes to.
        return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro&immutable=1", uri=True)

    def detect(self, path):
        try:
            with self.connect(path) as connection:
                return {"Geraete", "Ergebnisse", "DbInfos"} <= _tables(connection)
        except sqlite3.DatabaseError:
            return False

    def read(self, path):
        try:
            connection = self.connect(path)
            try:
                tables = _tables(connection)
                if not {"Geraete", "Ergebnisse"} <= tables:
                    raise FormatError(_("This is not a database of a BENNING ST 755/760."))
                return list(self._read(connection, tables))
            finally:
                connection.close()
        except sqlite3.DatabaseError as error:
            message = str(error).lower()
            if "malformed" in message or "locked" in message:
                raise DeviceBusy(str(error)) from error
            raise FormatError(_("The file cannot be read as a database: %(error)s") % {"error": error}) from error

    def _read(self, connection, tables):
        devices = {row["Geraete_Index"]: row for row in _rows(connection, "SELECT * FROM Geraete")}
        sequences = {}
        if "Sequences" in tables:
            for row in _rows(connection, "SELECT * FROM Sequences ORDER BY id"):
                sequences.setdefault(row.get("testResultId"), row)
        questions = self._questions(connection, tables)
        for row in _rows(connection, "SELECT * FROM Ergebnisse ORDER BY Ergebnisse_Index"):
            where = _("result %(number)s") % {"number": row.get("Ergebnisse_Index")}
            occurred_at = _time(row.get("Ergebnisse_Datum"))
            if occurred_at is None:
                yield Fault(where, _("It has no valid date."))
                continue
            device = devices.get(row.get("Ergebnisse_Geraete_Index"), {})
            sequence = sequences.get(row.get("Ergebnisse_Index"))
            serial = _text(row.get("Ergebnisse_SN_Messgerae")) or "unknown"
            yield Result(
                key=f"benning:{serial}:{occurred_at.isoformat(sep=' ')}",
                ident=_text(device.get("Geraete_ID")),
                occurred_at=occurred_at,
                passed=self._passed(sequence),
                description=_text(device.get("Geraete_Bezeichnung")),
                manufacturer=_text(device.get("Geraete_Hersteller")),
                procedure=_text(row.get("Ergebnisse_Pruefablauf_Name")),
                test_type=self._test_type(row.get("Ergebnisse_Pruefung")),
                protection_class=PROTECTION_CLASSES.get(device.get("Geraete_SK"), ""),
                interval_months=device.get("Geraete_Pruefintervall") or None,
                steps=self._steps(connection, tables, sequence, row),
                checks=self._checks(connection, tables, questions, row.get("Ergebnisse_Index")),
                checks_passed=_flag(sequence.get("viewTestOk")) if sequence else None,
                remark=_text(row.get("Ergebnisse_Bemerkung")),
                device_model=_text(row.get("Ergebnisse_Messgeraet")),
                device_serial=serial if serial != "unknown" else "",
                software=" / ".join(filter(None, (_text(row.get("Ergebnisse_Softversion_Messgeraet")),
                                                  _text(row.get("Ergebnisse_Softversion_GUI"))))),
                tester=_text(row.get("Ergebnisse_Pruefername")),
                private_property=_flag(device.get("Geraete_Private_Anschaffung")),
            )

    @staticmethod
    def _passed(sequence):
        """Passed as the device says (Sequences.success); unclear without it, or when the visual inspection says
        otherwise than the whole."""
        if sequence is None:
            return None
        success, visual = _flag(sequence.get("success")), _flag(sequence.get("viewTestOk"))
        if success is None or (success and visual is False):
            return None
        return success

    @staticmethod
    def _test_type(code):
        # The codes' meaning is not documented; until it is known from tests of each kind, the number is shown.
        return str(_("test type %(code)s") % {"code": code}) if code not in (None, "") else ""

    @staticmethod
    def _steps(connection, tables, sequence, row):
        if sequence is None or "SqProcedures" not in tables:
            return []
        steps = []
        for procedure in _rows(connection, "SELECT * FROM SqProcedures WHERE sequenceId = ? ORDER BY id",
                               sequence["id"]):
            name = _text(procedure.get("procName"))
            limit_for = LIMITS.get(name)
            measurements = []
            values = _rows(connection, "SELECT * FROM SqProcValues WHERE sqProcId = ? ORDER BY id",
                           procedure["id"]) if "SqProcValues" in tables else []
            for value in values:
                display = _text(value.get("valueStr"))
                measurement = Measurement(name=_text(value.get("ident")), display=display, value=value.get("value"),
                                          unit=_unit(display))
                if limit_for and measurement.name.startswith(limit_for[0]):
                    limit = row.get(limit_for[1])
                    if limit:
                        measurement.limit = f"{limit_for[3]} {limit:g} {limit_for[2]}"
                measurements.append(measurement)
            steps.append(Step(name=name, passed=_flag(procedure.get("success")), measurements=measurements))
        return steps

    @staticmethod
    def _questions(connection, tables):
        questions = {}
        if "ViewQuestions" in tables:
            questions["admin"] = {row["id"]: _text(row.get("Question"))
                                  for row in _rows(connection, "SELECT * FROM ViewQuestions")}
        if "SichtPruefung" in tables:
            questions["customer"] = {row["ID_Nr"]: _text(row.get("Text"))
                                     for row in _rows(connection, "SELECT * FROM SichtPruefung")}
        return questions

    @staticmethod
    def _checks(connection, tables, questions, result_index):
        checks = []
        for kind, table in (("admin", "TestResult2Admin2Answers"), ("customer", "TestResult2Customer2Answers")):
            if table not in tables:
                continue
            for answer in _rows(connection, f'SELECT * FROM "{table}" WHERE testResultId = ? ORDER BY questionId',
                                result_index):
                question = questions.get(kind, {}).get(answer.get("questionId")) or str(
                    _("question %(number)s") % {"number": answer.get("questionId")})
                # 1 is "yes, in order"; other answers are not known yet (unclear rather than failed).
                checks.append(Check(question=question, passed=True if answer.get("answerId") == 1 else None))
        return checks
