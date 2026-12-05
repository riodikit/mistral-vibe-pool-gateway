"""mis2a: formatting, frame building and endpoint reading.

The interesting parts are arithmetic and layout (a bad percentage or a
misaligned column is visible immediately), plus the HTTP edge cases: a keyed
request, an error status and a refused connection. The curses layer is a thin
draw loop over the same frame this tests.
"""
import io
import json
import os
import pathlib
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import mis2a  # noqa: E402


def deepseek_row(**overrides) -> dict:
    row = {
        "ts": "10:00:00", "client": "opencode", "model": "deepseek-v4-1-flash-1017",
        "prompt_tokens": 145_000, "completion_tokens": 200, "ms": 2000,
        "ttft_ms": 1500, "decode_ms": 500, "status": "ok",
    }
    row.update(overrides)
    return row


def healthy_data() -> dict:
    return {
        "reachable": True,
        "base": "http://127.0.0.1:8788",
        "health": {"version": "1.1.1"},
        "pool": {"serving": ["vibe"]},
        "quota": {
            "subscription": {"plan_name": "EDU"},
            "budget": {
                "vibe_budget": {"usage_percentage": 10.0, "initial_budget": 150.0, "reset_at": "2027-01-01"},
                "api_budget": {"usage_percentage": 25.0, "initial_budget": 15.0, "reset_at": "2027-01-01"},
            },
        },
        "feed": {
            "summary": {"last_60s": 2, "ok": 3, "failed": 0, "p50_ms": 900,
                        "p50_ttft_ms": 400, "tokens_in": 12_345, "tokens_out": 678},
            "inflight": 1,
            "requests": [deepseek_row()],
        },
        "usage": {"usage": [
            {"day": "2026-12-05", "model": "deepseek-v4-1-flash-1017", "account": "vibe",
             "requests": 3, "prompt_tokens": 1000, "cached_tokens": 500, "completion_tokens": 10},
        ]},
    }


class FormatTests(unittest.TestCase):
    def test_fmt_tokens(self):
        self.assertEqual(mis2a.fmt_tokens(999), "999")
        self.assertEqual(mis2a.fmt_tokens(12_345), "12.3k")
        self.assertEqual(mis2a.fmt_tokens(1_234_567), "1.2M")
        self.assertEqual(mis2a.fmt_tokens(None), "0")

    def test_fmt_ms(self):
        self.assertEqual(mis2a.fmt_ms(None), "-")
        self.assertEqual(mis2a.fmt_ms(950), "950ms")
        self.assertEqual(mis2a.fmt_ms(12_345), "12.3s")

    def test_fmt_rate_needs_both_numbers(self):
        self.assertEqual(mis2a.fmt_rate(100, 1000), "100")
        self.assertEqual(mis2a.fmt_rate(0, 1000), "-")
        self.assertEqual(mis2a.fmt_rate(100, None), "-")

    def test_bar_is_bounded(self):
        self.assertEqual(mis2a.bar(0, 4), "░░░░")
        self.assertEqual(mis2a.bar(100, 4), "████")
        self.assertEqual(mis2a.bar(50, 4), "██░░")
        self.assertEqual(mis2a.bar(150, 4), "████", "over 100 must not overflow the bar")

    def test_table_aligns_and_handles_empty(self):
        lines = mis2a.table(["a", "bb"], [["1", "2"], ["333", "4"]])
        self.assertTrue(lines[3].startswith("333"))
        self.assertEqual(lines[0].index("bb"), lines[3].index("4"))
        self.assertEqual(mis2a.table(["a"], [])[1], "(kosong)")

    def test_budget_lines_show_remaining_money(self):
        lines = mis2a.budget_lines(healthy_data()["quota"])
        self.assertEqual(len(lines), 2)
        self.assertIn("$135.00", lines[0])
        self.assertIn("$11.25", lines[1])

    def test_budget_lines_empty_without_quota(self):
        self.assertEqual(mis2a.budget_lines({}), [])

    def test_request_row_summarises_one_request(self):
        row = mis2a.request_row(deepseek_row())
        self.assertEqual(row[0], "10:00:00")
        self.assertEqual(row[1], "opencode")
        self.assertEqual(row[3], "145.0k")
        self.assertEqual(row[5], "100")   # 200 tokens in 2 s
        self.assertEqual(row[6], "1.5s")


class FrameTests(unittest.TestCase):
    def test_down_state_names_the_reason_and_the_fix(self):
        lines = mis2a.build_frame({"reachable": False, "base": "http://x",
                                   "health": {"error": "connection refused"}, "feed": {}})
        self.assertIn("DOWN", lines[0])
        text = "\n".join(lines)
        self.assertIn("connection refused", text)
        self.assertIn("systemctl", text)

    def test_healthy_frame_carries_every_section(self):
        text = "\n".join(mis2a.build_frame(healthy_data()))
        for expected in ("UP", "EDU", "serving vibe", "opencode", "1.1.1", "$135.00"):
            self.assertIn(expected, text)

    def test_usage_view_lists_days_instead_of_requests(self):
        text = "\n".join(mis2a.build_frame(healthy_data(), show_usage=True))
        self.assertIn("2026-12-05", text)
        self.assertIn("usage per hari", text)
        self.assertNotIn("request terakhir", text)


class SnapshotTests(unittest.TestCase):
    def test_snapshot_collects_each_section(self):
        def fake(path, timeout=10):
            return 200, {"path": path}

        with mock.patch.object(mis2a, "_get", side_effect=fake):
            data = mis2a.snapshot(limit=5, days=2)
        self.assertTrue(data["reachable"])
        self.assertEqual(data["feed"], {"path": "/requests?limit=5"})
        self.assertEqual(data["usage"], {"path": "/usage?days=2"})

    def test_snapshot_is_unreachable_when_nothing_answers(self):
        with mock.patch.object(mis2a, "_get", return_value=(0, {"error": "refused"})):
            data = mis2a.snapshot()
        self.assertFalse(data["reachable"])

    def test_env_file_wins_over_shell(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = pathlib.Path(tmp) / "gateway.env"
            env.write_text("PORT=2\n")
            with mock.patch.object(mis2a, "ENV_FILE", env), \
                 mock.patch.dict(os.environ, {"PORT": "1"}):
                self.assertEqual(mis2a._gateway_env()["PORT"], "2")


class HttpTests(unittest.TestCase):
    def setUp(self):
        seen = {}

        class Stub(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                seen["path"] = self.path
                seen["auth"] = self.headers.get("Authorization")
                if self.path == "/denied":
                    body = json.dumps({"error": "unauthorized"}).encode()
                    self.send_response(401)
                else:
                    body = json.dumps({"ok": 1}).encode()
                    self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        self.seen = seen
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def test_get_sends_the_key_and_parses_json(self):
        with mock.patch.object(mis2a, "BASE_OVERRIDE", self.base), \
             mock.patch.object(mis2a, "KEY_OVERRIDE", "secret"):
            status, data = mis2a._get("/health")
        self.assertEqual((status, data), (200, {"ok": 1}))
        self.assertEqual(self.seen["path"], "/health")
        self.assertEqual(self.seen["auth"], "Bearer secret")

    def test_get_reports_http_errors(self):
        with mock.patch.object(mis2a, "BASE_OVERRIDE", self.base), \
             mock.patch.object(mis2a, "KEY_OVERRIDE", "secret"):
            status, data = mis2a._get("/denied")
        self.assertEqual(status, 401)
        self.assertEqual(data, {"error": "unauthorized"})

    def test_get_reports_a_refused_connection(self):
        with mock.patch.object(mis2a, "BASE_OVERRIDE", "http://127.0.0.1:1"):
            status, data = mis2a._get("/health", timeout=1)
        self.assertEqual(status, 0)
        self.assertIn("error", data)


class CommandTests(unittest.TestCase):
    def test_default_command_is_top(self):
        self.assertEqual(mis2a.build_parser().parse_args([]).func, mis2a.cmd_top)

    def test_once_prints_the_frame(self):
        data = {"reachable": False, "base": "http://x", "health": {"error": "refused"}, "feed": {}}
        with mock.patch.object(mis2a, "snapshot", return_value=data), \
             mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(mis2a.main(["once"]), 0)
        self.assertIn("DOWN", out.getvalue())

    def test_json_command_is_valid_json(self):
        with mock.patch.object(mis2a, "snapshot", return_value={"reachable": True, "base": "http://x"}), \
             mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(mis2a.main(["json"]), 0)
        self.assertTrue(json.loads(out.getvalue())["reachable"])

    def test_url_option_overrides_the_env(self):
        with mock.patch.object(mis2a, "snapshot", return_value={"reachable": False, "base": "http://x",
                                                               "health": {}, "feed": {}}), \
             mock.patch("sys.stdout", new_callable=io.StringIO):
            mis2a.main(["once", "--url", "http://127.0.0.1:9999"])
        self.assertEqual(mis2a.BASE_OVERRIDE, "http://127.0.0.1:9999")


if __name__ == "__main__":
    unittest.main()
