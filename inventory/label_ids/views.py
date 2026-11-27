"""Inventory-side views for label IDs: info, claiming and QR images (labels: label_printing)."""
from dal import autocomplete
from django.contrib import messages
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.forms import Media
from django.http import Http404, HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views import View
from django.views.decorators.http import require_safe


from .. import logbook, new_assets
from ..models import Item, Asset, Location
from ..models import LabelId
from . import access, core, naming, parsing, qr, services
from .forms import CaptureAssetForm, ClaimAssetForm, ClaimItemForm, ClaimLocationForm, ClaimNewItemForm
from .resolver_views import target_url
from .targets import RELATED_TARGETS


def label_preview_url(lid):
    """The ID's label, drawn from a ZAMid label template (label_printing), or None if there is none."""
    from label_printing.selection import preferred_template

    template = preferred_template("labelid", lid)
    return reverse("label_template_preview", args=[template.pk, "labelid", lid.code]) if template else None


def get_label_id(code):
    try:
        code = parsing.code_from_scan(code)
    except core.InvalidLabelId:
        raise Http404
    return get_object_or_404(LabelId.objects.select_related(*RELATED_TARGETS), pk=code)


class InfoView(PermissionRequiredMixin, View):
    permission_required = "inventory.view_labelid"

    def get(self, request, code):
        lid = get_label_id(code)
        return render(request, "inventory/label_id/info.html", {
            "lid": lid,
            "target_url": target_url(request, lid),
            "label_url": label_preview_url(lid),
            "claimable": lid.status == LabelId.Status.RESERVED,
            "can_claim": request.user.has_perm("inventory.claim_labelid"),
            "accesses": access.latest(lid),
            "can_see_access_user": request.user.has_perm("inventory.view_labelid_access_user"),
        })


# What the claim page remembers between captures, so that labelling one thing after another goes fast: the
# location of the last capture and the items captured last (newest first).
CAPTURE_SESSION_KEY = "label_id_capture"
RECENT_ITEMS = 6


class ClaimView(PermissionRequiredMixin, View):
    permission_required = "inventory.claim_labelid"
    forms = {"item": ClaimItemForm, "location": ClaimLocationForm, "new_item": ClaimNewItemForm,
             "new_asset": CaptureAssetForm, "asset": ClaimAssetForm}
    # Creating something new needs the permission to add it.
    add_permissions = {"new_item": "inventory.add_item", "new_asset": "inventory.add_asset"}

    def make_form(self, request, kind, data=None, files=None):
        kwargs = {"prefix": kind}
        if kind == "new_asset":
            kwargs["user"] = request.user
            if data is None:
                kwargs["initial"] = {"location": self.capture_location(request)}
        form = self.forms[kind](data, files, **kwargs) if data is not None else self.forms[kind](**kwargs)
        form.user = request.user
        return form

    @staticmethod
    def capture_location(request):
        """The location of an item label (?loc=), else that of the last capture."""
        for pk in (request.GET.get("loc", ""), request.session.get(CAPTURE_SESSION_KEY, {}).get("location")):
            if str(pk or "").isdigit():
                location = Location.active.filter(pk=pk).first()
                if location is not None:
                    return location
        return None

    @staticmethod
    def recent_items(request):
        """The items captured last that are still serialized items in the inventory, newest first; each with whether
        its assets have the electrical inspection duty (preselected by its chip, claim_capture.js)."""
        pks = request.session.get(CAPTURE_SESSION_KEY, {}).get("items", [])
        items = Item.active.filter(kind=Item.Kind.SERIALIZED, pk__in=pks).in_bulk()
        topic = logbook.electrical_topic()
        return [{"item": items[pk], "electrical": logbook.item_has_topic(items[pk], topic)}
                for pk in pks if pk in items]

    @staticmethod
    def remember_capture(request, asset):
        memory = request.session.get(CAPTURE_SESSION_KEY, {})
        items = [asset.item_id, *[pk for pk in memory.get("items", []) if pk != asset.item_id]][:RECENT_ITEMS]
        request.session[CAPTURE_SESSION_KEY] = {"location": asset.location_id, "items": items}

    def render_page(self, request, lid, bound=None):
        context = {"lid": lid, "can_add_item": request.user.has_perm("inventory.add_item"),
                   "can_add_asset": request.user.has_perm("inventory.add_asset"),
                   "can_add_location": request.user.is_staff and request.user.has_perm("inventory.add_location"),
                   "assets_without_id": Asset.active.exclude(label_ids__status=LabelId.Status.ASSIGNED).exists(),
                   "recent_items": self.recent_items(request)}
        for kind in self.forms:
            context[f"{kind}_form"] = (bound or {}).get(kind) or self.make_form(request, kind)
        # The scripts and styles of all forms on the page, each once.
        context["form_media"] = sum((context[f"{kind}_form"].media for kind in self.forms), Media())
        return render(request, "inventory/label_id/claim.html", context)

    def get(self, request, code):
        lid = get_label_id(code)
        if lid.status != LabelId.Status.RESERVED:
            return redirect(reverse("label_id_resolve", args=[lid.code]))
        return self.render_page(request, lid)

    def post(self, request, code):
        lid = get_label_id(code)
        if lid.status != LabelId.Status.RESERVED:
            return redirect(reverse("label_id_resolve", args=[lid.code]))
        kind = request.POST.get("kind")
        if kind not in self.forms:
            return HttpResponseBadRequest()
        if kind in self.add_permissions and not request.user.has_perm(self.add_permissions[kind]):
            raise PermissionDenied
        form = self.make_form(request, kind, request.POST, request.FILES)
        if not form.is_valid():
            return self.render_page(request, lid, {kind: form})
        try:
            with transaction.atomic():
                if kind == "new_asset":
                    # What optional apps added to the form (e.g. its place on the map) goes with the save.
                    form.instance.move_context = request.POST
                target = form.save() if kind in self.add_permissions else form.cleaned_data[kind]
                if kind == "new_asset":
                    new_assets.complete(target, request.user, label_code=lid.code, electrical=form.is_electrical)
                    form.save_photo(target)
                else:
                    services.claim(lid.code, target, request.user)
        except services.LabelIdError as e:
            messages.error(request, str(e))
            return self.render_page(request, lid, {kind: form})
        messages.success(request, _("The %(name)s %(code)s now belongs to %(target)s.") % {
            "name": naming.name(), "code": lid.display, "target": target})
        if kind == "new_item":
            return redirect("update_item", pk=target.pk)
        if kind == "new_asset":
            # On to the next label: its page offers to scan it (asset_detail.html).
            self.remember_capture(request, target)
            return redirect(target.get_absolute_url() + "?captured=1")
        return redirect(target)


class ItemAutocomplete(autocomplete.Select2QuerySetView):
    """Items that can still get an ID."""

    def get_queryset(self):
        if not self.request.user.has_perm("inventory.claim_labelid"):
            return Item.objects.none()
        qs = Item.active.exclude(label_ids__status=LabelId.Status.ASSIGNED)
        if self.q:
            condition = Q(name__icontains=self.q) | Q(description__icontains=self.q)
            if self.q.isdigit():
                condition |= Q(pk=int(self.q))
            qs = qs.filter(condition)
        return qs.order_by("name")


def _image(content, content_type):
    response = HttpResponse(content, content_type=content_type)
    response["Cache-Control"] = "public, max-age=86400"
    return response


@require_safe
def qr_svg(request, code):
    return _image(qr.svg(get_label_id(code).code), "image/svg+xml")


@require_safe
def qr_png(request, code):
    return _image(qr.png(get_label_id(code).code), "image/png")
