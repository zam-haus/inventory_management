from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _

# Where the app shows up in the inventory's pages (inventory/slots.py).
SLOTS = [
    ("logbook.extra", "test_equipment/slots/logbook_extra.html"),
]


class TestEquipmentConfig(AppConfig):
    """Results of test devices (e.g. the BENNING ST 760+ of the electrical tests) into the logbooks of the assets
    (docs/test-equipment.md). The inventory never imports this app; it uses the inventory's logbook."""
    default_auto_field = "django.db.models.BigAutoField"
    name = "test_equipment"
    verbose_name = _("Test devices")

    def ready(self):
        from inventory import signals, slots
        from inventory.public_export import EXCLUDED_MODELS

        from . import adapters, services, transports
        from .adapters.benning_st7xx import BenningST7xx
        from .transports.sftp import SFTP

        adapters.register(BenningST7xx())
        transports.register(SFTP())
        for slot, template in SLOTS:
            slots.register(slot, template)
        # A label captured after its test: the waiting result goes into the logbook right away.
        signals.label_assigned.connect(services.label_assigned, dispatch_uid="test_equipment.take_over")
        # Logbook data (members only) and who tested: never in the public data export.
        EXCLUDED_MODELS.update({
            "test_equipment.testdevice": "test devices and their access; internal",
            "test_equipment.importrun": "imports of test results (logbook data), who started them",
            "test_equipment.importedresult": "test results (logbook data) and who tested",
            "test_equipment.importfault": "unreadable parts of imported files",
            "test_equipment.testprofile": "what items are tested with on a test device; internal",
            "test_equipment.syncrun": "syncs with test devices, who started them",
            "test_equipment.testobjectrow": "rows written into a test device's file; internal",
        })
