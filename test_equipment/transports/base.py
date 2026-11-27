"""What every transport does: fetch the result files of a test device into local temporary files."""
import fnmatch
from dataclasses import dataclass


@dataclass
class FetchedFile:
    name: str  # as on the device, e.g. "ZAM Test.db"
    path: str  # the local copy
    fingerprint: str  # changes when the file on the device changes (e.g. size and modification time)
    copy: str = ""  # the device's copy read instead, when the file itself was locked (Adapter.copy_patterns)


class Unreachable(Exception):
    """The device cannot be reached now (switched off, another network): normal, nothing to report."""


class TransportError(Exception):
    """The device answered, but fetching failed (wrong password, unknown host key, missing folder): to be fixed."""


class Transport:
    slug = ""
    label = ""

    def fetch(self, device, known, directory):
        """Yields a FetchedFile for each result file of `device` (TestDevice) whose fingerprint is not the one in
        `known` ({name: fingerprint}), copied into `directory`. Raises Unreachable or TransportError."""
        raise NotImplementedError

    def listing(self, device):
        """[(path, size, is_dir)] of everything the device offers, to set it up (test_equipment_fetch --list)."""
        raise NotImplementedError

    def host_key(self, device):
        """The device's host key as `type base64`, to pin it (test_equipment_fetch --show-host-key)."""
        raise NotImplementedError


def wanted(name, adapter):
    """Whether a file of the device holds results, by the adapter's patterns (case-insensitive)."""
    lower = name.lower()
    return (any(fnmatch.fnmatch(lower, pattern.lower()) for pattern in adapter.file_patterns)
            and not any(fnmatch.fnmatch(lower, pattern.lower()) for pattern in adapter.exclude_patterns))
