"""Makes a test fixture of a real BENNING ST 755+/760+ database without personal data:

    python3 test_equipment/tests/fixtures/benning/anonymize.py "tmp/ZAM Test.db" test_equipment/tests/fixtures/benning/zam-test.db

Who tested and their company become "Prüfer A" and empty; the remarks on devices (they can name the owner), the place
of the test and the photos are emptied; the customers become one "ZAM" without address; then VACUUM, so nothing of
it stays in free pages. The original stays where it is (tmp/, not in git)."""
import shutil
import sqlite3
import sys


def anonymize(source, target):
    shutil.copyfile(source, target)
    connection = sqlite3.connect(target)
    try:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(Ergebnisse)")}
        updates = {"Ergebnisse_Pruefername": "'Prüfer A'", "Ergebnisse_Prueffirma": "''", "Ergebnisse_Ort": "''",
                   "Ergebnisse_Bild": "NULL", "Bild": "NULL"}
        connection.execute("UPDATE Ergebnisse SET " + ", ".join(
            f'"{column}" = {value}' for column, value in updates.items() if column in columns))
        connection.execute("UPDATE Geraete SET Geraete_Bemerkung = ''")
        connection.execute("DELETE FROM Kunden")
        connection.execute("INSERT INTO Kunden (Kunden_Index, Kunden_Name) VALUES (1, 'ZAM')")
        connection.commit()
        connection.execute("VACUUM")
    finally:
        connection.close()


if __name__ == "__main__":
    anonymize(sys.argv[1], sys.argv[2])
