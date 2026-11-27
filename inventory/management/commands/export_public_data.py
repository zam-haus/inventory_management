from django.core.management.base import BaseCommand, CommandError

from inventory import public_export


class Command(BaseCommand):
    help = ("Export the inventory without personal data, for development databases (import_public_data); "
            "safe to publish after the review in docs/data-export.md. TARGET ending in .tar is written as "
            "an archive, otherwise as a new directory. --full: everything, personal data included, for the team's "
            "own test systems only (never to be published); its TARGET must be named inventory-full-….")

    def add_arguments(self, parser):
        parser.add_argument("target")
        parser.add_argument("--full", action="store_true",
                            help="everything, with personal data: never to be published or passed on")

    def handle(self, *args, target, full=False, **options):
        name = target.rstrip("/").rsplit("/", 1)[-1]
        if full != name.startswith("inventory-full-"):
            # A full copy must not pass for the publishable export, nor the other way round.
            raise CommandError("A full copy (--full) is named inventory-full-…, the export without personal data "
                               "anything else.")
        if full:
            rows = public_export.full_rows()
        else:
            try:
                rows = public_export.export_rows()
            except public_export.UnreviewedData as e:
                raise CommandError("Export stopped, inventory/public_export.py needs a review:\n  "
                                   + "\n  ".join(e.args[0]))
        try:
            public_export.write_export(target, rows, full=full)
        except FileExistsError:
            raise CommandError(f"{target} exists already.")
        if full:
            self.stdout.write(self.style.WARNING(
                f"Exported {len(rows)} objects to {target}, WITH PERSONAL DATA: for the team's own test systems "
                "only; never publish it or pass it on."))
            return
        found = public_export.possible_personal_data(rows)
        for model, pk, field, match in found:
            self.stderr.write(self.style.WARNING(f"check {model} {pk} {field}: contains {match!r}"))
        self.stdout.write(f"Exported {len(rows)} objects to {target}.")
        if found:
            self.stdout.write(self.style.WARNING(
                f"{len(found)} kept texts contain a user's name or address; review them before publishing."))
