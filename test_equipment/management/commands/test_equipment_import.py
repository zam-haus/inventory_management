"""Import a file of a test device by hand (as the upload on the page does), with the report on the console."""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from ...adapters.base import DeviceBusy
from ...models import ImportedResult, ImportRun, TestDevice
from ... import services
from ...services import import_file


class Command(BaseCommand):
    help = "Import a result file of a test device; --dry-run shows what would happen and changes nothing."

    def add_arguments(self, parser):
        parser.add_argument("file")
        parser.add_argument("--device", required=True, help="Name of the test device.")
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        device = TestDevice.objects.filter(name=options["device"]).first()
        if device is None:
            raise CommandError(f"No test device {options['device']!r}.")
        try:
            with transaction.atomic():
                run = import_file(device, options["file"], source=ImportRun.Source.UPLOAD)
                self.report(run)
                if options["dry_run"]:
                    self.stdout.write("Dry run: nothing was kept.")
                    transaction.set_rollback(True)
        except DeviceBusy as error:
            raise CommandError(f"The file was caught half written ({error}); copy it again.")

    def report(self, run):
        if run.error:
            self.stdout.write(f"Not read: {run.error}")
            return
        self.stdout.write(", ".join(f"{name}: {count}" for name, count in run.counts.items()))
        for result in run.results.exclude(state=ImportedResult.State.IMPORTED):
            self.stdout.write(f"  {result.occurred_at:%Y-%m-%d %H:%M} {result.ident or '—'}: "
                              f"{result.get_state_display()}: {result.problem}")
        for result in run.results.filter(state=ImportedResult.State.IMPORTED):
            target = (f"{result.asset}" if result.asset is not None
                      else ", ".join(str(lid.asset) for _code, lid, _why in services.group_labels(result.group) if lid))
            self.stdout.write(f"  {result.occurred_at:%Y-%m-%d %H:%M} {result.ident}: into the logbook of "
                              f"{target}{' (' + result.problem + ')' if result.problem else ''}")
        for item in run.differing:
            self.stdout.write(f"  differs from what was imported: result {item['result']}: {', '.join(item['fields'])}")
        for fault in run.faults.all():
            self.stdout.write(f"  unreadable: {fault}")
