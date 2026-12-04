"""Contract tests for ui/server.py — the panel's JSON API.

These exist because the panel is about to get a second front end (ui/app, React)
speaking to the same endpoints. A second consumer is exactly when an unpinned
contract starts to drift, so the shape is asserted here rather than discovered
later by a broken page.

They also cover the three failures the panel shipped with, because each one is a
regression that a test can keep dead:

  * the rotate endpoint returned a *masked* key, so the one moment the raw key
    existed it was thrown away and every client had to be re-keyed blind;
  * POST handlers accepted an empty body, so any page could drive the admin
    surface with a bare cross-origin form;
  * a cross-site request was served normally instead of refused.

The server is exercised in-process through Handler with a fake socket, so these
run in milliseconds and never touch systemd or the gateway.
"""
import importlib.util
import io
import json
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent


def load_server():
    spec = importlib.util.spec_from_file_location("panel_server_under_test", ROOT / "ui" / "server.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load ui/server.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeSocket:
    """Just enough of a socket for BaseHTTPRequestHandler to write a response."""

    def __init__(self):
        self.out = io.BytesIO()

    def makefile(self, mode="rb", *args, **kwargs):
        if "r" in mode:
            return io.BytesIO(getattr(self, "request", b""))
        return self.out

    def sendall(self, data):
        self.out.write(data)

    def close(self):
        pass


class Response:
    def __init__(self, status, headers, body):
        self.status = status
        self.headers = headers
        self.body = body
        try:
            self.json = json.loads(body) if body else None
        except (ValueError, UnicodeDecodeError):
            self.json = None

    def header(self, name):
        for k, v in self.headers:
            if k.lower() == name.lower():
                return v
        return None


def call(server, method, path, body=None, headers=None, request_headers=None):
    """Drive Handler once and return the parsed response.

    `body` is the JSON payload; pass `raw` via request_headers["Content-Length"]
    and bytes through body when the test needs a malformed request.
    """
    sock = FakeSocket()
    hdrs = dict(headers or {})
    payload = b""
    if body is not None:
        payload = body if isinstance(body, bytes) else json.dumps(body).encode()
        hdrs.setdefault("Content-Type", "application/json")
        hdrs.setdefault("Content-Length", str(len(payload)))
    for name, value in (request_headers or {}).items():
        hdrs[name] = value

    raw = f"{method} {path} HTTP/1.1\r\nHost: 127.0.0.1\r\n".encode()
    for name, value in hdrs.items():
        raw += f"{name}: {value}\r\n".encode()
    raw += b"\r\n" + payload
    sock.request = raw

    server.Handler(sock, ("127.0.0.1", 50000), object())
    text = sock.out.getvalue().decode("utf-8", "replace")
    head, _, response_body = text.partition("\r\n\r\n")
    lines = head.split("\r\n")
    status = int(lines[0].split()[1])
    parsed = []
    for line in lines[1:]:
        if ":" in line:
            k, _, v = line.partition(":")
            parsed.append((k.strip(), v.strip()))
    return Response(status, parsed, response_body)


class ContractTests(unittest.TestCase):
    """The shape ui/app depends on. Change these only with the React side."""

    @classmethod
    def setUpClass(cls):
        cls.srv = load_server()

    def setUp(self):
        # every endpoint that reaches the gateway is stubbed; no network, no systemd
        self._saved = {
            "gw_get": self.srv.gw_get,
            "systemctl": self.srv.systemctl,
            "read_env": self.srv.read_env,
            "snapshot_budget": self.srv.snapshot_budget,
        }

        def fake_gw_get(path, timeout=8.0):
            if path == "/health":
                return True, {"version": "test", "accounts": 1, "serving": "vibe"}
            if path == "/quota":
                return True, {
                    "subscription": {"plan_name": "TEST"},
                    "budget": {
                        "vibe_budget": {"usage_percentage": 3.5, "initial_budget": 150.0,
                                        "reset_at": "2027-01-01T00:00:00Z"},
                        "api_budget": {"usage_percentage": 100.0, "initial_budget": 15.0,
                                       "reset_at": "2027-01-01T00:00:00Z"},
                    },
                }
            if path == "/usage":
                return True, {"usage": [
                    {"day": "2026-12-05", "requests": 10, "prompt_tokens": 1000,
                     "completion_tokens": 20, "cached_tokens": 900, "account": "vibe"},
                ]}
            if path == "/v1/models":
                return True, {"data": [
                    {"id": "m1", "name": "M1", "max_context_length": 32000,
                     "capabilities": {"vision": True, "function_calling": True}},
                ]}
            if path.startswith("/requests"):
                return True, {
                    "requests": [{"ts": "00:00:00", "status": "ok", "model": "m1"}],
                    "summary": {"by_pool": {"vibe": {"requests": 1}, "api": {"requests": 0}}},
                    "inflight": 0, "total_tracked": 1, "uptime_s": 60,
                }
            return False, {"error": "unexpected " + path}

        self.srv.gw_get = fake_gw_get
        self.srv.systemctl = lambda action: (True, "active" if action == "is-active" else "enabled")
        self.srv.read_env = lambda: {"BIND": "127.0.0.1", "PORT": "8788",
                                     "VIBE_ATTRIBUTION": "1", "GATEWAY_KEY": "sk-test"}
        self.srv.snapshot_budget = lambda vibe, api: {}

    def tearDown(self):
        for name, fn in self._saved.items():
            setattr(self.srv, name, fn)

    # -- /api/state ---------------------------------------------------------

    def test_state_has_the_shape_the_panel_renders(self):
        r = call(self.srv, "GET", "/api/state")
        self.assertEqual(r.status, 200)
        d = r.json
        for key in ("gateway", "service", "pools", "usage", "models", "config"):
            self.assertIn(key, d, f"/api/state lost {key}")

        self.assertTrue(d["gateway"]["up"])
        self.assertIn("vibe", d["pools"])
        self.assertIn("api", d["pools"])
        self.assertAlmostEqual(d["pools"]["vibe"]["usage_percentage"], 3.5)

        usage = d["usage"]
        for key in ("today", "totals", "days", "span"):
            self.assertIn(key, usage, f"usage lost {key}")
        self.assertEqual(usage["days"][0]["day"], "2026-12-05")
        for key in ("requests", "prompt_tokens", "completion_tokens", "cached_tokens", "cost"):
            self.assertIn(key, usage["days"][0])

        self.assertEqual(d["models"]["count"], 1)
        self.assertEqual(d["models"]["vision"], 1)
        for key in ("bind", "port", "attribution"):
            self.assertIn(key, d["config"])

    def test_state_masks_the_gateway_key(self):
        r = call(self.srv, "GET", "/api/state")
        shown = r.json["config"].get("gateway_key", "")
        self.assertNotIn("sk-test", shown, "the raw gateway key reached the browser")

    def test_state_survives_a_dead_gateway(self):
        self.srv.gw_get = lambda path, timeout=8.0: (False, {"error": "URLError",
                                                             "detail": "refused"})
        r = call(self.srv, "GET", "/api/state")
        self.assertEqual(r.status, 200, "state must still answer when the gateway is down")
        self.assertFalse(r.json["gateway"]["up"])

    # -- /api/models --------------------------------------------------------

    def test_models_lists_capabilities(self):
        r = call(self.srv, "GET", "/api/models")
        self.assertEqual(r.status, 200)
        models = r.json["models"]
        self.assertEqual(len(models), 1)
        m = models[0]
        for key in ("id", "name", "context", "vision", "tools"):
            self.assertIn(key, m, f"model lost {key}")
        self.assertEqual(m["id"], "m1")
        self.assertEqual(m["context"], 32000)

    # -- /api/requests ------------------------------------------------------

    def test_requests_passes_the_feed_through(self):
        r = call(self.srv, "GET", "/api/requests?limit=60")
        self.assertEqual(r.status, 200)
        d = r.json
        self.assertTrue(d["ok"])
        self.assertEqual(len(d["requests"]), 1)
        self.assertIn("by_pool", d["summary"])

    def test_requests_names_a_dead_gateway_plainly(self):
        self.srv.gw_get = lambda path, timeout=8.0: (False, {"error": "URLError",
                                                             "detail": "connection refused"})
        r = call(self.srv, "GET", "/api/requests")
        d = r.json
        self.assertFalse(d["ok"])
        self.assertEqual(d["error"], "gateway tidak berjalan")

    def test_requests_route_clamps_an_absurd_limit(self):
        seen = {}

        def capture(path, timeout=8.0):
            seen["path"] = path
            return True, {"requests": [], "summary": {}}

        self.srv.gw_get = capture
        call(self.srv, "GET", "/api/requests?limit=999999")
        limit = int(seen["path"].split("limit=")[1].split("&")[0])
        self.assertLessEqual(limit, 500, "an unbounded limit is a memory amplifier")

    # -- CSRF ---------------------------------------------------------------

    def test_post_without_a_json_content_type_is_refused(self):
        r = call(self.srv, "POST", "/api/config",
                 body=b'{"PORT":"8789"}',
                 request_headers={"Content-Type": "text/plain"})
        self.assertEqual(r.status, 415, "a bare form POST must not drive the admin surface")

    def test_post_with_an_empty_body_is_refused(self):
        r = call(self.srv, "POST", "/api/service/is-active", body=b"",
                 request_headers={"Content-Length": "0"})
        self.assertIn(r.status, (400, 415))

    def test_cross_site_post_is_refused(self):
        r = call(self.srv, "POST", "/api/service/is-active", body={},
                 request_headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(r.status, 403)

    def test_same_origin_post_is_allowed(self):
        r = call(self.srv, "POST", "/api/service/is-active", body={},
                 request_headers={"Sec-Fetch-Site": "same-origin"})
        self.assertEqual(r.status, 200)
        self.assertTrue(r.json["ok"])

    def test_cross_site_get_is_still_refused(self):
        r = call(self.srv, "GET", "/api/state",
                 request_headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(r.status, 403)

    # -- POST bodies --------------------------------------------------------

    def test_config_validates_the_bind(self):
        r = call(self.srv, "POST", "/api/config", body={"bind": "not an ip"})
        self.assertIn("error", r.json)
        self.assertIn("BIND", r.json["error"])

    def test_config_validates_the_port(self):
        r = call(self.srv, "POST", "/api/config", body={"port": 99999})
        self.assertIn("error", r.json)

    def test_config_reports_a_restart(self):
        written = {}
        self.srv.write_env = lambda updates: written.update(updates)
        try:
            r = call(self.srv, "POST", "/api/config",
                     body={"bind": "127.0.0.1", "port": 8788, "attribution": True})
        finally:
            self.srv.write_env = self._saved.get("write_env", self.srv.write_env)
        self.assertTrue(r.json.get("restart_required"))
        self.assertEqual(written["VIBE_ATTRIBUTION"], "1")

    def test_service_action_whitelist(self):
        seen = {}

        def fake(action):
            seen["action"] = action
            return False, "unsupported action"

        self.srv.systemctl = fake
        r = call(self.srv, "POST", "/api/service/rm-rf", body={})
        self.assertIsInstance(r.json, dict)
        self.assertFalse(r.json.get("ok", True))

    # -- key rotation -------------------------------------------------------

    def test_rotate_returns_the_raw_key_exactly_once(self):
        """The bug: the endpoint masked the key it had just generated, so the only
        value that could ever be installed was thrown away."""
        written = {}
        self.srv.write_env = lambda updates: written.update(updates)
        try:
            r = call(self.srv, "POST", "/api/key/rotate", body={})
        finally:
            self.srv.write_env = self._saved.get("write_env", self.srv.write_env)

        raw = written.get("GATEWAY_KEY")
        self.assertTrue(raw and raw.startswith("sk-gw-"), "no key was written")
        self.assertEqual(r.json.get("gateway_key"), raw,
                         "rotate must hand back the key it wrote, not a mask")
        self.assertNotIn("•", r.json.get("gateway_key", ""), "that is a mask, not a key")

    def test_rotate_does_not_leak_the_key_through_state(self):
        written = {}
        self.srv.write_env = lambda updates: written.update(updates)
        saved_read_env = self.srv.read_env
        try:
            call(self.srv, "POST", "/api/key/rotate", body={})
            self.srv.read_env = lambda: {"GATEWAY_KEY": written["GATEWAY_KEY"],
                                         "BIND": "127.0.0.1", "PORT": "8788"}
            r = call(self.srv, "GET", "/api/state")
        finally:
            self.srv.read_env = saved_read_env
            self.srv.write_env = self._saved.get("write_env", self.srv.write_env)
        self.assertNotIn(written["GATEWAY_KEY"], json.dumps(r.json))

    # -- transport hardening ------------------------------------------------

    def test_fonts_are_allowed_by_the_policy(self):
        r = call(self.srv, "GET", "/api/state")
        csp = r.header("Content-Security-Policy") or ""
        self.assertIn("font-src 'self'", csp,
                      "self-hosted fonts need font-src; without it the browser blocks them")

    def test_unknown_route_is_404(self):
        r = call(self.srv, "GET", "/api/nope")
        self.assertEqual(r.status, 404)


if __name__ == "__main__":
    unittest.main()
