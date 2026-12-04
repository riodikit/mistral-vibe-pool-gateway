#!/usr/bin/env python3
"""Control panel for mistral-gateway.

Serves a single-page UI on loopback and exposes a small JSON API so the panel can
read budgets, drive the systemd unit, and edit gateway.env without a terminal.

Deliberate choices:
  * stdlib only — no pip install, runs on the system python.
  * binds 127.0.0.1 by default; this thing can restart services and rewrite config,
    so it must not be reachable from the LAN without a deliberate decision.
  * the Vibe plan key never leaves the server. The browser only sees a masked form;
    requests to the gateway are made server-side with the real key.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import urllib.error
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

HOME = Path.home()
GATEWAY_DIR = Path(os.environ.get("GATEWAY_DIR", HOME / "mistral-gateway"))
ENV_FILE = GATEWAY_DIR / "gateway.env"
UNIT = "mistral-gateway.service"
UI_BIND = os.environ.get("UI_BIND", "127.0.0.1")
UI_PORT = int(os.environ.get("UI_PORT", "8789"))
HTML_FILE = Path(__file__).with_name("index.html")

SECRET_RE = re.compile(r"^(VIBE_KEY|STUDIO_API_KEY|GATEWAY_KEY)$")


# ---------------------------------------------------------------- env handling

def read_env() -> dict[str, str]:
    """Parse gateway.env into a dict, ignoring comments and blanks."""
    out: dict[str, str] = {}
    if not ENV_FILE.exists():
        return out
    for line in ENV_FILE.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        out[k.strip()] = v.strip()
    return out


def write_env(updates: dict[str, str]) -> None:
    """Rewrite gateway.env in place, preserving comments and key order.

    Only the named keys are touched; unknown lines survive verbatim so a hand-edited
    file does not lose its notes.
    """
    lines = ENV_FILE.read_text().splitlines() if ENV_FILE.exists() else []
    seen: set[str] = set()
    out: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.partition("=")[0].strip()
            if key in updates:
                out.append(f"{key}={updates[key]}")
                seen.add(key)
                continue
        out.append(line)
    for key, value in updates.items():
        if key not in seen:
            out.append(f"{key}={value}")
    ENV_FILE.write_text("\n".join(out) + "\n")
    ENV_FILE.chmod(0o600)


def mask(value: str) -> str:
    """Never return a whole secret to the browser."""
    if not value:
        return ""
    if len(value) <= 8:
        return "•" * len(value)
    return f"{value[:5]}{'•' * 10}{value[-2:]}  ({len(value)} chars)"


def gateway_creds() -> tuple[str, str]:
    """Return (base_url, gateway_key) for server-side calls into the gateway."""
    env = read_env()
    port = env.get("PORT") or "8788"
    bind = env.get("BIND") or "127.0.0.1"
    host = "127.0.0.1" if bind in ("0.0.0.0", "::") else bind
    return f"http://{host}:{port}", env.get("GATEWAY_KEY", "")


# ------------------------------------------------------------ gateway upstream

def gw_get(path: str, timeout: float = 8.0):
    base, key = gateway_creds()
    req = urllib.request.Request(f"{base}{path}")
    if key:
        req.add_header("Authorization", f"Bearer {key}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return True, json.load(r)
    except urllib.error.HTTPError as e:
        return False, {"error": f"HTTP {e.code}", "detail": e.read()[:300].decode("utf-8", "replace")}
    except Exception as e:  # connection refused, timeout, bad JSON
        return False, {"error": type(e).__name__, "detail": str(e)}


def systemctl(action: str) -> tuple[bool, str]:
    """Drive the user unit. `action` is whitelisted — never interpolate raw input."""
    if action not in {"start", "stop", "restart", "is-active", "is-enabled"}:
        return False, "unsupported action"
    cmd = ["systemctl", "--user", action, UNIT]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
        return p.returncode == 0, (p.stdout or p.stderr or "").strip()
    except Exception as e:
        return False, str(e)


def service_state() -> dict:
    return {
        "active": systemctl("is-active")[1] == "active",
        "enabled": systemctl("is-enabled")[1] == "enabled",
    }


# --------------------------------------------------- budget snapshots (cost)

PANEL_STATE = Path(__file__).with_name("panel_state.json")


def _load_panel_state() -> dict:
    try:
        state = json.loads(PANEL_STATE.read_text())
        if isinstance(state, dict) and isinstance(state.get("budget_days"), dict):
            return state
    except Exception:
        pass
    return {"schema": 1, "budget_days": {}}


def _save_panel_state(state: dict) -> None:
    """Keep one budget reading per day. Small, atomic, and never fatal."""
    tmp = PANEL_STATE.with_suffix(".json.tmp")
    try:
        tmp.write_text(json.dumps(state, indent=1, sort_keys=True))
        tmp.replace(PANEL_STATE)
    except Exception:
        pass


def snapshot_budget(vibe: dict | None, api: dict | None) -> dict:
    """Record the last quota percentage seen today.

    The gateway reports cumulative percentages, not per-day spend, so the only
    honest way to get a daily cost is to difference consecutive readings. That
    means a day on which the panel was never opened has no reading, and its spend
    gets folded into the next day that does — the UI says so rather than
    pretending the numbers are exact.
    """
    if not isinstance(vibe, dict) or not isinstance(api, dict):
        return {}
    try:
        vp = float(vibe.get("usage_percentage") or 0)
        ap_ = float(api.get("usage_percentage") or 0)
    except (TypeError, ValueError):
        return {}

    state = _load_panel_state()
    days = state.setdefault("budget_days", {})
    today = datetime.now().strftime("%Y-%m-%d")
    days[today] = {"vibe": vp, "api": ap_}
    # a month of daily readings is enough; keep the file bounded
    for key in sorted(days)[:-400]:
        days.pop(key, None)
    _save_panel_state(state)
    return days


def daily_costs(snaps: dict, budgets: dict) -> dict:
    """Turn cumulative percentages into per-day USD by differencing snapshots."""
    out = {}
    prev = None
    for day in sorted(snaps):
        cur = snaps[day]
        if prev is None:
            # first reading has no predecessor: report it as a baseline, not a cost
            out[day] = {"baseline": True, "vibe": 0.0, "api": 0.0}
        else:
            dv = max(0.0, cur.get("vibe", 0) - prev.get("vibe", 0))
            da = max(0.0, cur.get("api", 0) - prev.get("api", 0))
            out[day] = {
                "baseline": False,
                "vibe": dv / 100.0 * budgets.get("vibe", 0),
                "api": da / 100.0 * budgets.get("api", 0),
            }
        prev = cur
    return out


# ------------------------------------------------------------------- api routes

def api_state() -> dict:
    ok_health, health = gw_get("/health")
    ok_quota, quota = gw_get("/quota")
    ok_usage, usage = gw_get("/usage")
    ok_models, models = gw_get("/v1/models")

    vibe = api = None
    if ok_quota and isinstance(quota.get("budget"), dict):
        b = quota["budget"]
        vibe = b.get("vibe_budget")
        api = b.get("api_budget")

    rows_raw = usage.get("usage", []) if ok_usage else []
    rows = [r for r in rows_raw if isinstance(r, dict)] if isinstance(rows_raw, list) else []
    today = rows[0].get("day") if rows else None
    today_rows = [r for r in rows if r.get("day") == today]
    totals_today = {
        "requests": sum(int(r.get("requests") or 0) for r in today_rows),
        "prompt_tokens": sum(int(r.get("prompt_tokens") or 0) for r in today_rows),
        "completion_tokens": sum(int(r.get("completion_tokens") or 0) for r in today_rows),
        "cached_tokens": sum(int(r.get("cached_tokens") or 0) for r in today_rows),
    }

    # full history, aggregated per day: the range selector filters this client-side
    days: dict[str, dict] = {}
    for r in rows:
        d = r.get("day")
        if not d:
            continue
        cur = days.setdefault(d, {"day": d, "requests": 0, "prompt_tokens": 0,
                                  "completion_tokens": 0, "cached_tokens": 0,
                                  "models": 0, "accounts": set()})
        cur["requests"] += int(r.get("requests") or 0)
        cur["prompt_tokens"] += int(r.get("prompt_tokens") or 0)
        cur["completion_tokens"] += int(r.get("completion_tokens") or 0)
        cur["cached_tokens"] += int(r.get("cached_tokens") or 0)
        cur["models"] += 1
        if r.get("account"):
            cur["accounts"].add(r["account"])

    budgets = {
        "vibe": float(vibe.get("initial_budget") or 0) if isinstance(vibe, dict) else 0.0,
        "api": float(api.get("initial_budget") or 0) if isinstance(api, dict) else 0.0,
    }
    snaps = snapshot_budget(vibe, api)
    costs = daily_costs(snaps, budgets)

    day_list = []
    for d in sorted(days, reverse=True):
        row = days[d]
        row["accounts"] = sorted(row["accounts"])
        row["cost"] = costs.get(d) or {"baseline": True, "vibe": 0.0, "api": 0.0}
        day_list.append(row)

    model_raw = models.get("data", []) if ok_models else []
    model_list = [m for m in model_raw if isinstance(m, dict)] if isinstance(model_raw, list) else []
    env = read_env()

    return {
        "gateway": {
            "up": ok_health,
            "version": health.get("version"),
            "accounts": health.get("accounts"),
            "serving": health.get("serving"),
            "base_url": f"{gateway_creds()[0]}/v1",
        },
        "service": service_state(),
        "plan": (quota.get("subscription") if ok_quota else None),
        "pools": {"vibe": vibe, "api": api},
        "usage": {
            "today": today,
            "totals": totals_today,
            "days": day_list,
            "span": {"first": day_list[-1]["day"] if day_list else None,
                     "last": day_list[0]["day"] if day_list else None,
                     "count": len(day_list)},
            "cost_basis": "selisih persentase kuota antar snapshot harian",
        },
        "models": {
            "count": len(model_list),
            "vision": sum(1 for m in model_list if (m.get("capabilities") or {}).get("vision")),
            "context_max": max((m.get("max_context_length") or 0) for m in model_list) if model_list else 0,
        },
        "config": {
            "bind": env.get("BIND", "127.0.0.1"),
            "port": env.get("PORT", "8788"),
            "attribution": env.get("VIBE_ATTRIBUTION", "1") not in {"0", "false", "no", "off"},
            "gateway_key": mask(env.get("GATEWAY_KEY", "")),
            "has_key": bool(env.get("GATEWAY_KEY")),
            "has_vibe_key": bool(env.get("VIBE_KEY")),
        },
    }


def api_models() -> dict:
    ok, data = gw_get("/v1/models")
    if not ok:
        return {"error": data}
    out = []
    for m in data.get("data", []):
        caps = m.get("capabilities") or {}
        out.append({
            "id": m.get("id"),
            "name": m.get("name") or m.get("id"),
            "context": m.get("max_context_length"),
            "vision": bool(caps.get("vision")),
            "tools": bool(caps.get("function_calling")),
        })
    out.sort(key=lambda m: (m["name"] or "").lower())
    return {"models": out}


def api_test(payload: dict) -> dict:
    """Send one real completion through the gateway and report the pool delta.

    The delta alone is not evidence: another machine on the same account can move
    either counter while the test runs, and a naive read then blames the wrong pool.
    So measure idle drift first, subtract it, and judge on the corrected numbers.
    """
    import time

    model = payload.get("model") or "mistral-small-latest"
    base, key = gateway_creds()

    def budget() -> dict:
        ok, q = gw_get("/quota", timeout=15)
        if not ok:
            return {}
        b = q.get("budget", {})
        return {
            "vibe": (b.get("vibe_budget") or {}).get("usage_percentage"),
            "api": (b.get("api_budget") or {}).get("usage_percentage"),
        }

    # 1. baseline: how much do the counters move with no request of ours?
    base_a = budget()
    time.sleep(11)
    base_b = budget()
    drift = {p: round((base_b.get(p) or 0) - (base_a.get(p) or 0), 6) for p in ("vibe", "api")}

    # 2. the actual request
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": "Reply with exactly: PANEL-OK"}],
        "max_tokens": 12,
    }).encode()
    req = urllib.request.Request(f"{base}/v1/chat/completions", data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    if key:
        req.add_header("Authorization", f"Bearer {key}")

    started = time.time()
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            reply = json.load(r)
        latency = int((time.time() - started) * 1000)
        text = (reply["choices"][0]["message"].get("content") or "").strip()
        ok = True
        error = None
    except urllib.error.HTTPError as e:
        latency = int((time.time() - started) * 1000)
        text, ok = None, False
        error = f"HTTP {e.code}: {e.read()[:200].decode('utf-8', 'replace')}"
    except Exception as e:
        latency = int((time.time() - started) * 1000)
        text, ok = None, False
        error = f"{type(e).__name__}: {e}"

    # counters lag a few seconds; without this wait the delta lands on the next read
    time.sleep(6)
    after = budget()

    raw = {}
    for pool in ("vibe", "api"):
        if base_b.get(pool) is not None and after.get(pool) is not None:
            raw[pool] = round(after[pool] - base_b[pool], 6)
        else:
            raw[pool] = 0.0

    # 3. subtract what was already moving before we sent anything
    adjusted = {p: round(raw[p] - drift[p], 6) for p in ("vibe", "api")}

    # 4. Judge on the API side alone.
    # The Vibe counter oscillates by ~0.002% on its own (billing is recalculated, so it
    # can even fall), which is far larger than what one small request adds. A positive
    # Vibe delta therefore cannot confirm anything — but the *absence* of an API charge
    # can: if the request consumed tokens and the API counter did not move, it was billed
    # to Vibe. That is the only signal with a usable signal-to-noise ratio.
    if not ok:
        verdict = "error"
    elif adjusted["api"] <= 0.000002:
        verdict = "vibe"
    else:
        verdict = "api"

    return {
        "ok": ok, "reply": text, "error": error, "latency_ms": latency,
        "before": base_b, "after": after,
        "drift": drift, "raw": raw, "delta": adjusted,
        "verdict": verdict,
    }


def api_requests(limit: int = 80) -> dict:
    """Live request feed, proxied from the gateway.

    Deliberately not folded into api_state(): the state call is slow (it reads the
    billing API) while this one is a memory read, so the panel can poll this every
    couple of seconds without hammering Mistral.
    """
    # The feed is an in-memory list; an unbounded limit would copy the whole thing
    # on every poll for anyone who typed a big number into the query string.
    limit = max(1, min(int(limit), 500))
    ok, data = gw_get(f"/requests?limit={limit}")
    if not ok:
        # A raw exception class name ("URLError") tells the reader nothing and
        # looks like a panel bug. This is the one case worth naming plainly:
        # the gateway service is down, which the reader can act on.
        err = data.get("error") or ""
        detail = data.get("detail") or ""
        if err in ("URLError", "ConnectionRefusedError", "TimeoutError") or "refused" in detail:
            message = "gateway tidak berjalan"
        else:
            message = err or "tidak diketahui"
        return {"ok": False, "requests": [], "summary": {}, "error": message}
    return {"ok": True, **data}


def api_config(payload: dict) -> dict:
    updates: dict[str, str] = {}
    if "bind" in payload:
        bind = str(payload["bind"]).strip()
        if not re.fullmatch(r"(\d{1,3}\.){3}\d{1,3}", bind):
            return {"error": "BIND must be an IPv4 address"}
        updates["BIND"] = bind
    if "port" in payload:
        try:
            port = int(payload["port"])
        except (TypeError, ValueError):
            return {"error": "PORT must be a number"}
        if not 1 <= port <= 65535:
            return {"error": "PORT out of range"}
        updates["PORT"] = str(port)
    if "attribution" in payload:
        updates["VIBE_ATTRIBUTION"] = "1" if payload["attribution"] else "0"
    if not updates:
        return {"error": "nothing to change"}
    write_env(updates)
    return {"saved": updates, "restart_required": True}


def api_rotate_key() -> dict:
    """Generate a new GATEWAY_KEY and hand it back **once**.

    The first version returned mask(new_key), which threw away the only value a
    client could ever install: every consumer had to be re-keyed blind, and the
    key was unrecoverable without reading gateway.env by hand. Rotation is
    useless unless the new key reaches the person rotating it, so this returns
    the raw value. It is a one-shot response to a loopback-only POST — the key is
    never stored in the page, never logged, and /api/state keeps masking it.
    """
    new_key = "sk-gw-" + secrets.token_hex(12)
    write_env({"GATEWAY_KEY": new_key})
    return {"rotated": True, "gateway_key": new_key,
            "note": "simpan sekarang: kunci ini tidak ditampilkan lagi. Semua klien perlu diperbarui."}


# --------------------------------------------------------------------- routing

ROUTES_GET = {"/api/state": api_state, "/api/models": api_models}
ROUTES_POST = {"config": api_config, "test": api_test}

# The React front end lives beside the classic one. / stays index.html so the
# classic panel keeps working byte for byte; /app is an additive branch that can
# be removed without touching anything else.
APP_DIST = Path(__file__).with_name("app") / "dist"
FONT_DIR = Path(__file__).with_name("fonts")

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json",
    ".map": "application/json",
    ".woff2": "font/woff2",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
}

LOOPBACK_BINDS = {"127.0.0.1", "localhost", "::1"}
LOOPBACK_NAMES = {"127.0.0.1", "localhost", "::1"}

# safe file name: no separators, no leading dot, no traversal
SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


def _hostname(host_header: str) -> str:
    """Strip a port from a Host header, including the [::1]:8789 form."""
    h = (host_header or "").strip()
    if h.startswith("["):
        end = h.find("]")
        return (h[1:end] if end != -1 else h).lower()
    if ":" in h:
        return h.rsplit(":", 1)[0].lower()
    return h.lower()


class Handler(BaseHTTPRequestHandler):
    server_version = "pool-panel/1.1"

    def log_message(self, fmt, *args):  # quieter than default; keep a one-liner
        print(f"  {self.address_string()} {fmt % args}", flush=True)

    # ------------------------------------------------------------ transport guards

    def _origin_ok(self) -> bool:
        """Refuse a browser request that did not come from this panel.

        The panel can restart services and rewrite config. Without this check any
        page the user happens to have open could POST a bare form at loopback and
        drive it — no CORS preflight involved, because a form POST is a "simple
        request". Two independent signals are checked:

          * Sec-Fetch-Site: the browser's own classification, which a page cannot
            forge from JavaScript;
          * Origin: compared against the Host actually addressed.

        A missing Origin is allowed: curl and the systemd probe send none, and a
        non-browser client is not the threat this targets.
        """
        site = (self.headers.get("Sec-Fetch-Site") or "").lower()
        if site == "cross-site":
            return False

        origin = self.headers.get("Origin")
        if not origin:
            return True
        if origin == "null":
            return False
        try:
            parts = urlsplit(origin)
        except ValueError:
            return False
        origin_host = (parts.hostname or "").lower()
        if not origin_host:
            return False

        request_host = _hostname(self.headers.get("Host", ""))
        allowed = {request_host} if request_host else set()
        if UI_BIND in LOOPBACK_BINDS:
            # only the loopback names can address a loopback bind anyway
            allowed |= LOOPBACK_NAMES
            if origin_host not in LOOPBACK_NAMES:
                return False
        return origin_host in allowed

    def _host_ok(self) -> bool:
        """Refuse DNS rebinding while bound to loopback.

        A rebinding attack points a public name at 127.0.0.1; the browser then
        sends that public name in Host. When the operator deliberately binds
        wider (UI_BIND=0.0.0.0) there is no name to pin, so the check is skipped.
        """
        if UI_BIND not in LOOPBACK_BINDS:
            return True
        host = _hostname(self.headers.get("Host", ""))
        return host in LOOPBACK_NAMES

    # ---------------------------------------------------------------- responses

    def _send(self, code: int, body: bytes, ctype: str,
              cache: str = "no-store", extra: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        # No external resources are used by either page; forbid them outright.
        # font-src is separate from default-src, and a browser will not load a
        # self-hosted woff2 without it.
        self.send_header("Content-Security-Policy",
                         "default-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                         "connect-src 'self'; font-src 'self'; object-src 'none'; "
                         "base-uri 'none'; frame-ancestors 'none'")
        for name, value in (extra or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj, code: int = 200):
        self._send(code, json.dumps(obj).encode(), "application/json")

    def _file(self, path: Path, cache: str = "no-store") -> bool:
        """Serve one file from disk, or send 404. Returns whether it was sent."""
        try:
            body = path.read_bytes()
        except (FileNotFoundError, IsADirectoryError, PermissionError):
            return False
        ctype = CONTENT_TYPES.get(path.suffix.lower(), "application/octet-stream")
        self._send(200, body, ctype, cache=cache)
        return True

    # -------------------------------------------------------------------- GET

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = self.path.split("?")[0]

        if not self._host_ok():
            return self._json({"error": "host not allowed"}, 403)
        if not self._origin_ok():
            return self._json({"error": "cross-origin request refused"}, 403)

        if path in ("/", "/index.html"):
            if not self._file(HTML_FILE):
                self._send(500, b"index.html missing", "text/plain")
            return

        # ---- React app (additive; removing this branch restores the old panel)
        if path in ("/app", "/app/"):
            if not self._file(APP_DIST / "index.html"):
                self._json({"error": "ui/app/dist missing — run `npm run build` in ui/app"}, 503)
            return

        if path.startswith("/app/"):
            name = path[len("/app/"):]
            # assets/xxx only, and only plain names: no ../, no absolute paths
            if name.startswith("assets/"):
                leaf = name[len("assets/"):]
                if SAFE_NAME.match(leaf) and "/" not in leaf:
                    if self._file(APP_DIST / "assets" / leaf, cache="public, max-age=31536000, immutable"):
                        return
            if SAFE_NAME.match(name) and "/" not in name:
                if self._file(APP_DIST / name):
                    return
            return self._json({"error": f"unknown asset {path}"}, 404)

        # ---- self-hosted fonts (whitelisted names only)
        if path.startswith("/fonts/"):
            leaf = path[len("/fonts/"):]
            if SAFE_NAME.match(leaf) and leaf.endswith(".woff2"):
                if self._file(FONT_DIR / leaf, cache="public, max-age=31536000, immutable"):
                    return
            return self._json({"error": f"unknown font {path}"}, 404)

        if path == "/api/state":
            return self._json(api_state())
        if path == "/api/models":
            return self._json(api_models())
        if path == "/api/requests":
            query = self.path.partition("?")[2]
            try:
                limit = int((query.split("limit=")[1].split("&")[0]) if "limit=" in query else 80)
            except (ValueError, IndexError):
                limit = 80
            return self._json(api_requests(limit))
        if path == "/favicon.ico":
            return self._send(204, b"", "image/x-icon")
        self._json({"error": f"unknown route {path}"}, 404)

    # ------------------------------------------------------------------- POST

    def do_POST(self):
        path = self.path.split("?")[0]

        if not self._host_ok():
            return self._json({"error": "host not allowed"}, 403)
        if not self._origin_ok():
            return self._json({"error": "cross-origin request refused"}, 403)

        # A form-encoded POST is a "simple request": no preflight, no CORS. That
        # is the whole CSRF vector, so a JSON content type is required — a page
        # cannot send application/json cross-origin without a preflight this
        # server never answers.
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            return self._json({"error": "Content-Type must be application/json"}, 415)

        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return self._json({"error": "empty body"}, 400)
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            return self._json({"error": "invalid JSON"}, 400)
        if not isinstance(payload, dict):
            return self._json({"error": "body must be a JSON object"}, 400)

        if path.startswith("/api/service/"):
            action = path.rsplit("/", 1)[-1]
            ok, out = systemctl(action)
            return self._json({"ok": ok, "result": out, "state": service_state()})
        if path == "/api/config":
            return self._json(api_config(payload))
        if path == "/api/test":
            return self._json(api_test(payload))
        if path == "/api/key/rotate":
            return self._json(api_rotate_key())
        self._json({"error": f"unknown route {path}"}, 404)



def main():
    if not HTML_FILE.exists():
        raise SystemExit(f"missing {HTML_FILE}")
    srv = ThreadingHTTPServer((UI_BIND, UI_PORT), Handler)
    print(f"pool panel  ->  http://{UI_BIND}:{UI_PORT}")
    print(f"gateway dir ->  {GATEWAY_DIR}")
    print("Ctrl-C to stop")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")


if __name__ == "__main__":
    main()
