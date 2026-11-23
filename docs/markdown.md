# Markdown texts and embedded images

Descriptions of items, notes of assets and logbook texts are Markdown
(`inventory.markdown.MARKDOWN_FIELDS`), rendered by the `markdown` filter (`inventory/templatetags/mytemplatetags.py`,
only the tags in `MARKDOWN_TAGS`). They are edited with a WYSIWYG editor and may embed images. A text is shown in a
section with its own heading (an h2: "Notes", "About this item"), so its headings go below it: `#` becomes an h3,
`##` an h4, and so on, at most an h6; they are styled smaller than the section's heading.

## Editor

`widgets.MarkdownEditor` renders the field's textarea; `markdown_editor.js` puts the
[TOAST UI Editor](../inventory/static/inventory/vendor/toastui-editor/README.md) (vendored, without its usage
statistics) over it and writes the Markdown back into the textarea, which the form sends. Without
JavaScript the textarea stays. Loading a text into the editor changes nothing; only what people edit is
written back (the editor writes some Markdown differently, e.g. `*` for list items). Resetting the form,
e.g. by closing its dialog, resets the editor; a script that sets the textarea (e.g. a logbook topic template)
fires `markdown-editor-update` on it, and the editor shows the new text. The toolbar offers only what the pages
show: headings, bold, italic, lists, checklists, links and images, in one row that fits a phone. The image button opens the device's file choice (on
phones: camera or gallery) instead of the editor's own image popup, which does not fit narrow screens; the
link popup stays within the editor. Without an upload URL (`data-markdown-editor` empty) there is no image button
and pasted or dropped images are left out. On phones the switch between WYSIWYG and the Markdown source is hidden.
Every form with a field of `MARKDOWN_FIELDS` must use the widget; a test checks that.
In the admin, `MarkdownFieldsAdminMixin` gives every such field the editor too (item description, asset notes,
logbook topic templates). What is written looks as it will on the page (`markdown_editor.css`): the page's font and
line height, lists and checklist boxes where the page has them, also in the admin, whose own list margins are
undone; the editor shows a blank line as an empty paragraph, which stands in for the space between paragraphs.
The script also works where it comes before the fields (the admin loads it in the `<head>`).

**Checklists** are lists whose items start with `[ ]` or `[x]` (`- [ ] Rungs firm`, the editor writes `* [ ]`):
the pages show each item with a box, ticked or empty, that cannot be changed there (`mytemplatetags._TaskList`).
The sanitizer turns every `input`, also one written as HTML, into such a disabled checkbox.

django-autocomplete-light watches the whole page (a MutationObserver on `<html>`) and runs jQuery's `find()` on
every node added anywhere, which briefly sets an `id` on it. In the editor that counts as an edit: the editor draws
anew, adds nodes, and typing hangs in that loop (seen in Firefox, also reproducible in Chrome). `observer_guard.js`,
loaded before dal's script with every autocomplete (`widgets.AutocompleteSelect`), keeps observers of the whole
page out of `[data-observer-private]`, which the editor's holder is; the editor's own observer is unaffected.

## Images

Images pasted, dropped or chosen in the editor are uploaded (`markdown/images/upload`, needs
`inventory.add_markdownimage`, which migration `inventory.0060` grants to the local group) and embedded with
their URL. They are stored as `inventory.MarkdownImage` below `MEDIA_ROOT/markdown/<random folder>/`, turned
upright and scaled down to 2000 pixels at most (animations are kept as they are), and served like photos.

Rendered Markdown (the `markdown` filter) shows images only from that folder; images from anywhere else
are left out, so a text cannot load anything from other sites. Images fit their column (`markdown.css`).

An image is kept while a text in `MARKDOWN_FIELDS` refers to it (also of deleted items). Images no text
refers to are deleted a day after their upload (`inventory.markdown.remove_unused_images`, nightly by Celery
beat), so a text being written can still take them. The admin lists them under **Embedded images**.
