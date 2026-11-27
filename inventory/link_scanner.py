"""Hosts whose links the QR scanner in the navbar opens (inventory/static/inventory/link_scanner.js)."""
from django.conf import settings
from django.http.request import split_domain_port

from .label_ids import hosts as label_id_hosts


def scan_hosts(request):
    """Patterns as in ALLOWED_HOSTS, plus the label hosts and earlier domains on old labels (label_ids.hosts), which
    redirect to the main one."""
    named = {label_id_hosts.hostname(url) for url in (*label_id_hosts.resolver_urls(), *label_id_hosts.inventory_urls())}
    hosts = {*settings.ALLOWED_HOSTS, *(host for host in named if host), split_domain_port(request.get_host())[0]}
    return {"scan_hosts": sorted(hosts)}
