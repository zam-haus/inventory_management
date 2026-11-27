"""Settings that only work together, checked when Django starts (manage.py check, migrate, runserver): what the
environment sets (.env, imzam/settings.py) is read once, a mismatch shows before the first request trips over it."""
import ipaddress
from urllib.parse import urlsplit

from django.conf import settings
from django.core import checks
from django.http.request import validate_host

from .canonical_host import is_development_host

DEVELOPMENT_HOSTS = [".localhost", "127.0.0.1", "[::1]"]  # Django allows these with DEBUG and no ALLOWED_HOSTS


@checks.register(checks.Tags.security)
def secret_key(app_configs, **kwargs):
    # A missing one Django refuses itself.
    if not settings.DEBUG and len(settings.SECRET_KEY) < 32:
        return [checks.Warning("SECRET_KEY is short (fewer than 32 characters).", id="imzam.W002",
                               hint="Set it in .env to a long random string, e.g. openssl rand -base64 48.")]
    return []


@checks.register()
def hosts_served(app_configs, **kwargs):
    """The inventory's address, the resolver's and the resolver hosts are not redirected (canonical_host.py): each
    must pass ALLOWED_HOSTS, else every request to it fails (400)."""
    allowed = settings.ALLOWED_HOSTS or (DEVELOPMENT_HOSTS if settings.DEBUG else [])
    needed = {
        "DEFAULT_URL": [urlsplit(settings.DEFAULT_URL).hostname],
        "LABEL_ID_RESOLVER_URL": [urlsplit(settings.LABEL_ID_RESOLVER_URL).hostname],
        "LABEL_ID_RESOLVER_HOSTS": settings.LABEL_ID_RESOLVER_HOSTS,
    }
    return [checks.Warning(f"{host} ({name}) is not in ALLOWED_HOSTS: requests to it are refused.",
                           hint="Add it to ALLOWED_HOSTS in .env.", id="imzam.W001")
            for name, hosts in needed.items() for host in hosts
            if host and not is_development_host(host.lower()) and not validate_host(host.lower(), allowed)]


@checks.register()
def addresses(app_configs, **kwargs):
    """Values read on every request: an unreadable one would fail each of them, not the start."""
    errors = []
    for source in settings.TRUSTED_PROXIES:
        try:
            ipaddress.ip_network(source, strict=False)
        except ValueError:
            errors.append(checks.Error(f"TRUSTED_PROXIES: {source!r} is no address or network.",
                                       hint="Addresses or CIDR networks, separated by commas.", id="imzam.E002"))
    start = getattr(settings, "MAPS_START", None)
    if getattr(settings, "MAPS_ENABLED", False) and not (
            isinstance(start, list) and len(start) == 3 and all(isinstance(value, (int, float)) for value in start)):
        errors.append(checks.Error(f"MAPS_START={start!r} is not [latitude, longitude, zoom].", id="imzam.E003"))
    return errors
