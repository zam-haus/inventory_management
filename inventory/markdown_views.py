"""Uploads of images embedded in Markdown texts (markdown_editor.js, docs/markdown.md)."""
from django import forms
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.http import JsonResponse
from django.template.defaultfilters import filesizeformat
from django.utils.translation import gettext as _, gettext_lazy
from django.views import View

from .models import MarkdownImage

MAX_UPLOAD_SIZE = 25 * 1024 * 1024


class MarkdownImageForm(forms.Form):
    image = forms.ImageField(label=gettext_lazy("image"))

    def clean_image(self):
        image = self.cleaned_data["image"]
        if image.size > MAX_UPLOAD_SIZE:
            raise forms.ValidationError(_("Images can have at most %(size)s.") % {"size": filesizeformat(MAX_UPLOAD_SIZE)})
        return image


class MarkdownImageUploadView(PermissionRequiredMixin, View):
    """Stores an image from the editor and answers with its URL to embed: {"ok": true, "url": …}, or
    {"ok": false, "error": …} (requests.js)."""
    permission_required = "inventory.add_markdownimage"
    raise_exception = True
    http_method_names = ["post"]

    def post(self, request):
        form = MarkdownImageForm(files=request.FILES)
        if not form.is_valid():
            return JsonResponse({"ok": False, "error": " ".join(form.errors.get("image", []))}, status=400)
        image = MarkdownImage.create_from_upload(form.cleaned_data["image"], request.user)
        return JsonResponse({"ok": True, "url": image.image.url})
