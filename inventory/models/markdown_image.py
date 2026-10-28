"""
Images embedded in Markdown texts (docs/markdown.md), uploaded from the editor. A text refers to an image by
its URL; images no text refers to are removed after a day (inventory.markdown.remove_unused_images).
"""
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from django.conf import settings
from django.core.files.base import ContentFile
from django.db import models, transaction
from django.db.models.signals import pre_delete
from django.dispatch import receiver
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from PIL import Image, ImageOps
from sorl.thumbnail import delete

# Phone photos are scaled down to this many pixels on their longer side.
MAX_SIZE = 2000
ORIENTATION = 0x0112  # EXIF tag


def get_markdown_image_upload_path(instance, filename):
    return f"{MarkdownImage.FOLDER}{uuid4().hex}/{Path(filename).name}"


class MarkdownImage(models.Model):
    # Below MEDIA_URL; rendered Markdown shows images from here only.
    FOLDER = "markdown/"

    image = models.ImageField(_("image"), upload_to=get_markdown_image_upload_path, max_length=255)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name=_("uploaded by"),
    )
    created_at = models.DateTimeField(_("uploaded"), default=timezone.now)

    class Meta:
        verbose_name = _("embedded image")
        verbose_name_plural = _("embedded images")
        ordering = ("-created_at", "-pk")
        default_permissions = ("add", "view", "delete")

    def __str__(self):
        return Path(self.image.name).name

    @classmethod
    def create_from_upload(cls, upload, user=None):
        """Stores an uploaded image upright and at most MAX_SIZE pixels large; animations are kept as they are."""
        return cls.objects.create(image=scaled(upload), uploaded_by=user if user and user.is_authenticated else None)


def scaled(upload):
    """The upload, or a smaller or turned copy of it in the same format (JPEG for other formats)."""
    image = Image.open(upload)
    turned = image.getexif().get(ORIENTATION, 1) != 1
    if getattr(image, "is_animated", False) or (max(image.size) <= MAX_SIZE and not turned):
        upload.seek(0)
        return upload
    image_format = image.format if image.format in ("PNG", "WEBP") else "JPEG"
    image = ImageOps.exif_transpose(image)
    image.thumbnail((MAX_SIZE, MAX_SIZE))
    if image_format == "JPEG" and image.mode not in ("RGB", "L"):
        image = image.convert("RGB")
    output = BytesIO()
    image.save(output, format=image_format, quality=85)
    suffix = {"PNG": ".png", "WEBP": ".webp"}.get(image_format, ".jpg")
    return ContentFile(output.getvalue(), name=Path(upload.name).with_suffix(suffix).name)


@receiver(pre_delete, sender=MarkdownImage)
def delete_markdown_image(sender, instance, using, **kwargs):
    image = instance.image
    if image:
        def cleanup():
            delete(image, delete_file=False)
            image.delete(save=False)
        transaction.on_commit(cleanup, using=using)
