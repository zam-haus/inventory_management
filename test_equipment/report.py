"""The text an imported result gets in the logbook (Markdown, in the site's language), from its neutral data
(adapters.base.Result.as_data); and the mail about results that need someone."""
from django.conf import settings
from django.core.mail import send_mail
from django.urls import reverse
from django.utils import translation
from django.utils.translation import gettext as _

MARKS = {True: "✓", False: "✗", None: "?"}


def _measurement(measurement):
    text = f"{measurement['name']} {measurement['display']}".strip()
    return f"{text} ({measurement['limit']})" if measurement.get("limit") else text


def protocol(data, file_name="", run=None, chosen=None):
    """The logbook text of a result: the test device, the procedure, each step with what it measured and the limit,
    the visual inspection as a checklist, the remark, and where it was imported from. `chosen`: the result someone
    chose when settling it, where the test device did not say clearly."""
    with translation.override(settings.LANGUAGE_CODE):
        lines = []
        device = data.get("device_model") or ""
        details = ", ".join(filter(None, (
            _("SN %(serial)s") % {"serial": data["device_serial"]} if data.get("device_serial") else "",
            _("software %(version)s") % {"version": data["software"]} if data.get("software") else "")))
        if device or details:
            lines.append(f"**{device or _('Test device')}**" + (f" ({details})" if details else ""))
        about = ", ".join(filter(None, (
            _("procedure “%(name)s”") % {"name": data["procedure"]} if data.get("procedure") else "",
            _("protection class %(class)s") % {"class": data["protection_class"]} if data.get("protection_class") else "",
            data.get("test_type") or "",
            data.get("standard") or "")))
        if about:
            lines.append(about[0].upper() + about[1:])
        verdict = {True: _("Passed according to the test device."), False: _("Failed according to the test device."),
                   None: _("The test device does not say clearly whether it passed.")}[data.get("passed")]
        lines.append(verdict)
        if chosen is not None:
            lines.append(_("Chosen when importing: %(result)s.") % {
                "result": _("passed") if chosen else _("defect found")})
        steps = data.get("steps") or []
        if steps:
            lines.append("")
            for step in steps:
                measured = ", ".join(_measurement(measurement) for measurement in step.get("measurements", []))
                lines.append(f"- {MARKS[step.get('passed')]} **{step['name']}**" + (f": {measured}" if measured else ""))
        checks = data.get("checks") or []
        if checks or data.get("checks_passed") is not None:
            lines.append("")
            visual = {True: _("in order"), False: _("not in order"), None: _("unclear")}[data.get("checks_passed")]
            lines.append(f"**{_('Visual inspection')}**: {visual}")
            for check in checks:
                box = {True: "[x]", False: "[ ]", None: "[ ]"}[check.get("passed")]
                suffix = "" if check.get("passed") else f" ({_('not in order') if check.get('passed') is False else _('answer unclear')})"
                lines.append(f"- {box} {check['question']}{suffix}")
        if data.get("remark"):
            lines.extend(["", f"**{_('Remark')}**: {data['remark']}"])
        if file_name or run is not None:
            lines.extend(["", "_" + _("Imported from “%(file)s” (test device import #%(run)s).") % {
                "file": file_name, "run": run.pk if run is not None else "–"} + "_"])
        return "\n".join(lines)


def recipients():
    return [address.strip() for address in (settings.TEST_EQUIPMENT_REPORT_EMAIL or "").split(",") if address.strip()]


def mail_open_results(run, results):
    """Tells TEST_EQUIPMENT_REPORT_EMAIL about results of an automatic fetch that need someone (no asset found, or
    to be checked), with a link to them; never who tested."""
    addresses = recipients()
    if not results or not addresses:
        return
    with translation.override(settings.LANGUAGE_CODE):
        url = settings.DEFAULT_URL.rstrip("/") + reverse("test_equipment:run", args=[run.pk])
        subject = _("%(count)d test results from %(device)s need someone") % {"count": len(results),
                                                                           "device": run.device}
        lines = [_("These results could not go into a logbook by themselves:"), ""]
        for result in results:
            lines.append(f"- {result.occurred_at:%Y-%m-%d %H:%M} {result.ident or '—'}"
                         f"{' (' + result.description + ')' if result.description else ''}: {result.problem}")
        lines.extend(["", _("Settle them here: %(url)s") % {"url": url}])
        body = "\n".join(lines)
    for address in addresses:
        send_mail(subject, body, None, [address], fail_silently=True)
