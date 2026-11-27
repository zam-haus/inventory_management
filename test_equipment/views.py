"""The page of the test devices (docs/test-equipment.md): upload a file or fetch now, the reports of the imports, and
settling the results that could not go into a logbook by themselves."""
import tempfile
from pathlib import Path

from django.contrib import messages
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.views import View

from . import report, services
from .adapters.base import DeviceBusy
from .forms import SettleForm, UploadForm
from .models import ImportedResult, ImportRun, TestDevice
from .transports.base import TransportError

# Importing results makes inspections in the logbooks: both permissions.
PERMISSIONS = ("test_equipment.import_results", "inventory.record_inspection")


def with_protocol(results):
    """Each result with its logbook text as it would be (report.protocol), to show what it measured."""
    for result in results:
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
        return render(request, "test_equipment/index.html", {
            "devices": TestDevice.objects.all(),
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
            "imported": [result for result in results if result.state == ImportedResult.State.IMPORTED],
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
        asset = None
        if data["label"]:
            asset, problem = services.find_asset(data["label"])
            if asset is None:
                messages.error(request, problem)
                return redirect(back)
        passed = {"yes": True, "no": False}.get(data["passed"])
        services.settle(result, asset=asset, passed=passed, tester=data["tester"].strip(), user=request.user)
        if result.state == ImportedResult.State.IMPORTED:
            messages.success(request, _("In the logbook of %(asset)s now.") % {"asset": result.asset})
        else:
            messages.warning(request, result.problem)
        return redirect(back)
