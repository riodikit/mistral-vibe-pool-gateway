"""Client attribution must survive two clients sharing one HTTP library.

Hermes and a bare script both send `python-httpx/0.28.1` as their User-Agent.
Sniffing alone cannot tell them apart — whichever marker appears first in the
table claims both. An explicit X-Client-Name header is self-declared and
therefore unambiguous, so it has to win over sniffing, not lose to it.
"""
import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent


def load_gateway():
    spec = importlib.util.spec_from_file_location("gateway_label_under_test", ROOT / "gateway.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load gateway.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeHandler:
    def __init__(self, headers):
        self.headers = headers


class DeclaredHeaderWinsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gw = load_gateway()

    def test_header_beats_a_matching_user_agent(self):
        """The exact bug: httpx is listed before hermes, so sniffing said python."""
        label = self.gw.client_label(FakeHandler({
            "User-Agent": "python-httpx/0.28.1",
            "X-Client-Name": "hermes",
        }))
        self.assertEqual(label, "hermes")

    def test_header_beats_opencode_user_agent(self):
        label = self.gw.client_label(FakeHandler({
            "User-Agent": "opencode/0.4.2",
            "X-Client-Name": "hermes",
        }))
        self.assertEqual(label, "hermes")

    def test_header_is_lowercased_and_trimmed(self):
        label = self.gw.client_label(FakeHandler({"X-Client-Name": "  MyAgent  "}))
        self.assertEqual(label, "myagent")

    def test_header_is_capped_at_24_chars(self):
        label = self.gw.client_label(FakeHandler({"X-Client-Name": "x" * 40}))
        self.assertEqual(len(label), 24)

    def test_blank_header_falls_through(self):
        label = self.gw.client_label(FakeHandler({
            "User-Agent": "opencode/0.4.2",
            "X-Client-Name": "   ",
        }))
        self.assertEqual(label, "opencode")


class SniffingStillWorksTests(unittest.TestCase):
    """Removing the header must not change behaviour for everyone else."""

    @classmethod
    def setUpClass(cls):
        cls.gw = load_gateway()

    def test_opencode(self):
        self.assertEqual(self.gw.client_label(FakeHandler({"User-Agent": "opencode/0.4.2"})), "opencode")

    def test_httpx_without_header_is_python(self):
        self.assertEqual(
            self.gw.client_label(FakeHandler({"User-Agent": "python-httpx/0.28.1"})), "python")

    def test_curl(self):
        self.assertEqual(self.gw.client_label(FakeHandler({"User-Agent": "curl/8.5.0"})), "curl")

    def test_unknown_agent_is_lain(self):
        self.assertEqual(self.gw.client_label(FakeHandler({"User-Agent": "weird/1.0"})), "lain")

    def test_missing_user_agent_is_question_mark(self):
        self.assertEqual(self.gw.client_label(FakeHandler({})), "?")

    def test_no_headers_at_all_does_not_raise(self):
        class Bare:
            headers = {}
        self.assertEqual(self.gw.client_label(Bare()), "?")


class ServerAcceptsHeaderTests(unittest.TestCase):
    """End-to-end: the header must actually arrive and be recorded."""

    def test_live_attribution(self):
        import http.client
        import json
        import os

        env = ROOT / "gateway.env"
        if not env.exists():
            self.skipTest("no gateway.env")
        admin = env.read_text().split("GATEWAY_KEY=")[1].split("\n")[0]
        payload = json.dumps({"model": "mistral-small-latest", "max_tokens": 5,
                              "messages": [{"role": "user", "content": "selftest"}]}).encode()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", 8788, timeout=60)
            conn.request("POST", "/v1/chat/completions", payload, {
                "Authorization": f"Bearer {admin}",
                "Content-Type": "application/json",
                "User-Agent": "python-httpx/0.28.1",
                "X-Client-Name": "hermes-selftest",
            })
            conn.getresponse().read()
            conn.close()

            check = http.client.HTTPConnection("127.0.0.1", 8788, timeout=20)
            check.request("GET", "/requests?limit=1", body=None,
                          headers={"Authorization": f"Bearer {admin}"})
            body = json.loads(check.getresponse().read())
            check.close()
        except (ConnectionRefusedError, OSError) as exc:
            self.skipTest(f"gateway not running: {exc}")

        self.assertEqual(body["requests"][0]["client"], "hermes-selftest")


if __name__ == "__main__":
    unittest.main()
