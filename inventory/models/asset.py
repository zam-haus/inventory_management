"""
Assets: single physical objects of a serialized item (an Item with kind
"serialized"), such as one particular fire extinguisher. Each one is
at exactly one location and identified by its label ID. Assets are never
deleted: they leave the inventory by being disposed; the change log keeps their
history.
"""
from functools import cached_property
from pathlib import Path
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _

from ..actor import acting_as
from ..label_ids import naming as label_id_naming
from ..signals import moved, send_moved
from .item import UsageLevel


class ActiveAssetManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().filter(disposed_at__isnull=True)


class Asset(models.Model):
    class DisposalReason(models.TextChoices):
        SOLD = "sold", _("Sold")
        SCRAPPED = "scrapped", _("Scrapped")
        LOST = "lost", _("Lost")
        RETURNED = "returned", _("Returned to owner")
        GIVEN_AWAY = "given_away", _("Given away")
        OTHER = "other", _("Other")

    item = models.ForeignKey(
        "Item", on_delete=models.PROTECT, related_name="assets", verbose_name=_("item"),
        limit_choices_to={"kind": "serialized"},
    )
    # Optional, to tell assets of one item apart; shown between the item and the label ID (__str__).
    name = models.CharField(
        _("name"), max_length=100, blank=True,
        help_text=_("Optional, to tell it apart from others of the item, e.g. “blue” or “spare for the workshop”. "
                    "It is shown between the item's name and its label ID."),
    )
    # Empty only once the asset has been disposed (see the constraint below).
    location = models.ForeignKey(
        "Location", on_delete=models.PROTECT, null=True, blank=True, related_name="assets",
        verbose_name=_("location"),
    )
    notes = models.TextField(_("notes"), blank=True, help_text=_("Markdown is supported."))
    warranty_until = models.DateField(_("warranty until"), null=True, blank=True)
    purchase_date = models.DateField(_("purchase date"), null=True, blank=True)
    # Internal: shown only with inventory.view_internal_details.
    purchase_price = models.DecimalField(_("purchase price"), max_digits=10, decimal_places=2, null=True, blank=True)
    procurement_source = models.TextField(_("procurement source"), blank=True)
    usage_level = models.CharField(
        _("usage level"), max_length=8, choices=UsageLevel.choices, blank=True,
        help_text=_("Leave empty to use the level of the item."),
    )
    responsible_team = models.ForeignKey(
        "accounts.Team", on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name=_("responsible team"),
    )
    responsible_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name=_("responsible person"),
    )
    # Without an owner the asset belongs to the ZAM. First names are public;
    # full names and contact details are internal.
    # PROTECT: deleting the account must not silently turn the asset into ZAM property.
    owner_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+",
        verbose_name=_("owner (account)"),
    )
    owner_first_name = models.CharField(
        _("owner's first name"), max_length=150, blank=True,
        help_text=_("For owners without an account. Shown publicly."),
    )
    owner_contact = models.TextField(
        _("owner's name and contact"), blank=True,
        help_text=_("For owners without an account. Internal."),
    )
    disposed_at = models.DateTimeField(_("disposed at"), null=True, blank=True)
    disposal_reason = models.CharField(_("disposal reason"), max_length=12, choices=DisposalReason.choices, blank=True)
    disposal_note = models.TextField(_("disposal note"), blank=True)

    objects = models.Manager()
    active = ActiveAssetManager()

    class Meta:
        verbose_name = _("asset")
        verbose_name_plural = _("assets")
        ordering = ["item__name", "pk"]
        permissions = [
            ("dispose_asset", _("Can remove an asset from the inventory")),
            # The owner is set when the asset is created; changing it later is restricted.
            ("change_asset_owner", _("Can change the owner of an asset after it was created")),
        ]
        constraints = [
            models.CheckConstraint(
                name="asset_located_unless_disposed",
                condition=models.Q(disposed_at__isnull=False) | models.Q(location__isnull=False),
            ),
        ]

    def __str__(self):
        """The item, its own name if it has one, and its label ID: "Akkuschrauber blau K7R-4XD"."""
        return f"{self.title} {self.label_display or f'#{self.pk}'}"

    @property
    def title(self):
        """Its name: the item and its own name if it has one, one name ("Akkuschrauber blau"); its label ID follows."""
        return " ".join(part for part in (str(self.item), self.name) if part)

    @property
    def code_html(self):
        """Its label ID as everywhere (bold mono, label_ids/naming.py), or its number while it has none (grey)."""
        if self.label_code:
            return label_id_naming.html(self.label_display)
        return format_html('<span class="asset-number">#{}</span>', self.pk)

    @property
    def name_html(self):
        """Like __str__, the way every list names it: its title, then its label ID (or its number). A link to it holds
        the title only, the code follows outside it (location_display.asset_html, docs/design-rules.md)."""
        return format_html("{} {}", self.title, self.code_html)

    def get_absolute_url(self):
        return reverse("view_asset", kwargs={"pk": self.pk})

    @property
    def label_code(self):
        """The active label ID code; annotate_label_code() fills it without a query."""
        if "_label_code" not in self.__dict__:
            from ..label_ids.lookup import active_code
            self._label_code = active_code(self)
        return self._label_code

    @label_code.setter
    def label_code(self, value):
        self._label_code = value

    @property
    def label_display(self):
        from ..label_ids import core
        return core.display(self.label_code) if self.label_code else ""

    @property
    def is_disposed(self):
        return self.disposed_at is not None

    @property
    def effective_usage_level(self):
        return self.usage_level or self.item.usage_level

    @cached_property
    def responsible_teams_source(self):
        """Where its responsible teams come from without a team of its own: the location whose teams are responsible
        where it is (Location.responsible_teams_source); None with its own team, or none found."""
        if self.responsible_team_id or self.location_id is None:
            return None
        return self.location.responsible_teams_source

    @cached_property
    def effective_responsible_teams(self):
        """Its own team, else those of its location (as a location takes those of the one it is in)."""
        if self.responsible_team_id:
            return [self.responsible_team]
        source = self.responsible_teams_source
        return list(source.responsible_teams.select_related("group")) if source else []

    def get_effective_usage_level_display(self):
        level = self.effective_usage_level
        return UsageLevel(level).label if level else ""

    @property
    def warranty_expired(self):
        return self.warranty_until is not None and self.warranty_until < timezone.localdate()

    @property
    def has_owner(self):
        return bool(self.owner_user_id or self.owner_first_name or self.owner_contact)

    @property
    def owner_first_name_display(self):
        return self.owner_user.first_name if self.owner_user_id else self.owner_first_name

    @property
    def responsible_first_name(self):
        return self.responsible_user.first_name if self.responsible_user_id else ""

    def clean(self):
        super().clean()
        errors = {}
        if self.item_id and not self.item.is_serialized:
            errors["item"] = _("Bulk items cannot have assets.")
        if self.disposed_at is None:
            if self.location_id is None:
                errors["location"] = _("An asset in the inventory needs a location.")
            elif self.location.is_deleted:
                errors["location"] = _("Deleted locations cannot be used as destinations.")
        if self.owner_user_id and (self.owner_first_name or self.owner_contact):
            errors["owner_user"] = _("Choose an owner account or enter the owner's details, not both.")
        if errors:
            raise ValidationError(errors)

    def save(self, *args, actor=None, **kwargs):
        """Saves; the change log records it with `actor` or the current user as who acted."""
        update_fields = kwargs.get("update_fields")
        # Only looked up when an app follows moves (signals.moved). A new asset "moves" to its first location
        # (old_parent None), so that what the creating form sent along (e.g. its place on the map) is taken over.
        follow = moved.has_listeners(type(self)) and (update_fields is None or "location" in update_fields)
        with transaction.atomic(using=kwargs.get("using")), acting_as(actor):
            before = type(self).objects.filter(pk=self.pk).values_list("location_id", flat=True).first() \
                if follow and self.pk else None
            super().save(*args, **kwargs)
            if follow and before != self.location_id:
                send_moved(self, before)

    def dispose(self, reason, note="", actor=None):
        """Remove the asset from the inventory. Its label ID stays assigned."""
        self.disposed_at = timezone.now()
        self.disposal_reason = reason
        self.disposal_note = note
        self.location = None
        self.save(actor=actor)


def get_asset_upload_path(instance, filename):
    # Only referenced by migrations: asset photos and files are now ItemImage and ItemFile rows.
    return f"assets/{instance.asset.id}/{uuid4().hex}{Path(filename).suffix.lower()}"


def inherit_responsible_teams(assets):
    """Works out the teams of many assets without one of their own (Asset.effective_responsible_teams)
    once per location instead of once per asset, e.g. for the list on an item's page."""
    by_location = {}
    for asset in assets:
        if asset.responsible_team_id or asset.location_id is None:
            continue
        if asset.location_id not in by_location:
            source = asset.location.responsible_teams_source
            by_location[asset.location_id] = (
                source, list(source.responsible_teams.select_related("group")) if source else [])
        asset.__dict__["responsible_teams_source"], asset.__dict__["effective_responsible_teams"] = \
            by_location[asset.location_id]
