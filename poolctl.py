#!/usr/bin/env python3
"""poolctl - manage the Mistral Vibe pool (the $150 EDU Vibe allowance).

Brings the local mistral-gateway up, keeps it fed with a live Vibe key, and
wires any OpenAI-compatible agent/client onto it so the whole Vibe allowance
can be shared instead of being spent only by `vibe` itself.

Subcommands
-----------
  setup                Install, then point every client at the gateway (one command)
  install              Fetch the latest Vibe key into gateway.env and (re)start the service
  uninstall [--purge]  Stop and remove the service; --purge also removes key and databases
  status               Health, plan, remaining Vibe/Studio budget, ready-to-use facts
  connect <client>     Point a client at the gateway (hermes | opencode | openchamber | all | list)
  key                  Print the gateway API key (for scripts / manual wiring)
  models               Proxy the gateway's live /v1/models list
  env                  Print the shell exports an OpenAI-compatible client needs

Runbook
-------
  poolctl status
  poolctl connect hermes
  poolctl connect all
  systemctl --user restart mistral-gateway    # after a key rotation / relogin

Design notes
------------
- The Vibe EDU key is a plan key, not a Studio API key. It lives in the OS
  keyring under service "ai.mistral.vibe" (written by `vibe --setup`), and is
  pulled here so it never has to be copy-pasted by hand.
- Operators pass the key to the gateway through the gateway's own VIBE_KEY
  entry, never by mutating the process environment: gateway.env always wins
  over the shell, which is what keeps a stale exported key from shadowing a
  fresh one.
- Only stdlib on purpose, same as gateway.py (single-file, no venv needed).
- Secret-safe: never prints full keys, only short prefixes.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

HOME = pathlib.Path.home()
# The checkout this script lives in, unless GATEWAY_DIR says otherwise. A
# hardcoded ~/mistral-gateway pointed the service and gateway.env at a directory
# that need not exist on the machine (a clone elsewhere, a root container).
GATEWAY_DIR = pathlib.Path(os.environ.get("GATEWAY_DIR") or pathlib.Path(__file__).resolve().parent)
GATEWAY_ENV = GATEWAY_DIR / "gateway.env"
SERVICE = "mistral-gateway"
UNIT_DIR = HOME / ".config" / "systemd" / "user"
UNIT_FILE = UNIT_DIR / f"{SERVICE}.service"
SYSTEM_UNIT_DIR = pathlib.Path("/etc/systemd/system")
SYSTEM_UNIT_FILE = SYSTEM_UNIT_DIR / f"{SERVICE}.service"
KEYRING_SERVICE = "ai.mistral.vibe"
KEYRING_USER = "MISTRAL_API_KEY"
HERMES_ENV = HOME / ".hermes" / ".env"
OPENCODE_JSON = HOME / ".config" / "opencode" / "opencode.json"
OPENCODE_DB = HOME / ".local" / "share" / "opencode" / "opencode.db"
PROVIDER_ID = "mvibe-pool"
HERMES_PROVIDER = "mvibe"            # the provider block already in ~/.hermes/config.yaml
HERMES_KEY_ENV = "HERMES_CUSTOM_MVIBE_API_KEY"
DEFAULT_MODEL = "deepseek-v4-1-flash-1017"
FALLBACK_MODEL = "mistral-large-4"


# --------------------------------------------------------------------------- #
# small helpers
# --------------------------------------------------------------------------- #
def _parse_env_text(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        values[name.strip()] = value.strip().strip("\"'")
    return values


def _read_env_file(path: pathlib.Path) -> dict[str, str]:
    """KEY=VALUE pairs from one file, empty dict when it is missing."""
    return _parse_env_text(path.read_text()) if path.exists() else {}


def _write_env_value(path: pathlib.Path, name: str, value: str) -> None:
    """Replace or append KEY=value in a .env, keeping every other line as-is."""
    lines = path.read_text().splitlines() if path.exists() else []
    pattern = re.compile(rf"^\s*{re.escape(name)}\s*=")
    found = False
    out: list[str] = []
    for line in lines:
        if pattern.match(line):
            if not found:
                out.append(f"{name}={value}")
                found = True
            # drop later duplicates
        else:
            out.append(line)
    if not found:
        out.append(f"{name}={value}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out) + "\n")
    try:
        path.chmod(0o600)
    except OSError:
        pass


def _gateway_env() -> dict[str, str]:
    """gateway.env wins, then the example file, then a few shell overrides.

    This mirrors gateway.py's load order (os.environ.update(read_env_file)),
    so status/connect report exactly what the service will use.
    """
    values: dict[str, str] = {}
    for candidate in (GATEWAY_DIR / "gateway.env.example", GATEWAY_DIR / "gateway.env"):
        values.update({k: v for k, v in _read_env_file(candidate).items() if v})
    values.update({k: v for k, v in os.environ.items() if k in
                   {"PORT", "BIND", "GATEWAY_KEY", "VIBE_KEY", "STUDIO_API_KEY"}})
    values.update({k: v for k, v in _read_env_file(GATEWAY_ENV).items() if v})
    return values


def _bind(env: dict[str, str]) -> str:
    bind = env.get("BIND", "127.0.0.1")
    return "127.0.0.1" if bind in ("0.0.0.0", "::", "") else bind


def _base_url(env: dict[str, str]) -> str:
    return f"http://{_bind(env)}:{env.get('PORT', '8788')}/v1"


def _gateway_host() -> str:
    return f"http://{_bind(_gateway_env())}:{_gateway_env().get('PORT', '8788')}"


def _gateway_key() -> str:
    return _gateway_env().get("GATEWAY_KEY", "")


def _mask(secret: str, show: int = 6) -> str:
    if not secret:
        return "(none)"
    return f"{secret[:show]}…({len(secret)} chars)"


def _run(cmd: list[str], *, capture: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, text=True, capture_output=capture, timeout=120)


def _systemctl(*args: str, system: bool = False) -> subprocess.CompletedProcess:
    return _run(["systemctl", *([] if system else ["--user"]), *args])


def _systemd_available(system: bool = False) -> bool:
    """True when systemctl can actually talk to a running manager."""
    if not shutil.which("systemctl"):
        return False
    return _systemctl("show-environment", system=system).returncode == 0


def _write_unit(system: bool) -> pathlib.Path:
    """Write the unit for this checkout, replacing one that points elsewhere.

    The unit carries absolute paths, so a unit left from another install (or
    the example copied by hand) starts the wrong gateway, or none at all.
    """
    path = SYSTEM_UNIT_FILE if system else UNIT_FILE
    env = _gateway_env()
    bind = _bind(env)
    port = env.get("PORT", "8788")
    target = "multi-user.target" if system else "default.target"
    content = (
        "[Unit]\n"
        f"Description=mistral-gateway (Mistral Vibe subscription -> OpenAI-compatible API on :{port})\n"
        "After=network-online.target\n"
        "Wants=network-online.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        f"WorkingDirectory={GATEWAY_DIR}\n"
        f"ExecStart={sys.executable} {GATEWAY_DIR / 'gateway.py'}\n"
        f'Environment="BIND={bind}"\n'
        f'Environment="PORT={port}"\n'
        "Restart=on-failure\n"
        "RestartSec=10\n"
        "StandardOutput=journal\n"
        "StandardError=journal\n\n"
        "[Install]\n"
        f"WantedBy={target}\n"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.read_text() == content:
        return path
    path.write_text(content)
    return path


def _print_manual_start() -> int:
    """No service manager: say how to run it anyway, without pretending."""
    print(f"   Start it directly from this checkout:", file=sys.stderr)
    print(f"   cd {GATEWAY_DIR} && python3 gateway.py", file=sys.stderr)
    print("   Or, as root on a machine with systemd: poolctl install --system", file=sys.stderr)
    return 2


# --------------------------------------------------------------------------- #
# key handling
# --------------------------------------------------------------------------- #
def _looks_like_key(key: str) -> bool:
    return bool(key) and "\n" not in key and (key.startswith("mstrl_") or len(key) >= 32)


def _key_from_keyring() -> str | None:
    """Pull the Vibe plan key from the OS keyring the way the Vibe CLI stored it."""
    # 1. python-keyring through the Vibe tool venv (same interpreter that wrote it)
    for py in (HOME / ".local/share/uv/tools/mistral-vibe/bin/python",
               HOME / ".local/share/uv/tools/mistral-vibe/bin/python3"):
        if not py.exists():
            continue
        code = ("import keyring,sys;"
                f"sys.stdout.write(keyring.get_password({KEYRING_SERVICE!r},"
                f"{KEYRING_USER!r}) or '')")
        try:
            done = subprocess.run([str(py), "-c", code], capture_output=True,
                                  text=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            continue
        key = (done.stdout or "").strip()
        if _looks_like_key(key):
            return key
    # 2. secret-tool (GNOME/KDE Secret Service), both attribute orders
    if shutil.which("secret-tool"):
        for attrs in (("service", KEYRING_SERVICE, "username", KEYRING_USER),
                      ("username", KEYRING_USER, "service", KEYRING_SERVICE)):
            try:
                done = subprocess.run(["secret-tool", "lookup", *attrs],
                                      capture_output=True, text=True, timeout=20)
            except (OSError, subprocess.TimeoutExpired):
                continue
            key = (done.stdout or "").strip()
            if _looks_like_key(key):
                return key
    return None


def _key_from_vibe_env() -> str | None:
    for path in (HOME / ".vibe" / ".env", GATEWAY_ENV):
        values = _read_env_file(path)
        value = values.get("MISTRAL_API_KEY") or values.get("VIBE_KEY")
        if value:
            return value
    return None


def resolve_vibe_key() -> str | None:
    return os.environ.get("VIBE_KEY") or _key_from_keyring() or _key_from_vibe_env()


# --------------------------------------------------------------------------- #
# gateway HTTP
# --------------------------------------------------------------------------- #
def _get_json(path: str) -> tuple[int, object]:
    url = _gateway_host() + path
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {_gateway_key()}"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.loads(error.read() or b"{}")
        except ValueError:
            return error.code, {}
    except (urllib.error.URLError, OSError) as error:
        return 0, {"error": str(error)}


def _health() -> bool:
    status, _ = _get_json("/pool/status")
    return status == 200


# --------------------------------------------------------------------------- #
# commands
# --------------------------------------------------------------------------- #
def cmd_install(args: argparse.Namespace) -> int:
    key = args.key or resolve_vibe_key()
    if not key:
        print("!! No Vibe key found.", file=sys.stderr)
        print("   Run `vibe --setup` (browser login) or copy the key from", file=sys.stderr)
        print("   https://chat.mistral.ai/code/extensions -> Advanced, then:", file=sys.stderr)
        print(f"   python3 {sys.argv[0]} install --key <KEY>", file=sys.stderr)
        return 1

    current = _read_env_file(GATEWAY_ENV).get("VIBE_KEY", "")
    if current and current == key and not args.force:
        print(f"Vibe key already in gateway.env ({_mask(key)}). Use --force to rewrite.")
    else:
        _write_env_value(GATEWAY_ENV, "VIBE_KEY", key)
        print(f"Wrote VIBE_KEY ({_mask(key)}) -> {GATEWAY_ENV}")

    if not _read_env_file(GATEWAY_ENV).get("GATEWAY_KEY"):
        generated = os.urandom(24).hex()
        _write_env_value(GATEWAY_ENV, "GATEWAY_KEY", generated)
        print(f"Generated GATEWAY_KEY ({_mask(generated)}) for remote-safe auth")

    system = bool(getattr(args, "system", False))
    if system and not _systemd_available(system=True):
        print("!! systemd is not available on this machine.", file=sys.stderr)
        return _print_manual_start()
    if not system and not _systemd_available():
        if hasattr(os, "geteuid") and os.geteuid() == 0 and _systemd_available(system=True):
            print("No systemd --user session; installing as a system service (root).")
            system = True
        else:
            print("!! systemd --user is not available on this machine.", file=sys.stderr)
            return _print_manual_start()

    unit = _write_unit(system)
    print(f"Unit: {unit}")
    _systemctl("daemon-reload", system=system)
    _systemctl("reset-failed", SERVICE, system=system)
    print(f"Starting {SERVICE} …")
    _systemctl("enable", SERVICE, system=system)
    _systemctl("restart", SERVICE, system=system)
    for _ in range(15):
        if _health():
            print("Gateway is up:", _gateway_host())
            break
        time.sleep(1)
    else:
        hint = "journalctl -u" if system else "journalctl --user -u"
        print(f"!! Gateway did not answer /pool/status; check `{hint} {SERVICE} -n 30`",
              file=sys.stderr)
        return 2
    print()
    return cmd_status(args)


def cmd_setup(args: argparse.Namespace) -> int:
    """One command: install the gateway, then wire every client onto it."""
    rc = cmd_install(args)
    if rc:
        return rc
    if not args.no_clients:
        print()
        print("Wiring clients …")
        rc |= cmd_connect(argparse.Namespace(client="all"))
    return rc


def cmd_uninstall(args: argparse.Namespace) -> int:
    """Stop and remove the gateway service.

    By default the key, the usage history and the client configs are kept: they
    are the parts that are annoying to recreate, and a client pointed at a
    stopped gateway fails loudly rather than silently going somewhere else.
    --purge also removes the key file and the local databases.
    """
    print(f"Stopping and disabling {SERVICE} …")
    system = bool(getattr(args, "system", False))
    if not system and SYSTEM_UNIT_FILE.exists() and not UNIT_FILE.exists():
        system = True
        print("Found a system service; removing that one.")
    unit = SYSTEM_UNIT_FILE if system else UNIT_FILE
    _systemctl("disable", "--now", SERVICE, system=system)
    removed: list[str] = []
    if unit.exists():
        unit.unlink()
        removed.append(str(unit))
    _systemctl("daemon-reload", system=system)
    if args.purge:
        for path in (GATEWAY_ENV, GATEWAY_DIR / "usage.db",
                     GATEWAY_DIR / "usage.db-wal", GATEWAY_DIR / "usage.db-shm",
                     GATEWAY_DIR / "pool_state.json"):
            if path.exists():
                path.unlink()
                removed.append(str(path))
    for path in removed:
        print(f"removed {path}")
    if not args.purge:
        print("kept gateway.env, usage.db and pool_state.json (use --purge to remove them)")
    print("client configs (Hermes, OpenCode) were not changed")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    env = _gateway_env()
    alive = _health()
    print(f"gateway : {'UP  ' if alive else 'DOWN'} {_gateway_host()}")
    print(f"base URL: {_base_url(env)}")
    print(f"api key : {_mask(_gateway_key())}  (run `poolctl key` to print it)")
    if not alive:
        print(f"next    : run `poolctl install` (or `systemctl --user start {SERVICE}`)")
        return 1

    status, pool = _get_json("/pool/status")
    if status == 200 and isinstance(pool, dict):
        serving = ", ".join(pool.get("serving", [])) or "(none)"
        print(f"accounts: {serving}")

    status, quota = _get_json("/quota")
    if status == 200 and isinstance(quota, dict):
        sub = quota.get("subscription", {})
        budget = quota.get("budget", {})
        print(f"plan    : {sub.get('plan_name', '?')}  payg={sub.get('payg_enabled')}")
        for label, key in (("vibe", "vibe_budget"), ("studio", "api_budget")):
            entry = budget.get(key)
            if not entry:
                continue
            pct = float(entry.get("usage_percentage", 0))
            total = float(entry.get("initial_budget", 0))
            remaining = total * (1 - pct / 100)
            print(f"{label:7s} : ${remaining:6.2f} of ${total:.0f} left"
                  f"  ({pct:.2f}% used)  resets {entry.get('reset_at', '?')}")
    elif status:
        print(f"quota   : gateway answered HTTP {status} {quota}")

    status, models = _get_json("/v1/models")
    if status == 200 and isinstance(models, dict):
        ids = [m.get("id") for m in models.get("data", [])]
        print(f"models  : {len(ids)} available (e.g. {', '.join(map(str, ids[:4]))})")
    return 0


def cmd_key(args: argparse.Namespace) -> int:
    key = _gateway_key()
    if not key:
        print("No GATEWAY_KEY set (gateway is keyless on loopback).", file=sys.stderr)
        return 1
    print(key)
    return 0


def cmd_models(args: argparse.Namespace) -> int:
    status, models = _get_json("/v1/models")
    if status != 200:
        print(f"gateway answered HTTP {status}: {models}", file=sys.stderr)
        return status or 1
    for model in (models.get("data", []) if isinstance(models, dict) else []):
        print(model.get("id"))
    return 0


def cmd_env(args: argparse.Namespace) -> int:
    env = _gateway_env()
    print(f"export OPENAI_BASE_URL={_base_url(env)}")
    print(f"export OPENAI_API_BASE={_base_url(env)}")
    print(f"export OPENAI_API_KEY={_gateway_key()}")
    print(f"export {HERMES_KEY_ENV}={_gateway_key()}")
    return 0


# --------------------------------------------------------------------------- #
# connectors
# --------------------------------------------------------------------------- #
def _patch_yaml_base_url(config_path: pathlib.Path, base: str) -> str:
    """Point the provider's base_url at the gateway, for every helper that reads it.

    Hermes keeps the URL in two places: the top-level ``model.base_url`` that the
    runtime uses, and the ``providers.<name>.base_url`` block that setup/model
    pickers show. A wrong base_url in either sends traffic to a dead tunnel.
    """
    text = config_path.read_text()
    backup = config_path.with_suffix(f".yaml.bak-pool-{os.getpid()}")
    backup.write_text(text)

    # 1. top-level model.base_url (the one the runtime actually uses)
    edited, top = re.subn(r"(?m)^(model:\n(?:  .*\n)*?  base_url:[ \t]*)(['\"]?)[^'\"\n]+(\2)",
                          lambda m: m.group(1) + m.group(2) + base + m.group(3), text, count=1)
    # 2. providers.<name>.base_url block
    edited, block = re.subn(
        rf"(?m)^(  {HERMES_PROVIDER}:\n(?:    .*\n)*?    base_url:[ \t]*)(['\"]?)[^'\"\n]+(\2)",
        lambda m: m.group(1) + m.group(2) + base + m.group(3), edited, count=1)
    if not (top or block):
        backup.unlink(missing_ok=True)
        return "no base_url found (left untouched)"
    if edited != text:
        config_path.write_text(edited)
        return f"updated model.base_url={bool(top)}, providers.{HERMES_PROVIDER}={bool(block)}"
    backup.unlink(missing_ok=True)
    return "already pointing at the gateway"


def connect_hermes(_: str) -> int:
    key = _gateway_key()
    if not key:
        print("!! gateway.env has no GATEWAY_KEY; run `poolctl install` first", file=sys.stderr)
        return 1
    base = _base_url(_gateway_env())
    _write_env_value(HERMES_ENV, HERMES_KEY_ENV, key)
    print(f"hermes  : wrote {HERMES_KEY_ENV} to {HERMES_ENV} ({_mask(key)})")

    config_path = HOME / ".hermes" / "config.yaml"
    if config_path.exists():
        outcome = _patch_yaml_base_url(config_path, base)
        print(f"          {outcome} ({base})")
        if "updated" in outcome:
            print("          run `systemctl --user restart hermes-tunnel.service` to reload")
    print("          `hermes` reads ~/.hermes/.env directly (no restart for key changes)")
    return 0


def _store_opencode_credential(integration_id: str, key: str) -> bool:
    """Write (or refresh) an OpenCode API-key credential, the way `auth login` does.

    OpenCode keeps provider keys in the `credential` table of its SQLite store, not
    in opencode.json. Writing it here is the only deterministic, non-interactive
    path: the CLI's login form is an interactive TUI prompt.
    """
    import sqlite3

    if not OPENCODE_DB.exists():
        return False
    now = int(time.time() * 1000)
    value = json.dumps({"type": "key", "key": key})
    with sqlite3.connect(OPENCODE_DB, timeout=15) as connection:
        connection.execute(
            "INSERT INTO credential (id, integration_id, label, value, connector_id,"
            " method_id, active, time_created, time_updated)"
            " VALUES (?, ?, ?, ?, NULL, NULL, 1, ?, ?)"
            " ON CONFLICT(id) DO UPDATE SET value = excluded.value,"
            " active = 1, time_updated = excluded.time_updated",
            (f"cred_pool_{integration_id}", integration_id, integration_id, value, now, now),
        )
    return True


def _opencode_model_entry(mid: str, meta: dict | None) -> dict:
    """One opencode model entry, with limits taken from the gateway's own metadata.

    The old code hardcoded 262144 for every model, which silently understated
    any 1M-context model: OpenCode uses this number to decide when to compact,
    so a mistral-5-flash session would have been compacted at a quarter of the
    context it actually has. /v1/models proxies Mistral's live metadata, so read
    max_context_length from there and fall back only when it is missing.
    """
    context = 262144
    if isinstance(meta, dict):
        try:
            context = int(meta.get("max_context_length") or context)
        except (TypeError, ValueError):
            pass
    return {
        "modelID": mid,
        "name": f"{mid} (pool)",
        "limit": {"context": context, "output": 65536},
    }


def connect_opencode(_: str) -> int:
    env = _gateway_env()
    base = _base_url(env)
    key = _gateway_key()
    if not OPENCODE_JSON.exists():
        print(f"!! {OPENCODE_JSON} not found", file=sys.stderr)
        return 1

    raw = OPENCODE_JSON.read_text()
    config = json.loads(raw)
    status, models = _get_json("/v1/models")
    ids: list[str] = []
    metadata: dict[str, dict] = {}
    if status == 200 and isinstance(models, dict):
        for model in models.get("data", []):
            mid = model.get("id")
            if mid:
                ids.append(mid)
                metadata[mid] = model
    if not ids:
        ids = [DEFAULT_MODEL, FALLBACK_MODEL]

    config.setdefault("providers", {})[PROVIDER_ID] = {
        "name": "Mistral Vibe Pool ($150 EDU)",
        "package": "aisdk:@ai-sdk/openai-compatible",
        "settings": {"baseURL": base},
        "models": {mid: _opencode_model_entry(mid, metadata.get(mid))
                   for mid in ids},
    }

    disabled = config.get("disabled_providers")
    if isinstance(disabled, list) and PROVIDER_ID in disabled:
        disabled.remove(PROVIDER_ID)

    if key:
        backup = OPENCODE_JSON.with_suffix(f".json.bak-pool-{os.getpid()}")
        backup.write_text(raw)
        OPENCODE_JSON.write_text(json.dumps(config, indent=2) + "\n")
        print(f"opencode: provider '{PROVIDER_ID}' -> {base} with {len(ids)} models")
        print(f"          backup kept at {backup.name}")
        if _store_opencode_credential(PROVIDER_ID, key):
            print(f"          credential stored in opencode.db ({_mask(key)})")
        else:
            print("          WARN: opencode.db missing; run `opencode auth login "
                  f"{PROVIDER_ID}` and paste `poolctl key`")
    else:
        print("!! gateway.env has no GATEWAY_KEY; run `poolctl install` first", file=sys.stderr)
        return 1
    print(f"          pick it with: opencode -m {PROVIDER_ID}/{DEFAULT_MODEL}")
    return 0


CONNECTORS = {
    "hermes": connect_hermes,
    "opencode": connect_opencode,
    "openchamber": connect_opencode,  # OpenChamber reads the same opencode.json
}


def cmd_connect(args: argparse.Namespace) -> int:
    if args.client == "list":
        print("clients: " + ", ".join(CONNECTORS) + ", all")
        return 0
    targets = list(dict.fromkeys(CONNECTORS.values())) if args.client == "all" \
        else [CONNECTORS[args.client]]
    rc = 0
    for connector in targets:
        rc |= connector(args.client)
    return rc


# --------------------------------------------------------------------------- #
# argparse
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="poolctl",
        description="Manage the Mistral Vibe pool that shares the $150 EDU allowance "
                    "with other AI agents.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_install = sub.add_parser("install", help="fetch the Vibe key and start the gateway")
    p_install.add_argument("--key", help="Vibe key to write into gateway.env (else keyring/env)")
    p_install.add_argument("--force", action="store_true", help="rewrite an existing key")
    p_install.add_argument("--system", action="store_true",
                           help="install as a system service (/etc/systemd/system, root)")
    p_install.set_defaults(func=cmd_install)

    p_setup = sub.add_parser("setup", help="install, then point every client at the gateway")
    p_setup.add_argument("--key", help="Vibe key to write into gateway.env (else keyring/env)")
    p_setup.add_argument("--force", action="store_true", help="rewrite an existing key")
    p_setup.add_argument("--no-clients", action="store_true", help="install only, do not touch client configs")
    p_setup.add_argument("--system", action="store_true",
                         help="install as a system service (/etc/systemd/system, root)")
    p_setup.set_defaults(func=cmd_setup)

    p_uninstall = sub.add_parser("uninstall", help="stop and remove the gateway service")
    p_uninstall.add_argument("--purge", action="store_true",
                             help="also remove gateway.env, usage.db and pool_state.json")
    p_uninstall.add_argument("--system", action="store_true",
                             help="remove the system service instead of the user one")
    p_uninstall.set_defaults(func=cmd_uninstall)

    p_status = sub.add_parser("status", help="health, plan, budget, and endpoints")
    p_status.set_defaults(func=cmd_status)

    p_connect = sub.add_parser("connect", help="point a client at the pool")
    p_connect.add_argument("client", choices=[*CONNECTORS, "all", "list"])
    p_connect.set_defaults(func=cmd_connect)

    p_key = sub.add_parser("key", help="print the gateway API key")
    p_key.set_defaults(func=cmd_key)

    sub.add_parser("models", help="print the live model list").set_defaults(func=cmd_models)
    sub.add_parser("env", help="print OpenAI-compatible exports").set_defaults(func=cmd_env)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
