"""Turn whatever a person typed or a scanner read into a canonical label ID."""
import re

from . import core, hosts


def _url_prefix():
    """Scanned labels contain a resolver URL (hosts.resolver_urls); the inventory also serves it under /id/."""
    starts = [f"{re.escape(hosts.netloc(url))}/" for url in hosts.resolver_urls()]
    starts += [f"{re.escape(hosts.netloc(url))}/id/" for url in hosts.inventory_urls()]
    return rf"^\s*(?:https?://)?(?:{'|'.join(starts)})"


def strip_url(raw: str) -> str:
    """Typed or scanned input without the label host, arguments and trailing slashes."""
    return re.sub(_url_prefix(), "", raw, flags=re.IGNORECASE).split("?", 1)[0].rstrip("/ \t\r\n")


def code_from_scan(raw: str) -> str:
    """Return the canonical ID for typed or scanned input, or raise core.InvalidLabelId. Item labels add the
    location's code after the ID (K7R4XD/WH-1.R303.A)."""
    return core.normalize(strip_url(raw).split("/", 1)[0])


def suggestions_for_scan(raw: str) -> list[str]:
    return core.suggestions(strip_url(raw))
