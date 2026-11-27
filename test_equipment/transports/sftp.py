"""Fetching the result file of a test device that is an SFTP server (e.g. the BENNING ST 755+/760+: its SD card).
Read only: nothing is ever written to the device. Only the file the device names (TestDevice.file) is fetched, never a
backup of it: one the device has open (locked) is reported, to be closed there. The device's host key is pinned
(TestDevice.host_key).

paramiko is imported only when connecting, so the rest of the app works without it."""
import os
import posixpath
import socket
import stat

from django.utils.translation import gettext as _

from .base import FetchedFile, Transport, TransportError, Unreachable

TIMEOUT = 10  # seconds, for connecting and for each answer


def host_name(device):
    """As known_hosts names it: the host, with the port in brackets unless it is 22."""
    return device.host if device.port == 22 else f"[{device.host}]:{device.port}"


def locked(error):
    """Whether the device refused a file because it has it open (the BENNING: "File is already exclusively open")."""
    text = str(error).lower()
    return any(words in text for words in ("exclusively open", "used by another process", "locked"))


class SFTP(Transport):
    slug = "sftp"
    label = "SFTP"

    def connect(self, device):
        """An SSH client connected to the device, its host key checked; Unreachable or TransportError."""
        if not device.host_key:
            raise TransportError(_("The host key of %(device)s is not known yet: show it with "
                                   "“manage.py test_equipment_fetch --show-host-key”, check it and enter it in the "
                                   "admin.") % {"device": device})
        if not device.password:
            raise TransportError(_("The password of %(device)s is not set: enter it in the admin.") % {"device": device})
        import paramiko

        entry = paramiko.hostkeys.HostKeyEntry.from_line(f"{host_name(device)} {device.host_key.strip()}")
        if entry is None:
            raise TransportError(_("The host key of %(device)s cannot be read.") % {"device": device})
        client = paramiko.SSHClient()
        client.get_host_keys().add(host_name(device), entry.key.get_name(), entry.key)
        client.set_missing_host_key_policy(paramiko.RejectPolicy())
        try:
            client.connect(device.host, port=device.port, username=device.username, password=device.password,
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
        name = device.file.strip()
        if not name:
            raise TransportError(_("Which file of %(device)s to fetch is not set: enter its database file in the "
                                   "admin.") % {"device": device})
        client = self.connect(device)
        try:
            sftp = client.open_sftp()
            sftp.get_channel().settimeout(TIMEOUT * 6)
            try:
                attributes = sftp.stat(name)
            except FileNotFoundError as error:
                raise TransportError(_("%(device)s has no file “%(file)s”: check the database file in the admin "
                                       "(“manage.py test_equipment_fetch --list” shows what it offers).")
                                     % {"device": device, "file": name}) from error
            if stat.S_ISDIR(attributes.st_mode or 0):
                raise TransportError(_("“%(file)s” on %(device)s is a folder, not a database file.")
                                     % {"device": device, "file": name})
            fingerprint = f"{attributes.st_size}:{attributes.st_mtime}"
            if known.get(name) == fingerprint:
                return []
            local = os.path.join(directory, posixpath.basename(name))
            try:
                sftp.get(name, local)
            except OSError as error:
                if locked(error):
                    raise TransportError(_("“%(file)s” is open on %(device)s: close the database on the device, then "
                                           "fetch again.") % {"device": device, "file": name}) from error
                raise
            return [FetchedFile(name=name, path=local, fingerprint=fingerprint)]
        except (socket.timeout, EOFError, ConnectionError) as error:
            raise Unreachable(str(error)) from error
        except TransportError:
            raise
        except OSError as error:
            raise TransportError(_("Fetching from %(device)s failed: %(error)s") % {"device": device, "error": error}) \
                from error
        finally:
            client.close()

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

            walk(".", 1)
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
