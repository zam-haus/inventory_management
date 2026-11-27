"""What a print agent's display shows besides its jobs (touch.py, by the polls of api.py): its printers with what is
loaded and on hand, the labels waiting for one of them to be loaded, the jobs offered to it and those it finished,
and a job's preview."""
from django.core.exceptions import ObjectDoesNotExist
from django.db.models import Q
from django.utils import timezone

from .layouts import get_layout
from .models import LabelStock, PrintJob, Printer, Ribbon, ribbon_problem, suitable_ribbon
from .services import (OWN_LABELS, default_medium, job_medium, layout_name, subjects_of, subjects_of_refs,
                       waiting_outcomes)


def material_waits(agent, found=None):
    """Labels waiting for one of the agent's printers that is online, but has other labels loaded (or none left):
    [{"printer": uid, "printers": uids, "medium": pk, "material", "reason", "jobs"}], one entry per printer and
    labels, for its display; labels no printer has, loaded or on hand: for the first of them that takes such
    labels (as offered_jobs). printers: that one and, for a Brother, the other Brothers that would do (it reports
    its tape: put into any, they are printed). found: the outcomes jobs_for_agent worked out in the same request
    (waiting_outcomes)."""
    from . import outcomes

    waiting = list(PrintJob.objects.filter(status=PrintJob.Status.WAITING, payload__isnull=True)
                   .order_by("created_at")[:50])
    if not waiting:
        return []
    found = waiting_outcomes({job.subject_type for job in waiting}, found)
    entries, taking, printers = {}, {}, None
    for job in waiting:
        outcome = outcomes.waited_for(found[job.subject_type], job)
        if outcome is None:
            continue
        targets = [target for target in outcome.targets if job.printer_id in (None, target.printer.pk)]
        if any(not target.reason for target in targets):
            continue  # a printer can print it now
        here = [(target.printer, target.medium, short_name(target.medium.stock)) for target in targets
                if target.printer.agent_id == agent.pk and target.missing == "material"]
        if not here and not outcome.targets and not job.printer_id:  # labels no printer has
            printers = active_printers_of(agent) if printers is None else printers
            here = [(printer, medium, labels_to_put_in(outcome.layout, medium))
                    for printer, medium in printers_taking(outcome.layout, printers, taking)
                    if outcomes.unavailable(printer, medium)[1] == "material"]  # online, without these labels
        if not here:
            continue
        printer, medium, material = here[0]
        key = (printer.pk, material)
        if key not in entries:
            stock = medium.stock
            loaded = loaded_stock(printer)
            change = loaded is None or loaded.pk != stock.pk  # else only the ribbon
            problem = ribbon_problem(stock, printer.loaded_ribbon)
            ribbon = suitable_ribbon(stock, printer) if problem else None
            brothers = [other for other, _medium, _material in here
                        if printer.language == other.language == Printer.Language.PTOUCH]
            entries[key] = {
                "printer": printer.uid or printer.slug, "printers": with_alternatives(printer, brothers),
                "medium": stock.pk if change else None,
                "material": material if change else "",
                "loaded": short_name(loaded) if change and loaded else "",
                # these labels with the ribbon in the printer now: which to take out, which to put in
                "ribbon_problem": str(problem), "ribbon_out": str(printer.loaded_ribbon) if problem else "",
                "ribbon_in": str(ribbon) if ribbon else (stock.get_ribbon_display() if problem else ""),
                "jobs": 0}
        entries[key]["jobs"] += 1
    return list(entries.values())


def labels_to_put_in(layout, medium):
    """What to put into the printer for a layout waiting for labels no printer has: the labels' article number or
    name; a Brother, for a template that does not name its label stock: its labels in words ("18-mm-Band"), as
    the tape it gets (of any colour the template allows) is reported by the printer."""
    from . import outcomes

    template = getattr(layout, "template", None)
    if template is not None and not template.label_stock_id and medium.printer.language == Printer.Language.PTOUCH:
        return outcomes.labels_text(template)
    return short_name(medium.stock)


def short_name(stock):
    """Label material as people at a printer know it: its article number (TZe-231), else its name (57 × 32)."""
    return stock.code or stock.name or str(stock)


def loaded_stock(printer):
    """The label material in a printer now (a Zebra's set as loaded, Brother: of the tape it reported), or None."""
    ids = printer.loaded_stock_ids()
    return LabelStock.objects.filter(pk=ids[0]).first() if ids else None  # the likeliest


def agent_printers(agent):
    """What the agent needs to know of its printers: name, whether active, how to check them; for a network printer
    via the agent its host and port (Brother: model and resolution; a Zebra tells them itself); a Zebra's media and
    ribbons and which are loaded (to set them on the agent's display), and whether the ribbon suits the labels."""
    answer = {}
    materials = list(LabelStock.Ribbon.values)  # wax, wax/resin, resin
    ribbons = [{"id": ribbon.pk, "name": str(ribbon)} for ribbon in sorted(
        Ribbon.objects.all(), key=lambda ribbon: (ribbon.color != "schwarz", ribbon.color, ribbon.width_mm,
                                                  materials.index(ribbon.material)))]
    for printer in agent.printers.select_related("loaded_medium", "loaded_ribbon"):
        entry = {"name": printer.name, "active": printer.is_active, "language": printer.language,
                 "check_status": printer.reports_status, "offset_x": printer.offset_x, "offset_y": printer.offset_y}
        if printer.transport == Printer.Transport.AGENT_NETWORK:  # the agent prints on it over the network
            entry["network"] = {"host": printer.host, "port": printer.port, "model": printer.model,
                                **({"dpi": printer.dpi} if printer.language == Printer.Language.PTOUCH else {})}
        elif printer.transport != Printer.Transport.AGENT:
            continue  # a printer of the agent's once, now reached by the server
        if printer.language == Printer.Language.PTOUCH:  # the tape it reported, by article number (TZe-231)
            ids = printer.loaded_stock_ids()  # the likeliest first
            stocks = sorted(LabelStock.objects.filter(pk__in=ids), key=lambda stock: ids.index(stock.pk))
            entry["tapes"] = list(dict.fromkeys(stock.code or stock.name for stock in stocks))
        if printer.language == Printer.Language.ZPL:
            # each with whether the ribbon in it now would have to be changed for them
            entry["media"] = [{"id": medium.pk, "name": medium.name,
                               "ribbon_change": bool(ribbon_problem(medium.stock, printer.loaded_ribbon))}
                              for medium in sorted(printer.media(), key=lambda medium: medium.name)]
            entry["thermal_transfer"] = printer.thermal_transfer
            entry["loaded"] = printer.loaded_medium_id
            entry["ribbons"] = ribbons
            entry["ribbon"] = printer.loaded_ribbon_id
            entry["ribbon_problem"] = str(printer.ribbon_problem())
        answer[printer.uid or printer.slug] = entry
    return answer


def offered_jobs(agent, found=None, limit=30):
    """The waiting jobs one of the agent's printers could print, given the right labels (those for one of its
    printers, and those of the print dialog whose labels one of them takes; labels no printer has, loaded or on
    hand: the first of them that takes such labels at all), for its display to show, extend and cancel:
    [{"id", "subject", "label", "printer", "printers", "material", "expires_in"}], the oldest first; printers:
    all of the agent's printers that would do (the first is printer); material: what to put in for it ("" if
    any will do)."""
    from . import outcomes

    printers = {printer.pk: printer for printer in active_printers_of(agent)}
    if not printers:
        return []
    waiting = list(PrintJob.objects.filter(status=PrintJob.Status.WAITING).filter(
        Q(printer__isnull=True) | Q(printer__in=list(printers))).order_by("ready_at", "pk")[:200])
    found = waiting_outcomes({job.subject_type for job in waiting if not job.printer_id}, found)
    now, entries, taking = timezone.now(), [], {}
    for job in waiting:
        if job.printer_id:
            printer, label = printers[job.printer_id], layout_name(job)
            material, others = (short_name(job.medium) if job.medium_id else ""), []
        else:
            outcome = outcomes.waited_for(found.get(job.subject_type, {}), job)
            if outcome is None:
                continue
            here = [(target.printer, short_name(target.medium.stock)) for target in outcome.targets
                    if target.printer.pk in printers]
            if not outcome.targets:  # waits for labels no printer has
                here = [(printer, labels_to_put_in(outcome.layout, medium))
                        for printer, medium in printers_taking(outcome.layout, list(printers.values()), taking)]
            if not here:
                continue
            (printer, material), others = here[0], [other for other, _material in here]
            label = f"{outcome.name} ({outcome.size})"
        entries.append({"id": job.pk, "subject": job.subject_label, "label": str(label),
                        "printer": printer.uid or printer.slug, "printers": with_alternatives(printer, others),
                        "material": str(material),
                        "expires_in": max(0, int((job.expires_at - now).total_seconds())) if job.expires_at else None})
        if len(entries) >= limit:
            break
    return entries


def active_printers_of(agent):
    """The agent's active printers, those that reported a status first (connected to it at some time)."""
    return sorted(agent.printers.filter(is_active=True), key=lambda printer: (
        not printer.last_status, not printer.is_default, printer.name, printer.pk))


def printers_taking(layout, printers, taking):
    """[(printer, labels)]: each of the printers that takes labels the layout prints on, on hand or not, with the
    likeliest such labels (likely_media); taking: the answers so far, by layout key."""
    if layout.key not in taking:
        taking[layout.key] = [(printer, medium) for printer in printers for medium in [next(
            (medium for medium in likely_media(printer) if layout.supports(printer, medium)), None)] if medium]
    return taking[layout.key]


def likely_media(printer):
    """All labels the printer takes, the likeliest to be put in first: loaded, on hand, standard tape, white."""
    loaded = printer.loaded_stock_ids()
    return sorted(printer.media(in_stock=False), key=lambda medium: (
        loaded.index(medium.pk) if medium.pk in loaded else len(loaded), not medium.stock.in_stock,
        not medium.stock.description.startswith("Standard"), medium.stock.background_color not in ("", "weiß"),
        medium.pk))


def with_alternatives(printer, others):
    """The uids of the printer and of the others that would do as well, each once; of those, only printers that
    reported a status (connected to their agent at some time)."""
    uids = [printer.uid or printer.slug]
    for other in others:
        uid = other.uid or other.slug
        if uid not in uids and other.last_status:
            uids.append(uid)
    return uids


RECENT_JOBS = 25
def layouts():
    """get_layout for one answer: each layout (a label template's costs a query) looked up once; None if unknown."""
    found = {}

    def layout_of(key):
        if key not in found:
            try:
                found[key] = get_layout(key)
            except ValueError:
                found[key] = None
        return found[key]
    return layout_of


def concerns(agent, job, printers=None, taking=None, layout_of=None):
    """Whether a job is one for the agent's display: for one of its printers, or, without a printer, for labels
    one of its active printers takes (on hand or not)."""
    if job.printer_id:
        return job.printer.agent_id == agent.pk
    layout = (layout_of or layouts())(job.layout_key)
    if layout is None:
        return False
    printers = active_printers_of(agent) if printers is None else printers
    return bool(printers_taking(layout, printers, {} if taking is None else taking))


def job_entry(job, now=None, layout_of=None):
    """A job for the agent's display: {"id", "subject", "label", "printer", "material", "status", "message", "copies",
    "age" (seconds since it finished, or None)}."""
    now = now or timezone.now()
    layout = layout_of(job.layout_key) if layout_of else None
    name = layout.name if layout is not None else layout_name(job)
    return {"id": job.pk, "subject": job.subject_label, "label": str(name),
            "printer": (job.printer.uid or job.printer.slug) if job.printer_id else "",
            "material": short_name(job.medium) if job.medium_id else "", "status": job.status,
            "message": str(job.message), "copies": job.copies,
            "age": max(0, int((now - job.finished_at).total_seconds())) if job.finished_at else None}


def recent_jobs(agent, limit=RECENT_JOBS):
    """The agent's last finished jobs (printed, failed, expired), the newest first (job_entry each): those of its
    printers, and those without a printer for labels one of them takes."""
    printers, taking, now, layout_of = active_printers_of(agent), {}, timezone.now(), layouts()
    jobs = (PrintJob.objects.filter(status__in=PrintJob.FINISHED).filter(Q(printer__agent=agent) | Q(printer__isnull=True))
            .select_related("printer", "medium").order_by("-finished_at", "-pk")[:4 * limit])
    return [job_entry(job, now, layout_of) for job in jobs if concerns(agent, job, printers, taking, layout_of)][:limit]


def preview_target(agent, job):
    """(layout, subjects, labels) to show a job's labels with, as they would print now: on its printer and
    labels, else on labels one of the agent's printers takes; None if they cannot be shown (subjects gone)."""
    try:
        layout = get_layout(job.layout_key)
    except ValueError:
        return None
    if job.layout_key in OWN_LABELS:
        subjects = [job.printer] if job.printer_id else []
    elif job.snapshot:
        subjects = subjects_of(job)
    else:
        try:
            subjects = subjects_of_refs(job.request.get("subjects", []))
        except (LookupError, ObjectDoesNotExist):
            subjects = []
    medium = job_medium(job) or (default_medium(job.printer) if job.printer_id else None)
    if medium is None:
        taken = printers_taking(layout, active_printers_of(agent), {})
        medium = taken[0][1] if taken else None
    if not subjects or medium is None:
        return None
    return layout, subjects, medium


def offered_to(agent, job):
    """Whether a waiting job is one the agent's display may extend or cancel (offered_jobs)."""
    return job.status == PrintJob.Status.WAITING and any(entry["id"] == job.pk for entry in offered_jobs(agent, limit=200))
