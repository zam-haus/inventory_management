import re

from django.test import SimpleTestCase

from ..templatetags.mytemplatetags import markdown, markdown_plain


class MarkdownTests(SimpleTestCase):
    def test_links_and_lists(self):
        html = markdown("[Manual](https://example.org/manual.pdf)\n\n- one\n- two")
        self.assertInHTML('<a href="https://example.org/manual.pdf" rel="nofollow noopener noreferrer">Manual</a>', html)
        self.assertInHTML("<ul><li>one</li><li>two</li></ul>", html)

    def test_line_breaks_of_plain_descriptions_stay(self):
        self.assertInHTML("<p>Steel<br>M4 x 20</p>", markdown("Steel\nM4 x 20"))

    def test_unsafe_html_is_removed(self):
        html = markdown('<script>alert(1)</script><a href="/x" onclick="steal()">x</a> [y](javascript:alert(2)) '
                        '<img src=x onerror=alert(3)>')
        for unsafe in ("<script", "alert(1)", "onclick", "javascript:", "<img", "onerror"):
            self.assertNotIn(unsafe, html)

    def test_checklists_show_boxes_that_cannot_be_changed(self):
        html = markdown("- [ ] Rungs firm\n- [x] Feet complete\n- plain")
        self.assertInHTML('<li class="task-list-item"><input type="checkbox" disabled="disabled"> Rungs firm</li>', html)
        self.assertInHTML('<li class="task-list-item"><input checked="checked" type="checkbox" disabled="disabled">'
                          ' Feet complete</li>', html)
        self.assertInHTML("<li>plain</li>", html)
        self.assertEqual(markdown_plain("- [x] Feet complete"), "Feet complete")
        # An input written as HTML becomes such a box too, nothing to type into or to send.
        html = markdown('<input type="text" name="q" value="x" onfocus="steal()"> <form><input type="submit"></form>')
        self.assertNotIn("text", html)
        self.assertNotIn("submit", html)
        self.assertNotIn("onfocus", html)
        self.assertNotIn("<form", html)
        boxes = re.findall(r"<input[^>]*>", html)
        self.assertEqual(len(boxes), 2)
        self.assertTrue(all('type="checkbox"' in box and 'disabled="disabled"' in box for box in boxes))

    def test_text_is_escaped(self):
        self.assertInHTML("<p>a &amp; b &lt; c</p>", markdown("a & b < c"))

    def test_plain_preview(self):
        self.assertEqual(markdown_plain("# Head\nsome **bold** [link](https://example.org)"), "Head some bold link")
        self.assertEqual(markdown_plain(""), "")
