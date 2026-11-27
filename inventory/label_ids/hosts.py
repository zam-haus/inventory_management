"""The addresses printed labels and links name, in one place (docs/label-ids.md): reading a scan (parsing.strip_url,
codes.scan_prefixes), the navbar's QR scanner (link_scanner.py) and the resolver's links into the inventory
(resolver_views.py) all build from these.

- Resolver hosts serve a label ID at their root (i.zam.haus/<id>, id.zam.haus/<id>): LABEL_ID_RESOLVER_HOSTS and
  the hosts of LABEL_ID_BASE_URL (on the labels) and LABEL_ID_RESOLVER_URL (where they lead).
- The inventory serves it under /id/ (inventar.zam.haus/id/<id>), and location labels name its pages: its address
  (LABEL_ID_INVENTORY_BASE, else DEFAULT_URL) and earlier domains on old labels (DOMAIN_ALIASES).
"""
from urllib.parse import urlsplit

from django.conf import settings


def _https(host):
    return f"https://{host}"


def resolver_urls():
    """Each resolver host as an address with its scheme, without a slash at the end."""
    urls = [settings.LABEL_ID_BASE_URL, getattr(settings, "LABEL_ID_RESOLVER_URL", ""),
            *(_https(host) for host in settings.LABEL_ID_RESOLVER_HOSTS if host)]
    return _unique(urls)


def inventory_base():
    """Where the resolver links into the inventory."""
    return (getattr(settings, "LABEL_ID_INVENTORY_BASE", None) or settings.DEFAULT_URL).rstrip("/")


def inventory_urls():
    """The inventory's addresses, its current one first, without a slash at the end."""
    return _unique([inventory_base(), settings.DEFAULT_URL, *getattr(settings, "DOMAIN_ALIASES", ())])


def _unique(urls):
    """The URLs without a slash at the end, each host (with its port) once, the first one's scheme winning."""
    seen, result = set(), []
    for url in urls:
        url = (url or "").strip().rstrip("/")
        netloc = urlsplit(url).netloc.lower()
        if netloc and netloc not in seen:
            seen.add(netloc)
            result.append(url)
    return result


def netloc(url):
    return urlsplit(url).netloc.lower()


def hostname(url):
    return urlsplit(url).hostname
