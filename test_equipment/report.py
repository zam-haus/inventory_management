"""The text an imported result gets in the logbook (Markdown, in the site's language), from its neutral data
(adapters.base.Result.as_data)."""
from django.conf import settings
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
