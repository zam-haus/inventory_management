from django.core.management.base import BaseCommand, CommandError

from inventory.logbook_notify import send_digest


class Command(BaseCommand):
    help = ("Send the logbook digest now: new entries and what is due or coming up, to whoever is responsible "
            "(docs/logbook.md). Celery beat sends it at LOGBOOK_DIGEST_CRONTAB; with --dry-run, only list who "
            "would get what.")

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Send nothing, only list the recipients.")

    def handle(self, *args, dry_run, **options):
        run = send_digest(dry_run=dry_run)
        for address, digest in sorted(run.digests.items()):
            points = sum(len(group) for group in digest.groups.values())
            self.stdout.write(f"{address}: {len(digest.entries)} new entries, {points} due or coming up")
        for unique_item in run.unreached:
            self.stderr.write(f"Nobody to tell about unique item #{unique_item.pk} {unique_item} "
                              "(set LOGBOOK_FALLBACK_EMAIL)")
        if run.failed:
            raise CommandError(f"Could not send to: {', '.join(sorted(set(run.failed)))}")
        if not run.digests:
            self.stdout.write("Nothing to tell.")
