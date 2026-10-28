"""
Markdown texts and the images embedded in them (docs/markdown.md).

Texts are edited with the WYSIWYG editor (widgets.MarkdownEditor) and rendered by the `markdown` template
filter, which shows images only from MarkdownImage's folder. An image is kept while a text in
MARKDOWN_FIELDS refers to it; unused ones are removed a day after their upload, so that a text being written
can still take them.
"""
import datetime
from pathlib import PurePosixPath

from django.apps import apps
from django.conf import settings
from django.utils import timezone

# Every model field written in Markdown: (app label.model, field).
MARKDOWN_FIELDS = [
    ("inventory.Item", "description"),
    ("inventory.UniqueItem", "notes"),
    ("inventory.LogbookEntry", "text"),
]
UNUSED_AFTER = datetime.timedelta(days=1)


def image_url_prefix():
    from .models import MarkdownImage
    return settings.MEDIA_URL + MarkdownImage.FOLDER


def is_used(image):
    """Whether a Markdown text refers to the image, by its folder (its URL may be quoted in the text)."""
    folder = str(PurePosixPath(image.image.name).parent)
    for label, field in MARKDOWN_FIELDS:
        model = apps.get_model(label)
        if model._base_manager.filter(**{f"{field}__contains": folder}).exists():
            return True
    return False


def remove_unused_images(now=None):
    """Deletes images uploaded more than a day ago that no text refers to; returns how many."""
    from .models import MarkdownImage
    removed = 0
    for image in MarkdownImage.objects.filter(created_at__lt=(now or timezone.now()) - UNUSED_AFTER):
        if not is_used(image):
            image.delete()
            removed += 1
    return removed
