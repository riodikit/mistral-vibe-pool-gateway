#!/usr/bin/env python3
"""mis2a - watch the Mistral Vibe pool gateway from a terminal.

One small, dependency-free CLI that reads the gateway's own read-only
endpoints and draws them:

  /health        gateway liveness and version
  /pool/status   which keys serve and whether they are cooling down
  /requests      the live request feed, with TTFT / decode / gaps per request
  /quota         plan and both monthly budgets
  /usage         token usage per day, model and account

Views
-----
  mis2a            live screen (curses) on a terminal, one snapshot otherwise
  mis2a once       one snapshot and exit
  mis2a usage      the token usage table
  mis2a watch      a snapshot refreshed every few seconds, no curses needed
  mis2a json       the raw combined snapshot

The gateway address and key come from gateway.env next to this script (or
GATEWAY_DIR / GATEWAY_ENV_FILE), and can be overridden with --url and --key.
Nothing here writes to the gateway: every call is a GET.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import time
import urllib.error
import urllib.request

HOME = pathlib.Path.home()
GATEWAY_DIR = pathlib.Path(os.environ.get("GATEWAY_DIR") or pathlib.Path(__file__).resolve().parent)
ENV_FILE = pathlib.Path(os.environ.get("GATEWAY_ENV_FILE") or GATEWAY_DIR / "gateway.env")
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "[::1]"}
BASE_OVERRIDE: str | None = None
KEY_OVERRIDE: str | None = None


# --------------------------------------------------------------------- config
def _parse_env_text(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        values[name.strip()] = value.strip().strip("\"'")
    return values


def _gateway_env() -> dict[str, str]:
    """Process environment, with gateway.env winning - same order gateway.py uses."""
    values = dict(os.environ)
    if ENV_FILE.exists():
        values.update({k: v for k, v in _parse_env_text(ENV_FILE.read_text()).items() if v})
    return values


def _bind(env: dict[str, str]) -> str:
    bind = env.get("BIND", "127.0.0.1")
    return "127.0.0.1" if bind in ("0.0.0.0", "::", "") else bind


def _base() -> str:
    if BASE_OVERRIDE:
        return BASE_OVERRIDE.rstrip("/")
    env = _gateway_env()
    return f"http://{_bind(env)}:{env.get('PORT', '8788')}"


def _key() -> str:
    return KEY_OVERRIDE if KEY_OVERRIDE is not None else _gateway_env().get("GATEWAY_KEY", "")


def _get(path: str, timeout: float = 10) -> tuple[int, object]:
    request = urllib.request.Request(_base() + path)
    key = _key()
    if key:
        request.add_header("Authorization", f"Bearer {key}")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.loads(error.read() or b"{}")
        except ValueError:
            return error.code, {}
    except (urllib.error.URLError, OSError, ValueError) as error:
        return 0, {"error": str(error)}


def snapshot(limit: int = 20, days: int = 7) -> dict:
    """All read-only endpoints, gathered once. Errors ride along per section."""
    health_status, health = _get("/health")
    _, pool = _get("/pool/status")
    feed_status, feed = _get(f"/requests?limit={limit}")
    _, quota = _get("/quota")
    _, usage = _get(f"/usage?days={days}")
    reachable = health_status == 200 or feed_status == 200
    return {
        "reachable": reachable,
        "base": _base(),
        "health": health,
        "pool": pool,
        "feed": feed,
        "quota": quota,
        "usage": usage,
    }


# ----------------------------------------------------------------- formatting
def fmt_tokens(value) -> str:
    number = int(value or 0)
    if number >= 1_000_000:
        return f"{number / 1_000_000:.1f}M"
    if number >= 1_000:
        return f"{number / 1_000:.1f}k"
    return str(number)


def fmt_ms(value) -> str:
    if value is None:
        return "-"
    milliseconds = int(value)
    if milliseconds < 1000:
        return f"{milliseconds}ms"
    return f"{milliseconds / 1000:.1f}s"


def fmt_rate(tokens, milliseconds) -> str:
    if not tokens or not milliseconds:
        return "-"
    return f"{tokens / (milliseconds / 1000):.0f}"


def bar(percent, width: int = 16, fill: str = "█", empty: str = "░") -> str:
    value = max(0.0, min(100.0, float(percent or 0)))
    filled = int(round(value / 100 * width))
    return fill * filled + empty * (width - filled)


def table(headers: list[str], rows: list[list]) -> list[str]:
    """Fixed-width text table; every column left-aligned."""
    if not rows:
        return ["  ".join(headers), "(kosong)"]
    widths = [max(len(str(row[i])) for row in [headers] + rows) for i in range(len(headers))]

    def line(row) -> str:
        return "  ".join(str(cell).ljust(widths[i]) for i, cell in enumerate(row)).rstrip()

    return [line(headers), "  ".join("─" * width for width in widths)] + [line(row) for row in rows]


def budget_lines(quota: dict) -> list[str]:
    budget = (quota or {}).get("budget") or {}
    lines = []
    for label, key in (("vibe", "vibe_budget"), ("api", "api_budget")):
        entry = budget.get(key) or {}
        if not entry:
            continue
        percent = float(entry.get("usage_percentage") or 0)
        total = float(entry.get("initial_budget") or 0)
        money = f"${total * (1 - percent / 100):.2f}"
        lines.append(
            f"{label:<5} [{bar(percent)}] {percent:5.1f}%  {money:>8} left"
            f" of ${total:.0f}  reset {entry.get('reset_at', '?')}"
        )
    return lines


def request_row(entry: dict) -> list:
    completion = int(entry.get("completion_tokens") or 0)
    return [
        entry.get("ts") or "-",
        (entry.get("client") or "?")[:9],
        (entry.get("model") or "?")[:18],
        fmt_tokens(entry.get("prompt_tokens")),
        str(completion),
        fmt_rate(completion, entry.get("ms")),
        fmt_ms(entry.get("ttft_ms")),
        entry.get("status") or "?",
    ]


def build_frame(data: dict, show_usage: bool = False) -> list[str]:
    """The whole screen as plain lines, so curses and --once share one renderer."""
    health = data.get("health") or {}
    pool = data.get("pool") or {}
    feed = data.get("feed") or {}
    stamp = time.strftime("%H:%M:%S")
    lines = [
        f"mis2a  ·  gateway {'UP  ' if data.get('reachable') else 'DOWN'} {data.get('base', '')}"
        f"   v{health.get('version', '?')}   {stamp}"
    ]
    if not data.get("reachable"):
        reason = health.get("error") or feed.get("error") or "no answer"
        lines.append(f"  tidak bisa menghubungi gateway: {reason}")
        lines.append("  jalankan: systemctl --user start mistral-gateway")
        return lines
    subscription = (data.get("quota") or {}).get("subscription") or {}
    serving = ", ".join(pool.get("serving") or []) or "(none)"
    lines.append(f"  plan {subscription.get('plan_name', '?')}  ·  serving {serving}")
    lines.extend("  " + line for line in budget_lines(data.get("quota") or {}))
    summary = feed.get("summary") or {}
    lines.append(
        f"  60s: {summary.get('last_60s', 0)} req  ·  ok {summary.get('ok', 0)}"
        f"  ·  gagal {summary.get('failed', 0)}  ·  in-flight {feed.get('inflight', 0)}"
        f"  ·  p50 {fmt_ms(summary.get('p50_ms'))}  ·  p50 ttft {fmt_ms(summary.get('p50_ttft_ms'))}"
        f"  ·  in {fmt_tokens(summary.get('tokens_in'))}  out {fmt_tokens(summary.get('tokens_out'))}"
    )
    lines.append("")
    if show_usage:
        rows = [
            [row.get("day"), (row.get("model") or "?")[:22], row.get("account"),
             row.get("requests"), fmt_tokens(row.get("prompt_tokens")),
             fmt_tokens(row.get("cached_tokens")), fmt_tokens(row.get("completion_tokens"))]
            for row in (data.get("usage") or {}).get("usage", [])
        ]
        lines.append("  usage per hari")
        lines.extend("  " + line for line in
                     table(["hari", "model", "akun", "req", "in", "cached", "out"], rows))
    else:
        rows = [request_row(entry) for entry in (feed.get("requests") or [])]
        lines.append("  request terakhir")
        lines.extend("  " + line for line in
                     table(["waktu", "klien", "model", "in", "out", "tok/s", "ttft", "status"], rows))
    return lines


# -------------------------------------------------------------------- commands
def cmd_once(args: argparse.Namespace) -> int:
    for line in build_frame(snapshot(args.limit, args.days), show_usage=args.usage_view):
        print(line)
    return 0


def cmd_usage(args: argparse.Namespace) -> int:
    args.usage_view = True
    return cmd_once(args)


def cmd_json(args: argparse.Namespace) -> int:
    print(json.dumps(snapshot(args.limit, args.days), indent=2, ensure_ascii=False))
    return 0


def cmd_watch(args: argparse.Namespace) -> int:
    """Refresh a plain snapshot in place; works in any terminal, no curses."""
    try:
        while True:
            frame = build_frame(snapshot(args.limit, args.days))
            sys.stdout.write("\033[H\033[2J" + "\n".join(frame) + "\n")
            sys.stdout.flush()
            time.sleep(args.interval)
    except KeyboardInterrupt:
        return 0


def cmd_top(args: argparse.Namespace) -> int:
    """Live screen. Falls back to one snapshot when there is no terminal."""
    if not sys.stdout.isatty():
        return cmd_once(args)
    import curses

    def draw(screen) -> int:
        curses.curs_set(0)
        screen.timeout(1000)
        paused = False
        usage_view = False
        data = snapshot(args.limit, args.days)
        while True:
            key = screen.getch()
            if key in (ord("q"), 27):
                return 0
            if key == ord("p"):
                paused = not paused
            elif key == ord("u"):
                usage_view = not usage_view
            elif key == ord("r"):
                paused = False
            if not paused:
                data = snapshot(args.limit, args.days)
            height, width = screen.getmaxyx()
            frame = build_frame(data, show_usage=usage_view)
            screen.erase()
            for index, line in enumerate(frame[: height - 1]):
                try:
                    screen.addnstr(index, 0, line, width - 1)
                except curses.error:
                    pass
            try:
                screen.addnstr(height - 1, 0,
                               " q keluar · r refresh · p pause · u usage", width - 1)
            except curses.error:
                pass
            screen.refresh()

    return curses.wrapper(draw)


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--url", help="gateway base URL, e.g. http://127.0.0.1:8788")
    parser.add_argument("--key", help="gateway key (else GATEWAY_KEY from gateway.env)")
    parser.add_argument("--limit", type=int, default=20, help="requests to show (default 20)")
    parser.add_argument("--days", type=int, default=7, help="usage window in days (default 7)")
    parser.add_argument("--interval", type=float, default=3, help="seconds between refreshes")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mis2a",
        description="Pantau mistral-gateway dari terminal: request, TTFT, budget, usage.",
    )
    _add_common(parser)
    parser.set_defaults(func=cmd_top, usage_view=False)
    sub = parser.add_subparsers(dest="command")
    for name, func, help_text in (
        ("top", cmd_top, "live screen (default)"),
        ("once", cmd_once, "one snapshot and exit"),
        ("usage", cmd_usage, "token usage table"),
        ("watch", cmd_watch, "refreshed snapshot, no curses"),
        ("json", cmd_json, "raw combined snapshot"),
    ):
        child = sub.add_parser(name, help=help_text)
        _add_common(child)
        child.set_defaults(func=func, usage_view=False)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    global BASE_OVERRIDE, KEY_OVERRIDE
    BASE_OVERRIDE = args.url
    KEY_OVERRIDE = args.key
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
