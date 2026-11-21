"""Quick actions on item and asset pages: add a photo or file, move an asset."""
from django.contrib import messages
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views import View

from . import forms, location_display
from .location_lookup import NotActivated, resolve_location_reference
from .models import Item, ItemImage, Location, Asset


class QuickAddView(PermissionRequiredMixin, View):
    """
    Adds one photo or file from the detail page; it belongs to the item in general
    (item page) or to the asset (asset page).
    """

    http_method_names = ["post"]
    form_class = None
    unique = False

    def get_target(self, pk):
        if self.unique:
            asset = get_object_or_404(Asset.active.select_related("item"), pk=pk)
            return asset.item, asset, asset.get_absolute_url()
        item = get_object_or_404(Item.active, pk=pk)
        return item, None, item.get_absolute_url()

    def post(self, request, pk):
        item, asset, page = self.get_target(pk)
        form = self.form_class(request.POST, request.FILES)
        if not form.is_valid():
            for errors in form.errors.values():
                for error in errors:
                    messages.error(request, error)
            return redirect(page)
        with transaction.atomic():
            attachment = form.save(commit=False)
            attachment.item, attachment.asset = item, asset
            if getattr(attachment, "is_primary", False):
                # One primary photo per level: this one replaces the previous one.
                ItemImage.objects.filter(item=item, asset=asset, is_primary=True).update(is_primary=False)
            attachment.save()
        messages.success(request, self.success_message % {"name": attachment.description or _("without description")})
        return redirect(page)


class QuickPhotoView(QuickAddView):
    permission_required = "inventory.add_itemimage"
    form_class = forms.QuickPhotoForm
    success_message = _("Photo added (%(name)s).")


class QuickFileView(QuickAddView):
    permission_required = "inventory.add_itemfile"
    form_class = forms.QuickFileForm
    success_message = _("File added (%(name)s).")


class MoveAssetView(PermissionRequiredMixin, View):
    permission_required = "inventory.change_asset"
    http_method_names = ["post"]

    def post(self, request, pk):
        with transaction.atomic():
            asset = get_object_or_404(Asset.active.select_for_update(of=("self",)), pk=pk)
            form = forms.MoveAssetForm(request.POST, instance=asset)
            if form.is_valid():
                asset = form.save(commit=False)
                # What optional apps added to the dialog goes with the move (signals.moved).
                asset.move_context = request.POST
                asset.save(actor=request.user)
                messages.success(request, _("Moved to %(location)s.") % {"location": asset.location.title_with_code})
            else:
                for errors in form.errors.values():
                    for error in errors:
                        messages.error(request, error)
        return redirect(asset)


def location_lookup(request):
    """A typed or scanned location reference (label ID, label URL or identifier) as JSON for location fields."""
    raw = request.GET.get("q", "").strip()
    try:
        location = resolve_location_reference(raw)
    except NotActivated as error:
        return JsonResponse({"error": " ".join(error.messages), "activate_label": _("Activate it now"),
                             "activate_url": reverse("container_activate", args=[error.location.pk])}, status=404)
    except ValidationError as error:
        return JsonResponse({"error": " ".join(error.messages)}, status=404)
    return JsonResponse({"id": location.pk, "text": location.title_with_code,
                         "html": location_display.label_html(location), "icon": location_display.icon_name(location)})
