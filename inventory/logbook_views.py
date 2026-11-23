"""The logbooks (docs/logbook.md): the panel on an asset's page, new entries and the overview of all logbooks."""
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Max
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views import View
from django.views.generic import TemplateView

from . import logbook, logbook_notify
from .forms import LogbookEntryForm
from .models import Item, LogbookEntry, LogbookTemplate, Asset

PERSON_PERMISSION = "inventory.view_changelog_actor"
# Logbooks are not public: seeing an asset's logbook, what it says is due and its files needs this (local group),
# or seeing the logbooks of all assets (view_logbooks).
VIEW_PERMISSION = "inventory.view_logbookentry"


def can_view(user):
    return user.has_perm(VIEW_PERMISSION) or user.has_perm("inventory.view_logbooks")


def topic_presets(asset):
    """{topic (case-insensitive): {topic, interval_days, priority}} from the latest entry of each topic,
    of this asset first, else of others of the same item; for the topic list and prefilling."""
    presets = {}
    entries = (LogbookEntry.objects.filter(asset__item_id=asset.item_id,
                                           kind__in=LogbookEntry.DUTY_KINDS)
               .order_by("occurred_on", "created_at", "pk").values("asset_id", "topic", "interval_days",
                                                                   "priority"))
    own = {}
    for entry in entries:
        target = own if entry["asset_id"] == asset.pk else presets
        target[entry["topic"].casefold()] = {key: entry[key] for key in ("topic", "interval_days", "priority")}
    return {**presets, **own}


# How many typical topics the dialog offers, and while the asset has fewer entries than this.
TYPICAL_SHOWN = 3
TYPICAL_WHILE_ENTRIES_BELOW = 5


def typical_topics(known, templates=None):
    """[{topic, priority}]: the TYPICAL_SHOWN topics of inspections, maintenance and inspection duties used on the
    most assets of the whole inventory, leaving out those in `known` (casefolded); while few are used, the topics
    with a template (LogbookTemplate), then logbook.TYPICAL_TOPICS fill up in this order. A topic suggests the
    highest priority it was given, else that of its template or of TYPICAL_TOPICS; an interval only from its
    template (otherwise it depends on the asset)."""
    if templates is None:
        templates = template_presets()
    counts = {}  # key: assets
    spellings = {}  # key: {topic: assets}
    highest = {}  # key: priority
    rows = (LogbookEntry.objects.filter(kind__in=LogbookEntry.DUTY_KINDS).exclude(topic="")
            .values("topic").annotate(assets=Count("asset", distinct=True), highest=Max("priority")))
    for row in rows:
        key = row["topic"].casefold()
        counts[key] = counts.get(key, 0) + row["assets"]
        spelling = spellings.setdefault(key, {})
        spelling[row["topic"]] = spelling.get(row["topic"], 0) + row["assets"]
        highest[key] = max(filter(None, (highest.get(key), row["highest"])), default=None)
    builtin = {key: (template["topic"], template["priority"]) for key, template in templates.items()}
    for topic, priority in logbook.TYPICAL_TOPICS:
        builtin.setdefault(str(topic).casefold(), (str(topic), priority))
    order = list(builtin)
    ranked = sorted((set(counts) | set(builtin)) - known, key=lambda key: (
        -counts.get(key, 0), order.index(key) if key in builtin else len(order), key))
    choices = []
    for key in ranked[:TYPICAL_SHOWN]:
        # Each topic as most assets spell it.
        topic = max(spellings[key], key=spellings[key].get) if key in spellings else builtin[key][0]
        priority = highest.get(key)
        if priority is None and key in builtin:
            priority = builtin[key][1]
        choices.append({"topic": topic, "priority": priority})
    return choices


def template_presets():
    """{topic (case-insensitive): {topic, text, guidance, interval_days, priority}} of the topic templates
    (LogbookTemplate)."""
    return {template["topic"].casefold(): template
            for template in LogbookTemplate.objects.values("topic", "text", "guidance", "interval_days", "priority")}


def topic_choices(asset):
    """The topics the dialog offers (logbook_entry_fields.html): those used for the item (topic_presets), then the
    typical ones (typical_topics) that are not among them, while the asset has fewer than TYPICAL_WHILE_ENTRIES_BELOW
    entries; and all of them by topic (case-insensitive) for
    prefilling: a used one's interval and priority come first (a priority it lacks from its template), then what a
    template or a typical topic suggests ("suggests": only what is set); a template's text is taken over into an empty text; and how each topic with a
    template is done ("guidance", shown while it is chosen)."""
    templates = template_presets()
    used = sorted(topic_presets(asset).values(), key=lambda preset: preset["topic"].casefold())
    known = {preset["topic"].casefold() for preset in used}
    typical = []
    if asset.logbook.count() < TYPICAL_WHILE_ENTRIES_BELOW:  # a logbook just begun; later its own topics suffice
        typical = [{**choice, "suggests": True} for choice in typical_topics(known, templates)]
    presets = {preset["topic"].casefold(): preset for preset in typical}
    for key, template in templates.items():
        presets[key] = {**presets.get(key, {}), **{name: value for name, value in template.items()
                                                    if value not in (None, "") and name != "guidance"},
                        "suggests": True}
    for preset in used:
        key = preset["topic"].casefold()
        template = templates.get(key, {})
        presets[key] = {**preset, **({"text": template["text"]} if template.get("text") else {})}
        # The previous entry's priority; without one, its template's (an interval left out means irregularly).
        if preset["priority"] is None and template.get("priority") is not None:
            presets[key]["priority"] = template["priority"]
    guidance = [(key, template["guidance"]) for key, template in templates.items() if template["guidance"].strip()]
    return {"used": used, "typical": typical, "presets": presets, "guidance": guidance}


def entry_form(asset, user, data=None, files=None, preset=None):
    """The form of a new entry, prefilled from `preset` (GET parameters: kind, topic, follow_up_of)."""
    initial = {}
    if preset:
        initial = {key: preset[key] for key in ("kind", "topic", "follow_up_of") if preset.get(key)}
        if (defaults := topic_choices(asset)["presets"].get(initial.get("topic", "").casefold())):
            initial.update({key: defaults[key] for key in ("interval_days", "priority", "text")
                            if key in defaults and not (defaults.get("suggests") and defaults[key] in (None, ""))})
    return LogbookEntryForm(data, files, asset=asset, user=user, initial=initial)


def panel_context(asset, user):
    """What the logbook panel of the asset's page shows."""
    if not can_view(user):
        return {}
    status = logbook.status(asset)
    entries = list(asset.logbook.select_related("follow_up_of", "performed_by").prefetch_related("files"))
    # Marks: a check after a defect of its topic is a re-inspection.
    defect = set()
    for entry in reversed(entries):
        key = entry.topic.casefold()
        entry.is_retest = entry.is_check and key in defect
        if entry.is_check and entry.result == LogbookEntry.Result.DEFECT:
            defect.add(key)
        elif entry.is_check:
            defect.discard(key)
    context = {"logbook_visible": True, "logbook_status": status, "logbook_entries": entries,
               "logbook_show_person": user.has_perm(PERSON_PERMISSION),
               "logbook_topics": topic_choices(asset)}
    if not asset.is_disposed and user.has_perm("inventory.add_logbookentry"):
        context["logbook_form"] = entry_form(asset, user)
    return context


class LogbookEntryCreateView(PermissionRequiredMixin, View):
    """A new entry: the dialog on the asset's page posts here; without JavaScript, this is its page."""
    permission_required = "inventory.add_logbookentry"
    template_name = "inventory/logbook_entry_form.html"

    def get_asset(self, pk):
        return get_object_or_404(Asset.active.select_related("item"), pk=pk)

    def render(self, request, asset, form, status=200):
        settles = form["follow_up_of"].value()
        settles = asset.logbook.filter(pk=settles).first() if str(settles or "").isdigit() else None
        return render(request, self.template_name, {"object": asset, "form": form, "settles": settles,
                                                    "logbook_topics": topic_choices(asset)}, status=status)

    def get(self, request, pk):
        asset = self.get_asset(pk)
        return self.render(request, asset, entry_form(asset, request.user, preset=request.GET))

    def post(self, request, pk):
        asset = self.get_asset(pk)
        form = entry_form(asset, request.user, request.POST, request.FILES)
        if not form.is_valid():
            return self.render(request, asset, form, status=400)
        with transaction.atomic():
            entry = form.save()
            logbook_notify.entry_created(entry)
        messages.success(request, _("Entered in the logbook: %(entry)s.") % {"entry": entry})
        return redirect(asset.get_absolute_url() + "#logbook")


class LogbookView(PermissionRequiredMixin, TemplateView):
    """
    The logbooks of all assets, for the group CHANGE_LOG_ACTOR_GROUP. "To do" (logbook.points): failures and
    defects, inspection duties due, follow-ups and what is coming up; "History": the entries, newest first, to see
    what has been going on. "Mine" (the default for anyone responsible for something) narrows both to the assets one is responsible for and shows everything coming up; "All" what is coming up within `days`.
    """
    permission_required = "inventory.view_logbooks"
    template_name = "inventory/logbook.html"
    PER_PAGE = 50

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        params = self.request.GET
        tab = "history" if params.get("tab") == "history" else "todo"
        item = Item.objects.filter(pk=params["item"]).first() if params.get("item", "").isdigit() else None
        # Responsibility is looked up for the assets in the inventory with a logbook.
        with_logbook = Asset.active.filter(logbook__isnull=False).distinct().select_related(
            "item", "location", "responsible_user", "responsible_team__group")
        if item is not None:
            with_logbook = with_logbook.filter(item=item)
        mine = list(with_logbook.filter(logbook.responsible_filter(self.request.user)))
        view = params.get("view") or ("mine" if mine else "all")
        context.update(tab=tab, view=view, filter_item=item, has_mine=bool(mine),
                       logbook_show_person=self.request.user.has_perm(PERSON_PERMISSION))
        if tab == "history":
            context.update(self.history(params, item, mine if view == "mine" else None))
        else:
            context.update(self.todo(params, item, mine if view == "mine" else None))
        return context

    def todo(self, params, item, mine):
        try:
            days = max(0, int(params.get("days", settings.LOGBOOK_DUE_SOON_DAYS)))
        except ValueError:
            days = settings.LOGBOOK_DUE_SOON_DAYS
        # At least this priority (LogbookEntry.Priority); 0: any.
        priority = int(params["priority"]) if params.get("priority") in ("1", "2") else 0
        candidates = mine if mine is not None else [
            asset for asset in logbook.candidates() if item is None or asset.item_id == item.pk]
        groups = logbook.points(candidates, horizon_days=None if mine is not None else days)
        if priority:
            groups = {key: [point for point in points if point.priority >= priority] for key, points in groups.items()}
        return {"days": days, "priority": priority, "priorities": LogbookEntry.Priority.choices,
                "groups": [(key, label, groups[key]) for key, label in logbook.GROUPS],
                "total": sum(len(points) for points in groups.values())}

    def history(self, params, item, mine):
        """All entries, also of assets removed from the inventory (but "Mine" only knows those in it)."""
        entries = LogbookEntry.objects.select_related(
            "asset__item", "asset__location", "follow_up_of").prefetch_related("files")
        kind = params.get("kind", "")
        if kind in LogbookEntry.Kind.values:
            entries = entries.filter(kind=kind)
        if item is not None:
            entries = entries.filter(asset__item=item)
        if mine is not None:
            entries = entries.filter(asset__in=mine)
        page = Paginator(entries.order_by("-occurred_on", "-created_at", "-pk"), self.PER_PAGE).get_page(params.get("page"))
        return {"page": page, "kind": kind, "kinds": LogbookEntry.Kind.choices}
