#!/usr/bin/env python3
"""sync/compose.py and quote.py: a formatted mail with the original under it,
as it goes out, and as a draft that is opened and saved again."""
import email
import email.policy
import os
import sys
import tempfile
import unittest
from email.message import EmailMessage

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kevinmail.api import convert  # noqa: E402
from kevinmail.fakes import fake_account  # noqa: E402
from kevinmail.models import (  # noqa: E402
    Address, KevinMark, Outgoing, Quote, RawMessage, TextFormat, Verdict,
)
from kevinmail.store.crypto import Keyring  # noqa: E402
from kevinmail.store.sqlite_store import SqliteStore  # noqa: E402
from kevinmail.sync import compose  # noqa: E402
from kevinmail.sync.parser import MailParser  # noqa: E402

OWNER = "u_alex"
DANA = Address("dana@example.com", "Dana Whitfield")
PICTURE = b"\x89PNG logo"
REPLY_HEADING = "On Dec 5, 2026 at 9:30 AM Dana Whitfield <dana@example.com> wrote:"
FORWARD_HEADING = "---------- Forwarded message ---------\nFrom: Dana Whitfield <dana@example.com>\nSubject: Trip"


def original_mail() -> bytes:
    """Mail with a layout, a picture of its own, one from the web and a file."""
    mail = EmailMessage(policy=email.policy.SMTP)
    mail["From"] = "Dana Whitfield <dana@example.com>"
    mail["To"] = "alex@example.com"
    mail["Subject"] = "Trip"
    mail["Message-ID"] = "<trip@example.com>"
    mail["Date"] = "Sat, 05 Dec 2026 09:30:00 +0000"
    mail.set_content("Bring chili.")
    mail.add_alternative(
        '<table bgcolor="#eeeeee"><tr><td>Bring <b>chili</b>.</td></tr></table><script>bad()</script>'
        '<img src="cid:logo@example.com"><img src="https://example.com/a.png">', subtype="html")
    mail.get_payload()[1].add_related(PICTURE, "image", "png", cid="<logo@example.com>")
    mail.add_attachment(b"%PDF", maintype="application", subtype="pdf", filename="map.pdf")
    return mail.as_bytes()


class Composing(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = SqliteStore(os.path.join(folder.name, "mail.db"), Keyring(b"k" * 32))
        self.addCleanup(self.store.close)
        self.account = fake_account(owner_id=OWNER)
        self.account.sender_name = "Alex Rivera"
        self.store.add_account(self.account, "app-password")
        self.uid = 0
        self.original = self.keep(original_mail(), "INBOX")

    def keep(self, rfc822: bytes, folder: str) -> str:
        self.uid += 1
        message_id = "m%d" % self.uid
        raw = RawMessage(self.account.id, folder, self.uid, rfc822)
        parser = MailParser({(self.account.id, folder): folder.lower()})
        self.store.upsert_message(raw, parser.parse(raw, message_id, "t_%s_trip" % self.account.id))
        return message_id

    def build(self, own_text, heading="", quoted="", formats=(), **more):
        text = own_text + ("\n\n" + heading + "\n\n" + quoted if heading else "")
        out = Outgoing(self.account.id, [DANA], "Re: Trip", text, formats=list(formats), **more)
        if heading:
            out.quote = Quote(more.get("in_reply_to") or more["forward_of"], len(own_text) + 2)
        return out

    def sent(self, out: Outgoing):
        rfc822 = compose.build(self.account, OWNER, out, self.store).rfc822
        return email.message_from_bytes(rfc822, policy=email.policy.default)

    @staticmethod
    def html_of(mail) -> str:
        return mail.get_body(("html",)).get_content()

    def reply(self):
        return self.build("Will do", REPLY_HEADING, "> Bring chili.", [TextFormat(0, 4, "bold")],
                          in_reply_to=self.original)

    def forward(self):
        return self.build("FYI", FORWARD_HEADING, "Bring chili.", forward_of=self.original)


class Sending(Composing):
    def test_an_app_without_formatting_sends_plain_text(self):
        mail = self.sent(Outgoing(self.account.id, [DANA], "Trip", "Hi"))
        self.assertEqual(mail["From"], "Alex Rivera <alex@example.com>")
        self.assertEqual(mail.get_content_type(), "text/plain")

    def test_formatted_mail_has_both(self):
        mail = self.sent(self.build("• chili", formats=[TextFormat(2, 7, "bold")]))
        self.assertEqual(mail.get_body(("plain",)).get_content().strip(), "• chili")
        self.assertIn("<ul><li><b>chili</b></li></ul>", self.html_of(mail))

    def test_a_reply_quotes_the_original(self):
        mail = self.sent(self.reply())
        made = self.html_of(mail)
        self.assertIn("<b>Will</b> do", made)
        self.assertIn("&lt;dana@example.com&gt; wrote:", made)
        self.assertIn('<blockquote class="gmail_quote"', made)
        self.assertIn('<table bgcolor="#eeeeee">', made)
        self.assertIn('src="https://example.com/a.png"', made)
        self.assertNotIn("bad()", made)
        self.assertTrue(mail.get_body(("plain",)).get_content().strip().endswith("> Bring chili."))
        self.assertEqual(list(mail.iter_attachments()), [], "a reply leaves the files out")

    def test_a_quoted_picture_comes_along(self):
        mail = self.sent(self.reply())
        [picture] = [part for part in mail.walk() if part.get_content_type() == "image/png"]
        self.assertEqual(picture.get_content(), PICTURE)
        self.assertIn('src="cid:%s"' % picture["Content-ID"].strip("<>"), self.html_of(mail))

    def test_a_forward_keeps_the_layout_and_the_files(self):
        mail = self.sent(self.forward())
        made = self.html_of(mail)
        self.assertIn("Forwarded message ---------<br>From: Dana", made)
        self.assertIn('<table bgcolor="#eeeeee">', made)
        self.assertNotIn("<blockquote", made)
        names = [part.get_filename() for part in mail.iter_attachments()]
        self.assertEqual(names, ["map.pdf"], "the picture is in the layout, and not twice")

    def test_phishing_is_quoted_without_its_links(self):
        self.store.set_mark(self.original, KevinMark(Verdict.PHISHING))
        made = self.html_of(self.sent(self.forward()))
        self.assertNotIn("<table", made)
        self.assertIn("Bring chili.", made)


class SavingAgain(Composing):
    def opened(self, out: Outgoing) -> tuple[str, dict]:
        """Save a draft -> (its id, what the app gets to go on with)."""
        rfc822 = compose.build(self.account, OWNER, out, self.store, draft=True).rfc822
        draft_id = self.keep(rfc822, "Drafts")
        message = self.store.message(OWNER, draft_id)
        return draft_id, convert.message(message, KevinMark())["draft"]

    def saved_again(self, out: Outgoing) -> Outgoing:
        """The same draft, opened and sent on as the app does."""
        draft_id, draft = self.opened(out)
        text = draft["body_text"] + "\n\n" + draft["quoted_text"]
        formats = [TextFormat(**part) for part in draft["formats"]]
        return Outgoing(self.account.id, [DANA], "Re: Trip", text, in_reply_to=out.in_reply_to,
                        forward_of=draft_id, formats=formats,
                        quote=Quote(draft_id, len(draft["body_text"]) + 2))

    def test_a_reply_stays_the_same(self):
        _, draft = self.opened(self.reply())
        self.assertEqual(draft, {"body_text": "Will do",
                                 "formats": [{"start": 0, "end": 4, "style": "bold"}],
                                 "quoted_text": REPLY_HEADING + "\n\n> Bring chili."})
        twice = self.saved_again(self.saved_again(self.reply()))
        mail = self.sent(twice)
        made = self.html_of(mail)
        self.assertEqual(made.count("wrote:"), 1)
        self.assertIn("<b>Will</b> do</div></div><br>", made)
        self.assertIn('src="https://example.com/a.png"', made)
        pictures = [part for part in mail.walk() if part.get_content_type() == "image/png"]
        self.assertEqual(len(pictures), 1)

    def test_a_forward_stays_the_same(self):
        mail = self.sent(self.saved_again(self.saved_again(self.forward())))
        made = self.html_of(mail)
        self.assertEqual(made.count("Forwarded message"), 1)
        self.assertIn('<table bgcolor="#eeeeee">', made)
        names = [part.get_filename() for part in mail.iter_attachments()]
        self.assertEqual(names, ["map.pdf"])

    def test_a_forwarded_forward_stays_whole(self):
        inner = "Look at this.\n\n" + FORWARD_HEADING + "\n\nBring chili."
        original = EmailMessage(policy=email.policy.SMTP)
        original["From"] = "dana@example.com"
        original.set_content(inner)
        forwarded = self.keep(original.as_bytes(), "INBOX")
        _, draft = self.opened(self.build("FYI", FORWARD_HEADING, inner, forward_of=forwarded))
        self.assertEqual(draft["quoted_text"], FORWARD_HEADING + "\n\n" + inner)

    def test_without_its_quote_a_draft_has_no_pictures_left(self):
        draft_id, _ = self.opened(self.reply())
        mail = self.sent(self.build("Will do", forward_of=draft_id))
        self.assertEqual(list(mail.iter_attachments()), [])

    def test_numbered_lines_stay_in_the_text(self):
        draft_id, draft = self.opened(self.build("1. drive\n2. cook"))
        self.assertEqual(draft["body_text"], "1. drive\n2. cook")
        self.assertEqual(self.store.message(OWNER, draft_id).body_text, "1. drive\n2. cook")


if __name__ == "__main__":
    unittest.main()
