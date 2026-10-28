"""The logbooks (docs/logbook.md): the panel on a unique item's page, new entries and the overview of all logbooks."""
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.core.paginator import Paginator
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views import View
from django.views.generic import TemplateView

from . import logbook, logbook_notify
from .forms import LogbookEntryForm
from .models import Item, LogbookEntry, UniqueItem

PERSON_PERMISSION = "inventory.view_changelog_actor"


def topic_presets(unique_item):
    """{topic (case-insensitive): {topic, interval_months, priority}} from the latest entry of each topic,
    of this unique item first, else of others of the same item; for the topic list and prefilling."""
    presets = {}
    entries = (LogbookEntry.objects.filter(unique_item__item_id=unique_item.item_id,
                                           kind__in=LogbookEntry.DUTY_KINDS)
               .order_by("occurred_on", "created_at", "pk").values("unique_item_id", "topic", "interval_months",
                                                                   "priority"))
    own = {}
    for entry in entries:
        target = own if entry["unique_item_id"] == unique_item.pk else presets
        target[entry["topic"].casefold()] = {key: entry[key] for key in ("topic", "interval_months", "priority")}
    return {**presets, **own}


def entry_form(unique_item, user, data=None, files=None, preset=None):
    """The form of a new entry, prefilled from `preset` (GET parameters: kind, topic, follow_up_of)."""
    initial = {}
    if preset:
        initial = {key: preset[key] for key in ("kind", "topic", "follow_up_of") if preset.get(key)}
        if (defaults := topic_presets(unique_item).get(initial.get("topic", "").casefold())):
            initial.update(interval_months=defaults["interval_months"], priority=defaults["priority"])
    return LogbookEntryForm(data, files, unique_item=unique_item, user=user, initial=initial)


def panel_context(unique_item, user):
    """What the logbook panel of the unique item's page shows."""
    status = logbook.status(unique_item)
    entries = list(unique_item.logbook.select_related("follow_up_of", "performed_by").prefetch_related("files"))
    # Marks: a check after a defect of its topic is a re-inspection.
    defect = set()
    for entry in reversed(entries):
        key = entry.topic.casefold()
        entry.is_retest = entry.is_check and key in defect
        if entry.is_check and entry.result == LogbookEntry.Result.DEFECT:
            defect.add(key)
        elif entry.is_check:
            defect.discard(key)
    context = {"logbook_status": status, "logbook_entries": entries,
               "logbook_show_person": user.has_perm(PERSON_PERMISSION),
               "logbook_topics": topic_presets(unique_item)}
    if not unique_item.is_disposed and user.has_perm("inventory.add_logbookentry"):
        context["logbook_form"] = entry_form(unique_item, user)
    return context


class LogbookEntryCreateView(PermissionRequiredMixin, View):
    """A new entry: the dialog on the unique item's page posts here; without JavaScript, this is its page."""
    permission_required = "inventory.add_logbookentry"
    template_name = "inventory/logbook_entry_form.html"

    def get_unique_item(self, pk):
        return get_object_or_404(UniqueItem.active.select_related("item"), pk=pk)

    def render(self, request, unique_item, form, status=200):
        settles = form["follow_up_of"].value()
        settles = unique_item.logbook.filter(pk=settles).first() if str(settles or "").isdigit() else None
        return render(request, self.template_name, {"object": unique_item, "form": form, "settles": settles,
                                                    "logbook_topics": topic_presets(unique_item)}, status=status)

    def get(self, request, pk):
        unique_item = self.get_unique_item(pk)
        return self.render(request, unique_item, entry_form(unique_item, request.user, preset=request.GET))

    def post(self, request, pk):
        unique_item = self.get_unique_item(pk)
        form = entry_form(unique_item, request.user, request.POST, request.FILES)
        if not form.is_valid():
            return self.render(request, unique_item, form, status=400)
        with transaction.atomic():
            entry = form.save()
            logbook_notify.entry_created(entry)
        messages.success(request, _("Entered in the logbook: %(entry)s.") % {"entry": entry})
        return redirect(unique_item.get_absolute_url() + "#logbook")


class LogbookView(PermissionRequiredMixin, TemplateView):
    """
    The logbooks of all unique items, for the group CHANGE_LOG_ACTOR_GROUP. "To do" (logbook.points): failures and
    defects, inspection duties due, follow-ups and what is coming up; "History": the entries, newest first, to see
    what has been going on. "Mine" (the default for anyone responsible for something) narrows both to the unique
    items one is responsible for and shows everything coming up; "All" what is coming up within `days`.
    """
    permission_required = "inventory.view_logbooks"
    template_name = "inventory/logbook.html"
    PER_PAGE = 50

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        params = self.request.GET
        tab = "history" if params.get("tab") == "history" else "todo"
        item = Item.objects.filter(pk=params["item"]).first() if params.get("item", "").isdigit() else None
        # Responsibility is looked up for the unique items in the inventory with a logbook.
        with_logbook = UniqueItem.active.filter(logbook__isnull=False).distinct().select_related(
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
            unique_item for unique_item in logbook.candidates() if item is None or unique_item.item_id == item.pk]
        groups = logbook.points(candidates, horizon_days=None if mine is not None else days)
        if priority:
            groups = {key: [point for point in points if point.priority >= priority] for key, points in groups.items()}
        return {"days": days, "priority": priority, "priorities": LogbookEntry.Priority.choices,
                "groups": [(key, label, groups[key]) for key, label in logbook.GROUPS],
                "total": sum(len(points) for points in groups.values())}

    def history(self, params, item, mine):
        """All entries, also of unique items removed from the inventory (but "Mine" only knows those in it)."""
        entries = LogbookEntry.objects.select_related(
            "unique_item__item", "unique_item__location", "follow_up_of").prefetch_related("files")
        kind = params.get("kind", "")
        if kind in LogbookEntry.Kind.values:
            entries = entries.filter(kind=kind)
        if item is not None:
            entries = entries.filter(unique_item__item=item)
        if mine is not None:
            entries = entries.filter(unique_item__in=mine)
        page = Paginator(entries.order_by("-occurred_on", "-created_at", "-pk"), self.PER_PAGE).get_page(params.get("page"))
        return {"page": page, "kind": kind, "kinds": LogbookEntry.Kind.choices}
