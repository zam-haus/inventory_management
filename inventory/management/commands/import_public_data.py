import json
import tarfile
import tempfile
from pathlib import Path

from django.conf import settings
from django.core.files import File
from django.core.files.storage import default_storage
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from inventory import public_export
from inventory.models import Item, Location

# Mail backends that send nothing (Django's console, file, in-memory and dummy backends).
QUIET_MAIL = {f"django.core.mail.backends.{name}" for name in (
    "console.EmailBackend", "filebased.EmailBackend", "locmem.EmailBackend", "dummy.EmailBackend")}


class Command(BaseCommand):
    help = "Load an export of export_public_data (archive or directory) into an empty, migrated database."

    def add_arguments(self, parser):
        parser.add_argument("source")

    def handle(self, *args, source, **options):
        source = Path(source)
        if not source.exists():
            raise CommandError(f"{source} does not exist.")
        if Item._base_manager.exists() or Location._base_manager.exists():
            raise CommandError("The database already holds an inventory. Start from an empty one: remove "
                               "db.sqlite3 (or create a new database), run migrate, then import again.")
        with tempfile.TemporaryDirectory() as tmp:
            if source.is_dir():
                directory = source
            else:
                directory = Path(tmp)
                with tarfile.open(source) as tar:
                    # The documents, and the files that travel with them (public_export.archived_files).
                    tar.extractall(directory, members=[
                        member for member in tar.getmembers() if member.isfile() and (
                            member.name in ("data.json", "export-info.json")
                            or member.name.startswith(public_export.MEDIA_FOLDER))], filter="data")
            info = json.loads((directory / "export-info.json").read_text())
            if info["format"] != public_export.FORMAT_VERSION:
                raise CommandError(f"Unsupported export format {info['format']}.")
            problem = public_export.migration_problem(info["migrations"])
            if problem:
                raise CommandError(problem)
            full = info.get("full", False)
            if full and settings.EMAIL_BACKEND not in QUIET_MAIL:
                # Real teams and members, with their addresses: logbook notices must not reach them from here.
                raise CommandError("A full copy (with personal data) is imported only where mails go nowhere: set "
                                   "EMAIL_BACKEND to django.core.mail.backends.console.EmailBackend in "
                                   "imzam/local_settings.py.")
            # Rows of apps this installation leaves out (e.g. maps) are not loaded.
            rows = json.loads((directory / "data.json").read_text())
            rows, skipped = public_export.importable(rows), len(rows)
            skipped -= len(rows)
            data = Path(tmp) / "importable.json"
            data.write_text(json.dumps(rows))
            # What the migrations made and the export brings under another primary key moves to it first
            # (public_export.make_room); all of it or nothing.
            with transaction.atomic():
                public_export.make_room(rows)
                call_command("loaddata", data, ignorenonexistent=True, verbosity=options["verbosity"])
                if full:
                    stopped = self.act_on_nothing()
            files = self.store_files(directory / public_export.MEDIA_FOLDER, rows)
        # Exports from before migration inventory 0051 name the kind of serialized items "unique".
        Item._base_manager.filter(kind="unique").update(kind=Item.Kind.SERIALIZED)
        if skipped:
            self.stdout.write(f"Left out {skipped} rows of apps this installation does not have (e.g. maps).")
        if files:
            self.stdout.write(f"Stored {files} files that came with the export (e.g. floor plans).")
        if full:
            self.stdout.write(self.style.WARNING(
                "A full copy WITH PERSONAL DATA: for this test system only; never publish it or pass it on. "
                f"Switched off here: {stopped}. Files come with ops/pull-from-prod.sh (rsync)."))
            return
        self.stdout.write("Photos and documents are not part of the export: with MEDIA_REMOTE_URL, pages load them "
                          "when shown, or all at once with: ./manage.py download_public_media")
        self.stdout.write("User accounts are not part of the export; create one with: ./manage.py createsuperuser")

    @staticmethod
    def act_on_nothing():
        """A full copy must not act on the world from a test system: its printers and print agents are switched off
        (the dispatcher would print on the real ones in the network). Returns what was switched off, in words."""
        from label_printing.models import PrintAgent, Printer
        printers = Printer.objects.filter(is_active=True).update(is_active=False)
        agents = PrintAgent.objects.filter(is_active=True).update(is_active=False)
        return f"{printers} printers, {agents} print agents"

    @staticmethod
    def store_files(folder, rows):
        """Put the files that came with the export (media/…) where the imported rows expect them, those of imported
        rows only; a file there already stays. Returns how many were stored."""
        if not folder.is_dir():
            return 0
        wanted = set(public_export.archived_files(rows))
        stored = 0
        for path in sorted(folder.rglob("*")):
            name = path.relative_to(folder).as_posix()
            if not path.is_file() or name not in wanted or default_storage.exists(name):
                continue
            with path.open("rb") as file:
                if default_storage.save(name, File(file)) != name:
                    raise CommandError(f"{name} could not be stored under its name.")
            stored += 1
        return stored
