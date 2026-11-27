"""
What the logbooks say is to be done (docs/logbook.md), and who is responsible for it.

- An inspection duty is due on the next due date of the latest inspection (or maintenance) or inspection duty
  entry of its topic; right away after a defect; not at all once an entry sets no next date.
- A failure stays open until a later repair or an inspection (or maintenance) without a defect.
- A follow-up is pending from its date until a later entry settles it (follow_up_of).

Responsible for an asset are its responsible person and team; without them, the responsible teams of
its location (inherited from the locations above it); without those, LOGBOOK_FALLBACK_EMAIL. Teams are
notified through their own addresses, never through their members.
"""
import datetime
from collections import defaultdict
from dataclasses import dataclass, field

from django.conf import settings
from django.db.models import Q
from django.utils import timezone, translation
from django.utils.translation import gettext, gettext_lazy as _

from accounts.models import Team, email_addresses
from .models import Location, LocationType, LogbookEntry, LogbookTemplate, Asset
from .models.logbook import normalize_topic

Kind, Result = LogbookEntry.Kind, LogbookEntry.Result
Priority = LogbookEntry.Priority

# Typical topics of inspections and maintenance, with the priority they suggest (docs/logbook.md: red for the safety
# of people, yellow for protecting the machine); no interval, which depends on the asset. The dialog offers the
# topics used most in the inventory and fills up from these, in this order, while few are used
# (logbook_views.typical_topics).
TYPICAL_TOPICS = [
    ("DGUV V3", Priority.HIGH),
    (_("Visual inspection"), Priority.HIGH),
    (_("Lubrication"), Priority.MEDIUM),
    (_("Guards and safety devices"), Priority.HIGH),
    (_("Cleaning"), None),
    (_("Oil change"), Priority.MEDIUM),
    (_("Emergency stop"), Priority.HIGH),
    (_("Filter change"), Priority.MEDIUM),
    (_("Dust extraction"), Priority.HIGH),
    (_("Belts and chains"), Priority.MEDIUM),
    (_("Pressure vessel"), Priority.HIGH),
    (_("Safety valve"), Priority.HIGH),
    (_("Drain condensate"), Priority.MEDIUM),
    (_("Ladder inspection"), Priority.HIGH),
    (_("Fire extinguisher inspection"), Priority.HIGH),
    (_("First aid kit"), Priority.HIGH),
    (_("Calibration"), None),
    (_("Battery care"), None),
    (_("Software updates"), None),
]


@dataclass
class Duty:
    """The inspection duty of one topic of an asset, by its latest entry."""
    entry: LogbookEntry
    due_on: datetime.date
    today: datetime.date

    @property
    def topic(self):
        return self.entry.topic

    @property
    def priority(self):
        return self.entry.priority or 0

    @property
    def defect(self):
        return self.entry.result == Result.DEFECT

    @property
    def is_due(self):
        return self.defect or self.due_on <= self.today

    @property
    def due_soon(self):
        return not self.is_due and self.due_on <= self.today + datetime.timedelta(days=settings.LOGBOOK_DUE_SOON_DAYS)

    @property
    def state(self):
        return "defect" if self.defect else "due" if self.is_due else "soon" if self.due_soon else "ok"


@dataclass
class Status:
    """What the logbook of one asset says is to be done."""
    today: datetime.date
    duties: list = field(default_factory=list)
    failure: LogbookEntry = None
    follow_ups: list = field(default_factory=list)  # pending, whatever their date
    topics: dict = field(default_factory=dict)  # topic (case-insensitive) -> latest entry of its chain

    @property
    def priority(self):
        """The highest priority of its duties (0: none)."""
        return max((duty.priority for duty in self.duties), default=0)

    @property
    def needs_attention(self):
        """A failure or defect is open or an inspection duty is due: shown as a notice on the asset's page."""
        return self.failure is not None or any(duty.is_due for duty in self.duties)

    @property
    def due_follow_ups(self):
        return [entry for entry in self.follow_ups if entry.follow_up_on <= self.today]


# Only these entries decide what is to be done.
RELEVANT = (Q(kind__in=LogbookEntry.DUTY_KINDS) | Q(kind__in=(Kind.FAILURE, Kind.REPAIR))
            | Q(follow_up_on__isnull=False) | Q(follow_up_of__isnull=False))


def due_on_its_date(entry):
    """An inspection duty due on its own date: "to be inspected before use" (e.g. start_inspection_duty)."""
    return entry.kind == Kind.OBLIGATION and entry.next_due is not None and entry.next_due <= entry.occurred_on


def statuses(assets, today=None):
    """{asset ID: Status} for the given assets (IDs or instances); two queries.

    The latest entry of a topic by date says what is due (docs/logbook.md), with one exception: an inspection duty
    due on its own date is fulfilled by an inspection entered after it even if that is dated earlier (tested before
    it was captured, the result came in afterwards); that inspection's date and interval then say what is due."""
    today = today or timezone.localdate()
    ids = [getattr(asset, "pk", asset) for asset in assets]
    result = {pk: Status(today) for pk in ids}
    entries = (LogbookEntry.objects.filter(RELEVANT, asset_id__in=ids)
               .order_by("asset_id", "occurred_on", "created_at", "pk"))
    checks = defaultdict(list)  # (asset ID, topic) -> its inspections by date
    for entry in entries:
        status = result[entry.asset_id]
        if entry.is_duty:
            status.topics[entry.topic.casefold()] = entry
            if entry.is_check:
                checks[entry.asset_id, entry.topic.casefold()].append(entry)
        if entry.kind == Kind.FAILURE:
            status.failure = entry
        elif entry.kind == Kind.REPAIR or (entry.is_check and entry.result == Result.OK):
            status.failure = None
        if entry.follow_up_of_id is not None:
            status.follow_ups = [pending for pending in status.follow_ups if pending.pk != entry.follow_up_of_id]
        if entry.follow_up_on is not None:
            status.follow_ups.append(entry)
    for pk, status in result.items():
        for topic, entry in list(status.topics.items()):
            if due_on_its_date(entry):
                later = [check for check in checks[pk, topic] if check.created_at > entry.created_at]
                if later:
                    status.topics[topic] = entry = later[-1]
            if entry.result == Result.DEFECT:
                status.duties.append(Duty(entry, entry.occurred_on, today))
            elif entry.next_due is not None:
                status.duties.append(Duty(entry, entry.next_due, today))
        status.duties.sort(key=lambda duty: (not duty.is_due, -duty.priority, duty.due_on, duty.topic))
        status.follow_ups.sort(key=lambda entry: entry.follow_up_on)
    return result


def status(asset):
    return statuses([asset])[asset.pk]


def electrical_topic():
    """The topic of the inspection duty of electrical devices with a mains plug (LOGBOOK_ELECTRICAL_TOPIC)."""
    return normalize_topic(settings.LOGBOOK_ELECTRICAL_TOPIC)


def item_has_topic(item, topic):
    """Whether an asset of the item has inspections, maintenance or inspection duties of the topic."""
    return LogbookEntry.objects.filter(asset__item=item, kind__in=LogbookEntry.DUTY_KINDS,
                                       topic__iexact=normalize_topic(topic)).exists()


def start_inspection_duty(asset, user, topic=None):
    """The inspection duty of `topic` (else electrical_topic()) for a new asset, due right away: asked when the asset
    is created (e.g. "an electrical device with a mains plug?"), so that it shows up as due until its first
    inspection. Part of creating the asset, it needs no inventory.record_inspection. Interval and priority come from
    the topic's template (LogbookTemplate), else red without an interval."""
    topic = normalize_topic(topic or electrical_topic())
    template = LogbookTemplate.objects.filter(topic__iexact=topic).first()
    today = timezone.localdate()
    with translation.override(settings.LANGUAGE_CODE):
        text = gettext("Recorded when it was entered into the inventory: to be inspected before use.")
    entry = LogbookEntry(
        asset=asset, kind=Kind.OBLIGATION, topic=topic, occurred_on=today, next_due=today, text=text,
        interval_days=template.interval_days if template else None,
        priority=(template.priority if template and template.priority else Priority.HIGH),
        performed_by=user,
    )
    entry.full_clean()
    entry.save()
    return entry


@dataclass
class Point:
    """One line of the due list or the digest: an asset and what is to be done there."""
    asset: Asset
    kind: str  # "failure", "defect", "duty" or "follow_up"
    entry: LogbookEntry
    date: datetime.date  # when it happened (failure, defect) or is due (duty, follow-up)
    priority: int  # LogbookEntry.Priority, 0: none

    @property
    def topic(self):
        return self.entry.topic


GROUPS = [
    ("open", _("Failure or defect open")),
    ("due", _("Due or overdue")),
    ("follow_up", _("Follow-ups")),
    ("upcoming", _("Coming up")),
]


def points(assets, horizon_days=None, today=None):
    """{group: [Point]} for the assets, in the order of GROUPS; `horizon_days` limits what is coming up
    (None: everything)."""
    today = today or timezone.localdate()
    assets = list(assets)
    by_id = {asset.pk: asset for asset in assets}
    until = None if horizon_days is None else today + datetime.timedelta(days=horizon_days)
    groups = {key: [] for key, _label in GROUPS}
    for pk, status in statuses(assets, today).items():
        asset = by_id[pk]
        if status.failure is not None:
            groups["open"].append(Point(asset, "failure", status.failure, status.failure.occurred_on,
                                        status.priority))
        for duty in status.duties:
            if duty.defect:
                groups["open"].append(Point(asset, "defect", duty.entry, duty.due_on, duty.priority))
            elif duty.is_due:
                groups["due"].append(Point(asset, "duty", duty.entry, duty.due_on, duty.priority))
            elif until is None or duty.due_on <= until:
                groups["upcoming"].append(Point(asset, "duty", duty.entry, duty.due_on, duty.priority))
        for entry in status.follow_ups:
            point = Point(asset, "follow_up", entry, entry.follow_up_on, 0)
            if entry.follow_up_on <= today:
                groups["follow_up"].append(point)
            elif until is None or entry.follow_up_on <= until:
                groups["upcoming"].append(point)
    for group in groups.values():
        group.sort(key=lambda point: (-point.priority, point.date, str(point.asset)))
    return groups


def candidates():
    """Assets in the inventory whose logbook can have something to do."""
    return (Asset.active.filter(logbook__in=LogbookEntry.objects.filter(RELEVANT)).distinct()
            .select_related("item", "location", "responsible_user", "responsible_team__group"))


@dataclass
class Responsible:
    """Who is responsible for an asset, and on which level: "asset", "location" or "fallback"."""
    level: str
    users: list = field(default_factory=list)
    teams: list = field(default_factory=list)

    @property
    def addresses(self):
        found = [user.email for user in self.users if user.is_active and user.email]
        for team in self.teams:
            found.extend(team.email_list)
        if self.level == "fallback":
            found.extend(email_addresses(settings.LOGBOOK_FALLBACK_EMAIL))
        return list(dict.fromkeys(found))


def responsible(asset, notify=True, _location_teams=None):
    """The responsible person and team of the asset, else the teams of its location, else the fallback.
    To notify (`notify`), a level whose people and teams have no address counts as none; otherwise any
    person or team counts."""
    cache = _location_teams if _location_teams is not None else {}
    found = lambda level: bool(level.addresses) if notify else bool(level.users or level.teams)
    own = Responsible("asset", [asset.responsible_user] if asset.responsible_user_id else [],
                      [asset.responsible_team] if asset.responsible_team_id else [])
    if found(own):
        return own
    location = asset.location
    if location is not None:
        if location.pk not in cache:
            cache[location.pk] = list(location.effective_responsible_teams.select_related("group"))
        by_location = Responsible("location", teams=cache[location.pk])
        if found(by_location):
            return by_location
    return Responsible("fallback")


def responsible_filter(user):
    """A filter (Q) for the assets the user is responsible for, as their responsible person or as a member
    of a responsible team, on the first level that names anyone (see responsible()). Location teams are worked
    out for all locations at once, without a query per location."""
    if not user.is_authenticated:
        return Q(pk__in=[])
    groups = list(user.groups.values_list("pk", flat=True))
    own = Q(responsible_user=user) | Q(responsible_team__group__in=groups)
    teams = set(Team.objects.filter(group__in=groups).values_list("pk", flat=True))
    if not teams:
        return own
    return own | Q(responsible_user__isnull=True, responsible_team__isnull=True,
                   location__in=locations_of_teams(teams))


def locations_of_teams(teams):
    """The IDs of the locations whose responsible teams (Location.effective_responsible_teams: their own, else
    those of the location above, up to a level, room or area with its own code) include one of `teams`."""
    own = {}
    for location_id, team_id in Location.responsible_teams.through.objects.values_list("location_id", "team_id"):
        own.setdefault(location_id, set()).add(team_id)
    # Where the search upwards ends, as in Location._inherited_from.
    coded = set(LocationType.objects.filter(LocationType.CODED_STRUCTURE).values_list("pk", flat=True))
    nodes = {pk: (parent_id, type_id in coded) for pk, parent_id, type_id in
             Location.objects.values_list("pk", "parent_location_id", "type_id")}
    effective = {}

    def teams_at(pk):
        path = []
        while pk is not None and pk not in effective:
            path.append(pk)
            if pk in own:
                found = own[pk]
                break
            parent_id, coded = nodes.get(pk, (None, True))
            if coded or len(path) > len(nodes):  # ends here (or a loop)
                found = set()
                break
            pk = parent_id
        else:
            found = effective.get(pk, set())
        for node in path:
            effective[node] = found
        return found

    return [pk for pk in nodes if teams_at(pk) & teams]
