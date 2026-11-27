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

Never read: `Kunden` (addresses; only its index and name, to find the customer to write into), `Users`, and
`Geraete_Bemerkung` (it can hold a name, e.g. of the owner).

Telling the device what to test (sync.py, docs/test-equipment.md, Syncing): the devices under test are the rows of
`Geraete`; what they are tested with (the procedure from `Pruefung`, protection class, cable, …) is their profile
(PROFILE_COLUMNS), copied as the device wrote it. `write` changes only `Geraete`, `Departments`, `Manufacturers` and
`Kunden` (the device's triggers note the change in `timestamp`), on a copy, and never `Geraete_Bemerkung`. A new row
gets what the device gives a new one (FRESH, seen on the real device).
"""
import datetime
import re
import sqlite3
from pathlib import Path

from django.utils.translation import gettext_lazy as _

from .base import Adapter, Check, DeviceBusy, DeviceObject, Fault, FormatError, Measurement, Result, Step

# The limit of a step's main value (only in Ergebnisse): step name → (value name prefix, column, unit, comparison).
LIMITS = {
    "RPE": ("RPE", "Ergebnisse_RSL_gw_rsl", "Ω", "≤"),
    "RISO-1": ("RISO-1", "Ergebnisse_RISO_gw_riso_prim_pe", "MΩ", "≥"),
    "Funkt.": ("IPE", "Ergebnisse_FM_gw_ifehler", "mA", "≤"),
}
PROTECTION_CLASSES = {1: "I", 2: "II", 3: "III"}
# What a device under test is tested with, as the device keeps it in Geraete (and the Geraete_Zeit_* durations).
PROFILE_COLUMNS = (
    "Geraete_Pruefablauf", "Geraete_Pruefablauf_Name", "Geraete_Pruefablauf_Index", "Geraete_Pruefablauf_Admin_Index",
    "Geraete_Pruefablauf_Customer_Index", "Geraete_Pruefablauf_2", "Geraete_EV_Pruefablauf", "Geraete_EV_Fehlertest",
    "Geraete_SK", "Geraete_VDE", "Geraete_Sichtpruefung", "Geraete_Pruefoptionen", "Geraete_Zusatz_Pruefungen",
    "Geraete_Fragen", "ThresholdListID", "Geraete_Leitungslaenge", "Geraete_Anz_Leiter", "Geraete_Leitungsquerschnitt",
    "Geraete_Nennleistung", "Geraete_U_Ausgang", "Geraete_Hersteller", "Geraete_Typ", "Geraete_Modell",
)
# What the device gives a new device under test before anything is chosen (seen on the real device, 2026-11-27).
FRESH = {"Geraete_Pruefintervall": 12, "Geraete_VDE": 1, "Geraete_Sichtpruefung": 1, "Geraete_Leitungslaenge": 5.0,
         "Geraete_Leitungsquerschnitt": 1.5, "Geraete_Anz_Leiter": 3.0, "Geraete_Nennleistung": 0.0,
         "Geraete_Zusatz_Pruefungen": 0, "Geraete_Pruefablauf_2": 0, "Geraete_EV_Pruefablauf": 0,
         "Geraete_EV_Fehlertest": 0, "AusserBetrieb": 0, "Geraete_Private_Anschaffung": 0}
TEXT_LENGTH = 50  # nvarchar(50): name, department, ident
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


def _date(value):
    moment = _time(value)
    return moment.date() if moment else None


def _stamp(day):
    return f"{day:%Y-%m-%d} 00:00:00"


def _short(text, length=TEXT_LENGTH):
    text = " ".join(str(text or "").split())
    return text if len(text) <= length else text[:length - 1] + "…"


def _quote(column):
    return '"' + column.replace('"', '""') + '"'


def _columns(connection, table):
    return [row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')]


def _unit(display):
    match = UNIT.match(display or "")
    return (match.group("unit") or "").strip() if match else ""


class BenningST7xx(Adapter):
    slug = "benning_st7xx"
    label = "BENNING ST 755+ / ST 760+"
    transports = ("sftp",)
    # Closing under Einstellungen → Datenbank verwalten frees the file but keeps every database from opening until a
    # restart (firmware 1.19: ManageDatabase.CloseDatabase, ObjectDisposedException in Program.set_AppDb); closing in
    # the Automatikprüfung frees it cleanly. Switching databases does not free the file before.
    release_hint = _("in the automatic test (Automatikprüfung), choose the database line and press “Schließen”; not "
                     "under Settings → Manage database (no database opens after that until a restart), and without "
                     "switching databases before")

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

    # Telling the device what to test (sync.py).
    syncs = True

    def catalog(self, path):
        with self.connect(path) as connection:
            if "Pruefung" not in _tables(connection):
                return []
            rows = _rows(connection, "SELECT * FROM Pruefung ORDER BY Pruefung_SK, Pruefung_Nr, Pruefung_ID")
        return [{"id": row.get("Pruefung_ID"), "name": _text(row.get("Pruefung_Name")),
                 "number": row.get("Pruefung_Nr"), "sk": row.get("Pruefung_SK"),
                 "protection_class": PROTECTION_CLASSES.get(row.get("Pruefung_SK"), ""),
                 "code": row.get("Pruefung_Ablauf"), "code_2": row.get("Pruefung_Ablauf_2"),
                 "ev": row.get("Pruefung_EV_Pruefablauf"), "ev_fault": row.get("Pruefung_EV_Fehlertest")}
                for row in rows if not row.get("Ungueltig")]

    def objects(self, path):
        with self.connect(path) as connection:
            tables = _tables(connection)
            columns = _columns(connection, "Geraete")
            profile_columns = [column for column in (*PROFILE_COLUMNS, *sorted(
                column for column in columns if column.startswith("Geraete_Zeit_"))) if column in columns]
            tested = set()
            if "Ergebnisse" in tables:
                tested |= {row[0] for row in connection.execute("SELECT Ergebnisse_Geraete_Index FROM Ergebnisse")}
            if "Sequences" in tables:
                tested |= {row[0] for row in connection.execute("SELECT deviceId FROM Sequences")}
            # Never the remark (Geraete_Bemerkung): it can name a person.
            wanted = ", ".join(_quote(column) for column in ("Geraete_Index", "Geraete_ID", "Geraete_Pruefdatum",
                                                            "Geraete_Datum_Naechste_Pruefung", *profile_columns)
                               if column in columns)
            objects = []
            for row in _rows(connection, f"SELECT {wanted} FROM Geraete ORDER BY Geraete_Index"):
                profile = {column: row[column] for column in profile_columns if row.get(column) not in (None, "")}
                if not profile.get("Geraete_Pruefablauf"):
                    profile = {}
                objects.append(DeviceObject(
                    ref=row["Geraete_Index"], ident=_text(row.get("Geraete_ID")),
                    last_tested=_date(row.get("Geraete_Pruefdatum")),
                    next_due=_date(row.get("Geraete_Datum_Naechste_Pruefung")),
                    has_results=row["Geraete_Index"] in tested, profile=profile,
                    profile_label=self.profile_label(profile) if profile else ""))
        return objects

    def profile_from_catalog(self, entry, cable_length=None):
        sk = entry.get("sk")
        profile = {**FRESH, "Geraete_Pruefablauf": entry.get("code"), "Geraete_Pruefablauf_Name": entry.get("name"),
                   "Geraete_Pruefablauf_Index": entry.get("id"), "Geraete_SK": sk,
                   "Geraete_Anz_Leiter": 2.0 if sk == 2 else 3.0}
        for column in ("Geraete_Pruefintervall", "AusserBetrieb", "Geraete_Private_Anschaffung"):
            profile.pop(column)  # from the inventory, not what to test
        for column, key in (("Geraete_Pruefablauf_2", "code_2"), ("Geraete_EV_Pruefablauf", "ev"),
                            ("Geraete_EV_Fehlertest", "ev_fault")):
            profile[column] = entry.get(key) or 0
        if cable_length:
            profile["Geraete_Leitungslaenge"] = float(cable_length)
        return profile

    def profile_label(self, profile):
        parts = [_text(profile.get("Geraete_Pruefablauf_Name"))]
        if profile.get("Geraete_SK") in PROTECTION_CLASSES:
            parts.append(str(_("protection class %(class)s") % {"class": PROTECTION_CLASSES[profile["Geraete_SK"]]}))
        if "leitung" in parts[0].casefold() and profile.get("Geraete_Leitungslaenge"):
            parts.append(f"{profile['Geraete_Leitungslaenge']:g} m")
        return " · ".join(part for part in parts if part)

    def write(self, path, changes, *, customer=""):
        report = {"inserted": {}, "updated": 0, "deleted": 0, "departments": [], "customer": ""}
        try:
            connection = sqlite3.connect(Path(path))
        except sqlite3.DatabaseError as error:
            raise FormatError(str(error)) from error
        try:
            with connection:
                columns = set(_columns(connection, "Geraete"))
                customer_index, report["customer"] = self._customer(connection, customer)
                names = _Names(connection, customer_index, report)
                for change in changes:
                    if change.kind == "delete":
                        connection.execute("DELETE FROM Geraete WHERE Geraete_Index = ?", (change.ref,))
                        report["deleted"] += 1
                        continue
                    values = self._values(change.data, names)
                    if change.kind == "insert":
                        values = {**FRESH, "Geraete_Kunden_Index": customer_index,
                                  "Geraete_ID": change.ident[:TEXT_LENGTH], **values}
                        values = {column: value for column, value in values.items() if column in columns}
                        cursor = connection.execute(
                            f"INSERT INTO Geraete ({', '.join(map(_quote, values))}) "
                            f"VALUES ({', '.join('?' * len(values))})", list(values.values()))
                        report["inserted"][change.key] = cursor.lastrowid
                    else:
                        values = self._changed(connection, change.ref, {
                            column: value for column, value in values.items() if column in columns})
                        if not values:
                            continue
                        connection.execute(
                            f"UPDATE Geraete SET {', '.join(_quote(column) + ' = ?' for column in values)} "
                            "WHERE Geraete_Index = ?", [*values.values(), change.ref])
                        report["updated"] += 1
            check = connection.execute("PRAGMA integrity_check").fetchone()[0]
            if check != "ok":
                raise FormatError(_("The written database is not sound: %(check)s") % {"check": check})
        except sqlite3.DatabaseError as error:
            raise FormatError(_("The database could not be written: %(error)s") % {"error": error}) from error
        finally:
            connection.close()
        return report

    @staticmethod
    def _changed(connection, ref, values):
        """The values that differ from the row (with the change date then), or {} if none does."""
        connection.row_factory = sqlite3.Row
        row = connection.execute(f"SELECT {', '.join(map(_quote, values))} FROM Geraete WHERE Geraete_Index = ?",
                                 (ref,)).fetchone()
        connection.row_factory = None
        if row is None:
            return {}

        def same(old, new):
            if isinstance(new, (int, float)) and isinstance(old, (int, float)):
                return abs(old - new) < 1e-9
            return (old if old is not None else "") == (new if new is not None else "")

        changed = {column: value for column, value in values.items()
                   if column != "Aenderungsdatum" and not same(row[column], value)}
        return {**changed, "Aenderungsdatum": values["Aenderungsdatum"]} if changed else {}

    @staticmethod
    def _customer(connection, name):
        """(index, name) of the customer to write into: the one named so, else the device's first; created if
        missing. Only index and name are read (Kunden holds addresses)."""
        rows = connection.execute("SELECT Kunden_Index, Kunden_Name FROM Kunden ORDER BY Kunden_Index").fetchall()
        name = _short(name)
        if name:
            for index, existing in rows:
                if _text(existing).casefold() == name.casefold():
                    return index, _text(existing)
        elif rows:
            return rows[0][0], _text(rows[0][1])
        name = name or "ZAM"
        index = max((row[0] for row in rows), default=0) + 1
        connection.execute("INSERT INTO Kunden (Kunden_Index, Kunden_Name, Aenderungsdatum) VALUES (?, ?, ?)",
                           (index, name, f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}"))
        return index, name

    @staticmethod
    def _values(data, names):
        values = {"Geraete_Bezeichnung": _short(data.label), "AusserBetrieb": int(data.out_of_service),
                  "Geraete_Private_Anschaffung": int(data.private),
                  "Aenderungsdatum": f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}"}
        if data.department:
            values["Geraete_Abteilung"] = _short(data.department)
            values["departmentId"] = names.department(values["Geraete_Abteilung"])
        if data.interval_months:
            values["Geraete_Pruefintervall"] = data.interval_months
        if data.last_tested:
            values["Geraete_Pruefdatum"] = _stamp(data.last_tested)
        if data.next_due:
            values["Geraete_Datum_Naechste_Pruefung"] = _stamp(data.next_due)
        if data.profile:
            values.update({column: value for column, value in data.profile.items()
                           if column in PROFILE_COLUMNS or column.startswith("Geraete_Zeit_")})
            if data.profile.get("Geraete_Hersteller"):
                values["manufacturerId"] = names.manufacturer(_short(data.profile["Geraete_Hersteller"]))
        return values


class _Names:
    """Departments (of the customer) and manufacturers by name, created as the device does when missing."""

    def __init__(self, connection, customer_index, report):
        self.connection, self.customer, self.report = connection, customer_index, report
        self.departments = {_text(name).casefold(): pk for pk, name in connection.execute(
            "SELECT id, name FROM Departments WHERE customerId = ?", (customer_index,))}
        self.manufacturers = {_text(name).casefold(): pk for pk, name in connection.execute(
            "SELECT id, name FROM Manufacturers")}

    def department(self, name):
        if name.casefold() not in self.departments:
            cursor = self.connection.execute("INSERT INTO Departments (parentId, customerId, name) VALUES (NULL, ?, ?)",
                                             (self.customer, name))
            self.departments[name.casefold()] = cursor.lastrowid
            self.report["departments"].append(name)
        return self.departments[name.casefold()]

    def manufacturer(self, name):
        if name.casefold() not in self.manufacturers:
            cursor = self.connection.execute("INSERT INTO Manufacturers (name) VALUES (?)", (name,))
            self.manufacturers[name.casefold()] = cursor.lastrowid
        return self.manufacturers[name.casefold()]
