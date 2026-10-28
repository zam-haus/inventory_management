from celery import shared_task
from django.utils import timezone

from .models import ItemImage
from .ocr_util import ocr_on_image_path


@shared_task(name="inventory.tasks.recognize_text", ignore_result=True)
def recognize_text(image_id):
    """Recognize the text on a new or replaced photo (queue ocr, ItemImage.save). Skips photos deleted or already
    recognized meanwhile (manage.py ocr)."""
    image = ItemImage.objects.filter(pk=image_id, ocr_timestamp__isnull=True).first()
    if not image or not image.image:
        return
    text = ocr_on_image_path(image.image.path)
    # Only if the file is still the same: a photo replaced meanwhile gets its own task. An update, not save(), so
    # changes made to the photo meanwhile are kept.
    ItemImage.objects.filter(pk=image.pk, image=image.image.name).update(ocr_text=text, ocr_timestamp=timezone.now())


# On the default queue (the worker of docker-compose.yml takes it besides label printing).
@shared_task(name="inventory.logbook.notify_entry", ignore_result=True)
def notify_logbook_entry(entry_id):
    """Tell the responsible people about a failure or defect (logbook_notify.entry_created)."""
    from .logbook_notify import notify_entry
    notify_entry(entry_id)


@shared_task(name="inventory.logbook.send_digest", ignore_result=True)
def send_logbook_digest():
    """The digest of new logbook entries and what is due (CELERY_BEAT_SCHEDULE, LOGBOOK_DIGEST_CRONTAB)."""
    from .logbook_notify import send_digest
    send_digest()


@shared_task(name="inventory.markdown.remove_unused_images", ignore_result=True)
def remove_unused_markdown_images():
    """Daily (CELERY_BEAT_SCHEDULE): embedded images no text refers to any more."""
    from .markdown import remove_unused_images
    remove_unused_images()
