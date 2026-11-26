"""Every ZAMid on things is yellow (docs/label-printing.md, the colour rule of the label material): the templates for
label IDs and unique items (ZAMid, ZAMid with owner, cable labels) without a background colour of their own print on yellow
labels only, and those for a label size no yellow label stock comes in (57 × 32, 60 × 30, 70 × 32 mm) are
deactivated. Backwards: any colour again, those deactivated active again."""
from django.db import migrations

ZAMID_KINDS = ("labelid", "uniqueitem", "asset")  # unique items: "asset" once renamed (inventory 0058)
YELLOW = "gelb"
SIZE_TOLERANCE_MM, LARGER_MM = 1, 2.5  # layouts.designs: Zebra labels as large or a little larger take a template


def takes(label, template):
    if label is None or template is None:
        return False
    return abs(template - label) <= SIZE_TOLERANCE_MM or template < label <= template + LARGER_MM


def fits(template, stock):
    """Whether labels of the stock are of the template's size (layouts.designs.size_fits): tape as wide as the
    template is high (endless: any length), Zebra labels of its size."""
    if template.label_height is None:
        return False
    if stock.tape_mm is not None:
        width = 3.5 if stock.tape_mm == 4 else stock.tape_mm
        return template.label_height in (stock.tape_mm, width) and (
            stock.height_mm is None or (template.label_width is not None
                                        and abs(template.label_width - stock.height_mm) <= SIZE_TOLERANCE_MM))
    return takes(stock.width_mm, template.label_width) and takes(stock.height_mm, template.label_height)


def forwards(apps, schema_editor):
    Template = apps.get_model("inventory", "LocationLabelTemplate")
    Stock = apps.get_model("label_printing", "LabelStock")
    yellow = list(Stock.objects.filter(background_color__iexact=YELLOW))
    for template in Template.objects.filter(subject_type__in=ZAMID_KINDS, background_color="", label_stock=None):
        template.background_color = YELLOW
        if template.is_active and not any(fits(template, stock) for stock in yellow):
            template.is_active = False
        template.save(update_fields=["background_color", "is_active"])


def backwards(apps, schema_editor):
    Template = apps.get_model("inventory", "LocationLabelTemplate")
    Stock = apps.get_model("label_printing", "LabelStock")
    yellow = list(Stock.objects.filter(background_color__iexact=YELLOW))
    for template in Template.objects.filter(subject_type__in=ZAMID_KINDS, background_color=YELLOW, label_stock=None):
        template.background_color = ""
        if not template.is_active and not any(fits(template, stock) for stock in yellow):
            template.is_active = True
        template.save(update_fields=["background_color", "is_active"])


class Migration(migrations.Migration):

    dependencies = [
        ("label_printing", "0012_network_printer_via_agent"),
        ("inventory", "0057_split_compartments_and_drawers"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
