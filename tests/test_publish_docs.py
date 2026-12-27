import email.message
import http.client
import io
import json
import pathlib
import sys
import time
import unittest
import urllib.error
import urllib.parse
from unittest import mock

import pytest

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent / "scripts"
sys.path[:0] = [str(SCRIPTS), str(SCRIPTS / "ci")]

import download  # noqa: E402  # pylint: disable=wrong-import-position
import publish_docs  # noqa: E402  # pylint: disable=wrong-import-position

PAGE = b"<html>frontier</html>"

# The only host the credential may be sent to, derived from the production
# default the same way the client must derive it — never a second literal.
# `hostname` is typed Optional; the production default always carries a host.
HUB_HOST = urllib.parse.urlsplit(publish_docs.DEFAULT_URL).hostname
assert isinstance(HUB_HOST, str)


class Response:
    """Context-manager stand-in for urlopen's return value."""

    def __init__(self, status: int, body: bytes):
        self.status = status
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self) -> bytes:
        return self._body


class MultipartTests(unittest.TestCase):
    def test_encodes_fields_and_the_file_under_the_name_the_hub_reads(self):
        body, content_type = publish_docs.multipart(
            {"slug": "a/b", "from": "ai-researcher"}, "page.html", PAGE)

        boundary = content_type.split("boundary=")[1]
        self.assertIn(f"--{boundary}".encode(), body)
        self.assertIn(b'name="slug"', body)
        self.assertIn(b"a/b", body)
        # The hub takes the document from a part named exactly `file`.
        self.assertIn(b'name="file"; filename="page.html"', body)
        self.assertIn(PAGE, body)
        self.assertTrue(body.endswith(f"--{boundary}--\r\n".encode()))


class PublishTests(unittest.TestCase):
    def setUp(self):
        self.page = pathlib.Path(__file__).resolve().parent / "_page.html"
        self.page.write_bytes(PAGE)
        self.addCleanup(self.page.unlink)
        # The retry backoff runs on a clock only its own sleeps advance.
        self.sleeps = []
        for name, fake in (("sleep", self.sleeps.append),
                           ("monotonic", lambda: sum(self.sleeps))):
            patcher = mock.patch.object(download.time, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)

    def scripted(self, *answers):
        """A urlopen answering each call with the next answer, the last
        repeating: a status code, or an exception to raise."""
        calls = []

        def urlopen(req, timeout=None):
            calls.append(req.full_url)
            answer = answers[min(len(calls), len(answers)) - 1]
            if isinstance(answer, BaseException):
                raise answer
            if not 200 <= answer < 300:
                raise urllib.error.HTTPError(
                    req.full_url, answer, "refused", email.message.Message(),
                    io.BytesIO(b'{"error":"hub refusal"}'))
            return Response(answer, json.dumps({"ok": True}).encode())
        return urlopen, calls

    def publish(self, urlopen):
        with mock.patch.object(publish_docs.urllib.request, "urlopen", urlopen):
            return publish_docs.publish(str(self.page), {"slug": "a/b"},
                                        "secret-key", publish_docs.DEFAULT_URL)

    def publish_to(self, base, urlopen):
        with mock.patch.object(publish_docs.urllib.request, "urlopen", urlopen), \
                mock.patch.object(sys, "stderr", io.StringIO()) as err:
            return publish_docs.publish(str(self.page), {"slug": "a/b"},
                                        "secret-key", base), err.getvalue()

    def test_a_base_url_off_the_https_hub_is_refused_before_any_network_call(self):
        for base in (
                "http://127.0.0.1:9999",
                f"http://{HUB_HOST}",  # the right host: the scheme check alone refuses it
                "127.0.0.1:9999",
                "https:",  # no netloc: the host pin refuses it too
                "https://evil.com",  # the key would go to whoever controls that host
                "ftp://host",
                "",
                "http://[::1",  # urlsplit raises ValueError on it
                f"https://{HUB_HOST}:notaport",  # .hostname silently drops a bad port
                f"https://{HUB_HOST}:99999"):
            urlopen = mock.MagicMock(return_value=Response(200, b"{}"))
            with self.subTest(base=base):
                code, err = self.publish_to(base, urlopen)
                self.assertEqual(code, 2)
                self.assertIn(base, err)
                self.assertIn("https", err)
                self.assertIn(HUB_HOST, err)
                urlopen.assert_not_called()

    def test_an_equivalent_spelling_of_the_hub_is_accepted(self):
        # urlsplit lowercases scheme and host, and only a MALFORMED port refuses.
        for base in ("HTTPS://DOCS.NITJSEFNI.EU", "https://DOCS.NITJSEFNI.EU", f"https://{HUB_HOST}:443"):
            with self.subTest(base=base):
                code, _ = self.publish_to(base, lambda req, timeout=None: Response(200, b"{}"))
                self.assertEqual(code, 0)

    def test_sends_the_key_as_a_header_and_reports_success(self):
        seen = {}

        def urlopen(req, timeout=None):
            seen["url"] = req.full_url
            seen["key"] = req.get_header("X-docs-key")
            seen["timeout"] = timeout
            return Response(200, json.dumps({"ok": True, "version": 7}).encode())

        self.assertEqual(self.publish(urlopen), 0)
        self.assertEqual(seen["url"], publish_docs.DEFAULT_URL + "/api/publish")
        # Never a query parameter or an argument: headers stay out of logs.
        self.assertEqual(seen["key"], "secret-key")
        self.assertIsNotNone(seen["timeout"])

    def test_unreachable_hub_is_a_failure_not_a_traceback(self):
        def urlopen(req, timeout=None):
            raise urllib.error.URLError("connection refused")

        with mock.patch.object(sys, "stderr", io.StringIO()) as err:
            self.assertEqual(self.publish(urlopen), 1)
        self.assertIn("cannot reach", err.getvalue())

    def test_non_json_body_is_a_failure(self):
        # A Cloudflare error page answers 200 with HTML often enough to matter.
        def urlopen(req, timeout=None):
            return Response(200, b"<html>502</html>")

        with mock.patch.object(sys, "stderr", io.StringIO()) as err:
            self.assertEqual(self.publish(urlopen), 1)
        self.assertIn("non-JSON", err.getvalue())

    def test_a_5xx_or_429_then_success_is_retried_once(self):
        for status in (503, 429):
            with self.subTest(status=status):
                self.sleeps.clear()
                urlopen, calls = self.scripted(status, 200)
                self.assertEqual(self.publish(urlopen), 0)
                self.assertEqual((len(calls), self.sleeps), (2, [5]))

    def test_a_timeout_or_dropped_connection_is_retried(self):
        for fault in (urllib.error.URLError("connection refused"),
                      TimeoutError("timed out"),
                      ConnectionResetError("connection reset by peer"),
                      http.client.RemoteDisconnected("closed"),
                      http.client.IncompleteRead(b"")):
            with self.subTest(fault=fault):
                self.sleeps.clear()
                urlopen, calls = self.scripted(fault, 200)
                with mock.patch.object(sys, "stderr", io.StringIO()):
                    self.assertEqual(self.publish(urlopen), 0)
                self.assertEqual((len(calls), self.sleeps), (2, [5]))

    def test_another_4xx_fails_at_once_with_the_hubs_body(self):
        urlopen, calls = self.scripted(400)
        with mock.patch.object(sys, "stderr", io.StringIO()) as err:
            self.assertEqual(self.publish(urlopen), 1)
        self.assertEqual((len(calls), self.sleeps), (1, []))
        self.assertIn("publish failed: HTTP 400", err.getvalue())
        self.assertIn("hub refusal", err.getvalue())

    def test_a_2xx_error_field_fails_at_once(self):
        calls = []

        def urlopen(req, timeout=None):
            calls.append(req.full_url)
            return Response(200, json.dumps({"error": "slug rejected"}).encode())

        with mock.patch.object(sys, "stderr", io.StringIO()) as err, \
                mock.patch.object(sys, "stdout", io.StringIO()) as out:
            self.assertEqual(self.publish(urlopen), 1)
        self.assertEqual((len(calls), self.sleeps), (1, []))
        self.assertIn("publish failed: HTTP 200 with an error field", err.getvalue())
        self.assertIn("slug rejected", out.getvalue())

    def test_exhausting_the_window_fails_naming_the_attempts(self):
        urlopen, calls = self.scripted(503)
        with mock.patch.object(sys, "stderr", io.StringIO()) as err:
            self.assertEqual(self.publish(urlopen), 1)
        self.assertEqual((len(calls), self.sleeps), (8, [5, 10, 20, 40, 60, 60, 60]))
        self.assertIn("publish failed after 8 attempts in 255s: HTTP 503",
                      err.getvalue())
        self.assertIn("hub refusal", err.getvalue())

    def test_download_pys_window_governs_the_retry(self):
        # 5 + 10 fit a 15 s window and the next 20 s backoff does not, so
        # three attempts run: the window is download.py's, not a copy.
        urlopen, calls = self.scripted(503)
        with mock.patch.object(download, "WINDOW_SECONDS", 15), \
                mock.patch.object(sys, "stderr", io.StringIO()) as err:
            self.assertEqual(self.publish(urlopen), 1)
        self.assertEqual((len(calls), self.sleeps), (3, [5, 10]))
        self.assertIn("after 3 attempts in 15s", err.getvalue())


class MainTests(unittest.TestCase):
    def setUp(self):
        self.page = pathlib.Path(__file__).resolve().parent / "_page.html"
        self.page.write_bytes(PAGE)
        self.addCleanup(self.page.unlink)

    def argv(self):
        return ["publish_docs.py", str(self.page), "--slug", "a/b",
                "--title", "T", "--from", "ai-researcher"]

    def test_missing_key_exits_2_without_touching_the_network(self):
        argv = ["publish_docs.py", "page.html", "--slug", "a/b",
                "--title", "T", "--from", "ai-researcher"]
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.dict(publish_docs.os.environ, {"DOCS_HUB_API_KEY": ""}), \
                mock.patch.object(sys, "stderr", io.StringIO()) as err:
            self.assertEqual(publish_docs.main(), 2)

        self.assertIn("DOCS_HUB_API_KEY", err.getvalue())

    def test_default_url_is_the_https_one_and_reaches_the_network(self):
        seen = {}

        def urlopen(req, timeout=None):
            seen["url"] = req.full_url
            return Response(200, json.dumps({"ok": True, "version": 7}).encode())

        with mock.patch.object(sys, "argv", self.argv()), \
                mock.patch.dict(publish_docs.os.environ,
                                {"DOCS_HUB_API_KEY": "secret-key"}), \
                mock.patch.object(publish_docs.urllib.request, "urlopen", urlopen):
            # Absent from the environment, not merely blank: the override is
            # the attack surface, so the default must survive its absence.
            publish_docs.os.environ.pop("DOCS_HUB_URL", None)
            code = publish_docs.main()

        self.assertEqual(code, 0)
        self.assertEqual(seen["url"], publish_docs.DEFAULT_URL + "/api/publish")


NOW = 1_800_000_000
MINUTE, HOUR = 60, 3600


def _upload(tmp_path, monkeypatch, capsys, before, answer, base=publish_docs.DEFAULT_URL):
    """Run main() at NOW against a hub giving `answer`; return (exit, record, outputs, summary, printed)."""
    page, record = tmp_path / "page.html", tmp_path / "hub-outage.txt"
    page.write_bytes(PAGE)
    if before is not None:
        record.write_text(before, encoding="utf-8")
    sleeps = []
    monkeypatch.setattr(download.time, "sleep", sleeps.append)
    monkeypatch.setattr(download.time, "monotonic", lambda: sum(sleeps))
    monkeypatch.setattr(download.time, "time", lambda: NOW)

    def urlopen(req, timeout=None):
        if isinstance(answer, int) and answer != 200:
            raise urllib.error.HTTPError(req.full_url, answer, "refused", email.message.Message(), io.BytesIO())
        return Response(200, b"{}" if answer == 200 else answer)

    monkeypatch.setattr(publish_docs.urllib.request, "urlopen", urlopen)
    for name, value in (("DOCS_HUB_API_KEY", "secret-key"), ("DOCS_HUB_URL", base),
                        ("GITHUB_OUTPUT", str(tmp_path / "output")),
                        ("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))):
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(sys, "argv", ["publish_docs.py", str(page), "--slug", "a/b", "--title", "T",
                                      "--from", "ai-researcher", "--outage-record", str(record)])
    code = publish_docs.main()
    read = [path.read_text(encoding="utf-8") if path.exists() else None
            for path in (record, tmp_path / "output", tmp_path / "summary")]
    return code, *read, capsys.readouterr()


def _record(first_ago, last_ago):
    return f"{NOW - first_ago} {NOW - last_ago}\n"


@pytest.mark.parametrize("before, code, first_ago", [
    (None, 0, 0), ("junk", 0, 0), (f"{NOW}\n", 0, 0), (_record(10 * MINUTE, 10 * MINUTE), 0, 10 * MINUTE),
    (_record(30 * MINUTE, 10 * MINUTE), 1, 30 * MINUTE), (_record(48 * HOUR, 6 * HOUR), 1, 48 * HOUR),
    (_record(48 * HOUR, 6 * HOUR + 1), 0, 0),
])
def test_an_exhausted_window_is_red_once_the_outage_has_lasted(tmp_path, monkeypatch, capsys,
                                                               before, code, first_ago):
    done, record, output, summary, printed = _upload(tmp_path, monkeypatch, capsys, before, 503)
    assert (done, record, output) == (code, _record(first_ago, 0), "outage-changed=true\n")
    since = f"unavailable since {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(NOW - first_ago))}"
    if code:
        assert since in printed.err and "::warning::" not in printed.out
    else:
        for said in (str(summary), printed.out.split("::warning::")[1]):
            assert all(part in said for part in ("a/b", "503", "next hourly run", since)), said


HELD = _record(10 * MINUTE, 10 * MINUTE)
CHANGED = "outage-changed=true\n"


@pytest.mark.parametrize("before, answer, code, after, output", [
    (HELD, 401, 1, HELD, None), (HELD, b"<html>", 1, HELD, None), (HELD, b'{"error":"x"}', 1, HELD, None),
    (HELD, 200, 0, "", CHANGED), ("junk", 200, 0, "", CHANGED), ("", 200, 0, "", None), (None, 200, 0, None, None),
])
def test_only_an_accepted_upload_clears_a_record(tmp_path, monkeypatch, capsys, before, answer, code, after, output):
    done, record, written, _, _ = _upload(tmp_path, monkeypatch, capsys, before, answer)
    assert (done, record, written) == (code, after, output)


def test_a_refused_base_url_leaves_the_record(tmp_path, monkeypatch, capsys):
    done, record, output, _, printed = _upload(tmp_path, monkeypatch, capsys, HELD, 200, "http://127.0.0.1")
    assert (done, record, output) == (2, HELD, None) and "http://127.0.0.1" in printed.err


if __name__ == "__main__":
    unittest.main()
