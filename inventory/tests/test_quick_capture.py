"""Capturing assets with pre-printed labels (the claim page) and the electrical inspection duty asked wherever an asset
is created (docs/label-ids.md, docs/logbook.md)."""
import datetime
import io
import shutil
import tempfile

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from .. import logbook
from ..label_ids.testing import SETTINGS, InventoryFixture, local_group, make_id
from ..label_ids.views import CAPTURE_SESSION_KEY
from ..models import Asset, Item, ItemImage, ItemLocation, LabelId, Location, LogbookEntry, LogbookTemplate


def photo():
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(buffer, "PNG")
    return SimpleUploadedFile("monitor.png", buffer.getvalue(), content_type="image/png")


def grant(user, *codenames):
    user.user_permissions.add(*Permission.objects.filter(content_type__app_label="inventory", codename__in=codenames))


@override_settings(**SETTINGS, LOGBOOK_ELECTRICAL_TOPIC="DGUV V3")
class CaptureTests(InventoryFixture, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_inventory()
        cls.member = get_user_model().objects.create_user(username="member", first_name="Mia")
        cls.member.groups.add(local_group())
        grant(cls.member, "add_itemimage")
        cls.monitor = Item.objects.create(name="Monitor 24\"", kind=Item.Kind.SERIALIZED, measurement_unit=cls.unit)
        cls.room = Location.objects.create(name="Office", short_name="OF", type=cls.kind)
        cls.first, cls.second = make_id("K7R4X"), make_id("M3P2R")

    def setUp(self):
        super().setUp()
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media)
        override = override_settings(MEDIA_ROOT=self.media)
        override.enable()
        self.addCleanup(override.disable)
        self.client.force_login(self.member)

    def url(self, lid):
        return reverse("label_id_claim", args=[lid.code])

    def capture(self, lid, **data):
        values = {"kind": "new_asset", "new_asset-item": self.monitor.pk, "new_asset-location": self.room.pk,
                  "new_asset-electrical": "yes"}
        values.update({f"new_asset-{key}": value for key, value in data.items()})
        return self.client.post(self.url(lid), values)

    def test_captures_photo_name_and_the_due_inspection_duty(self):
        response = self.capture(self.first, name="left desk", photo=photo())
        asset = Asset.objects.get()
        self.assertRedirects(response, asset.get_absolute_url() + "?captured=1", fetch_redirect_response=False)
        self.assertEqual((asset.item, asset.name, asset.location), (self.monitor, "left desk", self.room))
        self.assertEqual(LabelId.objects.get(pk=self.first.pk).asset, asset)
        image = ItemImage.objects.get()
        self.assertEqual((image.item, image.asset, image.is_primary), (self.monitor, asset, True))
        duty = LogbookEntry.objects.get(asset=asset)
        today = timezone.localdate()
        self.assertEqual((duty.kind, duty.topic, duty.occurred_on, duty.next_due, duty.performed_by),
                         (LogbookEntry.Kind.OBLIGATION, "DGUV V3", today, today, self.member))
        self.assertEqual(duty.priority, LogbookEntry.Priority.HIGH)
        # Listed as due until its first inspection.
        due = logbook.points([asset])["due"]
        self.assertEqual([(point.asset, point.topic) for point in due], [(asset, "DGUV V3")])
        # Its page offers the next label.
        self.assertContains(self.client.get(asset.get_absolute_url() + "?captured=1"), "Scan the next label")

    def test_not_electrical_gets_no_duty(self):
        self.capture(self.first, electrical="no")
        self.assertFalse(LogbookEntry.objects.exists())
        self.assertTrue(Asset.objects.exists())

    def test_the_question_has_to_be_answered(self):
        response = self.capture(self.first, electrical="")
        self.assertEqual(response.status_code, 200)
        self.assertIn("electrical", response.context["new_asset_form"].errors)
        self.assertFalse(Asset.objects.exists())

    def test_a_new_item_on_the_way(self):
        self.capture(self.first, item="new:Power strip 3-way 3 m", electrical="yes")
        strip = Item.objects.get(name="Power strip 3-way 3 m")
        self.assertEqual((strip.kind, strip.assets.count()), (Item.Kind.SERIALIZED, 1))

    def test_the_next_label_remembers_location_and_item(self):
        self.capture(self.first)
        page = self.client.get(self.url(self.second))
        self.assertEqual(page.context["new_asset_form"]["location"].initial, self.room)
        self.assertEqual(page.context["recent_items"], [{"item": self.monitor, "electrical": True}])
        self.assertContains(page, 'data-recent-item="%d"' % self.monitor.pk)
        self.assertContains(page, "data-recent-electrical")
        self.assertEqual(self.client.session[CAPTURE_SESSION_KEY], {"location": self.room.pk, "items": [self.monitor.pk]})

    def test_an_item_labels_location_comes_first(self):
        self.capture(self.first)
        page = self.client.get(self.url(self.second), {"loc": self.location.pk})
        self.assertEqual(page.context["new_asset_form"]["location"].initial, self.location)

    def test_photo_disabled_without_permission(self):
        helper = get_user_model().objects.create_user(username="helper")
        grant(helper, "claim_labelid", "add_asset", "view_labelid")
        self.client.force_login(helper)
        page = self.client.get(self.url(self.first))
        self.assertTrue(page.context["new_asset_form"].fields["photo"].disabled)
        self.assertContains(page, "You may not add photos.")
        self.capture(self.first, photo=photo())
        self.assertFalse(ItemImage.objects.exists())
        self.assertTrue(Asset.objects.exists())


@override_settings(**SETTINGS, LOGBOOK_ELECTRICAL_TOPIC="DGUV V3")
class InspectionDutyTests(InventoryFixture, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_inventory()
        cls.member = get_user_model().objects.create_user(username="member")
        cls.member.groups.add(local_group())
        cls.monitor = Item.objects.create(name="Monitor", kind=Item.Kind.SERIALIZED, measurement_unit=cls.unit)
        cls.asset = Asset.objects.create(item=cls.monitor, location=cls.location)

    def test_a_duty_can_be_due_on_its_own_date_other_entries_cannot(self):
        today = timezone.localdate()
        duty = LogbookEntry(asset=self.asset, kind=LogbookEntry.Kind.OBLIGATION, topic="DGUV V3", occurred_on=today,
                            next_due=today, performed_by=self.member)
        duty.full_clean()
        duty.next_due = today - datetime.timedelta(days=1)
        with self.assertRaises(ValidationError):
            duty.full_clean()
        inspection = LogbookEntry(asset=self.asset, kind=LogbookEntry.Kind.INSPECTION, topic="DGUV V3",
                                  result=LogbookEntry.Result.OK, occurred_on=today, next_due=today,
                                  performed_by=self.member)
        with self.assertRaises(ValidationError):
            inspection.full_clean()

    def test_template_gives_interval_and_priority(self):
        LogbookTemplate.objects.update_or_create(topic="DGUV V3", defaults={"interval_days": 365,
                                                                            "priority": LogbookEntry.Priority.MEDIUM})
        duty = logbook.start_inspection_duty(self.asset, self.member)
        self.assertEqual((duty.interval_days, duty.priority, duty.next_due),
                         (365, LogbookEntry.Priority.MEDIUM, timezone.localdate()))

    def test_new_asset_form_asks_and_presets_from_the_item(self):
        grant(self.member, "add_asset", "claim_labelid")
        self.client.force_login(self.member)
        page = self.client.get(reverse("create_asset"), {"item": self.monitor.pk})
        self.assertContains(page, "Electrical device with a mains plug?")
        self.assertIsNone(page.context["form"].fields["electrical"].initial)
        logbook.start_inspection_duty(self.asset, self.member)
        page = self.client.get(reverse("create_asset"), {"item": self.monitor.pk})
        self.assertEqual(page.context["form"].fields["electrical"].initial, "yes")
        response = self.client.post(reverse("create_asset"), {
            "item": self.monitor.pk, "location": self.location.pk, "label_choice": "generate", "electrical": "yes",
            "files-TOTAL_FORMS": "0", "files-INITIAL_FORMS": "0", "images-TOTAL_FORMS": "0",
            "images-INITIAL_FORMS": "0"})
        new = Asset.objects.exclude(pk=self.asset.pk).get()
        self.assertRedirects(response, new.get_absolute_url(), fetch_redirect_response=False)
        self.assertTrue(new.logbook.filter(kind=LogbookEntry.Kind.OBLIGATION, topic="DGUV V3").exists())

    def test_a_new_items_first_asset_gets_the_duty(self):
        grant(self.member, "add_item", "add_asset", "claim_labelid")
        self.client.force_login(self.member)
        # The question is on the page (it was missing from the first asset's layout, so nothing could be saved).
        self.assertContains(self.client.get(reverse("create_item"), {"kind": "serialized"}),
                            'name="first_asset-0-electrical"')
        data = {"kind": "serialized", "name": "Kettle", "description": "", "usage_level": "", "barcode_data": "",
                "measurement_unit": self.unit.pk,
                "itemlocation_set-TOTAL_FORMS": "1", "itemlocation_set-INITIAL_FORMS": "0",
                "itemimage_set-TOTAL_FORMS": "0", "itemimage_set-INITIAL_FORMS": "0",
                "itemfile_set-TOTAL_FORMS": "0", "itemfile_set-INITIAL_FORMS": "0",
                "first_asset-TOTAL_FORMS": "1", "first_asset-INITIAL_FORMS": "0",
                "first_asset-0-label_choice": "generate", "first_asset-0-location": self.location.pk}
        response = self.client.post(reverse("create_item"), data)
        self.assertEqual(response.status_code, 200)  # the question is not answered
        self.assertFalse(Item.objects.filter(name="Kettle").exists())
        self.client.post(reverse("create_item"), {**data, "first_asset-0-electrical": "yes"})
        kettle = Asset.objects.get(item__name="Kettle")
        self.assertTrue(kettle.logbook.filter(kind=LogbookEntry.Kind.OBLIGATION, topic="DGUV V3").exists())

    def test_an_item_that_becomes_serialized_is_asked_too(self):
        grant(self.member, "change_item", "change_stock", "add_asset", "claim_labelid")
        self.client.force_login(self.member)
        ItemLocation.objects.create(item=self.item, location=self.location, amount=1)
        url = reverse("serialize_item", args=[self.item.pk])
        self.assertContains(self.client.get(url), 'name="electrical"')
        self.assertEqual(self.client.post(url, {"label_choice": "generate"}).status_code, 400)
        self.assertFalse(Asset.objects.filter(item=self.item).exists())
        self.client.post(url, {"label_choice": "generate", "electrical": "yes"})
        asset = Asset.objects.get(item=self.item)
        self.assertTrue(asset.logbook.filter(kind=LogbookEntry.Kind.OBLIGATION, topic="DGUV V3").exists())
        self.assertTrue(LabelId.objects.filter(asset=asset).exists())

    def test_the_admin_asks_too(self):
        self.client.force_login(get_user_model().objects.create_superuser(username="admin"))
        url = reverse("admin:inventory_asset_add")
        logbook.start_inspection_duty(self.asset, self.member)
        page = self.client.get(url, {"item": self.monitor.pk})
        self.assertContains(page, 'name="electrical"')
        self.assertEqual(page.context["adminform"].form.fields["electrical"].initial, "yes")  # as its item's assets
        self.assertNotContains(self.client.get(reverse("admin:inventory_asset_change", args=[self.asset.pk])),
                               'name="electrical"')
        data = {"item": self.monitor.pk, "location": self.location.pk, "usage_level": "",
                "files-TOTAL_FORMS": "0", "files-INITIAL_FORMS": "0", "images-TOTAL_FORMS": "0",
                "images-INITIAL_FORMS": "0", "change_log-TOTAL_FORMS": "0", "change_log-INITIAL_FORMS": "0",
                "electrical": "yes"}
        self.assertEqual(self.client.post(url, data).status_code, 302)
        new = Asset.objects.exclude(pk=self.asset.pk).get()
        self.assertTrue(new.logbook.filter(kind=LogbookEntry.Kind.OBLIGATION, topic="DGUV V3").exists())
        self.assertTrue(LabelId.objects.filter(asset=new).exists())
