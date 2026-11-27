"""
Label layouts: what goes on a label of a subject (location, item, the printer itself for a test).

Every label is a label template (inventory's LocationLabelTemplate), drawn from its description as a 1-bit image
for the printer (layouts/designs.py, label_printing.design). Only the admin's test labels for printers are drawn
in code (test_label.py).
"""
from dataclasses import dataclass, field

from PIL import Image

from .. import drivers


@dataclass
class Canvas:
    """The printable area in dots; width None is tape, where the layout chooses the length.

    squeeze 2 (Brother high resolution): everything is drawn at twice the resolution and the image is then
    squeezed to half its height (render.squeeze), keeping twice the dots along the tape. Layouts keep QR
    codes intact by placing them at multiples of squeeze (render.align)."""
    dpi: int
    height: int
    width: int | None = None
    squeeze: int = 1

    def dots(self, mm):
        return drivers.mm_to_dots(mm, self.dpi)

    @classmethod
    def for_medium(cls, medium, quality="standard"):
        printer = medium.printer
        if medium.is_tape:
            squeeze = 2 if quality == "high" else 1
            height = drivers.ptouch_print_pins(printer.model, medium.ptouch_tape) * squeeze
            dpi = printer.dpi * squeeze
            length = drivers.mm_to_dots(medium.height_mm, dpi) if medium.height_mm else None
            return cls(dpi, height, length, squeeze)
        return cls(printer.dpi, drivers.mm_to_dots(medium.height_mm, printer.dpi),
                   drivers.mm_to_dots(medium.width_mm, printer.dpi))


@dataclass
class Rendered:
    """One subject's label: its image, and what is on it; more: the labels a list goes on on (design/layout.py)."""
    image: Image.Image | None = None
    snapshot: dict = field(default_factory=dict)
    label_code: str = ""
    more: list = field(default_factory=list)

    @property
    def images(self):
        return [self.image, *self.more]


class LabelTooSmall(ValueError):
    """The content does not fit the label (e.g. no readable QR code)."""


class NotRendered(ValueError):
    """A label template cannot be drawn (a mistake in its description)."""


class Layout:
    key = ""
    name = ""
    subject_type = ""
    # Drawn pixel-exact for the printer's standard resolution: printed in high quality as standard.
    fixed_resolution = False
    # Its print quality (label templates set it); None: the medium's.
    quality = None

    def supports(self, printer, medium):
        return True

    def render(self, subject, canvas, medium, *, preview=False, user=None):
        """The label for `subject`; a preview must not change anything (e.g. hand out label IDs)."""
        raise NotImplementedError

    def __str__(self):
        return str(self.name)


def layouts_for(subject_type, printer, medium):
    """The layouts for subjects of this type on this printer and medium, label templates first."""
    layouts = list(template_layouts(subject_type, printer, medium))
    layouts += [layout for layout in OWN_LABELS.values()
                if layout.subject_type == subject_type and layout.supports(printer, medium)]
    return layouts


def get_layout(key):
    if key.startswith("design:"):
        return template_layout(key)
    try:
        return OWN_LABELS[key]
    except KeyError:
        raise ValueError(f"unknown layout {key!r}") from None


from .designs import template_layout, template_layouts  # noqa: E402
from .test_label import CalibrationLabel, TestLabel  # noqa: E402

# A printer's own labels, by key; all other labels are drawn from label templates (designs.py).
OWN_LABELS = {layout.key: layout for layout in (TestLabel(), CalibrationLabel())}
