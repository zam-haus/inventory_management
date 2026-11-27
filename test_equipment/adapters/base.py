"""What every adapter of a test device delivers, whatever the vendor (docs/test-equipment.md): the results of the tests
in a file the device writes, in neutral form. Adapters know a file format; transports (transports/) know how the file
gets here. Nothing here knows Django models: an adapter only reads a file."""
import datetime
from dataclasses import asdict, dataclass, field
from typing import Iterable, Optional, Union


@dataclass
class Measurement:
    """One value the device measured or judged, as it shows it."""
    name: str  # e.g. "RPE Widerstand", "IPE"
    display: str  # the value as the device shows it, with its unit: "0.070 Ω", ">100.0 MΩ", "OK"
    value: Optional[float] = None  # the number, if there is one
    unit: str = ""
    limit: str = ""  # e.g. "≤ 0.30 Ω"; empty if unknown
    passed: Optional[bool] = None


@dataclass
class Step:
    """A step of the test (e.g. protective conductor resistance) with what it measured."""
    name: str
    passed: Optional[bool]
    measurements: list = field(default_factory=list)  # [Measurement]


@dataclass
class Check:
    """A question of the visual or functional inspection and its answer."""
    question: str
    passed: Optional[bool]


@dataclass
class Result:
    """One test of one device under test, as read from the file.

    `key` identifies the test for good: the same test in another file (a backup, a later copy) has the same key, so it
    is imported once. It must not depend on what can be edited later on the device (such as the ident).
    `ident` is what the device under test was identified by (a scanned label: the inventory's label ID).
    `tester` is who tested, as the file says (a name, or an email address); personal data, never part of `as_data`."""
    key: str
    ident: str
    occurred_at: datetime.datetime
    passed: Optional[bool]  # None: the file does not say clearly
    description: str = ""  # what the device under test is called on the test device
    manufacturer: str = ""
    procedure: str = ""  # e.g. "Geräte SK I"
    test_type: str = ""  # e.g. repeat test, after repair
    standard: str = ""  # e.g. "DIN VDE 0701-0702"
    protection_class: str = ""
    interval_months: Optional[int] = None
    steps: list = field(default_factory=list)  # [Step]
    checks: list = field(default_factory=list)  # [Check]
    checks_passed: Optional[bool] = None  # the visual inspection as a whole
    remark: str = ""  # on this test
    device_model: str = ""  # the test device: model, serial number and software
    device_serial: str = ""
    software: str = ""
    tester: str = ""
    private_property: Optional[bool] = None  # the test device says it is someone's private property

    def as_data(self):
        """JSON-ready, without the tester (personal data)."""
        data = asdict(self)
        data.pop("tester")
        data["occurred_at"] = self.occurred_at.isoformat()
        return data


@dataclass
class Fault:
    """Something in the file that could not be read: where, and why."""
    where: str
    reason: str


class FormatError(Exception):
    """The file is not one this adapter reads (or not readable at all)."""


class DeviceBusy(Exception):
    """The file was caught while the device was writing it; try again later."""


class Adapter:
    """A file format of a kind of test device. Subclasses set the class attributes and implement detect and read."""
    slug = ""  # stored with the device (TestDevice.adapter)
    label = ""
    # Which files of the device hold results (fnmatch patterns, case-insensitive), and which of them to leave out.
    file_patterns = ()
    exclude_patterns = ()
    # Where the device keeps copies of a result file, to read when the file itself is locked (open on the device);
    # "{stem}" is the file's name without its extension, e.g. "Backups/{stem}_Backup.*". The newest one is read.
    copy_patterns = ()
    # How the device's files can get here besides an upload, by transport slug (transports/).
    transports = ()

    def detect(self, path) -> bool:
        """Whether the file is of this format (cheap: e.g. its tables or header)."""
        raise NotImplementedError

    def read(self, path) -> Iterable[Union[Result, Fault]]:
        """Every test in the file. Raises FormatError if the file is not of this format at all, DeviceBusy if it was
        caught half written."""
        raise NotImplementedError
