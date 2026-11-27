import json
import shutil
import tarfile
import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, TransactionTestCase, override_settings

from .. import public_export
from ..label_ids.testing import SETTINGS, InventoryFixture, make_id
from ..actor import acting_as
from accounts.models import Team
from ..models import ChangeLog, Item, ItemFile, LabelId, Location, LogbookEntry, MarkdownImage, Asset


class ExportFixture(InventoryFixture):
    def create_export_data(self):
        self.create_inventory()
        User = get_user_model()
        # Invented people only.
        self.owner = User.objects.create_user(username="robinprivate", first_name="Robin", last_name="Private",
                                              email="robin@example.org")
        self.unique_type = Item.objects.create(name="Fire extinguisher", kind=Item.Kind.SERIALIZED,
                                               measurement_unit=self.unit)
        with acting_as(self.owner):  # logged as who made the changes
            self.asset = Asset.objects.create(
                item=self.unique_type, location=self.location, notes="Checked yearly", owner_first_name="Robin")
            self.asset.owner_first_name = ""
            self.asset.owner_user, self.asset.responsible_user = self.owner, self.owner
            self.asset.owner_contact = "+49 170 0000000"
            self.asset.save()
            self.location.purpose = "Drills"
            self.location.save()
            ItemFile.objects.create(item=self.item, description="Manual",
                                    file=ContentFile(b"%PDF-1.4 manual", name="manual.pdf"))
            ItemFile.objects.create(item=self.item, description="Invoice of Robin Private", internal=True,
                                    file=ContentFile(b"%PDF-1.4 invoice", name="invoice.pdf"))
            # Logbooks are for members only: not exported, nor their entries in the change log.
            LogbookEntry.objects.create(asset=self.asset, kind=LogbookEntry.Kind.NOTE,
                                        text="Battery replaced", performed_by=self.owner)
        Team.objects.create(group=Group.objects.create(name="Wood"), emails="robin@example.org")
        self.zam_item = Asset.objects.create(item=self.unique_type, location=self.location)
        ChangeLog.objects.create(actor=self.owner, actor_name="robinprivate", action=ChangeLog.Action.STOCK,
                                 reason="sale", note="sold to Robin", subject_type="itemlocation",
                                 subject_label="Drill", item=self.item, location=self.location)

    def setUp(self):
        super().setUp()
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media)
        override = override_settings(MEDIA_ROOT=self.media)
        override.enable()
        self.addCleanup(override.disable)
        self.out = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.out)

    def export(self, *args):
        stdout, stderr = StringIO(), StringIO()
        call_command("export_public_data", *args, stdout=stdout, stderr=stderr)
        return stdout.getvalue(), stderr.getvalue()


@override_settings(**SETTINGS)
class PublicExportTests(ExportFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.create_export_data()
        # Label IDs are never deleted (database trigger), so only here and not in the flushed import tests.
        make_id("K7R4X", created_by=self.owner, note="printed by Robin")

    def rows(self, directory):
        return json.loads((directory / "data.json").read_text())

    def test_every_model_and_field_is_reviewed(self):
        public_export.check_review()

    def test_personal_looking_field_stops_the_export(self):
        spec = public_export.EXPORTED_MODELS["inventory.changelog"]
        exported = dict(public_export.EXPORTED_MODELS, **{"inventory.changelog": {"replace": {"note": spec["replace"]["note"]}}})
        with mock.patch.object(public_export, "EXPORTED_MODELS", exported), \
                self.assertRaisesMessage(CommandError, "field inventory.changelog.actor looks personal"):
            self.export(str(self.out / "export"))

    def test_other_fields_are_kept_without_listing_them(self):
        self.assertEqual(public_export.EXPORTED_MODELS["inventory.location"], {})
        self.assertFalse(public_export.looks_personal(Item, "description"))
        self.assertFalse(public_export.looks_personal(Item, "last_purchase_price"))  # internal, so replaced anyway
        for model, name in ((ChangeLog, "actor"), (Asset, "owner_contact"), (LabelId, "created_by")):
            self.assertTrue(public_export.looks_personal(model, name), name)

    def test_new_model_stops_the_export(self):
        exported = {label: spec for label, spec in public_export.EXPORTED_MODELS.items() if label != "inventory.item"}
        with mock.patch.object(public_export, "EXPORTED_MODELS", exported), \
                self.assertRaisesMessage(CommandError, "model inventory.item is neither exported nor excluded"):
            self.export(str(self.out / "export"))

    def test_no_personal_data(self):
        self.export(str(self.out / "export"))
        data = (self.out / "export" / "data.json").read_text()
        for personal in ("Robin", "Private", "robin@example.org", "robinprivate", "+49 170", str(self.owner.pk)):
            self.assertNotIn(personal, data)
        models = {row["model"] for row in self.rows(self.out / "export")}
        self.assertNotIn("accounts.user", models)
        self.assertNotIn("sessions.session", models)

    def test_owner_and_actor_stay_recognisable(self):
        self.export(str(self.out / "export"))
        rows = {(row["model"], row.get("pk")): row["fields"] for row in self.rows(self.out / "export")}
        owned = rows[("inventory.asset", self.asset.pk)]
        self.assertEqual((owned["owner_first_name"], owned["owner_contact"], owned["owner_user"]),
                         (public_export.REDACTED, "", None))
        self.assertEqual(rows[("inventory.asset", self.zam_item.pk)]["owner_first_name"], "")
        self.assertEqual(owned["notes"], "Checked yearly")  # public on the website
        log = [fields for (model, _pk), fields in rows.items() if model == "inventory.changelog"]
        self.assertEqual({(fields["actor"], fields["actor_name"], fields["note"]) for fields in log},
                         {(None, public_export.REDACTED, ""), (None, "", "")})
        changes = {change["field"]: change for fields in log for change in fields["changes"]}
        # Owners and internal values left out, and the logbook entry's values.
        self.assertEqual(set(changes), {"purpose"})
        self.assertEqual(changes["purpose"]["after"], "Drills")
        attached = {fields["subject_label"] for fields in log if fields["action"] == "attached"}
        self.assertEqual(attached, {"Manual", public_export.REDACTED})  # the internal file's name is left out
        team, = [fields for (model, _pk), fields in rows.items() if model == "accounts.team"]
        self.assertEqual(team["emails"], "")

    def test_logbooks_and_images_only_they_embed_are_left_out(self):
        public, private = (MarkdownImage.objects.create(image=ContentFile(b"GIF89a", name=f"{name}.gif"))
                           for name in ("public", "private"))
        folder = lambda image: str(Path(image.image.name).parent)
        self.item.description = f"![Drill](/media/{folder(public)}/public.gif)"
        self.item.save()
        LogbookEntry.objects.create(asset=self.asset, kind=LogbookEntry.Kind.NOTE, performed_by_name="Workshop",
                                    text=f"![Crack](/media/{folder(private)}/private.gif) ![Drill](/media/{folder(public)}/public.gif)")
        self.export(str(self.out / "export"))
        rows = self.rows(self.out / "export")
        self.assertFalse([row for row in rows if row["model"] in ("inventory.logbookentry", "inventory.logbookfile")])
        self.assertFalse([row for row in rows if row["model"] == "inventory.changelog"
                          and row["fields"]["subject_type"] == "logbookentry"])
        self.assertEqual([row["fields"]["image"] for row in rows if row["model"] == "inventory.markdownimage"],
                         [public.image.name])

    def test_internal_documents_are_left_out(self):
        self.export(str(self.out / "export"))
        files = [row["fields"]["description"] for row in self.rows(self.out / "export")
                 if row["model"] == "inventory.itemfile"]
        self.assertEqual(files, ["Manual"])

    def test_names_in_kept_texts_are_reported(self):
        self.item.description = "Donated by Robin Private"
        self.item.save()
        stdout, stderr = self.export(str(self.out / "export"))
        self.assertIn(f"check inventory.item {self.item.pk} description: contains 'Robin Private'", stderr)
        # Also in the change log, which holds the new description.
        self.assertIn("check inventory.changelog", stderr)
        self.assertIn("2 kept texts contain", stdout)

    def test_archive(self):
        """Without photos and documents: development systems load them (remote_media.py)."""
        self.export(str(self.out / "export.tar"))
        with tarfile.open(self.out / "export.tar") as tar:
            self.assertEqual(sorted(tar.getnames()), ["data.json", "export-info.json"])

    def test_existing_target(self):
        (self.out / "export").mkdir()
        with self.assertRaisesMessage(CommandError, "exists already"):
            self.export(str(self.out / "export"))


@override_settings(**SETTINGS)
class PublicImportTests(ExportFixture, TransactionTestCase):
    def test_round_trip(self):
        self.create_export_data()
        self.export(str(self.out / "export.tar"))
        call_command("flush", interactive=False, verbosity=0)
        call_command("import_public_data", str(self.out / "export.tar"), stdout=StringIO(), verbosity=0)
        self.assertEqual(Location.objects.get().name, "Workshop")
        owned = Asset.objects.get(owner_first_name=public_export.REDACTED)
        self.assertTrue(owned.has_owner)
        self.assertFalse(get_user_model().objects.exists())
        self.assertEqual(ItemFile.objects.get().description, "Manual")

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.console.EmailBackend")
    def test_a_full_copy_for_a_test_system(self):
        """export_public_data --full: everything, personal data included; the import makes it act on nothing."""
        from label_printing.models import PrintAgent, Printer
        self.create_export_data()
        printer = Printer.objects.create(name="Zebra", slug="zebra", language="zpl", host="192.0.2.1")
        agent = PrintAgent.objects.create(name="pi", is_active=True)
        for target, full in (("inventory-export-x.tar", True), ("inventory-full-x.tar", False)):
            with self.subTest(target=target), self.assertRaisesMessage(CommandError, "inventory-full-"):
                self.export(str(self.out / target), *(["--full"] if full else []))
        stdout, _stderr = self.export(str(self.out / "inventory-full-x.tar"), "--full")
        self.assertIn("WITH PERSONAL DATA", stdout)
        with tarfile.open(self.out / "inventory-full-x.tar") as tar:
            info = json.loads(tar.extractfile("export-info.json").read())
            data = tar.extractfile("data.json").read().decode()
        self.assertTrue(info["full"])
        for personal in ("robin@example.org", "+49 170 0000000", "Battery replaced", "Invoice of Robin Private"):
            self.assertIn(personal, data)  # owners, logbooks, internal documents: all of it

        call_command("flush", interactive=False, verbosity=0)
        with override_settings(EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend"), \
                self.assertRaisesMessage(CommandError, "mails go nowhere"):
            call_command("import_public_data", str(self.out / "inventory-full-x.tar"), stdout=StringIO())
        out = StringIO()
        call_command("import_public_data", str(self.out / "inventory-full-x.tar"), stdout=out, verbosity=0)
        self.assertIn("1 printers, 1 print agents", out.getvalue())
        self.assertEqual(get_user_model().objects.get(username="robinprivate").email, "robin@example.org")
        self.assertTrue(LogbookEntry.objects.filter(text="Battery replaced").exists())
        self.assertFalse(Printer.objects.get(pk=printer.pk).is_active)
        self.assertFalse(PrintAgent.objects.get(pk=agent.pk).is_active)

    def test_export_from_before_the_kind_was_renamed(self):
        self.create_export_data()
        self.export(str(self.out / "export"))
        data_path = self.out / "export" / "data.json"
        data_path.write_text(data_path.read_text().replace('"kind": "serialized"', '"kind": "unique"'))
        call_command("flush", interactive=False, verbosity=0)
        call_command("import_public_data", str(self.out / "export"), stdout=StringIO(), verbosity=0)
        self.assertEqual(Item.objects.get(name="Fire extinguisher").kind, Item.Kind.SERIALIZED)

    def test_rows_the_migrations_made_under_another_key(self):
        """As inventory 0056 makes "Tisch" in an empty database as pk 1, which is pk 15 in production: the row moves
        to the export's key with what points to it, and the export updates it in place."""
        from ..models import LocationType
        self.create_export_data()
        room_pk = self.kind.pk
        self.export(str(self.out / "export"))
        call_command("flush", interactive=False, verbosity=0)
        made = LocationType.objects.create(pk=room_pk + 100, name="Room", description="as a migration made it")
        drawer = LocationType.objects.create(pk=room_pk + 101, name="Drawer", sublocation_type=made)
        call_command("import_public_data", str(self.out / "export"), stdout=StringIO(), verbosity=0)
        room = LocationType.objects.get(name="Room")
        self.assertEqual((room.pk, room.description), (room_pk, ""))
        self.assertEqual(Location.objects.get().type, room)
        drawer.refresh_from_db()
        self.assertEqual(drawer.sublocation_type, room)  # what pointed to it points to it still

    def test_refuses_a_filled_database(self):
        self.create_export_data()
        self.export(str(self.out / "export"))
        with self.assertRaisesMessage(CommandError, "already holds an inventory"):
            call_command("import_public_data", str(self.out / "export"), stdout=StringIO())

    def test_refuses_an_export_of_newer_code(self):
        self.create_export_data()
        self.export(str(self.out / "export"))
        info_path = self.out / "export" / "export-info.json"
        info = json.loads(info_path.read_text())
        info["migrations"].append("inventory.9999_future")
        info_path.write_text(json.dumps(info))
        call_command("flush", interactive=False, verbosity=0)
        with self.assertRaisesMessage(CommandError, "newer version of the code"):
            call_command("import_public_data", str(self.out / "export"), stdout=StringIO())
