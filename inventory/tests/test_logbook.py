import datetime
from tempfile import TemporaryDirectory
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import Team
from .. import logbook
from ..actor import acting_as
from ..label_ids.testing import SETTINGS, InventoryFixture
from ..models import ChangeLog, Item, Location, LocationType, LogbookEntry, UniqueItem, add_months

Kind, Result, Priority = LogbookEntry.Kind, LogbookEntry.Result, LogbookEntry.Priority
TODAY = datetime.date(2026, 6, 15)


def grant(user, *codenames):
    user.user_permissions.add(*Permission.objects.filter(content_type__app_label="inventory", codename__in=codenames))


def days(count):
    return TODAY + datetime.timedelta(days=count)


class LogbookFixture(InventoryFixture):
    @classmethod
    def create_logbook(cls):
        cls.create_inventory()
        User = get_user_model()
        # Invented people only.
        cls.inspector = User.objects.create_user(username="inspector", first_name="Kim", last_name="Tester",
                                                 email="kim@example.org")
        cls.member = User.objects.create_user(username="member", first_name="Alex", last_name="Example",
                                              email="alex@example.org")
        cls.drill = Item.objects.create(name="Cordless drill", kind=Item.Kind.SERIALIZED, measurement_unit=cls.unit)
        cls.unique_item = UniqueItem.objects.create(item=cls.drill, location=cls.location)
        cls.other = UniqueItem.objects.create(item=cls.drill, location=cls.location)

    def entry(self, kind, on=TODAY, unique_item=None, **fields):
        fields.setdefault("performed_by", self.inspector)
        entry = LogbookEntry(unique_item=unique_item or self.unique_item, kind=kind, occurred_on=on, **fields)
        with mock.patch("django.utils.timezone.localdate", return_value=TODAY):
            entry.full_clean()
        entry.save()
        return entry


@override_settings(**SETTINGS, LOGBOOK_DUE_SOON_DAYS=30)
class LogbookEntryTests(LogbookFixture, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_logbook()

    def test_add_months_keeps_the_day_or_takes_the_last_one(self):
        self.assertEqual(add_months(datetime.date(2026, 1, 31), 1), datetime.date(2026, 2, 28))
        self.assertEqual(add_months(datetime.date(2027, 12, 31), 2), datetime.date(2028, 2, 29))
        self.assertEqual(add_months(datetime.date(2026, 11, 15), 14), datetime.date(2028, 1, 15))

    def test_next_due_from_the_interval(self):
        entry = self.entry(Kind.INSPECTION, topic=" DGUV   V3 ", result=Result.OK, interval_months=12)
        self.assertEqual(entry.topic, "DGUV V3")
        self.assertEqual(entry.next_due, datetime.date(2027, 6, 15))
        duty = self.entry(Kind.OBLIGATION, topic="Chain", interval_months=3)
        self.assertEqual(duty.next_due, datetime.date(2026, 9, 15))

    def test_a_defect_has_no_next_due_date(self):
        entry = self.entry(Kind.INSPECTION, topic="DGUV V3", result=Result.DEFECT, interval_months=12)
        self.assertIsNone(entry.next_due)
        with self.assertRaises(ValidationError) as raised:
            self.entry(Kind.INSPECTION, topic="DGUV V3", result=Result.DEFECT, next_due=days(10))
        self.assertIn("next_due", raised.exception.message_dict)

    def test_fields_must_fit_the_kind(self):
        cases = [
            (Kind.INSPECTION, {}, {"topic", "result"}),
            (Kind.OBLIGATION, {"topic": "X", "result": Result.OK}, {"result"}),
            (Kind.NOTE, {"topic": "X", "interval_months": 3, "priority": Priority.HIGH}, {"topic", "interval_months",
                                                                                          "priority"}),
            (Kind.MAINTENANCE, {"topic": "X", "result": Result.OK, "follow_up_on": days(5)}, {"follow_up_on"}),
            (Kind.NOTE, {"follow_up_on": TODAY}, {"follow_up_on"}),
            (Kind.NOTE, {"on": days(1)}, {"occurred_on"}),
            (Kind.NOTE, {"performed_by": None}, {"performed_by_name"}),
        ]
        for kind, fields, errors in cases:
            with self.subTest(kind=kind, fields=fields), self.assertRaises(ValidationError) as raised:
                self.entry(kind, **fields)
            self.assertEqual(set(raised.exception.message_dict), errors)
        self.entry(Kind.NOTE, performed_by=None, performed_by_name="Outside company")

    def test_no_entries_for_removed_unique_items(self):
        self.other.dispose(UniqueItem.DisposalReason.SCRAPPED)
        with self.assertRaises(ValidationError) as raised:
            self.entry(Kind.NOTE, unique_item=self.other)
        self.assertIn("unique_item", raised.exception.message_dict)

    def test_a_follow_up_is_settled_on_the_same_unique_item_only(self):
        pending = self.entry(Kind.FAILURE, follow_up_on=days(7))
        plain = self.entry(Kind.NOTE)
        with self.assertRaises(ValidationError) as raised:
            self.entry(Kind.NOTE, unique_item=self.other, follow_up_of=pending)
        self.assertIn("follow_up_of", raised.exception.message_dict)
        with self.assertRaises(ValidationError):
            self.entry(Kind.NOTE, follow_up_of=plain)
        self.entry(Kind.REPAIR, follow_up_of=pending)

    def test_the_account_name_is_kept(self):
        entry = self.entry(Kind.NOTE)
        self.assertEqual(entry.performed_by_name, "Kim Tester")

    def test_a_deleted_account_stays_named_on_inspection_entries_only(self):
        inspection = self.entry(Kind.INSPECTION, topic="DGUV V3", result=Result.OK, interval_months=12)
        duty = self.entry(Kind.OBLIGATION, topic="Chain", interval_months=3)
        failure = self.entry(Kind.FAILURE)
        other_person = self.entry(Kind.NOTE, performed_by=self.member)
        self.inspector.delete()
        for entry, name in ((inspection, "Kim Tester"), (duty, "Kim Tester"), (failure, ""),
                            (other_person, "Alex Example")):
            entry.refresh_from_db()
            self.assertEqual(entry.performed_by_name, name)
        self.assertIsNone(failure.performed_by_id)

    def test_the_migration_grants_the_local_and_the_active_group(self):
        local = Group.objects.get(name=settings.LOCAL_GROUP_NAME)
        active = Group.objects.get(name=settings.CHANGE_LOG_ACTOR_GROUP)
        logbook_permissions = lambda group: set(group.permissions.filter(
            content_type__model__in=("logbookentry", "markdownimage")).values_list("codename", flat=True))
        self.assertEqual(logbook_permissions(local), {"add_logbookentry", "add_markdownimage"})
        self.assertEqual(logbook_permissions(active), {"view_logbooks"})

    def test_entries_are_in_the_change_log_with_what_they_said(self):
        with acting_as(self.member):
            entry = self.entry(Kind.INSPECTION, topic="DGUV V3", result=Result.OK, interval_months=12)
        log = ChangeLog.objects.get(subject_type="logbookentry", subject_id=entry.pk)
        self.assertEqual((log.action, log.unique_item, log.actor), (ChangeLog.Action.CREATED, self.unique_item,
                                                                    self.member))
        self.assertEqual(log.subject_label, "Inspection: DGUV V3")
        fields = {change["field"]: change["after"] for change in log.changes}
        self.assertEqual(set(fields), {"kind", "topic", "result", "occurred_on", "interval_months", "next_due"})
        self.assertNotIn("Kim", str(log.changes))
        # Telling the responsible people is no change.
        LogbookEntry.objects.get(pk=entry.pk).save()
        self.assertEqual(ChangeLog.objects.filter(subject_type="logbookentry").count(), 1)
        pk = entry.pk
        entry.delete()
        deleted = ChangeLog.objects.get(subject_type="logbookentry", subject_id=pk, action=ChangeLog.Action.DELETED)
        self.assertEqual(deleted.unique_item, self.unique_item)
        self.assertEqual({change["field"]: change["before"] for change in deleted.changes}["topic"], "DGUV V3")


@override_settings(**SETTINGS, LOGBOOK_DUE_SOON_DAYS=30)
class LogbookStatusTests(LogbookFixture, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_logbook()

    def status(self, unique_item=None):
        return logbook.statuses([unique_item or self.unique_item], TODAY)[(unique_item or self.unique_item).pk]

    def test_an_inspection_duty_starts_with_any_of_its_entries(self):
        self.assertEqual(self.status().duties, [])
        self.entry(Kind.OBLIGATION, on=days(-80), topic="DGUV V3", interval_months=3)
        duty, = self.status().duties
        self.assertEqual((duty.due_on, duty.state), (add_months(days(-80), 3), "soon"))

    def test_the_latest_entry_of_a_topic_decides(self):
        self.entry(Kind.INSPECTION, on=days(-400), topic="DGUV V3", result=Result.OK, interval_months=12)
        self.assertEqual(self.status().duties[0].state, "due")
        self.entry(Kind.INSPECTION, on=days(-10), topic="dguv v3", result=Result.DEFECT)
        duty, = self.status().duties
        self.assertEqual((duty.state, duty.due_on), ("defect", days(-10)))
        self.assertTrue(self.status().needs_attention)
        self.entry(Kind.INSPECTION, on=days(-2), topic="DGUV V3", result=Result.OK, interval_months=12)
        duty, = self.status().duties
        self.assertEqual((duty.state, duty.due_on), ("ok", add_months(days(-2), 12)))
        self.assertFalse(self.status().needs_attention)

    def test_an_entry_made_later_about_an_earlier_day_does_not_hide_a_newer_one(self):
        self.entry(Kind.INSPECTION, on=days(-5), topic="DGUV V3", result=Result.OK, interval_months=12)
        self.entry(Kind.INSPECTION, on=days(-300), topic="DGUV V3", result=Result.DEFECT)
        self.assertEqual(self.status().duties[0].state, "ok")

    def test_topics_are_separate_and_a_duty_can_end(self):
        self.entry(Kind.OBLIGATION, topic="DGUV V3", interval_months=12)
        self.entry(Kind.MAINTENANCE, on=days(-60), topic="Chain", result=Result.OK, interval_months=1)
        self.assertEqual([duty.topic for duty in self.status().duties], ["Chain", "DGUV V3"])
        self.entry(Kind.OBLIGATION, topic="Chain")
        self.assertEqual([duty.topic for duty in self.status().duties], ["DGUV V3"])

    def test_a_failure_stays_open_until_a_repair_or_a_passed_inspection(self):
        self.entry(Kind.FAILURE, on=days(-3))
        self.assertIsNotNone(self.status().failure)
        self.entry(Kind.NOTE, on=days(-2))
        self.assertIsNotNone(self.status().failure)
        self.entry(Kind.REPAIR, on=days(-1))
        self.assertIsNone(self.status().failure)
        self.entry(Kind.FAILURE, on=days(-1))
        self.entry(Kind.INSPECTION, topic="DGUV V3", result=Result.DEFECT)
        self.assertIsNotNone(self.status().failure)
        self.entry(Kind.INSPECTION, topic="DGUV V3", result=Result.OK)
        self.assertIsNone(self.status().failure)

    def test_a_follow_up_is_pending_until_settled(self):
        pending = self.entry(Kind.INCIDENT, on=days(-5), follow_up_on=days(-1))
        later = self.entry(Kind.NOTE, on=days(-5), follow_up_on=days(20))
        self.assertEqual(self.status().follow_ups, [pending, later])
        self.assertEqual(self.status().due_follow_ups, [pending])
        self.entry(Kind.NOTE, follow_up_of=pending)
        self.assertEqual(self.status().follow_ups, [later])

    def test_points_are_grouped_with_the_highest_priority_first(self):
        self.entry(Kind.FAILURE, unique_item=self.other, on=days(-1))
        self.entry(Kind.OBLIGATION, on=days(-400), topic="Brakes", interval_months=12)
        self.entry(Kind.OBLIGATION, on=days(-400), topic="Guard", interval_months=12, priority=Priority.MEDIUM)
        self.entry(Kind.OBLIGATION, on=days(-400), topic="DGUV V3", interval_months=12, priority=Priority.HIGH)
        self.entry(Kind.OBLIGATION, on=days(-300), topic="Label", interval_months=12)
        self.entry(Kind.NOTE, on=days(-1), follow_up_on=TODAY)
        self.entry(Kind.NOTE, on=days(-1), follow_up_on=days(200))
        groups = logbook.points([self.unique_item, self.other], horizon_days=None, today=TODAY)
        self.assertEqual([(p.kind, p.unique_item) for p in groups["open"]], [("failure", self.other)])
        self.assertEqual([p.topic for p in groups["due"]], ["DGUV V3", "Guard", "Brakes"])
        self.assertEqual(self.status().priority, Priority.HIGH)
        self.assertEqual([p.kind for p in groups["follow_up"]], ["follow_up"])
        self.assertEqual([(p.kind, p.topic) for p in groups["upcoming"]], [("duty", "Label"), ("follow_up", "")])
        limited = logbook.points([self.unique_item], horizon_days=30, today=TODAY)
        self.assertEqual(limited["upcoming"], [])

    def test_removed_unique_items_are_no_candidates(self):
        self.entry(Kind.FAILURE)
        self.entry(Kind.FAILURE, unique_item=self.other)
        self.assertEqual(set(logbook.candidates()), {self.unique_item, self.other})
        self.other.dispose(UniqueItem.DisposalReason.SCRAPPED)
        self.assertEqual(list(logbook.candidates()), [self.unique_item])


@override_settings(**SETTINGS, LOGBOOK_FALLBACK_EMAIL="safety@example.org, board@example.org")
class ResponsibilityTests(LogbookFixture, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_logbook()
        cls.wood = Team.objects.create(group=Group.objects.create(name="Wood"), emails="wood@example.org")
        cls.metal = Team.objects.create(group=Group.objects.create(name="Metal"),
                                        emails="metal@example.org\nmetal-leads@example.org")
        cls.quiet = Team.objects.create(group=Group.objects.create(name="Quiet"))
        cls.shelf = cls.location.__class__.objects.create(name="Shelf", short_name="S", type=cls.kind,
                                                          parent_location=cls.location)

    def fresh(self, unique_item):
        return UniqueItem.objects.select_related("responsible_user", "responsible_team", "location").get(
            pk=unique_item.pk)

    def test_the_unique_item_then_its_location_then_the_fallback(self):
        self.assertEqual(logbook.responsible(self.fresh(self.unique_item)).addresses,
                         ["safety@example.org", "board@example.org"])
        self.location.responsible_teams.add(self.metal)
        found = logbook.responsible(self.fresh(self.unique_item))
        self.assertEqual((found.level, found.addresses), ("location", ["metal@example.org", "metal-leads@example.org"]))
        UniqueItem.objects.filter(pk=self.unique_item.pk).update(responsible_user=self.member, responsible_team=self.wood)
        found = logbook.responsible(self.fresh(self.unique_item))
        self.assertEqual((found.level, found.addresses), ("unique_item", ["alex@example.org", "wood@example.org"]))

    def test_the_location_team_is_inherited(self):
        self.location.responsible_teams.add(self.wood)
        UniqueItem.objects.filter(pk=self.unique_item.pk).update(location=self.shelf)
        self.assertEqual(logbook.responsible(self.fresh(self.unique_item)).addresses, ["wood@example.org"])

    def test_who_has_no_address_is_passed_over_for_notifications(self):
        self.member.is_active = False
        self.member.save()
        UniqueItem.objects.filter(pk=self.unique_item.pk).update(responsible_user=self.member,
                                                                 responsible_team=self.quiet)
        self.location.responsible_teams.add(self.wood)
        unique_item = self.fresh(self.unique_item)
        self.assertEqual(logbook.responsible(unique_item).addresses, ["wood@example.org"])
        # Still responsible, as far as their list goes.
        self.assertEqual(logbook.responsible(unique_item, notify=False).level, "unique_item")

    def test_mine_by_person_team_or_location_team(self):
        self.quiet.group.user_set.add(self.inspector)
        self.wood.group.user_set.add(self.inspector)
        third = UniqueItem.objects.create(item=self.drill, location=self.shelf)
        UniqueItem.objects.filter(pk=self.unique_item.pk).update(responsible_user=self.inspector)
        UniqueItem.objects.filter(pk=self.other.pk).update(responsible_team=self.quiet)
        mine = lambda user: set(UniqueItem.objects.filter(logbook.responsible_filter(user)))
        self.assertEqual(mine(self.inspector), {self.unique_item, self.other})
        self.location.responsible_teams.add(self.wood)
        self.assertEqual(mine(self.inspector), {self.unique_item, self.other, third})
        self.assertEqual(mine(self.member), set())
        self.assertEqual(set(UniqueItem.objects.filter(logbook.responsible_filter(AnonymousUser()))), set())

    def test_mine_stops_where_responsible_does(self):
        # A room with its own code does not inherit the teams of the level it is on; what is in it does.
        level = Location.objects.create(name="Level", short_name="L1",
                                        type=LocationType.objects.create(name="Level", unique=True, structure="level"))
        room = Location.objects.create(name="Room", short_name="R1", parent_location=level,
                                       type=LocationType.objects.create(name="Coded room", unique=True, structure="room"))
        box = Location.objects.create(name="Box", short_name="B1", parent_location=room, type=self.kind)
        level.responsible_teams.add(self.wood)
        self.wood.group.user_set.add(self.inspector)
        on_level, in_room, in_box = (UniqueItem.objects.create(item=self.drill, location=where)
                                     for where in (level, room, box))
        mine = set(UniqueItem.objects.filter(logbook.responsible_filter(self.inspector)))
        self.assertEqual(mine, {on_level})
        room.responsible_teams.add(self.wood)
        mine = set(UniqueItem.objects.filter(logbook.responsible_filter(self.inspector)))
        self.assertEqual(mine, {on_level, in_room, in_box})
        for unique_item in (on_level, in_room, in_box):  # the same as responsible() says
            self.assertIn(self.wood, logbook.responsible(self.fresh(unique_item), notify=False).teams)


@override_settings(**SETTINGS)
class LogbookAdminTests(LogbookFixture, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_logbook()
        cls.staff = get_user_model().objects.create_user(username="staff", is_staff=True)
        grant(cls.staff, "view_logbookentry", "view_uniqueitem")

    def test_entries_are_read_only_and_deleted_with_the_permission(self):
        entry = self.entry(Kind.NOTE, text="Handle loose")
        self.client.force_login(self.staff)
        change = reverse("admin:inventory_logbookentry_change", args=[entry.pk])
        page = self.client.get(change)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'name="_save"')
        self.assertNotContains(page, "Kim Tester")  # who did it needs view_changelog_actor
        self.assertEqual(self.client.post(change, {"text": "changed"}).status_code, 403)
        delete = reverse("admin:inventory_logbookentry_delete", args=[entry.pk])
        self.assertEqual(self.client.post(delete, {"post": "yes"}).status_code, 403)
        grant(self.staff, "delete_logbookentry", "view_changelog_actor")
        self.assertContains(self.client.get(change), "Kim Tester")
        self.client.post(delete, {"post": "yes"})
        self.assertFalse(LogbookEntry.objects.filter(pk=entry.pk).exists())
        log = ChangeLog.objects.get(subject_type="logbookentry", action=ChangeLog.Action.DELETED)
        self.assertEqual((log.actor, log.source), (self.staff, ChangeLog.Source.ADMIN))


@override_settings(**SETTINGS)
class LogbookViewTests(LogbookFixture, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_logbook()
        grant(cls.member, "add_logbookentry")
        grant(cls.inspector, "add_logbookentry", "record_inspection")
        cls.viewer = get_user_model().objects.create_user(username="viewer")
        cls.page = reverse("view_unique_item", args=[cls.unique_item.pk])
        cls.add = reverse("add_logbook_entry", args=[cls.unique_item.pk])

    def setUp(self):
        super().setUp()
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        media = override_settings(MEDIA_ROOT=directory.name)
        media.enable()
        self.addCleanup(media.disable)

    def post(self, user, **data):
        self.client.force_login(user)
        return self.client.post(self.add, {"occurred_on": TODAY.isoformat(), **data})

    def test_the_page_shows_the_logbook_and_who_did_it_only_with_the_permission(self):
        self.entry(Kind.INSPECTION, on=days(-400), topic="DGUV V3", result=Result.OK, interval_months=12,
                   priority=Priority.HIGH, text="All **fine**")
        page = self.client.get(self.page)
        self.assertContains(page, 'id="logbook"')
        self.assertContains(page, "<strong>fine</strong>", html=True)
        self.assertContains(page, "Check the logbook before using it")
        self.assertContains(page, 'class="logbook-priority logbook-priority-high"')
        self.assertNotContains(page, "Kim Tester")
        self.assertNotContains(page, 'id="logbook-modal"')
        self.assertNotContains(page, "New logbook entry")  # guests do not see what they cannot do
        self.client.force_login(self.viewer)
        page = self.client.get(self.page)
        self.assertContains(page, "New logbook entry")  # as a disabled button
        self.assertNotContains(page, 'id="logbook-modal"')
        grant(self.viewer, "view_changelog_actor")
        self.assertContains(self.client.get(self.page), "Kim Tester")

    def test_the_dialog_offers_inspections_only_with_the_permission(self):
        self.client.force_login(self.member)
        page = self.client.get(self.page)
        self.assertContains(page, 'id="logbook-modal"')
        self.assertContains(page, '<option value="failure">')
        self.assertNotContains(page, '<option value="inspection">')
        self.client.force_login(self.inspector)
        self.assertContains(self.client.get(self.page), '<option value="inspection">')

    def test_entering_a_failure(self):
        response = self.post(self.member, kind=Kind.FAILURE, text="Does not start", follow_up_on=days(7),
                             topic="ignored", interval_months="3", priority="2")
        self.assertRedirects(response, self.page + "#logbook", fetch_redirect_response=False)
        entry = LogbookEntry.objects.get()
        self.assertEqual((entry.kind, entry.performed_by, entry.performed_by_name, entry.topic, entry.interval_months,
                          entry.follow_up_on, entry.priority),
                         (Kind.FAILURE, self.member, "Alex Example", "", None, days(7), None))

    def test_inspections_need_the_permission(self):
        response = self.post(self.member, kind=Kind.INSPECTION, topic="DGUV V3", result=Result.OK)
        self.assertEqual(response.status_code, 400)
        self.assertFalse(LogbookEntry.objects.exists())
        self.post(self.inspector, kind=Kind.INSPECTION, topic="DGUV V3", result=Result.OK, interval_months="12",
                  performed_by_name="Outside Electrics Ltd", priority="2")
        entry = LogbookEntry.objects.get()
        self.assertEqual((entry.performed_by, entry.performed_by_name, entry.next_due, entry.priority),
                         (None, "Outside Electrics Ltd", add_months(TODAY, 12), Priority.HIGH))
        self.post(self.inspector, kind=Kind.MAINTENANCE, topic="Chain", result=Result.OK, priority="")
        self.assertIsNone(LogbookEntry.objects.get(topic="Chain").priority)  # optional: no priority is the lowest
        self.assertEqual(self.post(self.inspector, kind=Kind.MAINTENANCE, topic="Chain", result=Result.OK,
                                   priority="0").status_code, 400)  # there is no explicit low priority

    def test_mistakes_show_the_page_again(self):
        response = self.post(self.inspector, kind=Kind.INSPECTION, topic="", result=Result.OK)
        self.assertEqual(response.status_code, 400)
        self.assertTemplateUsed(response, "inventory/logbook_entry_form.html")
        self.assertContains(response, "Name what is inspected or maintained.", status_code=400)

    def test_files_are_kept_internal_by_default(self):
        self.post(self.inspector, kind=Kind.INSPECTION, topic="DGUV V3", result=Result.OK, files_internal="on",
                  files=[SimpleUploadedFile("report.pdf", b"%PDF-1.4"), SimpleUploadedFile("values.txt", b"0.3 MOhm")])
        files = LogbookEntry.objects.get().files.all()
        self.assertEqual(sorted(file.display_name for file in files), ["report.pdf", "values.txt"])
        self.assertTrue(all(file.internal for file in files))
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(files[0].get_absolute_url()).status_code, 403)
        grant(self.member, "view_internal_details")
        self.assertEqual(self.client.get(files[0].get_absolute_url()).status_code, 200)

    def test_settling_a_follow_up(self):
        pending = self.entry(Kind.INCIDENT, on=days(-3), follow_up_on=days(-1), text="Cable worn")
        self.client.force_login(self.member)
        page = self.client.get(self.page)
        self.assertContains(page, f'data-logbook-follow-up-of="{pending.pk}"')
        fallback = self.client.get(self.add, {"kind": "note", "follow_up_of": pending.pk})
        self.assertContains(fallback, "Settles the follow-up of")
        self.post(self.member, kind=Kind.REPAIR, follow_up_of=pending.pk, text="Cable replaced")
        self.assertEqual(logbook.status(self.unique_item).follow_ups, [])

    def test_a_topic_brings_its_interval_also_from_other_unique_items_of_the_item(self):
        self.entry(Kind.OBLIGATION, unique_item=self.other, topic="DGUV V3", interval_months=24, priority=Priority.MEDIUM)
        self.client.force_login(self.inspector)
        page = self.client.get(self.add, {"kind": "inspection", "topic": "dguv v3"})
        form = page.context["form"]
        self.assertEqual((form.initial["interval_months"], form.initial["priority"]), (24, Priority.MEDIUM))
        self.assertContains(page, '<option value="DGUV V3">')

    def test_no_entries_for_removed_unique_items_and_no_editing(self):
        self.other.dispose(UniqueItem.DisposalReason.SCRAPPED)
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(reverse("add_logbook_entry", args=[self.other.pk])).status_code, 404)
        self.assertNotContains(self.client.get(reverse("view_unique_item", args=[self.other.pk])),
                               'id="logbook-modal"')
        from ..urls import urlpatterns
        names = {pattern.name for pattern in urlpatterns if "logbook" in str(pattern.pattern)}
        self.assertEqual(names, {"add_logbook_entry", "logbook_file", "logbook"})


@override_settings(**SETTINGS, LOGBOOK_DUE_SOON_DAYS=30)
class LogbookOverviewTests(LogbookFixture, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_logbook()
        cls.active = Group.objects.get_or_create(name=settings.CHANGE_LOG_ACTOR_GROUP)[0]
        cls.member.groups.add(cls.active)
        cls.wood = Team.objects.create(group=Group.objects.create(name="Wood"))
        cls.wood.group.user_set.add(cls.member)
        cls.url = reverse("logbook")

    def setUp(self):
        super().setUp()
        today = mock.patch("django.utils.timezone.localdate", return_value=TODAY)
        today.start()
        self.addCleanup(today.stop)

    def test_only_for_the_active_group(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)
        self.client.force_login(self.inspector)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertNotContains(self.client.get(reverse("index")), self.url)
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertContains(self.client.get(reverse("index")), self.url)
        # In the Items menu, which is named after it while on it.
        self.assertContains(self.client.get(reverse("index")),
                            f'<a class="dropdown-item action-menu-item" href="{self.url}">')
        page = self.client.get(self.url)
        self.assertContains(page, f'<a class="nav-link app-nav-menu active" href="{self.url}" aria-current="true"')
        self.assertContains(page, f'<a class="dropdown-item action-menu-item active" href="{self.url}" aria-current="page">')

    def test_mine_shows_everything_coming_up_all_within_the_horizon(self):
        UniqueItem.objects.filter(pk=self.unique_item.pk).update(responsible_team=self.wood)
        self.entry(Kind.OBLIGATION, on=days(-1), topic="DGUV V3", interval_months=12)  # due in a year
        self.entry(Kind.FAILURE, unique_item=self.other, text="Smoke")
        self.client.force_login(self.member)
        page = self.client.get(self.url)
        self.assertEqual(page.context["view"], "mine")
        self.assertContains(page, "DGUV V3: due on")
        self.assertNotContains(page, "Failure reported")  # not theirs
        page = self.client.get(self.url, {"view": "all"})
        self.assertContains(page, "Failure reported")
        self.assertNotContains(page, "DGUV V3")
        self.assertContains(self.client.get(self.url, {"view": "all", "days": "400"}), "DGUV V3")
        self.assertNotContains(page, "Kim Tester")

    def test_all_is_the_default_without_responsibility_and_filters(self):
        self.entry(Kind.OBLIGATION, on=days(-400), topic="DGUV V3", interval_months=12, priority=Priority.HIGH)
        self.entry(Kind.OBLIGATION, on=days(-400), topic="Guard", interval_months=12, priority=Priority.MEDIUM)
        self.entry(Kind.OBLIGATION, on=days(-400), topic="Brakes", interval_months=12, unique_item=self.other)
        self.client.force_login(self.member)
        page = self.client.get(self.url)
        self.assertEqual(page.context["view"], "all")
        self.assertContains(page, "DGUV V3: due since")
        self.assertContains(page, "Brakes: due since")
        medium = self.client.get(self.url, {"view": "all", "priority": "1"})
        self.assertContains(medium, "DGUV V3")
        self.assertContains(medium, "Guard")
        self.assertNotContains(medium, "Brakes")
        high = self.client.get(self.url, {"view": "all", "priority": "2"})
        self.assertContains(high, "DGUV V3")
        self.assertNotContains(high, "Guard")
        other_item = Item.objects.create(name="Ladder", kind=Item.Kind.SERIALIZED, measurement_unit=self.unit)
        self.assertNotContains(self.client.get(self.url, {"view": "all", "item": other_item.pk}), "DGUV V3")

    def test_the_history_shows_what_has_been_going_on(self):
        UniqueItem.objects.filter(pk=self.unique_item.pk).update(responsible_team=self.wood)
        self.entry(Kind.NOTE, on=days(-3), text="Battery replaced")
        self.entry(Kind.FAILURE, on=days(-1), unique_item=self.other, text="Smoke from the motor")
        self.entry(Kind.INSPECTION, on=days(-2), topic="DGUV V3", result=Result.OK, interval_months=12)
        self.other.dispose(UniqueItem.DisposalReason.SCRAPPED)  # its history stays
        self.client.force_login(self.member)
        page = self.client.get(self.url, {"tab": "history", "view": "all"})
        texts = [entry.text for entry in page.context["page"].object_list]
        self.assertEqual(texts, ["Smoke from the motor", "", "Battery replaced"])  # newest first
        self.assertContains(page, f'href="{self.other.get_absolute_url()}#logbook"')
        self.assertContains(page, '<span class="logbook-where">', count=2)  # the other one was removed: no location
        self.assertContains(page, "Kim Tester")  # the active group sees who did it
        mine = self.client.get(self.url, {"tab": "history"})
        self.assertEqual(mine.context["view"], "mine")
        self.assertEqual([entry.text for entry in mine.context["page"].object_list], ["", "Battery replaced"])
        failures = self.client.get(self.url, {"tab": "history", "view": "all", "kind": Kind.FAILURE})
        self.assertEqual([entry.kind for entry in failures.context["page"].object_list], [Kind.FAILURE])

    def test_the_history_is_paged(self):
        for day in range(55):
            self.entry(Kind.NOTE, on=days(-day), text=f"Note {day}")
        self.client.force_login(self.member)
        first = self.client.get(self.url, {"tab": "history", "view": "all"})
        self.assertEqual(len(first.context["page"].object_list), 50)
        self.assertContains(first, "page=2")
        second = self.client.get(self.url, {"tab": "history", "view": "all", "page": 2})
        self.assertEqual([entry.text for entry in second.context["page"].object_list][-1], "Note 54")

    def test_the_item_page_tells_which_logbooks_need_attention(self):
        self.entry(Kind.FAILURE, text="Smoke")
        url = reverse("view_item", args=[self.drill.pk])
        page = self.client.get(url)
        self.assertContains(page, "The logbook of 1 unique item needs attention.")
        self.assertContains(page, "Check the logbook")
        self.assertNotContains(page, self.url)
        self.client.force_login(self.member)
        page = self.client.get(url)
        self.assertContains(page, f"{self.url}?view=all&amp;item={self.drill.pk}")
        self.assertContains(page, f"{self.url}?tab=history&amp;view=all&amp;item={self.drill.pk}")


@override_settings(**SETTINGS, LOGBOOK_DUE_SOON_DAYS=30, LOGBOOK_FALLBACK_EMAIL="",
                   EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend", CELERY_TASK_ALWAYS_EAGER=True)
class LogbookNotificationTests(LogbookFixture, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_logbook()
        grant(cls.member, "add_logbookentry")
        cls.wood = Team.objects.create(group=Group.objects.create(name="Wood"),
                                       emails="wood@example.org, wood-leads@example.org")
        UniqueItem.objects.filter(pk=cls.unique_item.pk).update(responsible_team=cls.wood)

    def setUp(self):
        super().setUp()
        from django.core import mail
        self.outbox = mail.outbox
        today = mock.patch("django.utils.timezone.localdate", return_value=TODAY)
        today.start()
        self.addCleanup(today.stop)

    def report(self, **data):
        self.client.force_login(self.member)
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(reverse("add_logbook_entry", args=[self.unique_item.pk]),
                                    {"occurred_on": TODAY.isoformat(), **data})

    def test_a_failure_is_told_right_away_without_names(self):
        self.report(kind=Kind.FAILURE, text="Smoke from the motor")
        self.assertEqual(sorted(message.to[0] for message in self.outbox), ["wood-leads@example.org", "wood@example.org"])
        message = self.outbox[0]
        self.assertIn("Failure", message.subject)
        self.assertIn("Smoke from the motor", message.body)
        self.assertIn(f"https://inv.zam.haus/item/unique/{self.unique_item.pk}#logbook", message.body)
        self.assertNotIn("Alex", message.body)
        self.assertIsNotNone(LogbookEntry.objects.get().notified_at)

    def test_other_entries_wait_for_the_digest(self):
        self.report(kind=Kind.NOTE, text="Battery replaced")
        self.assertEqual(self.outbox, [])
        self.assertIsNone(LogbookEntry.objects.get().notified_at)

    def test_an_unsent_failure_mail_does_not_fail_the_entry_and_goes_into_the_digest(self):
        with mock.patch("inventory.logbook_notify.send_mail", side_effect=OSError("no mail server")), \
                self.assertLogs("inventory.logbook_notify", "ERROR"):
            response = self.report(kind=Kind.FAILURE, text="Smoke")
        self.assertEqual(response.status_code, 302)
        entry = LogbookEntry.objects.get()
        self.assertIsNone(entry.notified_at)
        from ..logbook_notify import send_digest
        send_digest()
        self.assertEqual(len(self.outbox), 2)
        entry.refresh_from_db()
        self.assertIsNotNone(entry.notified_at)

    def test_the_digest_tells_new_entries_once_and_what_is_due_every_time(self):
        from ..logbook_notify import send_digest
        self.entry(Kind.NOTE, text="Battery replaced", performed_by=self.member)
        self.entry(Kind.OBLIGATION, on=days(-400), topic="DGUV V3", interval_months=12, priority=Priority.HIGH)
        self.entry(Kind.FAILURE, unique_item=self.other)  # nobody responsible, no fallback
        run = send_digest()
        self.assertEqual(sorted(run.digests), ["wood-leads@example.org", "wood@example.org"])
        self.assertEqual(run.unreached, [self.other])
        body = self.outbox[0].body
        self.assertIn("Battery replaced", body)
        self.assertIn("DGUV V3: due on", body)
        self.assertIn("[Priority red (high)]", body)
        self.assertNotIn("Alex", body)
        self.assertNotIn("Kim", body)
        self.outbox.clear()
        send_digest()
        self.assertNotIn("Battery replaced", self.outbox[0].body)
        self.assertIn("DGUV V3", self.outbox[0].body)

    def test_entries_whose_mail_failed_are_told_again(self):
        from ..logbook_notify import send_digest
        self.entry(Kind.NOTE, text="Battery replaced")

        def refuse(subject, body, sender, recipients):
            if recipients == ["wood@example.org"]:
                raise OSError("refused")
        with mock.patch("inventory.logbook_notify.send_mail", side_effect=refuse), \
                self.assertLogs("inventory.logbook_notify", "ERROR"):
            run = send_digest()
        self.assertEqual(run.failed, ["wood@example.org"])
        self.assertIsNone(LogbookEntry.objects.get().notified_at)

    def test_the_command_lists_without_sending(self):
        from io import StringIO
        from django.core.management import call_command
        self.entry(Kind.NOTE, text="Battery replaced")
        self.entry(Kind.FAILURE, unique_item=self.other)
        out, err = StringIO(), StringIO()
        call_command("logbook_digest", "--dry-run", stdout=out, stderr=err)
        self.assertIn("wood@example.org: 1 new entries, 0 due or coming up", out.getvalue())
        self.assertIn(f"unique item #{self.other.pk}", err.getvalue())
        self.assertEqual(self.outbox, [])
        self.assertFalse(LogbookEntry.objects.filter(notified_at__isnull=False).exists())
        with override_settings(LOGBOOK_FALLBACK_EMAIL="safety@example.org"):
            call_command("logbook_digest", stdout=out, stderr=StringIO())
        self.assertIn("safety@example.org", [message.to[0] for message in self.outbox])

    def test_the_digest_is_scheduled(self):
        schedule = settings.CELERY_BEAT_SCHEDULE["logbook-digest"]
        self.assertEqual(schedule["task"], "inventory.logbook.send_digest")
        self.assertEqual((schedule["schedule"].hour, schedule["schedule"].day_of_week), ({7}, {1}))
        self.assertEqual(settings.CELERY_BEAT_SCHEDULE["markdown-unused-images"]["task"],
                         "inventory.markdown.remove_unused_images")
