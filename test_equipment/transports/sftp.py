"""Fetching the result file of a test device that is an SFTP server (e.g. the BENNING ST 755+/760+: its SD card).
Only the file the device names (TestDevice.file) is fetched, never a backup of it: one the device has open (locked) is
reported, to be closed there. The only write is putting that file back after a sync (put): beside it first, then
renamed over it, and only if it is still as fetched. The device's host key is pinned (TestDevice.host_key).

paramiko is imported only when connecting, so the rest of the app works without it."""
import os
import posixpath
import socket
import stat

from django.utils.translation import gettext as _

from .base import FetchedFile, Transport, TransportError, Unreachable

TIMEOUT = 10  # seconds, for connecting and for each answer


class Stranded(TransportError):
    """Putting back went half way: the device has the new file under the temporary name only."""


def host_name(device):
    """As known_hosts names it: the host, with the port in brackets unless it is 22."""
    return device.host if device.port == 22 else f"[{device.host}]:{device.port}"


def fingerprint(attributes):
    return f"{attributes.st_size}:{attributes.st_mtime}"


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
            if known.get(name) == fingerprint(attributes):
                return []
            local = os.path.join(directory, posixpath.basename(name))
            try:
                sftp.get(name, local)
            except OSError as error:
                if locked(error):
                    raise TransportError(_("“%(file)s” is open on %(device)s. To fetch it, %(how)s; then fetch again.")
                                         % {"device": device, "file": name, "how": device.release_hint}) from error
                raise
            return [FetchedFile(name=name, path=local, fingerprint=fingerprint(attributes))]
        except (socket.timeout, EOFError, ConnectionError) as error:
            raise Unreachable(str(error)) from error
        except TransportError:
            raise
        except OSError as error:
            raise TransportError(_("Fetching from %(device)s failed: %(error)s") % {"device": device, "error": error}) \
                from error
        finally:
            client.close()

    writes = True

    def put(self, device, local, name, expected):
        client = self.connect(device)
        temporary, removed = f"{name}.inventar-tmp", False
        try:
            sftp = client.open_sftp()
            sftp.get_channel().settimeout(TIMEOUT * 6)
            if fingerprint(sftp.stat(name)) != expected:
                raise TransportError(_("“%(file)s” was changed on %(device)s since it was fetched: nothing was written. "
                                       "To sync, %(how)s; then sync again.")
                                     % {"device": device, "file": name, "how": device.release_hint})
            sftp.put(local, temporary, confirm=True)  # confirm: the size is checked
            try:
                sftp.posix_rename(temporary, name)
            except OSError as error:
                if locked(error):
                    raise
                # No posix-rename on this server: plain SFTP renames only onto a free name.
                sftp.remove(name)
                removed = True
                try:
                    sftp.rename(temporary, name)
                except OSError as error:
                    # The only copy on the device is the new one now: never removed, said where it is.
                    raise Stranded(_("%(device)s took the new file but not its name: rename “%(temporary)s” to "
                                     "“%(file)s” on the device (the fetched one is kept on the server too).")
                                   % {"device": device, "temporary": temporary, "file": name}) from error
            return fingerprint(sftp.stat(name))
        except Stranded:
            raise
        except (socket.timeout, EOFError, ConnectionError) as error:
            if removed:
                raise Stranded(_("The connection to %(device)s broke while the new file was renamed: on the device, "
                                 "rename “%(temporary)s” to “%(file)s” if it is there (the fetched one is kept on the "
                                 "server too).") % {"device": device, "temporary": temporary, "file": name}) from error
            raise Unreachable(str(error)) from error
        except TransportError:
            self._remove(client, temporary)
            raise
        except OSError as error:
            self._remove(client, temporary)
            if locked(error):
                raise TransportError(_("“%(file)s” was opened on %(device)s again before it could be written: nothing "
                                       "was written. To sync, %(how)s; then sync again.")
                                     % {"device": device, "file": name, "how": device.release_hint}) from error
            raise TransportError(_("Writing to %(device)s failed: %(error)s") % {"device": device, "error": error}) \
                from error
        finally:
            client.close()

    @staticmethod
    def _remove(client, path):
        try:
            client.open_sftp().remove(path)
        except Exception:  # gone or never there
            pass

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
