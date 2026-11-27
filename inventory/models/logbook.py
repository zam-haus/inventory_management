"""
The logbook of an asset (docs/logbook.md): what people enter by hand: inspections or maintenance, inspection
duties, failures, repairs and notes. Only kinds that need their own data, logic or display are kinds; what was
inspected or maintained is the topic, what happened the text.

Inspections, maintenance and inspection duties form one chain per topic (e.g. "DGUV V3"): the latest entry
says when the next one is due. Any other entry can ask to be followed up once; a later entry that refers to
it settles the follow-up. The website only adds entries; the admin can delete them, which the change log
records. Status, due dates and who is responsible are worked out in inventory/logbook.py.
"""
import datetime

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models, transaction
from django.db.models.functions import Lower
from django.db.models.signals import pre_delete
from django.dispatch import receiver
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _, ngettext

from .item import Document


# The units an interval is entered in, as days (the interval is kept in days): years, months, weeks, days.
INTERVAL_UNITS = (365, 30, 7, 1)


def split_interval(days):
    """(count, unit in days) in the largest unit that fits evenly, e.g. 730 → (2, 365), 90 → (3, 30)."""
    unit = next(unit for unit in INTERVAL_UNITS if days % unit == 0)
    return days // unit, unit


def interval_text(days):
    """'every 2 years', 'every month', 'every 10 days', …"""
    count, unit = split_interval(days)
    texts = {365: ngettext("every year", "every %(count)d years", count),
             30: ngettext("every month", "every %(count)d months", count),
             7: ngettext("every week", "every %(count)d weeks", count),
             1: ngettext("every day", "every %(count)d days", count)}
    return texts[unit] % {"count": count}


def normalize_topic(topic):
    return " ".join((topic or "").split())


class LogbookEntry(models.Model):
    class Kind(models.TextChoices):
        INSPECTION = "inspection", _("Inspection or maintenance")
        OBLIGATION = "obligation", _("Inspection duty")
        FAILURE = "failure", _("Failure")
        REPAIR = "repair", _("Repair")
        NOTE = "note", _("Note")

    class Result(models.TextChoices):
        OK = "ok", _("OK")
        DEFECT = "defect", _("Defect found")

    # Optional; without one is the lowest, there is no explicit low priority.
    class Priority(models.IntegerChoices):
        MEDIUM = 1, _("Yellow (medium)")
        HIGH = 2, _("Red (high)")

    # Kinds that belong to the chain of a topic; an inspection or maintenance has a result.
    DUTY_KINDS = (Kind.INSPECTION, Kind.OBLIGATION)
    CHECK_KINDS = (Kind.INSPECTION,)
    # Kinds that need inventory.record_inspection.
    INSPECTION_KINDS = DUTY_KINDS

    asset = models.ForeignKey(
        "Asset", on_delete=models.PROTECT, related_name="logbook", verbose_name=_("asset"),
    )
    kind = models.CharField(_("kind"), max_length=12, choices=Kind.choices)
    occurred_on = models.DateField(_("date"), default=timezone.localdate)
    text = models.TextField(_("text"), blank=True)
    # The chain of inspections, maintenance and inspection duties.
    topic = models.CharField(
        _("topic"), max_length=100, blank=True,
        help_text=_("What is inspected or maintained, e.g. “DGUV V3” or “chain lubrication”; "
                    "entries with the same topic continue each other."),
    )
    result = models.CharField(_("result"), max_length=8, choices=Result.choices, blank=True)
    # In days; entered in days, weeks (7), months (30) or years (365): forms.IntervalField.
    interval_days = models.PositiveIntegerField(
        _("interval"), null=True, blank=True, validators=[MinValueValidator(1)],
        help_text=_("The next one is due this long after. Empty: irregularly, none is due."),
    )
    next_due = models.DateField(
        _("next due"), null=True, blank=True,
        help_text=_("Calculated from the interval if empty."),
    )
    priority = models.PositiveSmallIntegerField(
        _("priority"), choices=Priority.choices, null=True, blank=True,
        help_text=_("Red: anything that concerns the safety of people. At least yellow: anything that protects "
                    "the machine. No priority is the lowest."),
    )
    # Following up other entries, once.
    follow_up_on = models.DateField(
        _("follow up on"), null=True, blank=True,
        help_text=_("Shows up again on this day until a later entry settles it."),
    )
    follow_up_of = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="follow_ups",
        verbose_name=_("settles the follow-up of"),
    )
    # Who did it: an account (its name is kept, see below) or a name, e.g. of an outside company. Shown only with
    # inventory.view_changelog_actor. When the account is deleted, the name stays only on inspection entries.
    performed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name=_("by (account)"),
    )
    performed_by_name = models.CharField(_("by"), max_length=200, blank=True)
    created_at = models.DateTimeField(_("entered"), default=timezone.now)
    # When the responsible people were told about the entry (immediately or in the digest).
    notified_at = models.DateTimeField(_("notified"), null=True, blank=True, editable=False)

    class Meta:
        verbose_name = _("logbook entry")
        verbose_name_plural = _("logbook entries")
        ordering = ("-occurred_on", "-created_at", "-pk")
        # Append-only on the website; the admin can delete.
        default_permissions = ("add", "view", "delete")
        permissions = [
            ("record_inspection", _("Can enter inspections, maintenance and inspection duties in the logbook")),
            ("view_logbooks", _("Can see the logbooks of all assets: what is to be done and what happened")),
        ]
        indexes = [models.Index(fields=["asset", "-occurred_on"], name="logbook_asset_idx")]

    def __str__(self):
        label = self.get_kind_display()
        return f"{label}: {self.topic}" if self.topic else str(label)

    @property
    def interval_display(self):
        return interval_text(self.interval_days) if self.interval_days else ""

    @property
    def is_duty(self):
        return self.kind in self.DUTY_KINDS

    @property
    def is_check(self):
        return self.kind in self.CHECK_KINDS

    def fill_defaults(self):
        """The topic cleaned up, the next due date from the interval and the account's name kept."""
        self.topic = normalize_topic(self.topic)
        if (self.next_due is None and self.interval_days and self.occurred_on
                and (self.kind == self.Kind.OBLIGATION or self.result == self.Result.OK)):
            self.next_due = self.occurred_on + datetime.timedelta(days=self.interval_days)
        if self.performed_by_id and not self.performed_by_name:
            user = self.performed_by
            self.performed_by_name = user.get_full_name() or user.get_username()

    def clean(self):
        super().clean()
        self.fill_defaults()
        errors = {}
        if self.asset_id and self.asset.disposed_at is not None:
            errors["asset"] = _("Removed assets get no logbook entries.")
        if self.occurred_on and self.occurred_on > timezone.localdate():
            errors["occurred_on"] = _("The date cannot be in the future.")
        if self.is_duty:
            if not self.topic:
                errors["topic"] = _("Name what is inspected or maintained.")
            if self.follow_up_on:
                errors["follow_up_on"] = _("Inspections and maintenance are followed up by their next due date.")
        else:
            for name in ("topic", "result", "interval_days", "next_due"):
                if getattr(self, name):
                    errors[name] = _("Only inspections, maintenance and inspection duties have this.")
            if self.priority:
                errors["priority"] = _("Only inspections, maintenance and inspection duties have this.")
        if self.is_check and not self.result:
            errors["result"] = _("Enter the result.")
        if self.kind == self.Kind.OBLIGATION and self.result:
            errors["result"] = _("An inspection duty has no result.")
        if self.result == self.Result.DEFECT and self.next_due:
            errors["next_due"] = _("After a defect, the next inspection is due right away.")
        for name in ("next_due", "follow_up_on"):
            date = getattr(self, name)
            if not (date and self.occurred_on):
                continue
            # An inspection duty can be due right away (logbook.start_inspection_duty: a new electrical device).
            if name == "next_due" and self.kind == self.Kind.OBLIGATION:
                if date < self.occurred_on:
                    errors[name] = _("This cannot be before the date of the entry.")
            elif date <= self.occurred_on:
                errors[name] = _("This has to be after the date of the entry.")
        if self.follow_up_of_id:
            followed = self.follow_up_of
            if followed.asset_id != self.asset_id:
                errors["follow_up_of"] = _("This entry belongs to another asset.")
            elif followed.follow_up_on is None:
                errors["follow_up_of"] = _("This entry has no follow-up.")
        if not self.performed_by_id and not self.performed_by_name:
            errors["performed_by_name"] = _("Enter who did it.")
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.fill_defaults()
        super().save(*args, **kwargs)


class LogbookTemplate(models.Model):
    """Logbook topic template: what a new inspection or maintenance of a topic of the logbook starts with
    (docs/logbook.md): its text, typically a checklist,
    the interval and priority it suggests where the asset's own entries suggest none, and how it is done (shown in
    the dialog, not kept with the entry). Kept in the admin."""

    topic = models.CharField(
        _("topic"), max_length=100,
        help_text=_("An inspection or maintenance topic of the logbook, as entered there, e.g. “DGUV V3”; compared "
                    "without case."))
    text = models.TextField(
        _("text"), blank=True,
        help_text=_("Markdown; a checklist is written as “- [ ] item”. Taken over into a new entry whose text is empty."))
    guidance = models.TextField(
        _("how it is done"), blank=True,
        help_text=_("Markdown, e.g. who may do it and a link to the information of the accident insurance. Shown in "
                    "the dialog while the topic is chosen, not kept with the entry."))
    interval_days = models.PositiveIntegerField(
        _("interval"), null=True, blank=True, validators=[MinValueValidator(1)],
        help_text=_("Suggested for assets without entries of the topic."))
    priority = models.PositiveSmallIntegerField(
        _("priority"), choices=LogbookEntry.Priority.choices, null=True, blank=True)

    class Meta:
        verbose_name = _("logbook topic template")
        verbose_name_plural = _("logbook topic templates")
        ordering = ("topic",)
        constraints = [models.UniqueConstraint(Lower("topic"), name="logbook_template_topic_unique",
                                               violation_error_message=_("There is a template for this topic."))]

    def __str__(self):
        return self.topic

    def save(self, *args, **kwargs):
        self.topic = normalize_topic(self.topic)
        super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        self.topic = normalize_topic(self.topic)


# When to use which kind (the dialog and the help page, logbook_tags.logbook_kinds).
KIND_HELP = {
    LogbookEntry.Kind.INSPECTION: _(
        "Checked or maintained, with a result, e.g. the DGUV V3 test, a check of the guards, an oil change or "
        "cleaning; the topic says which. Continues its topic: the next one is due after the interval."),
    LogbookEntry.Kind.OBLIGATION: _(
        "Starts a duty without doing it now, e.g. when it is put into service or with the date from an inspection "
        "sticker. Without an interval and a next date, it ends the duty."),
    LogbookEntry.Kind.FAILURE: _(
        "It does not work (any more) or is not safe to use. Stays open until a repair, or an inspection or "
        "maintenance without a defect; the people responsible are told right away."),
    LogbookEntry.Kind.REPAIR: _("Something was fixed, e.g. a part replaced. Closes an open failure."),
    LogbookEntry.Kind.NOTE: _(
        "Anything else worth knowing, e.g. a near miss or wrong use, how it is set up, new accessories, where the "
        "manual is, an appointment."),
}


@receiver(pre_delete, sender=settings.AUTH_USER_MODEL, dispatch_uid="logbook_forget_deleted_account")
def forget_deleted_account(sender, instance, using, **kwargs):
    """A deleted account's name is kept on inspections, maintenance and inspection duties only."""
    (LogbookEntry.objects.using(using).filter(performed_by=instance)
     .exclude(kind__in=LogbookEntry.INSPECTION_KINDS).update(performed_by_name=""))


class LogbookFile(Document):
    """A file of a logbook entry, e.g. an inspection report; internal by default."""

    entry = models.ForeignKey(LogbookEntry, on_delete=models.CASCADE, related_name="files", verbose_name=_("entry"))
    internal = models.BooleanField(
        _("internal document"), default=True,
        help_text=_("Only people allowed to see internal details can open it; others only see its name."),
    )

    class Meta(Document.Meta):
        verbose_name = _("logbook file")
        verbose_name_plural = _("logbook files")
        # Added only with their entry, deleted only with it (in the admin).
        default_permissions = ("view",)

    def __str__(self):
        return self.display_name

    def get_absolute_url(self):
        return reverse("logbook_file", kwargs={"pk": self.pk})


@receiver(pre_delete, sender=LogbookFile)
def delete_logbook_file(sender, instance, using, **kwargs):
    file = instance.file
    if file:
        transaction.on_commit(lambda: file.delete(save=False), using=using)
