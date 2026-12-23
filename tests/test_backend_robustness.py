"""Backend robustness: the failure modes that used to hang, leak or hide.

Each test pins one behaviour that was missing before 1.1:

* an idle timeout instead of one 600 s read that outlives the client;
* a terminated chunked body when the upstream dies mid-stream;
* a cut stream (clean EOF without usage or [DONE]) marked as such;
* a keep-alive connection pool for the upstream;
* timing metrics (TTFT, decode, gaps, reasoning tokens) in the feed;
* Retry-After honoured on a 429;
* per-model image caps and client-disconnect detection.

The fake upstream speaks HTTP/1.1 with chunked SSE, so the tests exercise the
real socket path rather than mocking http.client away.
"""
import http.client
import importlib.util
import json
import os
import pathlib
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parent.parent


def load_gateway():
    spec = importlib.util.spec_from_file_location("gateway_robustness_under_test", ROOT / "gateway.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load gateway.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeUpstream(BaseHTTPRequestHandler):
    """A minimal Mistral-shaped upstream: SSE on success, failure on request."""

    protocol_version = "HTTP/1.1"
    connections = 0
    requests = 0
    lock = threading.Lock()
    release = threading.Event()

    def log_message(self, *args):
        pass

    def setup(self):
        with FakeUpstream.lock:
            FakeUpstream.connections += 1
        super().setup()

    def _chunk(self, payload: bytes) -> None:
        self.wfile.write(b"%x\r\n%s\r\n" % (len(payload), payload))
        self.wfile.flush()

    def _event(self, payload: dict) -> None:
        self._chunk(b"data: " + json.dumps(payload).encode() + b"\n\n")

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            body = {}
        mode = body.get("mode") or "stream"
        with FakeUpstream.lock:
            FakeUpstream.requests += 1
            count = FakeUpstream.requests
        if mode == "hang":
            FakeUpstream.release.wait(5)
            return
        if mode == "retry-once" and count == 1:
            self.send_response(429)
            self.send_header("Retry-After", "1")
            self.send_header("Content-Length", "5")
            self.end_headers()
            self.wfile.write(b"nope!")
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        for piece in ("Hel", "lo", " world"):
            self._event({"id": "x", "model": "fake-model",
                         "choices": [{"index": 0, "delta": {"content": piece}, "finish_reason": None}]})
        if mode == "abort":
            # A partial chunk, then the socket dies: http.client raises
            # IncompleteRead, which is the mid-stream exception path.
            self.wfile.write(b"ff\r\ndata: partial")
            self.wfile.flush()
            self.close_connection = True
            return
        if mode == "no-usage":
            # Clean EOF at an event boundary, but the reply is incomplete.
            self._chunk(b"")
            return
        self._event({"id": "x", "model": "fake-model", "choices": [],
                     "usage": {"prompt_tokens": 11, "completion_tokens": 3,
                               "prompt_tokens_details": {"cached_tokens": 7},
                               "completion_tokens_details": {"reasoning_tokens": 2}}})
        self._chunk(b"data: [DONE]\n\n")
        self._chunk(b"")


class GatewayTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gw = load_gateway()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.gw.BASE_DIR = pathlib.Path(self.tmp.name)
        self.gw.STATE_FILE = self.gw.BASE_DIR / "pool_state.json"
        self.gw.COOLDOWNS = {429: 60.0, 401: 60.0, 402: 60.0}
        self.gw.RETRY_429 = {"seconds": 5.0, "interval": 0.1}
        self.gw.POOL = self.gw.KeyPool([self.gw.Account("vibe", "test-key")])
        self.gw.UPSTREAM_SLOTS = threading.BoundedSemaphore(2)
        with self.gw.REQUEST_FEED_LOCK:
            self.gw.REQUEST_FEED.clear()
        self._clear_pool()
        FakeUpstream.release.clear()
        FakeUpstream.requests = 0
        FakeUpstream.connections = 0
        os.environ.pop("GATEWAY_KEY", None)
        os.environ.pop("UPSTREAM_TIMEOUT", None)

    def tearDown(self):
        FakeUpstream.release.set()
        self._clear_pool()
        os.environ.pop("UPSTREAM_TIMEOUT", None)
        os.environ.pop("IMAGE_LIMIT", None)
        self.tmp.cleanup()

    def _clear_pool(self):
        with self.gw.UPSTREAM_POOL_LOCK:
            while self.gw.UPSTREAM_IDLE:
                try:
                    self.gw.UPSTREAM_IDLE.pop().close()
                except OSError:
                    pass


class PureHelperTests(GatewayTestCase):
    def test_gap_percentiles(self):
        self.assertEqual(self.gw.gap_percentiles([]), (None, None))
        p50, p95 = self.gw.gap_percentiles([0.01, 0.02, 0.03, 0.04])
        self.assertEqual(p50, 30)
        self.assertEqual(p95, 40)

    def test_elapsed_ms_handles_missing_stamps(self):
        self.assertIsNone(self.gw.elapsed_ms(None, 1.0))
        self.assertIsNone(self.gw.elapsed_ms(1.0, None))
        self.assertEqual(self.gw.elapsed_ms(1.25, 1.0), 250)

    def test_image_cap_follows_the_model(self):
        self.assertEqual(self.gw.image_limit_for("deepseek-v4-1-flash-1017"), 100)
        self.assertEqual(self.gw.image_limit_for("mistral-small-latest"), 8)
        self.assertEqual(self.gw.image_limit_for("mistral-5-flash"), 100)
        self.assertEqual(self.gw.image_limit_for("mistral-5-0-flash"), 100)
        self.assertEqual(self.gw.image_limit_for("mistral-5-nano"), 100)
        self.assertEqual(self.gw.image_limit_for("mistral-large-4"), 100)
        self.assertEqual(self.gw.image_limit_for("mistral-large-latest"), 8)
        os.environ["IMAGE_LIMIT"] = "12"
        self.assertEqual(self.gw.image_limit_for("deepseek-v4-1-flash-1017"), 12)
        self.assertEqual(self.gw.image_limit_for("mistral-5-flash"), 12)

    def test_retry_delay_honours_retry_after(self):
        class Headers(dict):
            pass

        self.assertEqual(self.gw.retry_delay(Headers({"Retry-After": "7"}), 10), 7)
        self.assertEqual(self.gw.retry_delay(Headers({"Retry-After": "soon"}), 10), 10)
        self.assertEqual(self.gw.retry_delay(Headers({}), 10), 10)

    def test_event_has_token_in_both_shapes(self):
        self.assertTrue(self.gw.event_has_token({"choices": [{"delta": {"content": "x"}}]}))
        self.assertTrue(self.gw.event_has_token({"choices": [{"delta": {"reasoning_content": "r"}}]}))
        self.assertFalse(self.gw.event_has_token({"choices": [{"delta": {}}]}))
        self.assertTrue(self.gw.event_has_token({"type": "response.output_text.delta", "delta": "hi"}))
        self.assertFalse(self.gw.event_has_token({"type": "response.created"}))

    def test_client_gone_detects_a_closed_peer(self):
        local, peer = socket.socketpair()
        try:
            self.assertFalse(self.gw.client_gone(local))
            peer.close()
            deadline = time.monotonic() + 1
            while time.monotonic() < deadline and not self.gw.client_gone(local):
                time.sleep(0.01)
            self.assertTrue(self.gw.client_gone(local), "closed peer must read as gone")
        finally:
            local.close()


class UpstreamConnectionTests(GatewayTestCase):
    def setUp(self):
        super().setUp()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeUpstream)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v1/chat/completions"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    def test_keep_alive_connection_is_reused(self):
        for _ in range(3):
            with self.gw.upstream_request(self.url, "k", b'{"mode": "stream"}') as response:
                response.read()
        self.assertEqual(FakeUpstream.connections, 1, "three requests must share one connection")

    def test_error_status_becomes_httperror_with_readable_body(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.gw.upstream_request(self.url, "k", b'{"mode": "retry-once"}')
        error = caught.exception
        try:
            self.assertEqual(error.code, 429)
            self.assertEqual(error.read(), b"nope!")
            self.assertEqual(self.gw.retry_delay(error.headers, 10), 1)
        finally:
            error.close()

    def test_idle_timeout_abandons_a_silent_upstream(self):
        os.environ["UPSTREAM_TIMEOUT"] = "0.3"
        started = time.monotonic()
        with self.assertRaises((TimeoutError, OSError)):
            self.gw.upstream_request(self.url, "k", b'{"mode": "hang"}')
        self.assertLess(time.monotonic() - started, 3, "must not wait for the server's own sleep")


class GatewayEndToEndTests(GatewayTestCase):
    def setUp(self):
        super().setUp()
        self.upstream = ThreadingHTTPServer(("127.0.0.1", 0), FakeUpstream)
        threading.Thread(target=self.upstream.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{self.upstream.server_address[1]}"
        self.gw.MISTRAL_CHAT_URL = f"{base}/v1/chat/completions"
        self.gw.MISTRAL_RESPONSES_URL = f"{base}/v1/responses"
        self.gateway = ThreadingHTTPServer(("127.0.0.1", 0), self.gw.Handler)
        threading.Thread(target=self.gateway.serve_forever, daemon=True).start()

    def tearDown(self):
        self.gateway.shutdown()
        self.gateway.server_close()
        self.upstream.shutdown()
        self.upstream.server_close()
        super().tearDown()

    def post(self, payload: dict, timeout: float = 8):
        connection = http.client.HTTPConnection(
            "127.0.0.1", self.gateway.server_address[1], timeout=timeout)
        connection.request("POST", "/v1/chat/completions", body=json.dumps(payload),
                           headers={"Content-Type": "application/json"})
        return connection, connection.getresponse()

    def feed_entry(self):
        with self.gw.REQUEST_FEED_LOCK:
            return dict(self.gw.REQUEST_FEED[-1])

    def wait_closed(self, timeout: float = 3):
        """The terminator reaches the client before the feed row is closed."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            entry = self.feed_entry()
            if entry["status"] != "jalan":
                return entry
            time.sleep(0.01)
        return self.feed_entry()

    def request(self, mode: str):
        return self.post({"model": "deepseek-v4-1-flash-1017", "stream": True, "mode": mode,
                          "messages": [{"role": "user", "content": mode}]})

    def test_stream_is_forwarded_and_timed(self):
        connection, response = self.request("stream")
        body = response.read().decode()
        connection.close()
        self.assertIn("Hel", body)
        self.assertIn("[DONE]", body)
        entry = self.wait_closed()
        self.assertEqual(entry["status"], "ok")
        self.assertIsNotNone(entry["ttft_ms"])
        self.assertIsNotNone(entry["decode_ms"])
        self.assertIsNotNone(entry["gap_p50_ms"])
        self.assertEqual(entry["reasoning_tokens"], 2)
        self.assertEqual(entry["prompt_tokens"], 11)
        self.assertEqual(entry["cached_tokens"], 7)

    def test_upstream_death_mid_stream_terminates_the_body(self):
        connection, response = self.request("abort")
        body = response.read().decode()
        connection.close()
        self.assertIn("upstream stream interrupted", body)
        self.assertEqual(self.wait_closed()["status"], "putus")

    def test_cut_stream_without_usage_is_not_reported_ok(self):
        connection, response = self.request("no-usage")
        response.read()
        connection.close()
        entry = self.wait_closed()
        self.assertEqual(entry["status"], "putus")
        self.assertEqual(entry["error"], "stream terpotong")

    def test_429_is_retried_after_retry_after(self):
        connection, response = self.request("retry-once")
        body = response.read().decode()
        connection.close()
        self.assertIn("Hel", body)
        self.assertGreaterEqual(FakeUpstream.requests, 2)
        self.assertEqual(self.wait_closed()["status"], "ok")


class SlowHandler(BaseHTTPRequestHandler):
    """Holds its connection until released, so overlap is observable."""

    protocol_version = "HTTP/1.1"
    release = threading.Event()
    lock = threading.Lock()
    active = 0
    peak = 0

    def log_message(self, *args):
        pass

    def do_GET(self):
        with SlowHandler.lock:
            SlowHandler.active += 1
            SlowHandler.peak = max(SlowHandler.peak, SlowHandler.active)
        SlowHandler.release.wait(5)
        with SlowHandler.lock:
            SlowHandler.active -= 1
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")


class BoundedServerTests(GatewayTestCase):
    def test_connection_limit_serializes_excess_connections(self):
        SlowHandler.release.clear()
        SlowHandler.active = SlowHandler.peak = 0
        server = self.gw.BoundedThreadingHTTPServer(("127.0.0.1", 0), SlowHandler, 1)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.server_address[1]
        results = []

        def fetch():
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
            connection.request("GET", "/")
            results.append(connection.getresponse().read())
            connection.close()

        first = threading.Thread(target=fetch)
        first.start()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and SlowHandler.active < 1:
            time.sleep(0.01)
        second = threading.Thread(target=fetch)
        second.start()
        time.sleep(0.3)  # the second connection must still be waiting
        self.assertEqual(SlowHandler.peak, 1)
        SlowHandler.release.set()
        first.join(5)
        second.join(5)
        server.shutdown()
        server.server_close()
        self.assertEqual(results, [b"ok", b"ok"])


if __name__ == "__main__":
    unittest.main()
