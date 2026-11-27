"""How the files of a test device get here besides an upload (docs/test-equipment.md), by slug. Registered in
apps.TestEquipmentConfig.ready()."""
_transports = {}


def register(transport):
    _transports[transport.slug] = transport
    return transport


def get(slug):
    return _transports[slug]


def choices():
    return [(transport.slug, transport.label) for transport in _transports.values()]
