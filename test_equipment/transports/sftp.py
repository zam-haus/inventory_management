"""Fetching the result files from a test device that is an SFTP server (e.g. the BENNING ST 755+/760+: its SD card).
Read only: nothing is ever written to the device. A file the device has open (locked) is read from its newest copy on
the device (Adapter.copy_patterns), until the file itself can be read again. The device's host key is pinned (TestDevice.host_key); its password
is in the settings (TEST_EQUIPMENT_SECRETS[TestDevice.secret_name]), never in the database.

paramiko is imported only when connecting, so the rest of the app works without it."""
import fnmatch
import os
import posixpath
import socket
import stat

from django.conf import settings
from django.utils.translation import gettext as _

from .base import FetchedFile, Transport, TransportError, Unreachable, wanted

TIMEOUT = 10  # seconds, for connecting and for each answer


def secret(device):
    value = getattr(settings, "TEST_EQUIPMENT_SECRETS", {}).get(device.secret_name or "")
    if not value:
        raise TransportError(_("No password for %(device)s: set TEST_EQUIPMENT_SECRETS[“%(name)s”].")
                             % {"device": device, "name": device.secret_name})
    return value


def host_name(device):
    """As known_hosts names it: the host, with the port in brackets unless it is 22."""
    return device.host if device.port == 22 else f"[{device.host}]:{device.port}"


def locked(error):
    """Whether the device refused a file because it has it open (the BENNING: "File is already exclusively open")."""
    text = str(error).lower()
    return any(words in text for words in ("exclusively open", "used by another process", "locked"))


def newest_copy(sftp, folder, name, adapter):
    """(path relative to `folder`, attributes) of the newest copy the device keeps of a file (Adapter.copy_patterns),
    or None."""
    stem = posixpath.splitext(name)[0]
    newest = None
    for pattern in adapter.copy_patterns:
        subfolder, file_pattern = posixpath.split(pattern.format(stem=stem))
        try:
            entries = sftp.listdir_attr(posixpath.join(folder, subfolder) if subfolder else folder)
        except OSError:
            continue
        for attributes in entries:
            if stat.S_ISDIR(attributes.st_mode or 0) or not fnmatch.fnmatch(attributes.filename.lower(),
                                                                            file_pattern.lower()):
                continue
            if newest is None or (attributes.st_mtime or 0) > (newest[1].st_mtime or 0):
                newest = (posixpath.join(subfolder, attributes.filename), attributes)
    return newest


class SFTP(Transport):
    slug = "sftp"
    label = "SFTP"

    def connect(self, device):
        """An SSH client connected to the device, its host key checked; Unreachable or TransportError."""
        import paramiko

        if not device.host_key:
            raise TransportError(_("The host key of %(device)s is not known yet: show it with "
                                   "“manage.py test_equipment_fetch --show-host-key”, check it and enter it in the "
                                   "admin.") % {"device": device})
        entry = paramiko.hostkeys.HostKeyEntry.from_line(f"{host_name(device)} {device.host_key.strip()}")
        if entry is None:
            raise TransportError(_("The host key of %(device)s cannot be read.") % {"device": device})
        client = paramiko.SSHClient()
        client.get_host_keys().add(host_name(device), entry.key.get_name(), entry.key)
        client.set_missing_host_key_policy(paramiko.RejectPolicy())
        try:
            client.connect(device.host, port=device.port, username=device.username, password=secret(device),
                           timeout=TIMEOUT, banner_timeout=TIMEOUT, auth_timeout=TIMEOUT,
                           allow_agent=False, look_for_keys=False)
        except paramiko.AuthenticationException as error:
            client.close()
            raise TransportError(_("%(device)s refused the user name or password.") % {"device": device}) from error
        except paramiko.BadHostKeyException as error:
            client.close()
            raise TransportError(_("%(device)s has another host key than the one entered: if it was replaced, check "
                                   "and enter the new one.") % {"device": device}) from error
        except (socket.timeout, socket.gaierror, ConnectionError, OSError, EOFError) as error:
            client.close()
            raise Unreachable(str(error)) from error
        except paramiko.SSHException as error:
            client.close()
            raise TransportError(str(error)) from error
        return client

    def fetch(self, device, known, directory):
        from .. import adapters

        adapter = adapters.get(device.adapter)
        client = self.connect(device)
        fetched = []
        try:
            sftp = client.open_sftp()
            sftp.get_channel().settimeout(TIMEOUT * 6)
            folder = device.path or "."
            for attributes in sftp.listdir_attr(folder):
                name = attributes.filename
                if stat.S_ISDIR(attributes.st_mode or 0) or not wanted(name, adapter):
                    continue
                fingerprint = f"{attributes.st_size}:{attributes.st_mtime}"
                if known.get(name) == fingerprint:
                    continue
                local = os.path.join(directory, f"{len(fetched)}-{os.path.basename(name)}")
                try:
                    sftp.get(posixpath.join(folder, name), local)
                except OSError as error:
                    if not locked(error) or not adapter.copy_patterns:
                        raise
                    # Open on the device: its newest copy instead, until the file itself can be read.
                    copy = newest_copy(sftp, folder, name, adapter)
                    if copy is None:
                        raise TransportError(_("%(file)s is open on %(device)s, which keeps no copy of it: close the "
                                               "database on the device.") % {"file": name, "device": device}) from error
                    path, copy_attributes = copy
                    copy_fingerprint = (f"copy:{fingerprint}|{path}:{copy_attributes.st_size}:"
                                        f"{copy_attributes.st_mtime}")
                    if known.get(name) == copy_fingerprint:
                        continue
                    local = f"{local}.copy"  # not the file the refused attempt left behind
                    sftp.get(posixpath.join(folder, path), local)
                    fetched.append(FetchedFile(name=name, path=local, fingerprint=copy_fingerprint, copy=path))
                    continue
                fetched.append(FetchedFile(name=name, path=local, fingerprint=fingerprint))
        except (socket.timeout, EOFError, ConnectionError) as error:
            raise Unreachable(str(error)) from error
        except OSError as error:
            raise TransportError(_("Fetching from %(device)s failed: %(error)s") % {"device": device, "error": error}) \
                from error
        finally:
            client.close()
        return fetched

    def listing(self, device, depth=3):
        client = self.connect(device)
        try:
            sftp = client.open_sftp()
            entries = []

            def walk(folder, level):
                for attributes in sorted(sftp.listdir_attr(folder), key=lambda entry: entry.filename.lower()):
                    path = posixpath.join(folder, attributes.filename)
                    is_dir = stat.S_ISDIR(attributes.st_mode or 0)
                    entries.append((path, attributes.st_size, is_dir))
                    if is_dir and level < depth:
                        walk(path, level + 1)

            walk(device.path or ".", 1)
            return entries
        finally:
            client.close()

    def host_key(self, device):
        import paramiko

        try:
            sock = socket.create_connection((device.host, device.port), timeout=TIMEOUT)
        except OSError as error:
            raise Unreachable(str(error)) from error
        transport = paramiko.Transport(sock)
        try:
            transport.start_client(timeout=TIMEOUT)
            key = transport.get_remote_server_key()
            return f"{key.get_name()} {key.get_base64()}"
        except paramiko.SSHException as error:
            raise TransportError(str(error)) from error
        finally:
            transport.close()
