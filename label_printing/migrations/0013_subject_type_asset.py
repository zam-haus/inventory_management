"""Unique items are called assets (inventory 0058): print jobs and the labels chosen last name them so, also in a
job's subjects and labels (request, snapshot)."""
from django.db import migrations


def rename(apps, old, new):
    PrintJob = apps.get_model("label_printing", "PrintJob")
    LastLabel = apps.get_model("label_printing", "LastLabel")
    LastLabel.objects.filter(subject_type=old).update(subject_type=new)
    for job in PrintJob.objects.all().only("subject_type", "request", "snapshot"):
        request = job.request if isinstance(job.request, dict) else {}
        subjects = [{**ref, "type": new} if isinstance(ref, dict) and ref.get("type") == old else ref
                    for ref in request.get("subjects", [])]
        snapshot = [{**label, "type": new} if isinstance(label, dict) and label.get("type") == old else label
                    for label in job.snapshot or []]
        changed = {"subject_type": new} if job.subject_type == old else {}
        if subjects != request.get("subjects", []):
            changed["request"] = {**request, "subjects": subjects}
        if snapshot != (job.snapshot or []):
            changed["snapshot"] = snapshot
        if changed:
            PrintJob.objects.filter(pk=job.pk).update(**changed)


class Migration(migrations.Migration):

    dependencies = [
        ("label_printing", "0012_network_printer_via_agent"),
    ]

    operations = [
        migrations.RunPython(lambda apps, schema_editor: rename(apps, "uniqueitem", "asset"),
                             lambda apps, schema_editor: rename(apps, "asset", "uniqueitem")),
    ]
