import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(name="test_equipment.tasks.fetch_all", ignore_result=True)
def fetch_all():
    """Fetch the new results of every test device that fetches regularly (Celery beat, TEST_EQUIPMENT_FETCH_CRONTAB).
    A device that is switched off is normal; other errors are kept with the device and shown on the page."""
    from .models import TestDevice
    from .services import fetch
    from .transports.base import TransportError

    for device in TestDevice.objects.filter(fetch_enabled=True).exclude(transport=""):
        try:
            fetch(device)
        except TransportError as error:
            logger.warning("Test device %s: %s", device, error)
        except Exception:  # one device's trouble must not keep the others from being fetched
            logger.exception("Test device %s: fetching failed", device)
