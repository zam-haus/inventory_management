"""
The print queue, an offering: every job waits for a printer (waiting → processing → done/sent/failed/expired)
until a printer that is free and can print it takes it (take): a print agent for its printers with each poll
(api.py), the network dispatcher for network printers (dispatch.py). Every way a job ends goes through end(). A job from the print dialog
is rendered when a printer takes it, for that printer and the labels in it; one for a given printer (test
labels, label IDs, reprints) is rendered when submitted and waits for that printer only.
"""
import uuid
from functools import partial
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext as _

from inventory import change_log
from inventory.label_ids import services as label_ids
from inventory.models import Item, LabelId, Location, Asset
from . import drivers, label_urls, messages, selection
from .devices.run import DONE, FAILED, SENT, send_timeout
from .layouts import Canvas, LabelTooSmall, NotRendered, get_layout, layouts_for
from .models import Medium, PrintJob, Printer, Quality
from .render import squeeze


class PrintError(Exception):
    """A job cannot be submitted; the message is meant for the user."""


RESULT_STATUS = {DONE: PrintJob.Status.DONE, SENT: PrintJob.Status.SENT, FAILED: PrintJob.Status.FAILED}


def build_payload(printer, medium, rendered, copies, quality=Quality.STANDARD):
    """(bytes, pages) for the printer: a ZPL format per label (the image as ^GFA, with the printer settings),
    or one P-touch job with half cuts between the labels."""
    if printer.language == Printer.Language.ZPL:
        formats = [drivers.zpl_raster_label(image, copies, (medium.offset_x, medium.offset_y),
                                            medium.zpl_darkness, quality) for label in rendered for image in label.images]
        return "".join(formats).encode("utf-8"), len(formats) * copies
    return drivers.ptouch_job(printer.model, medium.ptouch_tape, [image for label in rendered for image in label.images],
                              copies, quality,
                              offset=medium.offset_y, cut=printer.cut, chain=printer.chain_printing)


def print_quality(layout, printer, quality):
    """High quality prints as standard where the layout is drawn dot by dot or the printer has no high resolution
    (Brother PT-P700)."""
    if quality == Quality.HIGH and (layout.fixed_resolution or (
            printer.language == Printer.Language.PTOUCH and printer.model in drivers.PTOUCH_MODELS
            and not drivers.ptouch_high_resolution(printer.model))):
        return Quality.STANDARD
    return quality


def render(layout, subjects, medium, preview=False, user=None, quality=Quality.STANDARD):
    """The labels; for Brother high quality drawn at twice the resolution and squeezed across the tape."""
    canvas = Canvas.for_medium(medium, quality)
    try:
        rendered = [layout.render(subject, canvas, medium, preview=preview, user=user) for subject in subjects]
    except LabelTooSmall:
        raise PrintError(_("The content does not fit on %(medium)s; choose a larger label.") % {"medium": medium.name}) from None
    except NotRendered as error:
        raise PrintError(_("The label template has a mistake: %(error)s") % {"error": error}) from None
    for label in rendered:
        label.image = squeeze(label.image, canvas.squeeze)
        label.more = [squeeze(image, canvas.squeeze) for image in label.more]
    return rendered


def new_job(*, user=None, wait=None, copies=1, quality=None, request_id=None, **fields):
    """A waiting job: the one way one comes into being. Its user only if logged in; it waits `wait` seconds
    (PRINT_JOB_MAX_AGE); copies and quality are checked; a request_id seen before returns that job (also one created
    at the same moment). Then offered to the network printers."""
    if not 1 <= copies <= settings.PRINT_MAX_COPIES:
        raise PrintError(_("Print between 1 and %(max)d copies.") % {"max": settings.PRINT_MAX_COPIES})
    if quality and quality not in Quality.values:
        raise PrintError(_("Unknown print quality."))
    try:
        with transaction.atomic():
            job = PrintJob.objects.create(
                user=user if user is not None and user.is_authenticated else None, status=PrintJob.Status.WAITING,
                expires_at=timezone.now() + timedelta(seconds=wait or settings.PRINT_JOB_MAX_AGE), copies=copies,
                request_id=request_id, **({"quality": quality} if quality else {}), **fields)
    except IntegrityError:
        if request_id:  # the same request, submitted twice at once
            return PrintJob.objects.get(request_id=request_id)
        raise
    offer_soon()
    return job


def subject_label(subjects):
    """How a job names what it is for: the first subject, and how many more."""
    return (str(subjects[0]) + (f" (+{len(subjects) - 1})" if len(subjects) > 1 else ""))[:255]


def subject_pk(subjects):
    """The first subject's number (label IDs are known by their code, label_code, not a number)."""
    return pk if isinstance(pk := getattr(subjects[0], "pk", None), int) else None


def submit(*, printer, medium, layout_key, subject_type, subjects, copies=1, user=None, request_id=None,
           quality=None, batch=None):
    """Labels for `subjects` (all of `subject_type`) on this printer and medium: rendered now, waiting for the
    printer to take them (PRINT_JOB_MAX_AGE); a known request_id returns its job instead. Without a quality, the
    layout's (a label template's), else the medium's."""
    if request_id and (job := PrintJob.objects.filter(request_id=request_id).first()):
        return job
    if medium is None or medium.printer_id != printer.pk:
        raise PrintError(_("Choose labels for this printer."))
    if reason := printer.takes(medium.stock):
        raise PrintError(reason)
    if code := printer.unavailable_code():
        raise PrintError(messages.describe(code))
    if not 1 <= copies <= settings.PRINT_MAX_COPIES:  # before rendering (again in new_job)
        raise PrintError(_("Print between 1 and %(max)d copies.") % {"max": settings.PRINT_MAX_COPIES})
    if not subjects:
        raise PrintError(_("Nothing to print."))
    try:
        layout = get_layout(layout_key)
    except ValueError:
        raise PrintError(_("Unknown layout.")) from None
    if layout.subject_type != subject_type or not layout.supports(printer, medium):
        raise PrintError(_("This layout does not fit the chosen printer and medium."))
    quality = quality or layout.quality or medium.quality
    if quality not in Quality.values:
        raise PrintError(_("Unknown print quality."))
    quality = print_quality(layout, printer, quality)
    rendered = render(layout, subjects, medium, user=user if user is not None and user.is_authenticated else None,
                      quality=quality)
    payload, pages = build_payload(printer, medium, rendered, copies, quality)
    return new_job(user=user, copies=copies, quality=quality, request_id=request_id, printer=printer,
                   medium=medium.stock, layout_key=layout_key, subject_type=subject_type,
                   subject_id=subject_pk(subjects), subject_label=subject_label(subjects),
                   label_code=rendered[0].label_code, snapshot=[label.snapshot for label in rendered], pages=pages,
                   payload=payload, batch=batch)


def offer_soon():
    """Offer the waiting jobs to the network printers soon (dispatch.offer_soon), e.g. a new one."""
    from . import dispatch  # it builds on this module
    dispatch.offer_soon()


def end(jobs, status, code, now=None, **fields):
    """Ends the jobs of `jobs`, a queryset narrowed to the state they must still be in (so a job that moved on
    meanwhile is left alone): the status and code, when, and no data or command any more. Every way a job ends goes
    through here. Returns how many ended."""
    return jobs.update(status=status, code=code, finished_at=now or timezone.now(), payload=None, command="",
                       **fields)


def still_waiting(job):
    return PrintJob.objects.filter(pk=job.pk, status=PrintJob.Status.WAITING)


def still_processing(job):
    return PrintJob.objects.filter(pk=job.pk, status=PrintJob.Status.PROCESSING)


def expire_stale(now=None):
    """Jobs no printer took in time are not printed any more; jobs without a result count as failed: after
    PRINT_JOB_LEASE seconds without a sign of life (an agent's jobs: since its last report of them), a network
    printer's job after that plus as long as sending it may take (the worker reports back once the printer has
    printed it)."""
    now = now or timezone.now()
    end(PrintJob.objects.filter(status=PrintJob.Status.WAITING, expires_at__lt=now),
        PrintJob.Status.EXPIRED, "wait_expired", now)
    lease = timedelta(seconds=settings.PRINT_JOB_LEASE)
    overdue = [pk for pk, agent_id, claimed_at, pages in PrintJob.objects.filter(
                   status=PrintJob.Status.PROCESSING, claimed_at__lt=now - lease,
               ).values_list("pk", "agent_id", "claimed_at", "pages")
               if agent_id is not None or claimed_at + lease + timedelta(seconds=send_timeout(pages)) < now]
    if overdue:
        end(PrintJob.objects.filter(pk__in=overdue, status=PrintJob.Status.PROCESSING),
            PrintJob.Status.FAILED, "lease_expired", now)


def take(printer, by, agent=None, found=None):
    """Offer the waiting jobs to a free printer: the oldest it can print now is claimed for `by` (and the agent)
    and returned, rendered for this printer (processing); None if none fits. A job for another printer is left
    out; one rendered for its printer when submitted is taken while the printer can print on its labels (its test
    and calibration labels: while it is available at all); one of the print dialog when the printer has the
    labels of its outcome loaded and can print (outcomes.Target). found: outcomes worked out in this request.
    A job is claimed before it is rendered: rendering may create a label ID for its subject, which a job another
    printer took meanwhile must not do as well."""
    from . import outcomes

    waiting = list(PrintJob.objects.filter(status=PrintJob.Status.WAITING)
                   .filter(Q(printer__isnull=True) | Q(printer=printer)).select_related("user", "medium")
                   .order_by("ready_at", "pk")[:50])
    if not waiting:
        return None
    found = waiting_outcomes({job.subject_type for job in waiting if job.payload is None}, found)
    for job in waiting:
        if job.payload is not None:
            medium = Medium(printer, job.medium) if job.medium_id else None
            if (printer.unavailable_code() or printer.ribbon_problem() if medium is None or job.layout_key in OWN_LABELS
                    else outcomes.unavailable(printer, medium)[0]):
                continue
            rendering = None
        elif job.layout_key in OWN_LABELS:  # on the labels in the printer now, whatever they are
            medium = default_medium(printer)
            if medium is None or printer.unavailable_code() or printer.ribbon_problem():
                continue
            rendering = partial(own_label_for, job, printer, medium)
        else:
            outcome = outcomes.waited_for(found.get(job.subject_type, {}), job, printer)
            target = outcome and next((target for target in outcome.targets
                                       if target.printer.pk == printer.pk and not target.reason), None)
            if target is None:
                continue
            rendering = partial(rendered_for, job, outcome, target)
        if not still_waiting(job).update(status=PrintJob.Status.PROCESSING, claimed_by=by, claimed_at=timezone.now(),
                                         agent=agent):
            continue  # another printer took it meanwhile
        if rendering is not None:
            try:
                changes = rendering()
            except PrintError as error:
                changes = None
                end(still_processing(job), PrintJob.Status.FAILED, "not_rendered", detail={"error": str(error)})
            if changes is None:
                continue  # failed: not to be printed
            still_processing(job).update(**changes)
        return PrintJob.objects.select_related("printer", "medium").get(pk=job.pk)
    return None


def own_label_for(job, printer, medium):
    """The fields of a printer's test or calibration label rendered for the labels in it now."""
    layout = get_layout(job.layout_key)
    quality = print_quality(layout, printer, layout.quality or medium.quality)
    rendered = render(layout, [printer], medium, user=job.user, quality=quality)
    payload, pages = build_payload(printer, medium, rendered, job.copies, quality)
    return {"medium": medium.stock, "payload": payload, "pages": pages, "quality": quality,
            "snapshot": [label.snapshot for label in rendered]}


def rendered_for(job, outcome, target):
    """The fields of a job of the print dialog (claimed already) rendered for the target (printer and labels); None
    if it cannot be rendered (the job failed: its subject is gone, or the label does not come out)."""
    try:
        subjects = subjects_of_refs(job.request.get("subjects", []))
    except (LookupError, ObjectDoesNotExist):
        end(still_processing(job), PrintJob.Status.FAILED, "subject_gone")
        return None
    quality = print_quality(outcome.layout, target.printer, job.quality)
    try:
        rendered = render(outcome.layout, subjects, target.medium, user=job.user, quality=quality)
        payload, pages = build_payload(target.printer, target.medium, rendered, job.copies, quality)
    except PrintError as error:
        end(still_processing(job), PrintJob.Status.FAILED, "not_rendered", detail={"error": str(error)})
        return None
    return {"printer": target.printer, "medium": target.medium.stock, "layout_key": outcome.layout.key,
            "payload": payload, "pages": pages, "quality": quality, "label_code": rendered[0].label_code,
            "snapshot": [label.snapshot for label in rendered]}


def reportable(job):
    """The job, if a result may still be recorded for it: while it is being printed, or after its lease ran out
    without a result (the print agent was offline, or could not report it in time): what really happened wins."""
    return PrintJob.objects.filter(pk=job.pk).filter(
        Q(status=PrintJob.Status.PROCESSING) | Q(status=PrintJob.Status.FAILED, code="lease_expired"))


def finish(job, result):
    """Record the result of a job that was being printed; returns the job, reloaded."""
    finished = end(reportable(job), RESULT_STATUS[result.status], result.code, detail=result.detail or {},
                   printer_status=result.printer_status)
    job.printer.remember_status(result.printer_status)
    job.refresh_from_db()
    if job.status in (PrintJob.Status.DONE, PrintJob.Status.SENT):
        if job.subject_type in ("labelid", "asset"):
            label_ids.mark_printed(entry["code"] for entry in job.snapshot if entry.get("code"))
        if finished:  # once, also if a result is reported twice
            change_log.record_print(job, layout_name(job))
    return job


def layout_name(job):
    try:
        return get_layout(job.layout_key).name
    except ValueError:
        return job.layout_key


def jobs_for_agent(agent, busy=(), found=None):
    """A job for each of the agent's active printers but the `busy` ones (by uid or short name), each the oldest
    it can print now (take), now claimed by the agent: each printer prints on its own."""
    expire_stale()
    if not agent.is_active:
        return []
    printers = (agent.printers.filter(is_active=True, transport__in=Printer.VIA_AGENT)
                .exclude(uid__in=busy).exclude(slug__in=busy).select_related("loaded_medium", "loaded_ribbon"))
    found = {} if found is None else found
    return [job for printer in printers if (job := take(printer, agent.name, agent, found))]


def keep_printing(agent, printing):
    """The agent's report of its jobs ({job id: {"paused": bool}}): their lease starts again (they may be paused
    for long, or wait behind another job), paused_at follows the agent, and commands it carried out are
    done. Returns the commands still to send: {job id: command}."""
    now = timezone.now()
    ids = [int(job_id) for job_id in printing if str(job_id).isdigit()]
    jobs = PrintJob.objects.filter(pk__in=ids, agent=agent, status=PrintJob.Status.PROCESSING)
    for job in jobs:
        paused = bool((printing.get(str(job.pk)) or {}).get("paused"))
        changes = {"claimed_at": now}
        if paused != bool(job.paused_at):
            changes["paused_at"] = now if paused else None
        still_processing(job).update(**changes)
        if (job.command, paused) in ((PrintJob.Command.PAUSE, True), (PrintJob.Command.RESUME, False)):
            # Done, unless another command came meanwhile (e.g. abort): that one is still to be sent.
            still_processing(job).filter(command=job.command).update(command="")
    return dict(PrintJob.objects.filter(agent=agent, status=PrintJob.Status.PROCESSING).exclude(command="")
                .values_list("pk", "command"))


def held_printers(agent, held):
    """The agent's report of its held printers (by uid or short name): held_at follows it, and a "go on" asked for
    in the admin is done once the printer is no longer held. Returns the commands to send: {uid: "resume"}."""
    now, commands = timezone.now(), {}
    for printer in agent.printers.all():
        is_held = printer.uid in held or printer.slug in held
        if is_held and printer.held_at is None:
            Printer.objects.filter(pk=printer.pk).update(held_at=now)
        elif not is_held and (printer.held_at or printer.resume_requested):
            Printer.objects.filter(pk=printer.pk).update(held_at=None, resume_requested=False)
        if is_held and printer.resume_requested:
            commands[printer.uid or printer.slug] = PrintJob.Command.RESUME.value
    return commands


def resume_printer(printer):
    """Let a printer held on its print agent go on (admin), whoever held it (on the display, or by pausing a job
    since aborted): the agent gets the command with its next poll. Returns a message, or raises PrintError."""
    printer.refresh_from_db()
    if printer.held_at is None:
        raise PrintError(_("%(printer)s is not held.") % {"printer": printer})
    Printer.objects.filter(pk=printer.pk).update(resume_requested=True)
    return _("%(printer)s goes on with the next poll of its print agent.") % {"printer": printer}


def control(job, command, by="admin"):
    """Pause, go on with or abort a job (admin; by "display": a print agent's display, for a waiting job). A job a print agent is printing gets the command with the agent's
    next poll; a job no printer has taken yet is simply not printed when aborted. Returns a message, or raises
    PrintError."""
    job.refresh_from_db()
    if command == PrintJob.Command.ABORT and job.status == PrintJob.Status.WAITING:
        if end(still_waiting(job), PrintJob.Status.FAILED, "aborted", detail={"by": by}):
            return _("Job %(job)s aborted before it was printed.") % {"job": job.pk}
        job.refresh_from_db()
    if job.status != PrintJob.Status.PROCESSING:
        raise PrintError(_("Job %(job)s is %(status)s.") % {"job": job.pk, "status": job.get_status_display()})
    if job.agent_id is None:
        raise PrintError(_("Job %(job)s is printed by the print worker on the network; it cannot be stopped.")
                         % {"job": job.pk})
    if not still_processing(job).update(command=command):
        raise PrintError(_("Job %(job)s is no longer being printed.") % {"job": job.pk})
    return _("Job %(job)s: the print agent %(agent)s gets the command “%(command)s”.") % {
        "job": job.pk, "agent": job.agent, "command": PrintJob.Command(command).label}


def again(job):
    """A job's labels again, from the agent's display; the new job. A printed one on its printer and labels, as
    they are now (reprint); a test or calibration label as one; one that never got a printer (expired) back into
    the queue. PrintError if it cannot be."""
    if job.layout_key in OWN_LABELS and job.printer_id:
        return print_own_label(job.printer, job.layout_key)
    if job.printer_id and job.medium_id and job.snapshot:
        return reprint(job)
    if job.outcome and job.request.get("subjects"):
        try:
            subjects_of_refs(job.request["subjects"])
        except (LookupError, ObjectDoesNotExist):
            raise PrintError(_("Nothing of job %(job)s can be printed again.") % {"job": job.pk}) from None
        return new_job(wait=settings.PRINT_WAIT_MAX, copies=job.copies, quality=job.quality, printer=job.printer,
                       layout_key=job.layout_key, subject_type=job.subject_type, subject_id=job.subject_id,
                       subject_label=job.subject_label, pages=job.pages, outcome=job.outcome,
                       request={"subjects": job.request["subjects"]})
    raise PrintError(_("Nothing of job %(job)s can be printed again.") % {"job": job.pk})


def extend(job):
    """A waiting job waits PRINT_WAIT_MAX longer (from the agent's display), at most twelve times that from now."""
    now = timezone.now()
    step = timedelta(seconds=settings.PRINT_WAIT_MAX)
    expires_at = min(max(job.expires_at or now, now) + step, now + 12 * step)
    still_waiting(job).update(expires_at=expires_at)
    return expires_at


OFFSET_LIMIT = 999  # dots


def set_offsets(printer, offset_x, offset_y):
    """The printer's calibration (from its agent's display after a calibration label), in dots."""
    for value in (offset_x, offset_y):
        if not isinstance(value, int) or isinstance(value, bool) or abs(value) > OFFSET_LIMIT:
            raise PrintError(_("Offsets are whole numbers of dots between -%(limit)d and %(limit)d.") % {
                "limit": OFFSET_LIMIT})
    Printer.objects.filter(pk=printer.pk).update(offset_x=offset_x, offset_y=offset_y)
    printer.offset_x, printer.offset_y = offset_x, offset_y


def set_ribbon(printer, ribbon):
    """The ribbon now in a Zebra (set on its print agent's display), or None: none. Jobs waiting for its colour
    are taken with the agent's next poll."""
    Printer.objects.filter(pk=printer.pk).update(loaded_ribbon=ribbon)
    printer.loaded_ribbon = ribbon


def set_loaded(printer, stock):
    """The labels (label material) now in a Zebra (set on its print agent's display, or the admin's for a network
    Zebra); jobs waiting for them are taken by it next."""
    if reason := printer.takes(stock):
        raise PrintError(reason)
    Printer.objects.filter(pk=printer.pk).update(loaded_medium=stock)
    printer.loaded_medium = stock
    if printer.transport == Printer.Transport.NETWORK:
        offer_soon()


def rename_printer(printer, name):
    """A printer's name (set on its print agent's display): spaces run together, not empty."""
    name = " ".join(name.split()) if isinstance(name, str) else ""
    limit = Printer._meta.get_field("name").max_length
    if not name:
        raise PrintError(_("Give the printer a name."))
    if len(name) > limit:
        raise PrintError(_("A printer's name has at most %(limit)d characters.") % {"limit": limit})
    Printer.objects.filter(pk=printer.pk).update(name=name)
    printer.name = name


def set_active(printer, active):
    """Activate a printer (the admin's action, or its print agent's display) after checking it as the admin's form
    does, or deactivate it. Returns what is still to be done before it prints, in words ("" if nothing)."""
    if not active:
        Printer.objects.filter(pk=printer.pk).update(is_active=False)
        printer.is_active = False
        return ""
    try:
        printer.clean()
    except ValidationError as error:
        raise PrintError(" ".join(error.messages)) from None
    printer.is_active = True
    printer.save(update_fields=["is_active"])  # nothing else of it: its print agent may report at the same moment
    if not printer.media():
        return no_material_text()
    if printer.language == Printer.Language.ZPL and not printer.loaded_medium_id:
        return (_("Set the labels loaded in it on the print agent's display.")
                if printer.transport == Printer.Transport.AGENT else _("Set the labels loaded in it."))
    return ""


# ---------------------------------------------------------------- label outcomes and jobs that wait

def subject_refs(subjects):
    """How to find the subjects again (a waiting job's request)."""
    refs = []
    for subject in subjects:
        if isinstance(subject, label_urls.ItemAt):
            refs.append({"type": "item", "id": subject.item.pk, "location": getattr(subject.location, "pk", None)})
        elif isinstance(subject, LabelId):
            refs.append({"type": "labelid", "code": subject.code})
        elif isinstance(subject, Asset):
            refs.append({"type": "asset", "id": subject.pk})
        else:
            refs.append({"type": "location", "id": subject.pk})
    return refs


def subjects_of_refs(refs):
    """The subjects again; LookupError if one is gone."""
    subjects = []
    for ref in refs:
        if ref["type"] == "item":
            item = Item.active.filter(pk=ref["id"]).first()
            location = Location.active.filter(pk=ref.get("location")).first() if ref.get("location") else None
            if item is None:
                raise LookupError(ref)
            subjects.append(label_urls.ItemAt(item, location))
        elif ref["type"] == "labelid":
            subjects.append(LabelId.objects.get(code=ref["code"]))
        elif ref["type"] == "asset":
            subjects.append(Asset.objects.select_related("item", "location").get(pk=ref["id"]))
        else:
            subjects.append(Location.active.get(pk=ref["id"]))
    return subjects


def submit_outcome(outcome, *, subject_type, subjects, copies=1, user=None, request_id=None, quality=None,
                   wait=False, batch=None, printer=None):
    """Offer a label outcome (outcomes.py) to the printers: a job that waits until one that has its labels loaded
    and is free takes it (PRINT_WAIT_MAX); printer: only that one. Without wait, only if a printer can print it
    now."""
    if request_id and (job := PrintJob.objects.filter(request_id=request_id).first()):
        return job
    targets = [target for target in outcome.targets if printer is None or target.printer.pk == printer.pk]
    if printer is not None and not targets:
        raise PrintError(_("%(printer)s does not take these labels.") % {"printer": printer})
    if not any(not target.reason for target in targets) and (
            not wait or not (targets or (printer is None and outcome.waits_for_labels))):
        raise PrintError((targets[0].reason if targets else outcome.why_not)
                         or _("No printer can print this label now."))
    return queue_waiting(outcome, subject_type=subject_type, subjects=subjects, copies=copies, user=user,
                         request_id=request_id, quality=quality, batch=batch, printer=printer)


def queue_waiting(outcome, *, subject_type, subjects, copies, user, request_id, quality, batch=None, printer=None):
    if quality and quality not in Quality.values:
        raise PrintError(_("Unknown print quality."))
    quality = quality or outcome.layout.quality or (outcome.targets[0].medium.quality if outcome.targets
                                                    else Quality.STANDARD)
    return new_job(user=user, wait=settings.PRINT_WAIT_MAX, copies=copies, quality=quality, request_id=request_id,
                   printer=printer, layout_key=outcome.layout.key, subject_type=subject_type,
                   subject_id=subject_pk(subjects), subject_label=subject_label(subjects),
                   pages=len(subjects) * copies, outcome=outcome.key, request={"subjects": subject_refs(subjects)},
                   batch=batch)


def waiting_outcomes(kinds, found=None):
    """{subject type: {outcome key: outcome}} for waiting jobs of these kinds, added to `found` (kept for the rest
    of a request: building the outcomes asks every printer what it takes)."""
    from . import outcomes

    found = {} if found is None else found
    for kind in set(kinds) - found.keys():
        found[kind] = {outcome.key: outcome for outcome in outcomes.outcomes(kind)}
    return found


def default_medium(printer):
    """The labels loaded in the printer (a Zebra's set as loaded, Brother: the tape it reported), else the first
    material on hand it takes, or None."""
    loaded = printer.loaded_stock_ids()  # the likeliest first
    media = sorted(printer.media(), key=lambda medium: (loaded.index(medium.pk) if medium.pk in loaded else len(loaded),
                                                        medium.name))
    return media[0] if media else None


OWN_LABELS = ("test", "calibration")


def no_material_text():
    return " ".join((_("It takes no label material on hand."),
                     _("Mark label material as on hand (Label material) or check what the printer takes.")))


def print_own_label(printer, layout_key, user=None):
    """A printer's test or calibration label (the admin, the print agent's display): waiting for that printer,
    rendered when it takes it, on the labels loaded in it then (take)."""
    if layout_key not in OWN_LABELS:
        raise PrintError(_("Unknown layout."))
    if code := printer.unavailable_code():
        raise PrintError(messages.describe(code))
    if default_medium(printer) is None:
        raise PrintError(no_material_text())
    if problem := printer.ribbon_problem():
        raise PrintError(problem)
    return new_job(user=user, printer=printer, layout_key=layout_key, subject_type="printer",
                   subject_id=printer.pk, subject_label=subject_label([printer]))


def job_medium(job):
    """The job's labels on its printer, or None."""
    return Medium(job.printer, job.medium) if job.printer_id and job.medium_id else None


def expected_tape_mm(job):
    """Brother: the tape width the job is for (checked against the loaded tape before printing); else None."""
    return job.medium.tape_mm if job.medium_id and job.printer.language == Printer.Language.PTOUCH else None


def expected_length(job):
    """Zebra: (mm, dpi) of the job's labels, to compare with the label length the printer measured; else None."""
    if job.printer.language != Printer.Language.ZPL or not job.medium_id or not job.medium.height_mm:
        return None
    return [job.medium.height_mm, job.printer.dpi]


def default_target():
    """The default printer and its default medium, for printing from the admin."""
    printer = Printer.objects.filter(is_default=True, is_active=True).first()
    if printer is None:
        raise PrintError(_("No default printer is set up (admin: Label printing → Printers)."))
    medium = default_medium(printer)
    if medium is None:
        raise PrintError(_("The printer %(printer)s takes no label material on hand.") % {"printer": printer})
    return printer, medium


def print_batch(subject_type, subjects, *, outcome_key="", copies=1, user=None, chunk=20):
    """Labels for many subjects of one kind (the admin), printed like the print dialog's overviews: each with the
    label `outcome_key` (a template on labels of one size, outcomes.py) if that template is meant for it, else, without
    one, with the label the dialog preselects for it (its last one, else by the templates' rules). Each label prints on
    a printer that has its labels and can print now, else its job waits for one (submit_outcome). One batch, jobs of at
    most `chunk` labels, so long runs are not taken for stuck jobs. Returns (jobs, the subjects no label is meant
    for)."""
    from . import outcomes

    found = {outcome.key: outcome for kind in selection.KINDS[subject_type]
             for outcome in outcomes.outcomes(kind)}
    chosen = found.get(outcome_key) if outcome_key else None
    if outcome_key and chosen is None:
        raise PrintError(_("This label cannot be printed any more; choose another one."))
    meant = {id(subject) for subject in selection.meant_for(chosen.layout.template, subjects)} if chosen else set()
    groups, skipped = {}, []
    for subject in subjects:
        if chosen is not None:
            outcome = chosen if id(subject) in meant else None
        else:
            ranked = selection.rank(list(found.values()), subject_type, subject)
            outcome = ranked[0].outcome if ranked else None
        if outcome is None:
            skipped.append(subject)
        else:
            groups.setdefault(outcome.key, []).append(subject)
    batch = uuid.uuid4()
    jobs = [submit_outcome(found[key], subject_type=subject_type, subjects=group[start:start + chunk],
                           copies=copies, user=user, wait=True, batch=batch)
            for key, group in groups.items() for start in range(0, len(group), chunk)]
    return jobs, skipped


def outdated_reasons(job):
    """Why labels of a printed job no longer match the inventory: changed codes, names or prices."""
    reasons = []
    entries = [entry for entry in job.snapshot if isinstance(entry, dict)]
    locations = Location.objects.in_bulk([entry["id"] for entry in entries if entry.get("type") == "location"])
    items = Item.objects.select_related("measurement_unit").in_bulk(
        [entry["id"] for entry in entries if entry.get("type") == "item"])
    for entry in entries:
        if entry.get("type") == "location" and (location := locations.get(entry["id"])):
            if location.unique_identifier != entry["code"]:
                reasons.append(_("%(old)s is now %(new)s") % {"old": entry["code"], "new": location.unique_identifier})
        elif entry.get("type") == "item" and (item := items.get(entry["id"])):
            if label_urls.price_text(item) != entry.get("price", ""):
                reasons.append(_("%(name)s: price now %(price)s") % {
                    "name": item.name, "price": label_urls.price_text(item) or _("none")})
            elif item.name != entry.get("name"):
                reasons.append(_("%(old)s is now called %(new)s") % {"old": entry.get("name"), "new": item.name})
    return reasons


def snapshot_refs(snapshot):
    """A printed job's labels (its snapshot, label_urls.*_snapshot) as subject refs (subject_refs)."""
    refs = []
    for entry in snapshot or []:
        kind = entry.get("type")
        if kind == "item":
            refs.append({"type": "item", "id": entry["id"], "location": entry.get("location_id")})
        elif kind == "labelid":
            refs.append({"type": "labelid", "code": entry.get("code")})
        elif kind in ("location", "asset"):
            refs.append({"type": kind, "id": entry["id"]})
    return refs


def subjects_of(job):
    """The current subjects of a printed job's labels, to print them again; those gone are left out."""
    subjects = []
    for ref in snapshot_refs(job.snapshot):
        try:
            subjects.extend(subjects_of_refs([ref]))
        except (LookupError, ObjectDoesNotExist):
            continue
    return subjects


def reprint(job, user=None):
    """The same labels again, as they are now, on the same printer and medium."""
    subjects = subjects_of(job)
    if not subjects or job.medium is None:
        raise PrintError(_("Nothing of job %(job)s can be printed again.") % {"job": job.pk})
    return submit(printer=job.printer, medium=job_medium(job), layout_key=job.layout_key, subject_type=job.subject_type,
                  subjects=subjects, copies=job.copies, user=user, quality=job.quality)


def print_label_ids(lids, user=None, printer=None, medium=None, copies=1, chunk=20):
    """Label ID labels on the default printer (or the given one), with the label ID template its rules put first;
    jobs of at most `chunk` labels, so long batches are not taken for stuck jobs."""
    if printer is None:
        printer, medium = default_target()
    lids = list(lids)
    layout = selection.best_layout("labelid", lids[0], layouts_for("labelid", printer, medium)) if lids else None
    if layout is None:
        raise PrintError(_("No label ID label fits %(medium)s.") % {"medium": medium})
    return [submit(printer=printer, medium=medium, layout_key=layout.key, subject_type="labelid",
                   subjects=lids[start:start + chunk], copies=copies, user=user)
            for start in range(0, len(lids), chunk)]
