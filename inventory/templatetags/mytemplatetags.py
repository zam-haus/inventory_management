import re

import markdown as markdown_lib
import nh3
from markdown.extensions import Extension
from markdown.treeprocessors import Treeprocessor
from django import template
from django.utils.html import strip_tags
from django.utils.safestring import mark_safe

from ..markdown import image_url_prefix

register = template.Library()

# Descriptions are public; everything else written in Markdown is removed.
MARKDOWN_TAGS = {
    "p", "br", "strong", "em", "a", "ul", "ol", "li", "code", "pre", "blockquote",
    "h3", "h4", "h5", "h6", "hr", "img", "input",
}
# A checklist item ("- [ ] …", "- [x] …"; _TaskList) starts with this; the box is shown, never edited.
TASK = re.compile(r"\[([ xX])\] ")
IMAGE = re.compile(r"<img\b[^>]*>")
IMAGE_SOURCE = re.compile(r'\ssrc="[^"]+"')


@register.simple_tag
def url_replace(request, field, value):
    d = request.GET.copy()
    d[field] = value
    return d.urlencode()

@register.simple_tag
def url_delete(request, field):
    d = request.GET.copy()
    del d[field]
    return d.urlencode()


class _HeadingsBelowTheSection(Treeprocessor):
    """A text is shown in a section with its own heading (an h2, e.g. "Notes"): its headings go below it, # an h3,
    ## an h4 and so on, at most an h6."""

    def run(self, root):
        for element in root.iter():
            if element.tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
                element.tag = f"h{min(6, int(element.tag[1]) + 2)}"


class _HeadingsBelowTheSectionExtension(Extension):
    def extendMarkdown(self, md):
        md.treeprocessors.register(_HeadingsBelowTheSection(md), "headings_below_the_section", 5)


class _TaskList(Treeprocessor):
    """Checklists as the editor writes them ("- [ ] open", "- [x] done"): each such list item starts with a ticked
    or empty box (render_markdown makes every box a disabled checkbox)."""

    def run(self, root):
        for item in root.iter("li"):
            holder = item[0] if len(item) and item[0].tag == "p" and not (item.text or "").strip() else item
            match = TASK.match(holder.text or "")
            if not match:
                continue
            box = holder.makeelement("input", {"type": "checkbox"})
            if match[1] in "xX":
                box.set("checked", "checked")
            box.tail = " " + holder.text[match.end():]
            holder.text = ""
            holder.insert(0, box)
            item.set("class", "task-list-item")


class _TaskListExtension(Extension):
    def extendMarkdown(self, md):
        md.treeprocessors.register(_TaskList(md), "task_list", 4)
def _embedded_images_only(tag, attribute, value):
    """Images only from the folder of embedded images (MarkdownImage), never from elsewhere."""
    if tag == "img" and attribute == "src" and (not value.startswith(image_url_prefix()) or ".." in value):
        return None
    return value


def render_markdown(text):
    # nl2br keeps the line breaks of descriptions written before Markdown.
    html = markdown_lib.markdown(text or "", extensions=[
        "nl2br", "sane_lists", _HeadingsBelowTheSectionExtension(), _TaskListExtension()])
    html = nh3.clean(
        html, tags=MARKDOWN_TAGS,
        attributes={"a": {"href", "title"}, "img": {"src", "alt", "title"}, "input": {"checked"}},
        # Any input, also one written as HTML, is a checkbox that cannot be changed.
        set_tag_attribute_values={"input": {"type": "checkbox", "disabled": "disabled"}},
        allowed_classes={"li": {"task-list-item"}},
        url_schemes={"http", "https", "mailto"}, link_rel="nofollow noopener noreferrer",
        attribute_filter=_embedded_images_only,
    )
    # An image whose source was removed is left out.
    return IMAGE.sub(lambda match: match[0] if IMAGE_SOURCE.search(match[0]) else "", html)


@register.filter(is_safe=True)
def markdown(text):
    return mark_safe(render_markdown(text))


def plain_markdown(text):
    """The text of rendered Markdown, for short previews."""
    return " ".join(strip_tags(render_markdown(text)).split())


@register.filter
def markdown_plain(text):
    return plain_markdown(text)


@register.inclusion_tag("inventory/usage_level.html")
def usage_level(level, long=False):
    """
    The briefing requirement as a coloured symbol; the short form names the colour
    and explains it on hover, the long form shows the explanation.
    """
    from ..models import USAGE_LEVEL_DESCRIPTIONS, USAGE_LEVEL_ICONS, UsageLevel

    if not level:
        return {"level": None}
    return {"level": level, "label": UsageLevel(level).label, "icon": USAGE_LEVEL_ICONS[level],
            "description": USAGE_LEVEL_DESCRIPTIONS[level], "long": long}
