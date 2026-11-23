from unittest import mock

from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import Team
from ..label_ids.testing import SETTINGS
from ..models import Category, Item, Location, LogbookEntry, Asset
from .test_logbook import TODAY, Kind, LogbookFixture, Result, days, grant


@override_settings(**SETTINGS, LOGBOOK_DUE_SOON_DAYS=30)
class AssetListTests(LogbookFixture, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_logbook()
        cls.tools = Category.objects.create(name="Tools")
        cls.power = Category.objects.create(name="Power tools", parent_category=cls.tools)
        cls.drill.category = cls.power
        cls.drill.save()
        cls.shelf = Location.objects.create(name="Shelf", short_name="S", type=cls.kind, parent_location=cls.location)
        cls.store = Location.objects.create(name="Store", short_name="ST", type=cls.kind)
        cls.ladder = Item.objects.create(name="Ladder", kind=Item.Kind.SERIALIZED, measurement_unit=cls.unit)
        cls.on_shelf = Asset.objects.create(item=cls.drill, location=cls.shelf, name="blue")
        cls.in_store = Asset.objects.create(item=cls.ladder, location=cls.store)
        cls.wood = Team.objects.create(group=Group.objects.create(name="Wood"))
        cls.url = reverse("assets")

    def setUp(self):
        super().setUp()
        today = mock.patch("django.utils.timezone.localdate", return_value=TODAY)
        today.start()
        self.addCleanup(today.stop)

    def shown(self, response):
        return [entry.obj for entry in response.context["entries"]]

    def test_public_all_assets_in_the_inventory_by_item(self):
        self.other.dispose(Asset.DisposalReason.SCRAPPED)
        response = self.client.get(self.url)
        self.assertEqual(response.context["view"], "all")
        self.assertEqual(self.shown(response), [self.asset, self.on_shelf, self.in_store])
        self.assertNotContains(response, 'name="view"')  # "Mine" only when logged in
        self.assertContains(response, 'name="location"')
        self.assertContains(response, f'href="{self.url}"')  # in the navbar's Items menu
        self.assertContains(response, 'class="result-list')  # result rows as in the search
        self.assertContains(response, 'class="result-link"')  # the name a link, its ZAMid or number after it

    def test_filter_by_location_with_what_is_in_it_and_by_category_with_subcategories(self):
        by_location = self.client.get(self.url, {"location": self.location.pk})
        self.assertEqual(set(self.shown(by_location)), {self.asset, self.other, self.on_shelf})
        self.assertEqual(self.shown(self.client.get(self.url, {"location": self.shelf.pk})), [self.on_shelf])
        self.assertEqual(len(self.shown(self.client.get(self.url, {"category": self.tools.pk}))), 3)
        both = self.client.get(self.url, {"category": self.tools.pk, "location": self.store.pk})
        self.assertEqual(self.shown(both), [])
        self.assertContains(both, "No assets match.")

    def test_mine_is_the_default_for_the_responsible(self):
        self.wood.group.user_set.add(self.member)
        self.store.responsible_teams.add(self.wood)
        self.client.force_login(self.member)
        response = self.client.get(self.url)
        self.assertEqual((response.context["view"], self.shown(response)), ("mine", [self.in_store]))
        self.assertEqual(len(self.shown(self.client.get(self.url, {"view": "all"}))), 4)
        self.client.force_login(self.inspector)
        response = self.client.get(self.url, {"view": "mine"})
        self.assertEqual(self.shown(response), [])
        self.assertContains(response, "You are not responsible for any asset.")

    def test_the_logbook_in_brief_and_needing_attention(self):
        self.entry(Kind.FAILURE, asset=self.other, text="Smoke")
        self.entry(Kind.INSPECTION, on=days(-1), topic="DGUV V3", result=Result.OK, interval_days=365,
                   priority=LogbookEntry.Priority.HIGH)
        response = self.client.get(self.url)
        self.assertNotContains(response, "reported on")  # logbooks are not public
        self.assertNotContains(response, 'name="attention"')
        self.assertEqual(len(self.shown(self.client.get(self.url, {"attention": "on"}))), 4)  # no filter by them
        grant(self.member, "view_logbookentry")
        self.client.force_login(self.member)
        response = self.client.get(self.url, {"view": "all"})
        self.assertContains(response, "reported on")
        self.assertContains(response, "DGUV V3: next on")
        self.assertNotContains(response, "Kim Tester")
        attention = self.client.get(self.url, {"attention": "on", "view": "all"})
        self.assertEqual(self.shown(attention), [self.other])

    def test_only_the_results_for_the_live_filter(self):
        response = self.client.get(self.url, {"location": self.store.pk, "partial": "1"})
        self.assertTemplateUsed(response, "inventory/asset_results.html")
        self.assertTemplateNotUsed(response, "inventory/asset_list.html")
        self.assertContains(response, self.in_store.get_absolute_url())

    def test_more_rows_while_scrolling_without_losing_the_filters(self):
        for _number in range(50):
            Asset.objects.create(item=self.ladder, location=self.store)
        response = self.client.get(self.url, {"location": self.store.pk, "partial": "1"})
        self.assertEqual((len(self.shown(response)), response.context["count"]), (50, 51))
        self.assertContains(response, f'data-result-next="{self.url}?location={self.store.pk}&amp;offset=50"')
        more = self.client.get(self.url, {"location": self.store.pk, "offset": 50, "partial": "1"})
        self.assertTemplateUsed(more, "inventory/results/more.html")  # added to the list by results.js
        self.assertEqual(len(self.shown(more)), 1)
        self.assertIsNone(more.context["next_url"])

    def test_the_navbar_is_named_after_the_page_of_its_items_menu(self):
        response = self.client.get(self.url)
        self.assertContains(response, f'<a class="nav-link app-nav-menu active" href="{self.url}" aria-current="true"')
        response = self.client.get(self.asset.get_absolute_url())
        self.assertContains(response, f'<a class="nav-link app-nav-menu active" href="{self.url}" aria-current="true"')
        self.assertContains(self.client.get(reverse("index_items")),
                            f'<a class="nav-link app-nav-menu active" href="{reverse("index_items")}" aria-current="true"')
        self.assertContains(self.client.get(reverse("index_locations")),
                            f'<a class="nav-link app-nav-menu" href="{reverse("index_items")}"')
