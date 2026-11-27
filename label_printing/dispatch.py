"""Network printers (docs/label-printing.md): the dispatcher offers the waiting jobs (services.take) to the network
printers that are free, the Celery task label_printing.tasks.process_job prints one (process; without a broker the
request does), and their status is asked while jobs wait for them. Print agents take their printers' jobs with their
polls instead (api.py)."""
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from .devices.io import TcpDevice
from .devices.run import DONE, FAILED, Result, query_status, run_job
from .models import PrintJob, Printer
from .services import expected_length, expected_tape_mm, expire_stale, finish, take


def process(job_id, attempts=3, wait=2.0):
    """Print a job a network printer took (Celery task). A printer that was not reached is tried again a few
    times, as nothing was sent; anything else is never repeated, so no label is printed twice. Then the printer
    takes its next job."""
    expire_stale()
    job = PrintJob.objects.select_related("printer", "medium").filter(
        pk=job_id, status=PrintJob.Status.PROCESSING, agent__isnull=True).first()
    if job is None:
        return None
    printer = job.printer
    deadline = job.claimed_at + timedelta(seconds=settings.PRINT_JOB_MAX_AGE)
    for attempt in range(attempts):
        result = run_job(TcpDevice(printer.host, printer.port), printer.language, bytes(job.payload),
                         expected_tape_mm=expected_tape_mm(job),
                         expected_length=expected_length(job), pages=job.pages, check_status=printer.reports_status)
        if not result.retryable or attempt == attempts - 1 or timezone.now() + timedelta(seconds=wait) > deadline:
            break
        time.sleep(wait)
    job = finish(job, result)
    offer_soon()
    return job


def offer_soon():
    """Offer the waiting jobs to the network printers once the transaction is done: at once without a broker
    (the request prints), else by the worker (agents take theirs with their next poll)."""
    if not Printer.objects.filter(is_active=True, transport=Printer.Transport.NETWORK).exists():
        return
    if with_broker():
        schedule_dispatch(countdown=0)
    else:
        transaction.on_commit(lambda: offer_to_network_printers(refresh=False))


def schedule_dispatch(countdown=None):
    """With a broker, offer the waiting jobs to the network printers again in a few seconds
    (tasks.dispatch_waiting_jobs); once at a time. countdown 0: at once (a new job, a printer done)."""
    if not with_broker():
        return  # no broker: the print dialog's requests do (job_status)
    countdown = DISPATCH_EVERY if countdown is None else countdown
    if countdown == 0 or cache.add("label_printing:dispatch_scheduled", True, timeout=DISPATCH_EVERY):
        from .tasks import dispatch_waiting_jobs

        transaction.on_commit(lambda: dispatch_waiting_jobs.apply_async(countdown=countdown))


DISPATCH_EVERY = 10  # seconds between looks for printers for waiting jobs (with a broker)
STATUS_FRESH = 20  # seconds a network printer's status counts as current for waiting jobs


def with_broker():
    """Whether a Celery worker does the network printers' work (jobs, status checks); without, requests do."""
    return not getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False)


def printing_now(printers):
    """The pks of these printers that have a job being printed: nothing else is sent to them meanwhile (a Brother
    is reset before its status is read)."""
    return set(PrintJob.objects.filter(status=PrintJob.Status.PROCESSING, printer__in=printers)
               .values_list("printer_id", flat=True))


def ask_network_printers(printers):
    """Ask these network printers for their status, all at once, and keep it (an unanswered question as the
    error): whether they are online and what is loaded. Printers printing now are left alone. Returns those asked."""
    busy = printing_now(printers)
    printers = [printer for printer in printers if printer.pk not in busy]
    if not printers:
        return []
    with ThreadPoolExecutor(max_workers=len(printers)) as pool:
        results = list(pool.map(lambda printer: query_status(TcpDevice(printer.host, printer.port), printer.language),
                                printers))
    for printer, result in zip(printers, results):
        printer.remember_status(result.printer_status or {"ok": False, "errors": [result.code or "no_response"]})
    return printers


def check_network_printers(now=None):
    """Ask the network printers due for it (tasks.check_network_printers, Celery beat): active ones that report
    their status, whose last status (from a job, the dialog, the admin or the last check) is older than their
    status_interval. Returns those asked."""
    now = now or timezone.now()
    due = [printer for printer in Printer.objects.filter(transport=Printer.Transport.NETWORK, is_active=True,
                                                         reports_status=True, status_interval__gt=0)
           if printer.last_status_at is None
           or printer.last_status_at <= now - timedelta(seconds=printer.status_interval)]
    return ask_network_printers(due)


def offer_to_network_printers(refresh=True, found=None):
    """The network dispatcher: the first free active network printer that can print a waiting job now takes the
    oldest it can (take), printed by the worker (tasks.process_job; without a broker at once). One job at a time,
    and none while one is being sent: the worker sends them one after the other anyway (one process), so a job
    never waits in its queue while its lease runs (expire_stale). refresh: ask the printers for their status first.
    Returns the number of jobs taken; looks again in a while as long as jobs wait (with a broker)."""
    expire_stale()
    if not PrintJob.objects.filter(status=PrintJob.Status.WAITING).exists():
        return 0
    if PrintJob.objects.filter(status=PrintJob.Status.PROCESSING, agent__isnull=True).exists():
        schedule_dispatch()  # process() offers the next one when done; this, if the worker is lost meanwhile
        return 0
    printers = list(Printer.objects.filter(is_active=True, transport=Printer.Transport.NETWORK)
                    .select_related("loaded_medium", "loaded_ribbon"))
    busy = printing_now(printers)
    printers = [printer for printer in printers if printer.pk not in busy]
    if refresh:  # whether they are online and what is loaded, if not known of late
        stale = timezone.now() - timedelta(seconds=STATUS_FRESH)
        ask_network_printers([printer for printer in printers if printer.reports_status and (
            printer.last_status_at is None or printer.last_status_at < stale)])
    found = {} if found is None else found
    taken = next(([job] for printer in printers if (job := take(printer, "worker", found=found))), [])
    if taken:
        from .tasks import process_job

        for job in taken:
            transaction.on_commit(lambda pk=job.pk: process_job.delay(pk))
    if PrintJob.objects.filter(status=PrintJob.Status.WAITING).exists():
        schedule_dispatch()
    return len(taken)


def check_status(printer):
    """The printer's current status as a Result. Network printers are asked now, unless they are printing;
    printers on an agent report it with the agent's requests, so their last status is returned."""
    if printer.transport == Printer.Transport.NETWORK:
        if printing_now([printer]):
            return Result(FAILED, "printing")
        result = query_status(TcpDevice(printer.host, printer.port), printer.language)
        printer.remember_status(result.printer_status)
        return result
    if code := printer.unavailable_code():
        return Result(FAILED, code)
    return Result(DONE, printer_status=printer.last_status) if printer.last_status else Result(FAILED, "no_response")
