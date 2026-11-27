"""Fetch the results of test devices now (as Celery beat does regularly), or set a device up: list what it offers,
show its host key."""
from django.core.management.base import BaseCommand, CommandError

from ...models import TestDevice
from ...services import fetch
from ...transports.base import TransportError, Unreachable


class Command(BaseCommand):
    help = "Fetch new results from test devices; --list and --show-host-key help setting one up."

    def add_arguments(self, parser):
        parser.add_argument("--device", help="Name of the test device (default: all that fetch).")
        parser.add_argument("--list", action="store_true", help="List the files the device offers.")
        parser.add_argument("--show-host-key", action="store_true",
                            help="Show the device's host key, to check it and enter it in the admin.")

    def handle(self, *args, **options):
        devices = TestDevice.objects.exclude(transport="")
        if options["device"]:
            devices = devices.filter(name=options["device"])
            if not devices:
                raise CommandError(f"No test device {options['device']!r} that is fetched.")
        elif options["list"] or options["show_host_key"]:
            raise CommandError("Name the device with --device.")
        else:
            devices = devices.filter(fetch_enabled=True)
        for device in devices:
            transport = device.get_transport()
            try:
                if options["show_host_key"]:
                    self.stdout.write(transport.host_key(device))
                    continue
                if options["list"]:
                    for path, size, is_dir in transport.listing(device):
                        self.stdout.write(f"{path}/" if is_dir else f"{path}  {size} B")
                    continue
                runs = fetch(device)
            except Unreachable as error:
                self.stderr.write(f"{device}: not reachable ({error})")
                continue
            except TransportError as error:
                raise CommandError(f"{device}: {error}")
            if runs is None:
                self.stderr.write(f"{device}: not reachable")
                continue
            if not runs:
                self.stdout.write(f"{device}: nothing new")
            for run in runs:
                self.stdout.write(f"{device}: {run.file_name}: {run.counts or run.error}")
