"""The adapters of the test devices, by slug (docs/test-equipment.md). Registered in apps.TestEquipmentConfig.ready()."""
_adapters = {}


def register(adapter):
    _adapters[adapter.slug] = adapter
    return adapter


def get(slug):
    return _adapters[slug]


def all_adapters():
    return list(_adapters.values())


def choices():
    return [(adapter.slug, adapter.label) for adapter in _adapters.values()]


def detect(path):
    """The adapter that reads the file, or None."""
    for adapter in _adapters.values():
        try:
            if adapter.detect(path):
                return adapter
        except Exception:  # a file another adapter cannot even open is not its format
            continue
    return None
