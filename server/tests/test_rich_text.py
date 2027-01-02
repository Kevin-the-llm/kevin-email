#!/usr/bin/env python3
"""sync/rich_text.py: text with formats to HTML, and back."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kevinmail.models import TextFormat  # noqa: E402
from kevinmail.sync import rich_text  # noqa: E402
from kevinmail.sync.parser import sanitize  # noqa: E402


class ToHtml(unittest.TestCase):
    def test_lines_and_styles(self):
        made = rich_text.to_html("Hi Dana\n\nSee you", [TextFormat(3, 7, "bold"), TextFormat(5, 7, "italic")])
        self.assertEqual(made, "<div>Hi <b>Da</b><i><b>na</b></i></div><div><br></div><div>See you</div>")

    def test_lists(self):
        made = rich_text.to_html("Bring:\n• chili\n• wood\n1. drive\n2. cook", [])
        self.assertEqual(made, "<div>Bring:</div><ul><li>chili</li><li>wood</li></ul>"
                               "<ol><li>drive</li><li>cook</li></ol>")

    def test_a_number_that_does_not_count_from_one_stays(self):
        self.assertEqual(rich_text.to_html("5. May", []), "<div>5. May</div>")

    def test_markup_is_escaped_and_addresses_are_linked(self):
        made = rich_text.to_html('<b>&"</b> https://example.com/?a=1&b="x".', [])
        self.assertEqual(made, '<div>&lt;b&gt;&amp;"&lt;/b&gt; <a href="https://example.com/?a=1&amp;b=">'
                               'https://example.com/?a=1&amp;b=</a>"x".</div>')


class AndBack(unittest.TestCase):
    def assert_kept(self, text, formats=()):
        """What is sent comes back the same after the sanitizer."""
        safe_html, _, _ = sanitize('<div dir="ltr">%s</div>' % rich_text.to_html(text, list(formats)))
        self.assertEqual(rich_text.from_html(safe_html), (text, list(formats)))

    def test_plain(self):
        self.assert_kept("")
        self.assert_kept("Hi")
        self.assert_kept("\nHi\n\n\nDana\n")
        self.assert_kept("two  spaces   and a < b & c\n  indented")
        self.assert_kept("See https://example.com/a?b=1&c=2, ok 👍")

    def test_lists(self):
        self.assert_kept("Bring:\n• chili\n• wood\n\n1. drive\n2. cook\nBye")
        self.assert_kept("5. May\n1. one\n• ")

    def test_styles(self):
        self.assert_kept("Hi 👍 Dana", [TextFormat(3, 9, "bold")])
        self.assert_kept("• all of it", [TextFormat(2, 5, "strikethrough"), TextFormat(4, 9, "underline")])

    def test_what_gmail_writes(self):
        text, formats = rich_text.from_html(
            '<div dir="ltr"><div>Hi <strong>all</strong>,<br></div><div><br></div>\n'
            '<ol><li><div>one</div></li><li><font color="#ff0000">two</font></li></ol></div>')
        self.assertEqual((text, formats), ("Hi all,\n\n1. one\n2. two", [TextFormat(3, 6, "bold")]))


if __name__ == "__main__":
    unittest.main()
