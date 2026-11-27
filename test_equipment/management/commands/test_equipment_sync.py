"""Sync with a test device (like Sync now on the page): its file fetched and imported, then its electrical assets
written into it and put back. --output writes into a local file instead, to look at it first."""
from django.core.management.base import BaseCommand, CommandError

from ...models import TestDevice
from ...sync import sync


class Command(BaseCommand):
    help = "Sync with a test device: import its results, tell it what to test (let go of its database on it first, as the page says)."

    def add_arguments(self, parser):
        parser.add_argument("--device", required=True, help="Name of the test device.")
        parser.add_argument("--output", help="Write into this local file instead of putting it back on the device.")

    def handle(self, *args, **options):
        device = TestDevice.objects.filter(name=options["device"]).first()
        if device is None:
            raise CommandError(f"No test device {options['device']!r}.")
        run = sync(device, output=options["output"])
        if run.import_run is not None:
            self.stdout.write(f"Imported: {run.import_run.counts or run.import_run.error}")
        self.stdout.write(f"Counts: {run.counts}")
        for key in ("departments", "without_profile", "conflicts", "without_label"):
            if run.details.get(key):
                self.stdout.write(f"{key}: {run.details[key]}")
        if run.error:
            raise CommandError(run.error)
        if options["output"]:
            self.stdout.write(f"Written to {options['output']} (not to the device).")
        else:
            self.stdout.write("Written to the device." if run.written else "Nothing to change on the device.")
