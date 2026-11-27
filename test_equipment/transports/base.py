"""What every transport does: fetch the result file of a test device into a local temporary file."""
from dataclasses import dataclass


@dataclass
class FetchedFile:
    name: str  # as on the device, e.g. "ZAM Test.db"
    path: str  # the local copy
    fingerprint: str  # changes when the file on the device changes (e.g. size and modification time)


class Unreachable(Exception):
    """The device cannot be reached now (switched off, another network): normal, nothing to report."""


class TransportError(Exception):
    """The device answered, but fetching failed (wrong password, unknown host key, missing folder): to be fixed."""


class Transport:
    slug = ""
    label = ""

    def fetch(self, device, known, directory):
        """[FetchedFile] of the result file of `device` (TestDevice.file), copied into `directory`; empty if its
        fingerprint is the one in `known` ({name: fingerprint}). Raises Unreachable or TransportError."""
        raise NotImplementedError

    # Whether it can put a file back (sync.py).
    writes = False

    def put(self, device, local, name, fingerprint):
        """Puts the local file back as the device's `name`, only if that is still as fetched (`fingerprint`); returns
        the new fingerprint. Raises Unreachable or TransportError (then the device's file is as it was)."""
        raise NotImplementedError

    def listing(self, device):
        """[(path, size, is_dir)] of everything the device offers, to set it up (test_equipment_fetch --list)."""
        raise NotImplementedError

    def host_key(self, device):
        """The device's host key as `type base64`, to pin it (test_equipment_fetch --show-host-key)."""
        raise NotImplementedError

