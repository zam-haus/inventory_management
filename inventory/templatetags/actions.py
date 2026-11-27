"""Actions that are not available stay visible to logged-in users: a disabled button says why.

`action` writes both ways of an action, the link and the disabled button, from one place; the reason comes from
inventory/permissions.py, the same check the view makes. Guests do not see actions they lack the permission for. Technical reasons that a
guest can solve (no JavaScript, no camera) are explained to everyone: `script_action` (in Python script_button, e.g.
for the scan buttons of form fields) renders such a button disabled, and its script enables it or explains another
reason (inventoryActions in actions.js)."""
from itertools import count

from django import template
from django.utils.html import format_html, format_html_join
from django.utils.translation import gettext as _

from ..permissions import ACTION_PERMISSIONS

register = template.Library()
_ids = count(1)


@register.simple_tag(takes_context=True)
def disabled_action(context, content, name="", reason="", classes="btn btn-secondary", label=""):
    """A visible but disabled button; hovering, focusing or tapping it shows `reason`.

    Without a reason, it says the user lacks the permission. `content` is what the button
    shows (text or an icon), `label` a short text after it, `name` what screen readers
    announce (default: label, else content).
    Renders nothing for guests. Pass the classes of the usable button: disabled, it shows
    only the outline (actions.css).
    """
    user = context.get("user")
    if not (user and user.is_authenticated):
        return ""
    reason = reason or _("Your account is not allowed to do this. Ask an inventory admin for the permission.")
    if label:
        content = format_html('{} <span class="action-label">{}</span>', content, label)
        name = name or label
    return _disabled(content, name or content, reason, classes)


def _attributes(attributes):
    """Keyword arguments as HTML attributes: underscores written as hyphens, True an attribute without a value,
    None or False none."""
    return format_html_join(
        "", " {}", ((format_html('{}="{}"', key.replace("_", "-"), value) if value is not True else key.replace("_", "-"),)
                    for key, value in attributes.items() if value is not None and value is not False))


def _disabled(content, name, reason, classes, attributes=None, wrapper_classes=""):
    """The disabled button in its wrapper, which takes the focus, names it and shows `reason` (as a tooltip, and
    to screen readers as its description). `attributes` go on the button."""
    reason_id = f"disabled-action-{next(_ids)}"
    return format_html(
        '<span class="{}" tabindex="0" role="button" aria-disabled="true" aria-label="{}"'
        ' aria-describedby="{}" data-bs-toggle="tooltip" title="{}">'
        '<button class="{}" type="button" disabled aria-hidden="true"{}>{}</button>'
        '<span id="{}" class="visually-hidden">{}</span></span>',
        " ".join(["disabled-action", *wrapper_classes.split()]), name, reason_id, reason, classes,
        _attributes(attributes or {}), content, reason_id, reason,
    )


def script_button(content, name, classes="btn btn-secondary", wrapper_classes="", **attributes):
    """A button its script makes usable, disabled until then, for guests too: without JavaScript it says so; the
    script enables it or gives another reason, e.g. no camera (inventoryActions.enable/explain, actions.js).
    `name` is what screen readers announce, also once it is enabled; `attributes` go on the button, written as for
    `action` (data_scan_locations=True); `wrapper_classes` on the wrapper while it is disabled."""
    return _disabled(content, name, _("This needs JavaScript."), classes, {"aria_label": name, **attributes},
                     wrapper_classes)


@register.simple_tag
def script_action(content, name="", label="", classes="btn btn-secondary", wrapper_classes="", **attributes):
    """script_button in templates; `content`, `label` and `name` as for disabled_action."""
    if label:
        content = format_html('{} <span class="action-label">{}</span>', content, label)
        name = name or label
    return script_button(content, name or content, classes, wrapper_classes, **attributes)


@register.filter
def may(user, action_name):
    """Whether `user` has the permissions of the action (permissions.ACTION_PERMISSIONS), for `action`'s allowed."""
    return user.has_perms(ACTION_PERMISSIONS[action_name])


@register.simple_tag(takes_context=True)
def action(context, href, content, label="", name="", denied=None, allowed=True, classes="btn btn-secondary",
           **attributes):
    """A link to an action, or the same action disabled with why (disabled_action).

    It is disabled with `denied`, the reason from inventory/permissions.py (e.g. move_denied), or without
    `allowed` (e.g. perms.inventory.add_location), then with the reason that the account lacks the permission.
    `content`, `label` and `name` as for disabled_action; `name` is also the link's tooltip, and what screen readers
    announce of a link without a label. Further keyword arguments are attributes of the link, underscores written as
    hyphens: data_modal_open="…" is data-modal-open="…", True an attribute without a value, None or False none.
    """
    if denied or not allowed:
        return disabled_action(context, content, name=name, reason=denied or "", classes=classes, label=label)
    if label:
        content = format_html('{} <span class="action-label">{}</span>', content, label)
    if name:
        attributes = {**attributes, "data_bs_toggle": "tooltip", "title": name}
        if not label:
            attributes.setdefault("aria_label", name)
    return format_html('<a class="{}" href="{}"{}>{}</a>', classes, href, _attributes(attributes), content)
