"""The image proxy (api/images.py) and its two routes."""
import base64
import http.server
import socket
import threading
import unittest

from test_api_helpers import ApiCase, check, message

from kevinmail.api import images
from kevinmail.api.hosts import is_public
from kevinmail.models import KevinMark, RawMessage, Verdict

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFBQIAX8jx0gAAAABJRU5ErkJggg==")


class PictureServer(http.server.BaseHTTPRequestHandler):
    """A stand-in for a sender's picture host."""

    def do_GET(self):
        if self.path == "/pic.png":
            self.answer(200, "image/png", PNG)
        elif self.path == "/page":
            self.answer(200, "text/html", b"<p>not a picture</p>")
        elif self.path == "/drawing.svg":
            self.answer(200, "image/svg+xml", b"<svg><script>alert(1)</script></svg>")
        elif self.path == "/mislabelled.png":
            self.answer(200, "application/octet-stream", PNG)
        elif self.path == "/svg-as.png":
            self.answer(200, "image/png", b"<svg><script>alert(1)</script></svg>")
        elif self.path == "/huge.png":
            self.answer(200, "image/png", b"x" * (images.MAX_IMAGE_BYTES + 1))
        elif self.path == "/to-pic":
            self.redirect("/pic.png")
        elif self.path == "/to-inside":
            self.redirect("http://intranet.example.com:%d/pic.png" % self.server.server_port)
        elif self.path == "/loop":
            self.redirect("/loop")
        else:
            self.answer(404, "text/plain", b"no")

    def answer(self, code, content_type, body):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def redirect(self, location):
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


class QuietServer(http.server.ThreadingHTTPServer):
    """The fetch hangs up on purpose (too large); that's not an error here."""

    def handle_error(self, request, client_address):
        pass


class PictureHostMixin:
    """Starts PictureServer on 127.0.0.1 and a fence that lets the fetch
    reach it as pics.example.com, while the rest of the fence stays real."""

    def start_picture_host(self):
        self.picture_host = QuietServer(("127.0.0.1", 0), PictureServer)
        self.picture_port = self.picture_host.server_address[1]
        threading.Thread(target=self.picture_host.serve_forever, daemon=True).start()
        self.addCleanup(self.picture_host.server_close)
        self.addCleanup(self.picture_host.shutdown)
        self.fence = images.FetchFence(resolve=self.fake_dns, address_allowed=self.allowed,
                                       ports=frozenset({80, 443, self.picture_port}))

    def fake_dns(self, host, port, proto=0):
        names = {"pics.example.com": ["127.0.0.1"],
                 "intranet.example.com": ["192.168.1.10"],
                 "split.example.com": ["93.184.215.14", "10.0.0.5"]}
        if host not in names:
            raise socket.gaierror("no such host")
        answers = []
        for address in names[host]:
            answers.append((socket.AF_INET, socket.SOCK_STREAM, proto, "", (address, port)))
        return answers

    def allowed(self, address):
        return address == "127.0.0.1" or is_public(address)

    def url(self, path, host="pics.example.com"):
        return "http://%s:%d%s" % (host, self.picture_port, path)


class ImageRefsTest(unittest.TestCase):
    def test_counts_remote_and_inline_in_order(self):
        html = ('<p>Hi</p><img data-remote-src="https://a.example.com/1.png?x=1&amp;y=2" />'
                '<img alt="no source" /><img src="cid:att2" />'
                '<img data-remote-src="//b.example.com/2.gif" />')
        self.assertEqual(images.image_refs(html), [
            images.ImageRef("remote", "https://a.example.com/1.png?x=1&y=2"),
            images.ImageRef("inline", "att2"),
            images.ImageRef("remote", "//b.example.com/2.gif"),
        ])

    def test_no_html(self):
        self.assertEqual(images.image_refs(""), [])


class FetchTest(PictureHostMixin, unittest.TestCase):
    def setUp(self):
        self.start_picture_host()

    def fetch(self, url):
        return images.fetch_remote_image(url, self.fence)

    def refused(self, url):
        with self.assertRaises(images.ImageFetchFailed) as caught:
            self.fetch(url)
        return caught.exception.reason

    def test_fetches_a_picture(self):
        self.assertEqual(self.fetch(self.url("/pic.png")), ("image/png", PNG))

    def test_follows_a_redirect(self):
        self.assertEqual(self.fetch(self.url("/to-pic")), ("image/png", PNG))

    def test_refuses_what_is_not_a_raster_picture(self):
        self.assertEqual(self.refused(self.url("/page")), "not_an_image")
        self.assertEqual(self.refused(self.url("/drawing.svg")), "not_an_image")

    def test_a_vague_label_is_judged_by_the_bytes(self):
        self.assertEqual(self.fetch(self.url("/mislabelled.png")), ("image/png", PNG))

    def test_a_picture_label_on_something_else_is_refused(self):
        self.assertEqual(self.refused(self.url("/svg-as.png")), "not_an_image")

    def test_refuses_a_huge_picture(self):
        self.assertEqual(self.refused(self.url("/huge.png")), "too_large")

    def test_refuses_inside_addresses(self):
        self.assertEqual(self.refused(self.url("/pic.png", "intranet.example.com")),
                         "private_address")
        self.assertEqual(self.refused(self.url("/pic.png", "split.example.com")),
                         "private_address")
        self.assertEqual(self.refused("http://10.0.0.1/pic.png"), "private_address")
        self.assertEqual(self.refused("http://kevin.home/pic.png"), "private_address")
        self.assertEqual(self.refused("http://localhost/pic.png"), "private_address")

    def test_refuses_a_redirect_inside(self):
        self.assertEqual(self.refused(self.url("/to-inside")), "private_address")

    def test_refuses_endless_redirects(self):
        self.assertEqual(self.refused(self.url("/loop")), "too_many_redirects")

    def test_refuses_odd_addresses(self):
        self.assertEqual(self.refused("ftp://pics.example.com/pic.png"), "bad_address")
        self.assertEqual(self.refused("http://pics.example.com:8080/pic.png"), "bad_address")
        self.assertEqual(self.refused("http://user:pw@pics.example.com/pic.png"), "bad_address")
        self.assertEqual(self.refused("http://nowhere.example.com/pic.png"), "unknown_host")


class ImageRoutesTest(PictureHostMixin, ApiCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.start_picture_host()
        self.parts.image_fence = self.fence
        html = ('<p>Pictures</p><img data-remote-src="%s" /><img src="cid:att9" />'
                '<img data-remote-src="%s" />' % (self.url("/pic.png"), self.url("/page")))
        self.add("m_pics", "t_pics", html)
        self.add("m_spoof", "t_spoof", html, sender="dana@other.example.org")

    def add(self, message_id, thread_id, html, **fields):
        uid = 100 + len(self.store._messages)
        self.store.upsert_message(RawMessage("a_gmail", "INBOX", uid, b""),
                                  message(message_id, thread_id, html=html,
                                          remote_images=2, **fields))

    def test_remote_picture_comes_through_the_home_server(self):
        code, body, _, _ = self.call("GET", "/v1/messages/m_pics/images/0")
        self.assertEqual(code, 200)
        check(self, "/v1/messages/{messageId}/images/{index}", "GET", 200, body)
        self.assertEqual(body["content_type"], "image/png")
        self.assertEqual(base64.b64decode(body["data"]), PNG)
        self.assertEqual(self.registry.value("kevinmail_image_fetches_total",
                                             kind="remote", result="ok"), 1)
        # The picture's address never reaches the logs.
        self.assertNotIn("pics.example.com", self.logs.getvalue())

    def test_inline_picture_comes_from_the_message(self):
        self.store.attachment = lambda owner, message_id, attachment_id: ("a.png", "image/png", PNG)
        code, body, _, _ = self.call("GET", "/v1/messages/m_pics/images/1")
        self.assertEqual((code, base64.b64decode(body["data"])), (200, PNG))

    def test_mislabelled_inline_picture_still_shows(self):
        self.store.attachment = lambda owner, message_id, attachment_id: (
            "a.jpg", "application/octet-stream", PNG)
        code, body, _, _ = self.call("GET", "/v1/messages/m_pics/images/1")
        self.assertEqual((code, body["content_type"]), (200, "image/png"))

    def test_not_a_picture_is_a_502(self):
        code, body, _, _ = self.call("GET", "/v1/messages/m_pics/images/2")
        self.assertEqual(code, 502)
        check(self, "/v1/messages/{messageId}/images/{index}", "GET", 502, body)
        self.assertEqual(self.registry.value("kevinmail_image_fetches_total",
                                             kind="remote", result="not_an_image"), 1)

    def test_unknown_picture_or_message(self):
        self.assertEqual(self.call("GET", "/v1/messages/m_pics/images/3")[0], 404)
        self.assertEqual(self.call("GET", "/v1/messages/m_pics/images/x")[0], 404)
        self.assertEqual(self.call("GET", "/v1/messages/md/images/0")[0], 404)  # Dana's

    def test_phishing_pictures_stay_off(self):
        self.store.set_mark("m_pics", KevinMark(Verdict.PHISHING, "fake bank"))
        code, body, _, _ = self.call("GET", "/v1/messages/m_pics/images/0")
        self.assertEqual(code, 403)
        check(self, "/v1/messages/{messageId}/images/{index}", "GET", 403, body)

    def test_always_show_from_this_sender(self):
        code, body, _, _ = self.call("GET", "/v1/threads/t_pics")
        self.assertFalse(body["messages"][0]["show_images"])
        code, body, _, _ = self.call("PUT", "/v1/messages/m_pics/sender-images", {"always": True})
        self.assertEqual((code, body), (200, {"always": True}))
        check(self, "/v1/messages/{messageId}/sender-images", "PUT", 200, body)
        code, body, _, _ = self.call("GET", "/v1/threads/t_pics")
        check(self, "/v1/threads/{threadId}", "GET", 200, body)
        self.assertTrue(body["messages"][0]["show_images"])
        self.call("PUT", "/v1/messages/m_pics/sender-images", {"always": False})
        code, body, _, _ = self.call("GET", "/v1/threads/t_pics")
        self.assertFalse(body["messages"][0]["show_images"])

    def test_spam_never_shows_pictures_by_itself(self):
        self.call("PUT", "/v1/messages/m_pics/sender-images", {"always": True})
        self.store.set_mark("m_pics", KevinMark(Verdict.SPAM, "a sale"))
        code, body, _, _ = self.call("GET", "/v1/threads/t_pics")
        self.assertFalse(body["messages"][0]["show_images"])
        code, body, _, _ = self.call("PUT", "/v1/messages/m_pics/sender-images", {"always": True})
        self.assertEqual(code, 422)

    def test_unproven_sender_cant_always_show(self):
        code, body, _, _ = self.call("PUT", "/v1/messages/m_spoof/sender-images", {"always": True})
        self.assertEqual(code, 422)
        check(self, "/v1/messages/{messageId}/sender-images", "PUT", 422, body)
        self.assertEqual(self.call("PUT", "/v1/messages/m_pics/sender-images", {})[0], 400)


if __name__ == "__main__":
    unittest.main()
