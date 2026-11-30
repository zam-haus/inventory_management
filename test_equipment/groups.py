"""Test groups (docs/test-equipment.md, Test groups): several assets tested together in one test, e.g. a desk with
its power strips, monitor and cables, tested as one device of protection class I as agreed with the electrician.

A group is nothing but its code, never stored: `TG<count>.<ZAMid>.<ZAMid>…`, the members' label IDs sorted, built on
the phone page (views.GroupView) and scanned at the test device as the identification of the device under test. The
import reads the members back from it (services._settle_group).

- `.` separates: it is the same key on German, US, Swiss and UK keyboards, so a scanner with another layout does not
  garble it; the rest is letters and digits (Z/Y swapped by a layout is a look-alike of the label IDs anyway). All
  of it stays in the QR code's alphanumeric mode.
- The count makes a code cut off by the test device detectable: it never names a smaller group by mistake.
- Sorted, the same members always give the same code, so the test device finds its row again next time.
"""
import io
import re
from dataclasses import dataclass, field

import segno
from django.utils.translation import gettext as _

from inventory.label_ids import core

PREFIX = "TG"
SEPARATOR = "."
MIN_MEMBERS = 2
MAX_MEMBERS = 20  # a sanity limit of the page; the test device may keep fewer characters (docs)

# The start of a group code: TG, the count, a separator. Separators between the IDs may be any of these, or none.
_START = re.compile(rf"^\s*{PREFIX}\s*(\d{{1,2}})\s*[.\-_+:\s]\s*(.*?)\s*$", re.IGNORECASE | re.DOTALL)
_SEPARATORS = re.compile(r"[.\-_+:\s]+")


@dataclass
class Group:
    """A group code as read: the members' canonical label IDs (sorted) and, if it cannot be used, why not."""
    code: str  # canonical, as format() writes it; as read if it is broken
    codes: list = field(default_factory=list)
    problem: str = ""


def format(codes):
    """The group code of these label IDs (canonical, any order, duplicates once)."""
    codes = sorted(set(codes))
    return f"{PREFIX}{len(codes)}{SEPARATOR}" + SEPARATOR.join(codes)


def display_parts(code):
    """For people: ["TG3", "ABC-123", "DEF-456", "K7R-4XD"] (shown with · between them)."""
    group = parse(code)
    if group is None or group.problem:
        return [code]
    return [f"{PREFIX}{len(group.codes)}", *(core.display(lid) for lid in group.codes)]


def display(code):
    """For people: TG3 · ABC-123 · DEF-456 · K7R-4XD."""
    return " · ".join(display_parts(code))


def parse(ident):
    """The Group an identification names, or None if it is not a group code (a single label ID, a URL, …)."""
    match = _START.match(ident or "")
    if match is None:
        return None
    try:  # a single label ID that starts like a group code, written with its dash: TG3-4XD
        core.normalize(ident)
        return None
    except core.InvalidLabelId:
        pass
    count, rest = int(match[1]), _SEPARATORS.sub("", match[2]).upper()
    raw = (ident or "").strip()
    if count < MIN_MEMBERS:
        return Group(raw, problem=_("A test group has at least %(min)s parts; this code says %(count)s.") % {
            "min": MIN_MEMBERS, "count": count})
    chunks = [rest[start:start + core.ID_LEN] for start in range(0, len(rest), core.ID_LEN)]
    codes = []
    for chunk in chunks:
        try:
            codes.append(core.normalize(chunk))
        except core.InvalidLabelId:
            break
    if len(rest) > count * core.ID_LEN:
        return Group(raw, codes=codes, problem=_("The test group code is longer than its %(count)s parts.") % {
            "count": count})
    if len(rest) == count * core.ID_LEN and len(codes) < count:
        return Group(raw, codes=codes, problem=_(
            "Part %(number)s of the test group code is not a valid label ID (“%(chunk)s”): scan the whole code from "
            "the test group page again.") % {"number": len(codes) + 1, "chunk": chunks[len(codes)]})
    if len(codes) != count or len(chunks) != count:
        return Group(raw, codes=codes, problem=_(
            "The test device kept only part of the test group code: %(read)s of %(count)s parts are readable. Scan "
            "the whole code from the test group page, or test the parts again.") % {
                "read": len(codes), "count": count})
    if len(set(codes)) != count:
        return Group(raw, codes=sorted(set(codes)), problem=_("The test group code names a part twice."))
    return Group(format(codes), codes=sorted(codes))


def qr_svg(code):
    """The group code as a QR code (SVG, alphanumeric mode, without a size: as wide as its box) for the scanner of the
    test device."""
    qr = segno.make(code, error="m", micro=False)
    out = io.BytesIO()
    qr.save(out, kind="svg", scale=1, border=4, xmldecl=False, svgns=True, omitsize=True)
    return out.getvalue().decode()
