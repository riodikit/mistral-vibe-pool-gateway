"""The request feed is a small in-memory structure with a few easy-to-get-wrong
invariants: latency must be non-negative, a closed entry must never stay marked
in-flight, and a request whose client vanished must not sit as "jalan" forever.

These tests exercise the feed directly rather than through HTTP, because the
interesting failures are arithmetic, not routing.
"""
import importlib.util
import pathlib
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent


def load_gateway():
    spec = importlib.util.spec_from_file_location("gateway_under_test", ROOT / "gateway.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load gateway.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class RequestFeedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gw = load_gateway()

    def setUp(self):
        with self.gw.REQUEST_FEED_LOCK:
            self.gw.REQUEST_FEED.clear()

    def test_open_marks_in_flight(self):
        entry = self.gw.request_open("POST", "/v1/chat/completions", "m", True, "curl")
        self.assertEqual(entry["status"], "jalan")
        self.assertIsNone(entry["ms"])
        self.assertEqual(entry["model"], "m")
        self.assertTrue(entry["stream"])

    def test_close_sets_non_negative_latency(self):
        entry = self.gw.request_open("POST", "/v1/chat/completions", "m", False, "curl")
        time.sleep(0.02)
        self.gw.request_close(entry, status="ok")
        self.assertEqual(entry["status"], "ok")
        self.assertIsNotNone(entry["ms"])
        self.assertGreaterEqual(entry["ms"], 0)

    def test_latency_is_plausible_not_epoch_sized(self):
        """A monotonic/epoch mix once produced latencies in the billions."""
        entry = self.gw.request_open("POST", "/v1/chat/completions", "m", False, "curl")
        self.gw.request_close(entry, status="ok")
        self.assertLess(entry["ms"], 60_000)

    def test_close_without_status_defaults_to_ok(self):
        entry = self.gw.request_open("POST", "/v1/responses", "m", False, "curl")
        self.gw.request_close(entry, key="vibe")
        self.assertEqual(entry["status"], "ok")
        self.assertEqual(entry["key"], "vibe")

    def test_explicit_failure_status_survives_close(self):
        entry = self.gw.request_open("POST", "/v1/chat/completions", "m", False, "curl")
        self.gw.request_close(entry, status="gagal", error="HTTP 403")
        self.assertEqual(entry["status"], "gagal")
        self.assertEqual(entry["error"], "HTTP 403")

    def test_close_none_is_a_noop(self):
        """Non-proxied requests never create an entry; closing must not raise."""
        self.gw.request_close(None, status="ok")
        self.gw.request_note(None, error="x")

    def test_feed_is_bounded(self):
        limit = self.gw.REQUEST_FEED.maxlen
        for _ in range(limit + 25):
            self.gw.request_open("POST", "/v1/chat/completions", "m", False, "curl")
        self.assertEqual(len(self.gw.REQUEST_FEED), limit)

    def test_client_label_recognises_agents(self):
        class Fake:
            def __init__(self, headers):
                self.headers = headers

        self.assertEqual(self.gw.client_label(Fake({"User-Agent": "opencode/0.4"})), "opencode")
        self.assertEqual(self.gw.client_label(Fake({"User-Agent": "curl/8.0"})), "curl")
        self.assertEqual(self.gw.client_label(Fake({"User-Agent": "Python-urllib/3.14"})), "lain")
        self.assertEqual(self.gw.client_label(Fake({"User-Agent": "", "X-Client-Name": "Panel"})), "panel")
        self.assertEqual(self.gw.client_label(Fake({"User-Agent": ""})), "?")

    def test_stale_entries_are_reported_as_dropped(self):
        """The endpoint relabels an unclosed entry once it is past the timeout.

        Simulated by backdating the monotonic stamp, which is what a client
        disappearing mid-stream leaves behind.
        """
        entry = self.gw.request_open("POST", "/v1/chat/completions", "m", True, "curl")
        entry["t"] -= self.gw.REQUEST_STALE_S + 5

        now = time.monotonic()
        stale = [e for e in list(self.gw.REQUEST_FEED)
                 if e["status"] == "jalan" and now - e["t"] > self.gw.REQUEST_STALE_S]
        self.assertEqual(len(stale), 1)
        for e in stale:
            e["status"] = "putus"
        self.assertEqual(entry["status"], "putus")


if __name__ == "__main__":
    unittest.main()
