"""Test devices, the imports of their results and what each result became (docs/test-equipment.md).

Imports never overwrite: a result is known by (device, key) once and for all; a later file with the same test is
counted as known, or reported as differing, but changes nothing. What a result becomes is a logbook entry of its asset
(inventory.LogbookEntry), which is append-only anyway."""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _

from . import adapters, transports


class TestDevice(models.Model):
    """A test device whose results are imported, e.g. the BENNING ST 760+ of the electrical tests."""
    __test__ = False  # not a test case, despite its name

    name = models.CharField(_("name"), max_length=100, unique=True)
    adapter = models.CharField(_("kind of device"), max_length=50,
                               help_text=_("Which file format its results are read in."))
    serial = models.CharField(_("serial number"), max_length=100, blank=True)
    asset = models.OneToOneField("inventory.Asset", on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name="test_device", verbose_name=_("asset"),
                                 help_text=_("The test device itself in the inventory, if it is there."))
    topic = models.CharField(_("logbook topic"), max_length=100, default="DGUV V3",
                             help_text=_("The topic of the inspections its results become, e.g. “DGUV V3”."))
    transport = models.CharField(_("fetched by"), max_length=20, blank=True,
                                 help_text=_("Empty: its files are only uploaded."))
    host = models.CharField(_("host"), max_length=200, blank=True)
    port = models.PositiveIntegerField(_("port"), default=22)
    username = models.CharField(_("user name"), max_length=100, blank=True)
    password = models.CharField(
        _("password"), max_length=200, blank=True,
        help_text=_("Kept as plain text: give the device a user of its own for the inventory, with a password used "
                    "nowhere else."))
    host_key = models.TextField(
        _("host key"), blank=True,
        help_text=_("As “type base64”, e.g. from “manage.py test_equipment_fetch --show-host-key”, checked on the "
                    "device. Only this key is accepted."))
    file = models.CharField(
        _("database file"), max_length=255, blank=True,
        help_text=_("The file whose results are imported, as the device shows it (“manage.py test_equipment_fetch "
                    "--list”), e.g. “ZAM Test.db”. Only this file is fetched, never a backup of it."))
    last_reached_at = models.DateTimeField(_("last reached"), null=True, blank=True, editable=False)
    last_fetch_at = models.DateTimeField(_("last tried"), null=True, blank=True, editable=False)
    last_fetch_error = models.TextField(_("last error"), blank=True, editable=False)
    # {file: fingerprint} of the file last fetched, so an unchanged one is not imported again.
    fetched_files = models.JSONField(default=dict, blank=True, editable=False)

    class Meta:
        verbose_name = _("test device")
        verbose_name_plural = _("test devices")
        ordering = ("name",)
        permissions = [("import_results", _("Can import and settle the results of test devices"))]

    def __str__(self):
        return self.name

    def clean(self):
        if self.transport and not self.file.strip():
            raise ValidationError({"file": _("Which file to fetch: the device's database, e.g. “ZAM Test.db”.")})

    def get_adapter(self):
        return adapters.get(self.adapter)

    def get_transport(self):
        return transports.get(self.transport) if self.transport else None


class ImportRun(models.Model):
    """One file read: uploaded, or fetched from the device."""

    class Source(models.TextChoices):
        UPLOAD = "upload", _("Upload")
        FETCH = "fetch", _("Fetched from the device")

    device = models.ForeignKey(TestDevice, on_delete=models.PROTECT, related_name="runs", verbose_name=_("test device"))
    source = models.CharField(_("source"), max_length=10, choices=Source.choices)
    file_name = models.CharField(_("file"), max_length=255)
    sha256 = models.CharField(max_length=64)
    started_at = models.DateTimeField(_("started"), auto_now_add=True)
    finished_at = models.DateTimeField(_("finished"), null=True, blank=True)
    started_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="+", verbose_name=_("started by"))
    # {"new": n, "known": n, "unmatched": n, "faulty": n, "differing": n, "unreadable": n}
    counts = models.JSONField(default=dict, blank=True)
    # Same key, other data than imported before: [{"result": pk, "fields": [names]}]; nothing was changed.
    differing = models.JSONField(default=list, blank=True)
    error = models.TextField(_("error"), blank=True)

    class Meta:
        verbose_name = _("import")
        verbose_name_plural = _("imports")
        ordering = ("-started_at", "-pk")

    def __str__(self):
        return f"{self.device} · {self.file_name}"

    @property
    def problems(self):
        return sum(self.counts.get(name, 0) for name in ("unmatched", "faulty", "differing", "unreadable"))


class ImportedResult(models.Model):
    """One test of a device under test, as first read; with what it became, or why not yet."""

    class State(models.TextChoices):
        IMPORTED = "imported", _("In the logbook")
        UNMATCHED = "unmatched", _("No asset found")
        FAULTY = "faulty", _("To be checked")
        IGNORED = "ignored", _("Ignored")

    OPEN_STATES = (State.UNMATCHED, State.FAULTY)

    device = models.ForeignKey(TestDevice, on_delete=models.PROTECT, related_name="results",
                               verbose_name=_("test device"))
    key = models.CharField(max_length=255)
    run = models.ForeignKey(ImportRun, on_delete=models.PROTECT, related_name="results",
                            verbose_name=_("first read in"))
    ident = models.CharField(_("identification"), max_length=255, blank=True)
    description = models.CharField(_("name on the test device"), max_length=255, blank=True)
    occurred_at = models.DateTimeField(_("tested"))
    passed = models.BooleanField(_("passed"), null=True)
    data = models.JSONField(_("data"), default=dict)  # adapters.base.Result.as_data(): without the tester
    tester_name = models.CharField(_("tester"), max_length=200, blank=True,
                                   help_text=_("Kept only while the result is open; then in its logbook entry."))
    state = models.CharField(_("state"), max_length=10, choices=State.choices)
    problem = models.TextField(_("problem"), blank=True)
    asset = models.ForeignKey("inventory.Asset", on_delete=models.SET_NULL, null=True, blank=True,
                              related_name="+", verbose_name=_("asset"))
    entry = models.OneToOneField("inventory.LogbookEntry", on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name="imported_result", verbose_name=_("logbook entry"))
    settled_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="+", verbose_name=_("settled by"))
    settled_note = models.TextField(_("note"), blank=True)

    class Meta:
        verbose_name = _("imported result")
        verbose_name_plural = _("imported results")
        ordering = ("-occurred_at", "-pk")
        constraints = [models.UniqueConstraint(fields=["device", "key"], name="test_equipment_result_once")]
        indexes = [models.Index(fields=["state"], name="test_equipment_result_state")]

    def __str__(self):
        return f"{self.ident or '—'} · {self.occurred_at:%Y-%m-%d %H:%M}"

    @property
    def is_open(self):
        return self.state in self.OPEN_STATES


class ImportFault(models.Model):
    """Something in a file that could not be read at all (it has no key, so it is reported per run)."""
    run = models.ForeignKey(ImportRun, on_delete=models.CASCADE, related_name="faults", verbose_name=_("import"))
    where = models.CharField(_("where"), max_length=255)
    reason = models.TextField(_("reason"))

    class Meta:
        verbose_name = _("unreadable part")
        verbose_name_plural = _("unreadable parts")
        ordering = ("pk",)

    def __str__(self):
        return f"{self.where}: {self.reason}"
