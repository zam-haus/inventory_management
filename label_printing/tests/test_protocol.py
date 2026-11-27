"""The names the server and the print agent share (devices/protocol.py)."""
import re
from pathlib import Path

from django.test import SimpleTestCase

from .. import messages, station, touch
from ..devices import protocol
from ..models import PrintJob

DEVICES = Path(protocol.__file__).parent


class ProtocolTests(SimpleTestCase):
    def test_the_models_use_the_agents_values(self):
        self.assertEqual(set(PrintJob.Status.values), {protocol.WAITING, protocol.PROCESSING, *protocol.FINISHED})
        self.assertEqual(set(PrintJob.FINISHED), set(protocol.FINISHED))
        self.assertEqual(set(PrintJob.Command.values), {protocol.PAUSE, protocol.RESUME, protocol.ABORT})
        self.assertEqual(set(touch.JOB_STATES), set(PrintJob.Status.values))  # each in words on the display

    def test_every_printer_error_is_explained_on_the_server_and_on_the_display(self):
        for code in protocol.PRINTER_ERRORS:
            with self.subTest(code=code):
                self.assertIn(code, messages.MESSAGES)
                self.assertIn(code, station.ERRORS)

    def test_the_codes_the_devices_send_are_listed(self):
        """A code a device module reports (a string the server explains) is among PRINTER_ERRORS."""
        sent = {literal for path in DEVICES.glob("*.py") if path.name != "protocol.py"
                for literal in re.findall(r'"([a-z_]+)"', path.read_text())} & set(messages.MESSAGES)
        self.assertEqual(sent - set(protocol.PRINTER_ERRORS), set())

    def test_versions(self):
        for version, wanted, expected in (("6.4", (6, 4), True), ("6.10", (6, 4), True), ("6.3.9", (6, 4), False),
                                          ("7", (6,), True), ("5.9", (6,), False), ("", (6,), False),
                                          (None, (6,), False), ("dev", (6,), False)):
            with self.subTest(version=version, wanted=wanted):
                self.assertEqual(protocol.version_at_least(version, wanted), expected)
