import datetime
from io import BytesIO
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.forms import ModelForm
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from .. import forms, markdown
from ..label_ids.testing import SETTINGS, InventoryFixture
from ..models import Item, MarkdownImage, Asset
from ..templatetags.mytemplatetags import markdown as render
from ..widgets import MarkdownEditor


def image_file(size=(40, 30), image_format="PNG", name="photo.png", exif=None):
    content = BytesIO()
    Image.new("RGB", size, "blue").save(content, format=image_format, **({"exif": exif} if exif else {}))
    return SimpleUploadedFile(name, content.getvalue(), content_type=f"image/{image_format.lower()}")


@override_settings(**SETTINGS)
class MarkdownImageTests(InventoryFixture, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_inventory()
        cls.writer = get_user_model().objects.create_user(username="writer")
        cls.writer.user_permissions.add(Permission.objects.get(codename="add_markdownimage"))
        cls.reader = get_user_model().objects.create_user(username="reader")

    def setUp(self):
        super().setUp()
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        media = override_settings(MEDIA_ROOT=directory.name)
        media.enable()
        self.addCleanup(media.disable)

    def upload(self, file):
        return self.client.post(reverse("markdown_image_upload"), {"image": file})

    def test_uploading_needs_the_permission(self):
        self.assertEqual(self.upload(image_file()).status_code, 403)
        self.client.force_login(self.reader)
        self.assertEqual(self.upload(image_file()).status_code, 403)
        self.assertFalse(MarkdownImage.objects.exists())

    def test_an_uploaded_image_is_embedded_by_its_url(self):
        self.client.force_login(self.writer)
        response = self.upload(image_file())
        image = MarkdownImage.objects.get()
        self.assertEqual(response.json(), {"ok": True, "url": image.image.url})
        self.assertTrue(image.image.url.startswith(markdown.image_url_prefix()))
        self.assertEqual(image.uploaded_by, self.writer)
        html = render(f"Look: ![front]({image.image.url})")
        self.assertInHTML(f'<img alt="front" src="{image.image.url}">', html)

    def test_large_and_turned_photos_are_stored_smaller_and_upright(self):
        self.client.force_login(self.writer)
        self.upload(image_file((3000, 1000), "JPEG", "big.jpg"))
        exif = Image.Exif()
        exif[0x0112] = 6  # turned by 90°
        self.upload(image_file((40, 30), "JPEG", "turned.jpg", exif=exif))
        turned, big = MarkdownImage.objects.order_by("-pk")
        with Image.open(big.image) as stored:
            self.assertEqual(stored.size, (2000, 667))
        with Image.open(turned.image) as stored:
            self.assertEqual(stored.size, (30, 40))

    def test_files_that_are_no_images_are_refused(self):
        self.client.force_login(self.writer)
        response = self.upload(SimpleUploadedFile("notes.txt", b"not an image", content_type="text/plain"))
        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.json())
        self.assertFalse(MarkdownImage.objects.exists())

    def test_images_from_elsewhere_are_not_shown(self):
        prefix = markdown.image_url_prefix()
        for text in ("![x](https://example.org/tracker.png)", "![x](/media/documents/a/b.png)",
                     f"![x]({prefix}../documents/a/b.png)", '<img src="x" onerror="alert(1)">'):
            with self.subTest(text=text):
                self.assertNotIn("<img", render(text))

    def test_unused_images_are_removed_after_a_day(self):
        def stored(age_days):
            image = MarkdownImage.objects.create(image=image_file())
            MarkdownImage.objects.filter(pk=image.pk).update(created_at=timezone.now() - datetime.timedelta(days=age_days))
            return image
        unused, recent = stored(2), stored(0)
        in_description, in_notes, in_deleted_item = stored(2), stored(2), stored(2)
        Item.objects.filter(pk=self.item.pk).update(description=f"![]({in_description.image.url})")
        kind = Item.objects.create(name="Lamp", kind=Item.Kind.SERIALIZED, measurement_unit=self.unit)
        Asset.objects.create(item=kind, location=self.location, notes=f"![]({in_notes.image.url})")
        deleted = Item.objects.create(name="Old", description=f"![]({in_deleted_item.image.url})",
                                      measurement_unit=self.unit)
        deleted.delete()
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(markdown.remove_unused_images(), 1)
        self.assertEqual(set(MarkdownImage.objects.all()), {recent, in_description, in_notes, in_deleted_item})
        self.assertFalse(unused.image.storage.exists(unused.image.name))


class MarkdownFieldTests(TestCase):
    def test_every_form_edits_markdown_fields_with_the_editor(self):
        fields = {(label.split(".")[1].lower(), field) for label, field in markdown.MARKDOWN_FIELDS}

        def subclasses(cls):
            for subclass in cls.__subclasses__():
                yield subclass
                yield from subclasses(subclass)

        checked = 0
        for form_class in set(subclasses(ModelForm)):
            if not form_class.__module__.startswith("inventory."):
                continue
            model = form_class._meta.model
            for name, field in form_class.base_fields.items():
                if model is not None and (model._meta.model_name, name) in fields:
                    checked += 1
                    with self.subTest(form=form_class.__name__, field=name):
                        self.assertIsInstance(field.widget, MarkdownEditor)
        self.assertGreaterEqual(checked, 3)

    def test_pages_load_the_jquery_of_django_not_jquery_2(self):
        """jQuery 2's find() sets an id on the searched element; with django-autocomplete-light watching the page,
        the editor took that for typing, without end (Firefox and Safari hung on Enter)."""
        from pathlib import Path
        from django.conf import settings
        roots = [Path(settings.BASE_DIR) / name for name in ("inventory", "templates", "label_printing", "maps")]
        for path in (path for root in roots for path in root.rglob("*.html")):
            with self.subTest(template=str(path)):
                self.assertNotIn("static_jquery", path.read_text())
