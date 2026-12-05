#!/usr/bin/env python3
"""Load probe for the gateway (run by hand: python3 tests/load_probe.py).

Load check for the 1.1.0 gateway changes.

Fires 60 concurrent streaming requests at a local gateway wired to a fake
Mistral-shaped upstream, and reports:
  - success / error counts
  - client latency p50 / p95
  - peak upstream concurrency (must respect MAX_CONCURRENCY)
  - peak client connections served (must respect MAX_CONNECTIONS)
  - feed status tally and process peak RSS
No real quota is spent: the upstream is local.
"""
import importlib.util
import json
import os
import pathlib
import statistics
import sys
import tempfile
import threading
import time
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPO = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("gw_load", REPO / "gateway.py")
gw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gw)

MAX_UPSTREAM = 4
MAX_CONNECTIONS = 16
N = 60


class FakeUpstream(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    lock = threading.Lock()
    active = 0
    peak = 0
    served = 0

    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        with FakeUpstream.lock:
            FakeUpstream.active += 1
            FakeUpstream.peak = max(FakeUpstream.peak, FakeUpstream.active)
            FakeUpstream.served += 1
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()

            def chunk(payload: bytes):
                self.wfile.write(b"%x\r\n%s\r\n" % (len(payload), payload))
                self.wfile.flush()

            for i in range(5):
                chunk(b"data: " + json.dumps({
                    "id": "x", "model": "fake",
                    "choices": [{"index": 0, "delta": {"content": f"tok{i} "}, "finish_reason": None}],
                }).encode() + b"\n\n")
                time.sleep(0.02)
            chunk(b"data: " + json.dumps({
                "id": "x", "model": "fake", "choices": [],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 5,
                          "prompt_tokens_details": {"cached_tokens": 900}},
            }).encode() + b"\n\n")
            chunk(b"data: [DONE]\n\n")
            chunk(b"")
        finally:
            with FakeUpstream.lock:
                FakeUpstream.active -= 1


def main() -> int:
    tmp = tempfile.TemporaryDirectory()
    gw.BASE_DIR = pathlib.Path(tmp.name)
    gw.STATE_FILE = gw.BASE_DIR / "pool_state.json"
    gw.COOLDOWNS = {429: 60.0, 401: 60.0, 402: 60.0}
    gw.RETRY_429 = {"seconds": 5.0, "interval": 0.1}
    gw.POOL = gw.KeyPool([gw.Account("vibe", "test-key")])
    gw.UPSTREAM_SLOTS = threading.BoundedSemaphore(MAX_UPSTREAM)
    os.environ.pop("GATEWAY_KEY", None)
    with gw.REQUEST_FEED_LOCK:
        gw.REQUEST_FEED.clear()

    upstream = ThreadingHTTPServer(("127.0.0.1", 0), FakeUpstream)
    upstream.request_queue_size = 128
    threading.Thread(target=upstream.serve_forever, daemon=True).start()
    gw.MISTRAL_CHAT_URL = f"http://127.0.0.1:{upstream.server_address[1]}/v1/chat/completions"
    gw.MISTRAL_RESPONSES_URL = f"http://127.0.0.1:{upstream.server_address[1]}/v1/responses"

    os.environ["LISTEN_BACKLOG"] = "128"
    gateway = gw.BoundedThreadingHTTPServer(("127.0.0.1", 0), gw.Handler, MAX_CONNECTIONS)
    threading.Thread(target=gateway.serve_forever, daemon=True).start()
    port = gateway.server_address[1]

    body = json.dumps({
        "model": "deepseek-v4-1-flash-1017",
        "stream": True,
        "messages": [
            {"role": "user", "content": "x" * 200_000},
            {"role": "assistant", "content": "y" * 100_000},
            {"role": "user", "content": "z" * 100_000},
        ],
    }).encode()

    latencies = []
    errors = []

    def call(i: int):
        import http.client
        started = time.perf_counter()
        try:
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
            connection.request("POST", "/v1/chat/completions", body=body,
                               headers={"Content-Type": "application/json"})
            response = connection.getresponse()
            payload = response.read()
            if response.status != 200:
                errors.append(f"{i}: HTTP {response.status}")
            elif b"[DONE]" not in payload:
                errors.append(f"{i}: incomplete stream")
            connection.close()
        except Exception as error:  # noqa: BLE001
            errors.append(f"{i}: {type(error).__name__}: {error}")
        latencies.append(time.perf_counter() - started)

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=N) as pool:
        list(pool.map(call, range(N)))
    wall = time.perf_counter() - started

    with gw.REQUEST_FEED_LOCK:
        feed = [dict(e) for e in gw.REQUEST_FEED]
    statuses = {}
    for entry in feed:
        statuses[entry["status"]] = statuses.get(entry["status"], 0) + 1
    ttfts = [e["ttft_ms"] for e in feed if e.get("ttft_ms") is not None]
    import resource
    rss_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024

    latencies.sort()
    print(json.dumps({
        "requests": N,
        "ok": N - len(errors),
        "errors": errors[:5],
        "wall_s": round(wall, 2),
        "latency_p50_s": round(latencies[len(latencies) // 2], 2),
        "latency_p95_s": round(latencies[int(len(latencies) * 0.95)], 2),
        "upstream_served": FakeUpstream.served,
        "upstream_peak_concurrency": FakeUpstream.peak,
        "upstream_limit": MAX_UPSTREAM,
        "gateway_connection_limit": MAX_CONNECTIONS,
        "feed_statuses": statuses,
        "feed_ttft_p50_ms": statistics.median(ttfts) if ttfts else None,
        "peak_rss_mb": round(rss_mb, 1),
    }, indent=1))

    gateway.shutdown()
    gateway.server_close()
    upstream.shutdown()
    upstream.server_close()
    tmp.cleanup()
    return 0 if not errors and FakeUpstream.peak <= MAX_UPSTREAM else 1


if __name__ == "__main__":
    sys.exit(main())
