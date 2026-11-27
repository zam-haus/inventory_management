"""The address a request came from, as the proxies in front of the app saw it.

Behind HAProxy and nginx, X-Forwarded-For reads "<what the client sent>, <client as HAProxy saw it>, <HAProxy as
nginx saw it>": each proxy appends the address it was reached from. Everything left of what a trusted proxy
appended is the client's own word, so the header is read from the right, skipping the addresses of trusted proxies
(TRUSTED_PROXIES): the first other address is the client. A client can therefore not pass itself off as another
address (e.g. the local network's, which makes members of the local group, imzam/local_network.py).
"""
import functools
import ipaddress

from django.conf import settings


@functools.lru_cache(maxsize=8)
def _networks(sources):
    return tuple(ipaddress.ip_network(source, strict=False) for source in sources)


def trusted(address):
    return any(address in network for network in _networks(tuple(settings.TRUSTED_PROXIES)))


def client_ip(request):
    """The client's address as a string, or None if the chain holds something that is not an address."""
    chain = [part.strip() for part in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",") if part.strip()]
    chain.append(request.META.get("REMOTE_ADDR", ""))
    address = None
    for entry in reversed(chain):
        try:
            address = ipaddress.ip_address(entry)
        except ValueError:
            return None
        if not trusted(address):
            return str(address)
    # Only trusted addresses (a request from within, e.g. development on localhost): the one farthest out.
    return str(address) if address is not None else None
