"""The page of the test devices (docs/test-equipment.md): upload a file or fetch now, the reports of the imports, and
settling the results that could not go into a logbook by themselves; and assembling a test group on the phone."""
import tempfile
from dataclasses import dataclass
from pathlib import Path

from django.contrib import messages
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.views import View

from django.db.models import Count

from inventory import logbook
from inventory.label_ids import core as label_core
from inventory.models import Asset, Item

from . import groups, report, services, sync
from .adapters.base import DeviceBusy
from .forms import GroupForm, ProfileForm, SettleForm, UploadForm
from .models import ImportedResult, ImportRun, SyncRun, TestDevice, TestProfile
from .transports.base import TransportError

# Importing results makes inspections in the logbooks: both permissions.
PERMISSIONS = ("test_equipment.import_results", "inventory.record_inspection")


def with_parts(results):
    """Each result of a test group with its parts: [(label ID as shown, label ID object or None, why not)]."""
    for result in results:
        group = result.group
        result.parts = ([(label_core.display(code), lid, why) for code, lid, why in services.group_labels(group)]
                        if group is not None and not group.problem else None)
        result.is_group = group is not None
    return results


def with_protocol(results):
    """Each result with its logbook text as it would be (report.protocol), to show what it measured."""
    for result in with_parts(results):
        result.protocol = report.protocol(result.data)
        result.settle_form = SettleForm(prefix=f"r{result.pk}")
    return results


class IndexView(PermissionRequiredMixin, View):
    permission_required = PERMISSIONS

    def get(self, request):
        return self.render(request, UploadForm())

    def render(self, request, upload_form):
        open_results = with_protocol(list(
            ImportedResult.objects.filter(state__in=ImportedResult.OPEN_STATES)
            .select_related("device", "run").order_by("occurred_at", "pk")))
        devices = list(TestDevice.objects.all())
        for device in devices:
            device.recent_sync = device.sync_runs.first() if device.syncs else None
        return render(request, "test_equipment/index.html", {
            "devices": devices,
            "upload_form": upload_form,
            "open_results": open_results,
            "runs": ImportRun.objects.select_related("device", "started_by")[:20],
        })


class UploadView(IndexView):
    http_method_names = ["post"]

    def post(self, request):
        form = UploadForm(request.POST, request.FILES)
        if not form.is_valid():
            return self.render(request, form)
        upload = form.cleaned_data["file"]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "upload"
            with open(path, "wb") as file:
                for chunk in upload.chunks():
                    file.write(chunk)
            try:
                run = services.import_file(form.cleaned_data["device"], path, source=ImportRun.Source.UPLOAD,
                                           file_name=upload.name, user=request.user)
            except DeviceBusy:
                messages.error(request, _("The file was copied while the device was writing it. Copy it again."))
                return redirect("test_equipment:index")
        return redirect("test_equipment:run", pk=run.pk)


class FetchView(PermissionRequiredMixin, View):
    permission_required = PERMISSIONS
    http_method_names = ["post"]

    def post(self, request, pk):
        device = get_object_or_404(TestDevice, pk=pk)
        try:
            runs = services.fetch(device)
        except TransportError as error:
            messages.error(request, str(error))
            return redirect("test_equipment:index")
        if runs is None:
            messages.warning(request, _("%(device)s cannot be reached: is it switched on and in the network?")
                             % {"device": device})
            return redirect("test_equipment:index")
        if not runs:
            messages.info(request, _("Nothing new on %(device)s.") % {"device": device})
        if len(runs) == 1:
            return redirect("test_equipment:run", pk=runs[0].pk)
        return redirect("test_equipment:index")


class RunView(PermissionRequiredMixin, View):
    permission_required = PERMISSIONS

    def get(self, request, pk):
        run = get_object_or_404(ImportRun.objects.select_related("device", "started_by"), pk=pk)
        results = list(run.results.select_related("asset__item", "entry"))
        differing = []
        for item in run.differing:
            result = ImportedResult.objects.filter(pk=item["result"]).select_related("asset__item").first()
            if result is not None:
                differing.append({"result": result, "fields": item["fields"]})
        return render(request, "test_equipment/run.html", {
            "run": run,
            "imported": with_parts([result for result in results if result.state == ImportedResult.State.IMPORTED]),
            "hints": [result for result in results if result.state == ImportedResult.State.IMPORTED and result.problem],
            "open_results": with_protocol([result for result in results if result.is_open]),
            "ignored": [result for result in results if result.state == ImportedResult.State.IGNORED],
            "differing": differing,
            "faults": run.faults.all(),
        })


class SettleView(PermissionRequiredMixin, View):
    permission_required = PERMISSIONS
    http_method_names = ["post"]

    def post(self, request, pk):
        result = get_object_or_404(ImportedResult.objects.select_related("device", "run"), pk=pk)
        back = request.POST.get("next", "")
        if not url_has_allowed_host_and_scheme(back, {request.get_host()}, request.is_secure()):
            back = reverse("test_equipment:index")
        if not result.is_open:
            messages.info(request, _("This result was settled already."))
            return redirect(back)
        form = SettleForm(request.POST, prefix=f"r{result.pk}")
        if not form.is_valid():
            for errors in form.errors.values():
                for error in errors:
                    messages.error(request, error)
            return redirect(back)
        data = form.cleaned_data
        if data["ignore"]:
            services.ignore(result, request.user, data["note"])
            messages.success(request, _("Ignored."))
            return redirect(back)
        asset = group = None
        if data["label"]:
            group = groups.parse(data["label"])
            if group is not None and group.problem:
                messages.error(request, group.problem)
                return redirect(back)
            if group is None:
                asset, problem = services.find_asset(data["label"])
                if asset is None:
                    messages.error(request, problem)
                    return redirect(back)
        passed = {"yes": True, "no": False}.get(data["passed"])
        services.settle(result, asset=asset, group=group, passed=passed, tester=data["tester"].strip(),
                        user=request.user)
        if result.state == ImportedResult.State.IMPORTED and result.asset is None:
            messages.success(request, _("In the logbooks of the %(count)s parts of the test group now.")
                             % {"count": len(result.group.codes)})
        elif result.state == ImportedResult.State.IMPORTED:
            messages.success(request, _("In the logbook of %(asset)s now.") % {"asset": result.asset})
        elif result.state == ImportedResult.State.IGNORED:
            messages.info(request, result.settled_note)
        else:
            messages.warning(request, result.problem)
        return redirect(back)


class SyncView(PermissionRequiredMixin, View):
    """Sync with the device (sync.py): with its database closed there, then opened again."""
    permission_required = PERMISSIONS
    http_method_names = ["post"]

    def post(self, request, pk):
        device = get_object_or_404(TestDevice, pk=pk)
        run = sync.sync(device, request.user)
        if run.error:
            messages.error(request, run.error)
        elif run.written:
            messages.success(request, _("Written to %(device)s: open the database there again.") % {"device": device})
        else:
            messages.info(request, _("Nothing to change on %(device)s: open the database there again.")
                          % {"device": device})
        return redirect("test_equipment:sync_run", pk=run.pk)


class SyncRunView(PermissionRequiredMixin, View):
    permission_required = PERMISSIONS

    def get(self, request, pk):
        run = get_object_or_404(SyncRun.objects.select_related("device", "started_by", "import_run"), pk=pk)
        details = run.details or {}
        assets = Asset.objects.select_related("item").in_bulk(
            [*details.get("inserted", []), *details.get("without_label", []),
             *(conflict["asset"] for conflict in details.get("conflicts", []))])
        items = Item.objects.in_bulk([*details.get("learned", []), *details.get("without_profile", [])])
        profiles = {profile.item_id: profile for profile in TestProfile.objects.filter(
            adapter=run.device.adapter, item_id__in=details.get("learned", []))}
        return render(request, "test_equipment/sync.html", {
            "run": run,
            "inserted": [assets[pk] for pk in details.get("inserted", []) if pk in assets],
            "without_label": [assets[pk] for pk in details.get("without_label", []) if pk in assets],
            "conflicts": [{"asset": assets.get(conflict["asset"]), "idents": conflict["idents"]}
                          for conflict in details.get("conflicts", [])],
            "learned": [(items[pk], profiles.get(pk)) for pk in details.get("learned", []) if pk in items],
            "without_profile": [items[pk] for pk in details.get("without_profile", []) if pk in items],
        })


class ProfilesView(PermissionRequiredMixin, View):
    """The items of the device's electrical assets, with what they are tested with: missing ones first."""
    permission_required = PERMISSIONS

    def get(self, request, pk):
        device = get_object_or_404(TestDevice, pk=pk)
        asset_ids = [asset.pk for asset in sync.electrical_assets(device) if not asset.is_disposed]
        items = list(Item.objects.filter(assets__in=asset_ids).annotate(count=Count("assets", distinct=True))
                     .order_by("name"))
        profiles = {profile.item_id: profile for profile in TestProfile.objects.filter(
            adapter=device.adapter, item__in=items).select_related("learned_from")}
        for item in items:
            item.profile = profiles.get(item.pk)
        items.sort(key=lambda item: bool(item.profile and item.profile.data))
        return render(request, "test_equipment/profiles.html", {"device": device, "items": items})


class ProfileView(PermissionRequiredMixin, View):
    """Set by hand what an item's assets are tested with, or let it be learned from the device again."""
    permission_required = PERMISSIONS

    def dispatch(self, request, pk, item):
        if not self.has_permission():  # before looking anything up
            return self.handle_no_permission()
        self.device = get_object_or_404(TestDevice, pk=pk)
        self.item = get_object_or_404(Item, pk=item)
        self.profile = TestProfile.objects.filter(item=self.item, adapter=self.device.adapter).first()
        return super().dispatch(request, pk, item)

    def form(self, data=None):
        initial = {}
        if self.profile is not None:
            initial["ident_form"] = self.profile.ident_form
            index = self.profile.data.get("Geraete_Pruefablauf_Index")
            if index is not None:
                initial["procedure"] = str(index)
        return ProfileForm(data, catalog=self.device.catalog, initial=initial)

    def get(self, request, pk, item):
        return self.render(request, self.form())

    def render(self, request, form):
        return render(request, "test_equipment/profile.html", {
            "device": self.device, "item": self.item, "profile": self.profile, "form": form})

    def post(self, request, pk, item):
        if request.POST.get("action") == "learn":
            if self.profile is not None:
                self.profile.delete()
            messages.success(request, _("It is learned from %(device)s again, with the next sync.")
                             % {"device": self.device})
            return redirect("test_equipment:profiles", pk=self.device.pk)
        form = self.form(request.POST)
        if not form.is_valid():
            return self.render(request, form)
        adapter = self.device.get_adapter()
        data = adapter.profile_from_catalog(form.entry(), form.cleaned_data["cable_length"])
        TestProfile.objects.update_or_create(item=self.item, adapter=self.device.adapter, defaults={
            "data": data, "label": adapter.profile_label(data), "ident_form": form.cleaned_data["ident_form"],
            "source": TestProfile.Source.SET, "learned_from": None, "updated_by": request.user})
        messages.success(request, _("Saved: it goes to %(device)s with the next sync, for the assets it has not tested "
                                    "yet.") % {"device": self.device})
        return redirect("test_equipment:profiles", pk=self.device.pk)


@dataclass
class Part:
    """A line of the test group page: what was scanned, the label it names, or why it cannot be a part."""
    scanned: str
    lid: object = None
    problem: str = ""
    duty: object = None  # logbook.Duty of the electrical topic, if it has one


class GroupView(PermissionRequiredMixin, View):
    """Assembling a test group on the phone (groups.py): the parts' labels scanned, the group's code shown as a QR
    code to scan at the test device. Nothing is stored: the code is the group."""
    permission_required = "inventory.record_inspection"

    def get(self, request):
        form = GroupForm(request.GET or None)
        parts = self.parts(form.lines() if form.is_valid() else [])
        found = [part for part in parts if part.problem == ""]
        problem = ""
        if any(part.problem for part in parts):
            problem = _("Remove or fix the lines marked, then show the code again.")
        elif parts and len(found) < groups.MIN_MEMBERS:
            problem = _("A test group has at least %(min)s parts; test a single one on its own.") % {
                "min": groups.MIN_MEMBERS}
        elif len(found) > groups.MAX_MEMBERS:
            problem = _("A test group has at most %(max)s parts: split it into two groups.") % {
                "max": groups.MAX_MEMBERS}
        code = groups.format([part.lid.code for part in found]) if parts and not problem else ""
        return render(request, "test_equipment/group.html", {
            "form": form,
            "parts": parts,
            "problem": problem,
            "code": code,
            "display": groups.display_parts(code) if code else [],
            "qr": groups.qr_svg(code) if code else "",
            "topic": logbook.electrical_topic(),
        })

    @staticmethod
    def parts(lines):
        parts, seen = [], set()
        for line in lines:
            if groups.parse(line) is not None:
                parts.append(Part(line, problem=_("This is the code of a test group: scan the labels of its parts.")))
                continue
            lid, problem = services.find_label(line)
            if lid is None:
                parts.append(Part(line, problem=problem))
            elif lid.asset_id not in seen:  # the same part again, also by another of its labels: once
                seen.add(lid.asset_id)
                parts.append(Part(line, lid=lid))
        found = [part for part in parts if part.lid is not None]
        topic = logbook.electrical_topic().casefold()
        statuses = logbook.statuses([part.lid.asset for part in found])
        for part in found:
            part.duty = next((duty for duty in statuses[part.lid.asset_id].duties
                              if duty.topic.casefold() == topic), None)
        return parts
