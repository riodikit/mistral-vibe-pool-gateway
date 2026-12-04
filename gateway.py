#!/usr/bin/env python3
"""Local OpenAI-compatible gateway for a Mistral Vibe subscription.

Bridges OpenAI-style /v1/chat/completions and /v1/responses clients to
Mistral's endpoint of the same name using your Vibe plan key (from
`vibe --setup` or copied into VIBE_KEY from
https://chat.mistral.ai/code/extensions), with an optional Mistral AI
Studio API key as pay-as-you-go fallback.

Key logic:
  - 429  -> retry the same key every RETRY_429_INTERVAL (10s) for
            RETRY_429_SECONDS (60s); then cooldown COOLDOWN_429 (60s) and
            the fallback key serves meanwhile
  - 401/402 -> cooldown COOLDOWN_DEAD (6h): budget spent or key revoked
  - 404  -> no cooldown, this request falls through to the fallback key
  - cooldowns persist in pool_state.json so restarts keep the state

Auth: clients send the gateway's own key from GATEWAY_KEY, or the gateway
      runs keyless on loopback.
"""
import collections
import datetime
import hashlib
import hmac
import http.client
import itertools
import json
import logging
import os
import pathlib
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERSION = "1.0.7"

# Mistral rejects a request carrying too many images (HTTP 400, code 3051), and
# the cap is per-model, not global: measured 8 for mistral-small/medium/pixtral
# and 20 for deepseek-v4-1-flash. 8 is the default because a request that fits
# the strictest model works everywhere; raising it is a per-deployment decision.
IMAGE_LIMIT = int(os.environ.get("IMAGE_LIMIT", "8"))

# A request body cap. Long agent turns with many images legitimately reach tens of
# MB, so this is generous, but unbounded reads on a loopback socket let a runaway
# client exhaust memory. Applies to both the Content-Length and chunked paths.
MAX_BODY_BYTES = int(os.environ.get("MAX_BODY_BYTES", str(64 * 1024 * 1024)))

LOG = logging.getLogger("mistral-gateway")

# Sent as metadata.client_version / agent_version. Matches the Vibe CLI release
# whose surface the attribution marker claims to belong to.
CLIENT_VERSION = os.environ.get("VIBE_CLIENT_VERSION", "3.1.5")
# Attribute requests to the Vibe CLI surface so they bill against the plan's
# Vibe budget. Set VIBE_ATTRIBUTION=0 to pass requests through unattributed.
#
# Read lazily, not at import time: gateway.env is loaded inside main(), which runs
# after this module is imported, so a module-level read would only ever see the
# process environment and silently ignore the config file.
_ATTRIBUTION_OFF = {"0", "false", "no", "off"}


def attribution_enabled() -> bool:
    return os.environ.get("VIBE_ATTRIBUTION", "1").lower() not in _ATTRIBUTION_OFF


# ---------------------------------------------------------------- request feed
# A bounded, in-memory feed of recent requests. Deliberately not persisted: this
# is for watching traffic live, and a disk-backed log would grow forever and put
# a write on the hot path of every reply. Restarting the gateway clears it.
#
# Each entry is opened when the request starts and closed when it finishes, so the
# panel can show in-flight requests rather than only completed ones. That matters
# because a slow stream looks identical to an idle gateway otherwise.
REQUEST_FEED: collections.deque = collections.deque(maxlen=200)
REQUEST_SEQ = itertools.count(1)
REQUEST_FEED_LOCK = threading.Lock()
REQUEST_T0 = time.monotonic()
# How long an unclosed entry may look "in flight" before it is presumed dead.
# Sits above any plausible upstream read timeout so a genuinely slow stream is
# never mislabelled as dropped.
REQUEST_STALE_S = 180


def request_open(method: str, path: str, model: str, stream: bool, client: str,
                 pool: str = "api", attributed: bool = False) -> dict:
    """Register an in-flight request; returns the entry the caller later closes."""
    entry = {
        "id": next(REQUEST_SEQ),
        "t": round(time.monotonic(), 3),
        "ts": time.strftime("%H:%M:%S"),
        "method": method,
        "path": path,
        "model": model or "unknown",
        "stream": bool(stream),
        "client": client,
        "pool": pool,
        "attributed": bool(attributed),
        "key": None,
        "status": "jalan",
        "attempts": 0,
        "ms": None,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "cached_tokens": 0,
        "bytes": 0,
        "tool_calls": False,
        "error": None,
    }
    with REQUEST_FEED_LOCK:
        REQUEST_FEED.append(entry)
    return entry


def request_note(entry: dict | None, **fields) -> None:
    """Attach failure information as it happens, so a stuck request says why."""
    if entry is None:
        return
    with REQUEST_FEED_LOCK:
        entry.update(fields)


def request_close(entry: dict | None, **fields) -> None:
    """Finalise one request. Latency is measured from the moment it was opened.

    t is a monotonic timestamp, so no offset arithmetic is needed; storing a
    since-boot value instead produced negative latencies and overflowed ints.
    """
    if entry is None:
        return
    with REQUEST_FEED_LOCK:
        entry.update(fields)
        entry["ms"] = int((time.monotonic() - entry["t"]) * 1000)
        if entry["status"] == "jalan":
            entry["status"] = "ok"


# Recognised client markers, checked in order. The point is to tell a coding
# agent from the panel's own test from an unknown caller without storing the
# full User-Agent, which is long, noisy, and occasionally identifies the machine.
_CLIENT_MARKERS = (
    ("opencode", "opencode"),
    ("vibe", "vibe"),
    ("claude", "claude-code"),
    ("codex", "codex"),
    ("cursor", "cursor"),
    ("continue", "continue"),
    ("zed", "zed"),
    ("python-requests", "python"),
    ("httpx", "python"),
    ("curl", "curl"),
    ("node", "node"),
    ("hermes", "hermes"),
)


def client_label(handler) -> str:
    """A short, stable label for who sent the request.

    An explicit header wins over User-Agent sniffing. Sniffing cannot separate
    two clients that share a library: Hermes and a bare script both arrive as
    `python-httpx/...`, so whichever marker is listed first claims both. The
    X-Client-Name header is self-declared and therefore unambiguous; it is
    trusted here because this gateway listens on loopback, where the caller is
    already the account owner.
    """
    declared = (handler.headers.get("X-Client-Name") or "").strip().lower()
    if declared:
        return declared[:24]
    agent = (handler.headers.get("User-Agent") or "").lower()
    for marker, label in _CLIENT_MARKERS:
        if marker in agent:
            return label
    return "lain" if agent else "?"

MISTRAL_CHAT_URL = "https://api.mistral.ai/v1/chat/completions"
MISTRAL_RESPONSES_URL = "https://api.mistral.ai/v1/responses"
MISTRAL_MODELS_URL = "https://api.mistral.ai/v1/models"
MISTRAL_WHOAMI_URL = "https://console.mistral.ai/api/vibe/whoami"
MISTRAL_SUBSCRIPTION_URL = "https://api.mistral.ai/v1/billing/subscription"
MISTRAL_BUDGET_URL = "https://api.mistral.ai/v1/billing/budget"

BASE_DIR = pathlib.Path(__file__).parent
STATE_FILE = BASE_DIR / "pool_state.json"
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "[::1]"}
RESPONSES_ROUTES = ("/v1/responses", "/v1/responses/", "/responses")
POLL_SLEEP = 0.3
REASONING_EFFORT_LEVELS = ["none", "minimal", "low", "medium", "high", "xhigh", "max"]
# Gateway-only names -> the model Mistral serves them as.
MODEL_ALIASES = {
    "mistral-large": "mistral-large-4",
    "mistral-large-latest": "mistral-large-4",
    "deepseek-v4.1-flash": "deepseek-v4-1-flash-1017",
    "deepseek-v4.1-flash-1017": "deepseek-v4-1-flash-1017",
    "deepseek-v4-1-flash": "deepseek-v4-1-flash-1017",
    "deepseek-v4-flash-1017": "deepseek-v4-1-flash-1017",
    "zai-glm-5.3": "zai-glm-5-3",
    "zai-glm-5.3-flash": "zai-glm-5-3-flash",
    "glm-5.3": "zai-glm-5-3",
    "glm-5.3-flash": "zai-glm-5-3-flash",
    "zai-glm-5.2": "zai-glm-5-2",
    "glm-5.2": "zai-glm-5-2",
}
# Rejection code -> cooldown seconds for the account that was rejected.
# Built in main() after env files load, so gateway.env overrides apply.
COOLDOWNS: dict[int, float] = {}


def build_cooldowns() -> None:
    COOLDOWNS.update({
        429: float(os.environ.get("COOLDOWN_429", "60")),
        401: float(os.environ.get("COOLDOWN_DEAD", str(6 * 3600))),
        402: float(os.environ.get("COOLDOWN_DEAD", str(6 * 3600))),
    })


# 429 retry window ("seconds") and sleep between attempts ("interval"),
# built in main() after env files load like COOLDOWNS.
RETRY_429: dict[str, float] = {}


def build_retries() -> None:
    RETRY_429.update({
        "seconds": float(os.environ.get("RETRY_429_SECONDS", "60")),
        "interval": float(os.environ.get("RETRY_429_INTERVAL", "10")),
    })


def read_env_file(path: pathlib.Path) -> dict[str, str]:
    """Minimal KEY=VALUE parser so no python-dotenv dependency is needed."""
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        values[name.strip()] = value.strip().strip("\"'")
    return values


def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except (OSError, ValueError):
        return {}


def save_state(state: dict) -> None:
    temp_path = STATE_FILE.with_suffix(f".{os.getpid()}-{threading.get_ident()}.tmp")
    temp_path.write_text(json.dumps(state))
    temp_path.replace(STATE_FILE)


@dataclass(frozen=True)
class Account:
    name: str
    key: str


def count_images(messages) -> int:
    """Count image parts across a whole conversation."""
    total = 0
    if not isinstance(messages, list):
        return total
    for message in messages:
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for part in content:
            if isinstance(part, dict) and part.get("type") == "image_url":
                total += 1
    return total


def trim_images(messages, limit: int = IMAGE_LIMIT) -> bool:
    """Drop the oldest images until the request fits Mistral's per-request cap.

    Mistral rejects the entire request with HTTP 400 when a conversation carries
    more than 20 images, so a long agent session that keeps attaching screenshots
    dies completely rather than degrading. Older images are the least useful ones
    in practice, so they are replaced with a short text marker: the surrounding
    conversation keeps its shape and the model still knows an image was there.

    Only counted and trimmed within image parts; nothing else in the payload is
    touched. Returns True when the messages list was modified.
    """
    if not isinstance(messages, list):
        return False
    total = count_images(messages)
    if total <= limit:
        return False
    drop = total - limit
    for message in messages:
        if drop <= 0:
            break
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if not isinstance(content, list):
            continue
        kept = []
        for part in content:
            if drop > 0 and isinstance(part, dict) and part.get("type") == "image_url":
                kept.append({"type": "text", "text": "[gambar lama dihapus: batas gambar per request]"})
                drop -= 1
            else:
                kept.append(part)
        message["content"] = kept
    return True


def pool_for(chat_request: dict) -> tuple[str, bool]:
    """Which budget pool this request is asking Mistral to bill.

    The pool is not guessed from the key name: `metadata.call_source` is what moves
    a request between the $150 Vibe budget and the $15 API budget, verified by A/B
    probe (attribution off moved API +0.002875% and Vibe +0.000000%, on moved the
    opposite way). So the pool follows that field, and reading it back out of the
    payload is exact — it is the same value Mistral will act on.

    Returns (pool, attributed). "diminta" semantics: this is what the gateway sent,
    and the quota delta is what confirms Mistral honoured it.
    """
    metadata = chat_request.get("metadata")
    call_source = metadata.get("call_source") if isinstance(metadata, dict) else None
    if call_source == "vibe_code":
        return "vibe", True
    if call_source:
        # Something else claimed attribution; it will land wherever Mistral routes
        # that value, which the gateway does not control.
        return "api", False
    return "api", False


def apply_attribution(chat_request: dict) -> bool:
    """Mark a request as Vibe Code so Mistral bills the plan's Vibe budget.

    Measured with tests/bill_attribution_probe.py: `metadata.call_source` is what
    moves the request from the $15 API pool to the $150 Vibe pool. The Vibe
    User-Agent, the model name and every other metadata key make no difference.
    Returns True when the payload changed.
    """
    if not attribution_enabled():
        return False
    metadata = chat_request.get("metadata")
    if not isinstance(metadata, dict):
        metadata = {}
    metadata.setdefault("call_source", "vibe_code")
    metadata.setdefault("call_type", "main_call")
    metadata.setdefault("client_name", "vibe_programmatic")
    metadata.setdefault("client_version", CLIENT_VERSION)
    metadata.setdefault("agent_version", CLIENT_VERSION)
    if chat_request.get("metadata") == metadata:
        return False
    chat_request["metadata"] = metadata
    return True


def keyring_key() -> str:
    """The key the Vibe CLI stores in the OS keyring, when there is no dotenv.

    Recent Vibe releases keep MISTRAL_API_KEY in the Secret Service / Keychain
    instead of ~/.vibe/.env, so `vibe --setup` alone leaves no file to read.
    """
    if os.environ.get("VIBE_KEYRING_LOOKUP", "1").lower() in {"0", "false", "no", "off"}:
        return ""
    for service in ("ai.mistral.vibe", "vibe"):
        for command in (
            ["secret-tool", "lookup", "service", service],
            ["/usr/bin/security", "find-generic-password", "-s", service, "-w"],
        ):
            if not shutil.which(command[0]) and not os.path.exists(command[0]):
                continue
            try:
                result = subprocess.run(
                    command, capture_output=True, text=True, timeout=5,
                    stdin=subprocess.DEVNULL,
                )
            except (OSError, subprocess.SubprocessError):
                continue
            key = result.stdout.strip()
            if result.returncode == 0 and key:
                return key
    return ""


def load_accounts(vibe_env: dict[str, str]) -> list[Account]:
    """The Vibe plan key first, the optional Studio API key as fallback."""
    vibe_key = (
        os.environ.get("VIBE_KEY")
        or vibe_env.get("MISTRAL_API_KEY")
        or keyring_key()
        or ""
    )
    studio_key = os.environ.get("STUDIO_API_KEY") or ""
    accounts = []
    if vibe_key:
        accounts.append(Account("vibe", vibe_key))
    if studio_key:
        accounts.append(Account("studio", studio_key))
    if not accounts:
        raise SystemExit(
            "no key found. Get your Vibe key one of two ways:\n"
            "  1. run `vibe --setup` (the gateway reads ~/.vibe/.env or the keyring)\n"
            "  2. copy it from https://chat.mistral.ai/code/extensions (Advanced)"
            " into gateway.env as VIBE_KEY=...\n"
            "Or set STUDIO_API_KEY for a pay-as-you-go key."
        )
    return accounts


def key_fingerprint(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:12]


class KeyPool:
    def __init__(self, accounts: list[Account]) -> None:
        self.accounts = accounts
        self.state = load_state()  # {account name: {"down_until": epoch, "key": fingerprint}}
        self.lock = threading.Lock()

    def _down_until_locked(self, account: Account) -> float:
        entry = self.state.get(account.name, {})
        if entry.get("key") != key_fingerprint(account.key):
            return 0.0  # cooldown belonged to a key that has since been replaced
        return float(entry.get("down_until") or 0)

    def down_until(self, account: Account) -> float:
        with self.lock:
            return self._down_until_locked(account)

    def mark_down(self, account: Account, reason: str, cooldown: float) -> None:
        with self.lock:
            until = time.time() + cooldown
            if self._down_until_locked(account) >= until:
                return
            self.state[account.name] = {"down_until": until, "key": key_fingerprint(account.key)}
            save_state(self.state)
        LOG.warning("account %s cooling down (%s) for %.0fs", account.name, reason, cooldown)

    def accounts_for(self) -> list[Account]:
        """Serving keys in order. The Vibe key gets all traffic so its upstream
        prompt cache stays warm; the fallback only steps in while it cools down."""
        now = time.time()
        with self.lock:
            serving = [account for account in self.accounts if now >= self._down_until_locked(account)]
        if not serving:
            return [self.accounts[0]]  # all cooling: try the first anyway
        return serving


POOL: KeyPool | None = None  # set in main()
USAGE_DB_LOCK = threading.Lock()


def usage_db() -> sqlite3.Connection:
    """One row per (day, model, account) in usage.db; updated in place."""
    connection = sqlite3.connect(BASE_DIR / "usage.db", timeout=30)
    connection.execute(
        "CREATE TABLE IF NOT EXISTS usage ("
        "day TEXT, model TEXT, account TEXT,"
        "requests INTEGER DEFAULT 0, prompt_tokens INTEGER DEFAULT 0,"
        "cached_tokens INTEGER DEFAULT 0, completion_tokens INTEGER DEFAULT 0,"
        "PRIMARY KEY (day, model, account))"
    )
    return connection


def record_usage(model: str, account: str, usage: dict) -> None:
    """Upsert one request's usage into today's row; errors never kill a reply."""
    day = time.strftime("%Y-%m-%d")
    prompt = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
    details = usage.get("prompt_tokens_details") or usage.get("input_tokens_details") or {}
    cached = int(details.get("cached_tokens") or 0) if isinstance(details, dict) else 0
    completion = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
    with USAGE_DB_LOCK:
        try:
            with usage_db() as connection:
                connection.execute(
                    "UPDATE usage SET requests = requests + 1,"
                    " prompt_tokens = prompt_tokens + ?,"
                    " cached_tokens = cached_tokens + ?,"
                    " completion_tokens = completion_tokens + ?"
                    " WHERE day = ? AND model = ? AND account = ?",
                    (prompt, cached, completion, day, model, account),
                )
                if connection.total_changes == 0:
                    connection.execute(
                        "INSERT INTO usage (day, model, account, requests,"
                        " prompt_tokens, cached_tokens, completion_tokens)"
                        " VALUES (?, ?, ?, 1, ?, ?, ?)",
                        (day, model, account, prompt, cached, completion),
                    )
        except sqlite3.Error as error:
            LOG.warning("usage write failed: %s", error)


def upstream_request(url: str, key: str, body: bytes | None, method: str = "POST"):
    request = urllib.request.Request(
        url,
        data=body,
        method=method,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    return urllib.request.urlopen(request, timeout=600)


def read_quota(key: str) -> dict:
    """The plan and the monthly allowances the key's organization has used."""
    with upstream_request(MISTRAL_SUBSCRIPTION_URL, key, None, method="GET") as response:
        subscription = json.loads(response.read())
    with upstream_request(MISTRAL_BUDGET_URL, key, None, method="GET") as response:
        budget = json.loads(response.read())
    return {"subscription": subscription, "budget": budget}


def upstream_request_with_retry(
    url: str, key: str, name: str, body: bytes | None, method: str = "POST"
):
    """Like upstream_request, but a 429 retries the same key within the window."""
    deadline = time.time() + RETRY_429["seconds"]
    while True:
        try:
            return upstream_request(url, key, body, method)
        except urllib.error.HTTPError as error:
            if error.code != 429:
                raise
            remaining = deadline - time.time()
            if remaining <= 0:
                raise  # window spent
            try:
                detail = error.read()
            except OSError:
                detail = b""
            error.close()
            LOG.info("key=%s rejected: %s %s", name, error.code, detail[:200])
            time.sleep(min(RETRY_429["interval"], remaining))


def read_ratelimit_headers(response) -> dict:
    return {
        name.lower(): value
        for name, value in response.headers.items()
        if name.lower().startswith("x-ratelimit")
    }


def normalize_content_chunks(content):
    """Flatten Mistral GLM content chunks (thinking/text lists) to OpenAI shape.

    GLM replies put message.content as a list of typed parts; many clients
    do string ops on it and crash. Returns (plain_text, reasoning_text).
    """
    if not isinstance(content, list):
        return content, None
    text_parts, thinking_parts = [], []
    for part in content:
        if not isinstance(part, dict):
            continue
        if part.get("type") == "thinking":
            for item in part.get("thinking", []):
                if isinstance(item, dict):
                    thinking_parts.append(item.get("text", ""))
        elif part.get("type") == "text":
            if isinstance(part.get("text"), str):
                text_parts.append(part["text"])
            else:
                for item in part.get("text", []):
                    if isinstance(item, dict):
                        text_parts.append(item.get("text", ""))
    return "".join(text_parts), ("".join(thinking_parts) or None)


def normalize_stream_event(event: bytes, saw_tool_call: bool = False) -> tuple[bytes, bool]:
    """Rewrite one SSE event: GLM chunk-lists become plain fields, and a
    terminal "stop" after tool-call deltas becomes "tool_calls".

    Returns (event_bytes, saw_tool_call); the flag persists across events so
    the finish_reason translation can apply at the stream's last chunk.
    """
    if not event.startswith(b"data: "):
        return event, saw_tool_call
    # The caller passes whole events including the blank separator line;
    # split it off before parsing so the rewritten event keeps its framing.
    data_line, separator, tail = event.partition(b"\n\n")
    if not separator:
        data_line = data_line.rstrip(b"\n")
        tail = b"\n" if event.endswith(b"\n") else b""
    try:
        parsed = json.loads(data_line[6:])
    except ValueError:
        return event, saw_tool_call
    for choice in parsed.get("choices", []):
        delta = choice.get("delta")
        if not isinstance(delta, dict):
            continue
        content = delta.get("content")
        if isinstance(content, list):
            text, reasoning = normalize_content_chunks(content)
            delta["content"] = text
            if reasoning:
                delta["reasoning_content"] = reasoning
        if delta.get("tool_calls"):
            saw_tool_call = True
        if saw_tool_call and choice.get("finish_reason") == "stop":
            choice["finish_reason"] = "tool_calls"
    return b"data: " + json.dumps(parsed).encode() + separator + tail, saw_tool_call


def keep_chat_models(models: dict) -> dict:
    """Leave out the models that cannot chat, such as embedding, OCR and speech models."""
    models["data"] = [
        model
        for model in models.get("data", [])
        if model.get("capabilities", {}).get("completion_chat", True)
    ]
    return models


def add_alias_models(models: dict) -> dict:
    """List each gateway alias as a model of its own, replacing any upstream entry of that name."""
    upstream_models = {model["id"]: model for model in models.get("data", [])}
    listed = [model for model in models.get("data", []) if model["id"] not in MODEL_ALIASES]
    for alias, model_id in MODEL_ALIASES.items():
        if model_id in upstream_models:
            listed.append({**upstream_models[model_id], "id": alias})
    models["data"] = listed
    return models


def parse_event(event: bytes) -> dict | None:
    try:
        parsed = json.loads(event.partition(b"data:")[2])  # Responses events start with an event: line
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def is_cut_event(event: bytes) -> bool:
    """A cut stream leaves a trailing event whose data line no longer parses."""
    if b"\r\n\r\n" in event:
        return False  # CRLF framing never splits above, so this holds whole events
    data_line = next((line for line in event.splitlines() if line.startswith(b"data:")), None)
    if data_line is None:
        return False
    payload = data_line[5:].strip()
    return payload != b"[DONE]" and parse_event(b"data: " + payload) is None


def normalize_completion(payload: bytes) -> bytes:
    """Rewrite one non-streaming completion to plain OpenAI message shape."""
    try:
        parsed = json.loads(payload)
    except ValueError:
        return payload
    for choice in parsed.get("choices", []):
        message = choice.get("message")
        if not isinstance(message, dict):
            continue
        if isinstance(message.get("content"), list):
            text, reasoning = normalize_content_chunks(message["content"])
            message["content"] = text
            if reasoning:
                message["reasoning_content"] = reasoning
        if message.get("tool_calls") and choice.get("finish_reason") == "stop":
            choice["finish_reason"] = "tool_calls"
    return json.dumps(parsed).encode()


def snap_reasoning_effort(body: bytes, detail: bytes) -> bytes | None:
    """Swap a rejected reasoning_effort for the nearest allowed level, or drop it if the model has none."""
    error_text = detail.decode(errors="replace")
    if "reasoning_effort" not in error_text:
        return None
    chat_request = json.loads(body)
    # Responses requests nest the level as reasoning.effort.
    reasoning = chat_request.get("reasoning")
    effort_owner, effort_key = (reasoning, "effort") if isinstance(reasoning, dict) else (chat_request, "reasoning_effort")
    requested = effort_owner.get(effort_key)
    if "reasoning_effort is not enabled" in error_text and requested is not None:
        LOG.info("reasoning_effort %s unsupported, retrying without it", requested)
        del effort_owner[effort_key]
        return json.dumps(chat_request).encode()
    if "is not supported" not in error_text:
        return None
    listed = error_text.split("is not supported", 1)[1]
    supported = [level for level in REASONING_EFFORT_LEVELS if f"'{level}'" in listed]
    if requested not in REASONING_EFFORT_LEVELS or requested in supported or not supported:
        return None
    rank = REASONING_EFFORT_LEVELS.index(requested)
    # On a tie, low and below lean toward less reasoning, medium and above toward more.
    candidates = supported if requested in ("none", "minimal", "low") else reversed(supported)
    closest = min(candidates, key=lambda level: abs(REASONING_EFFORT_LEVELS.index(level) - rank))
    LOG.info("reasoning_effort %s unsupported, retrying as %s", requested, closest)
    effort_owner[effort_key] = closest
    return json.dumps(chat_request).encode()


# --- HTTP shaping ----------------------------------------------------------
# A native provider sends SSE with chunked framing and keeps the connection open.
# The gateway used to mark the end of a stream by closing the socket, which works
# for a bare client but breaks in front of any buffering proxy (nginx and Cloudflare
# hold non-chunked responses) and forces a fresh TCP connection for every turn of an
# agent loop.

CORS_ORIGINS = tuple(
    origin.strip()
    for origin in os.environ.get("CORS_ORIGINS", "").split(",")
    if origin.strip()
)


def loopback_origin(origin: str) -> bool:
    if not origin.startswith(("http://", "https://")):
        return False
    host = origin.split("://", 1)[1].split("/", 1)[0]
    if ":" in host and not host.endswith("]"):
        host = host.rsplit(":", 1)[0]
    return host in LOOPBACK_HOSTS


def cors_headers(origin: str | None) -> dict:
    """Answer a browser origin only if it is loopback or explicitly listed.

    A wildcard would let any page open in the user's browser drive this gateway
    with their quota, so the default stays loopback-only and CORS_ORIGINS opts in
    to more.
    """
    if not origin:
        return {}
    if origin in CORS_ORIGINS or loopback_origin(origin):
        return {
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Headers": "Authorization, Content-Type",
            "Access-Control-Allow-Methods": "POST, GET, OPTIONS",
            "Vary": "Origin",
        }
    return {}


def is_responses_path(path: str) -> bool:
    return path.partition("?")[0] in RESPONSES_ROUTES


def sse_chunk(payload: bytes) -> bytes:
    """Frame one SSE payload as an HTTP chunk."""
    return b"%x\r\n%s\r\n" % (len(payload), payload)


def finalize_usage_chunk(event: bytes) -> bytes:
    """Give a usage-only chunk the placeholder choice that clients expect.

    With stream_options.include_usage the last chunk carries the totals with
    `"choices": []`. OpenAI sends one empty-delta choice there instead, and clients
    that read choices[0] unconditionally either throw or report zero tokens for a
    response that did generate text.
    """
    if not event.startswith(b"data: "):
        return event
    data_line, separator, tail = event.partition(b"\n\n")
    if not separator:
        data_line = data_line.rstrip(b"\n")
        tail = b"\n" if event.endswith(b"\n") else b""
    body = data_line[6:].strip()
    if not body or body == b"[DONE]":
        return event
    try:
        parsed = json.loads(body)
    except ValueError:
        return event
    if not isinstance(parsed, dict) or "usage" not in parsed:
        return event
    if parsed.get("choices"):  # already carries a delta or a finish_reason
        return event
    parsed["choices"] = [{
        "index": 0,
        "delta": {},
        "logprobs": None,
        "finish_reason": None,
    }]
    return b"data: " + json.dumps(parsed).encode() + separator + tail


def upstream_error_message(code: int, detail: bytes, model: str | None = None) -> str:
    """Readable text for an error the provider wrapped inside a JSON envelope.

    The gateway used to forward the raw upstream body as `message`, so a client saw
    a JSON document where a sentence belongs; clients that print error.message then
    showed something like {\"object\":\"error\",\"message\":\"...\"} to the user.
    """
    text = detail.decode(errors="replace").strip()
    try:
        parsed = json.loads(text)
    except ValueError:
        return text[:500] or f"HTTP {code}"
    if isinstance(parsed, dict):
        inner = parsed.get("error")
        if isinstance(inner, dict):
            text = str(inner.get("message") or "").strip() or text
        elif isinstance(inner, str) and inner.strip():
            text = inner.strip()
        elif parsed.get("message"):
            text = str(parsed["message"]).strip()
    if code == 404 and model and "model" in text.lower():
        return f"model '{model}' tidak tersedia untuk key ini: {text}"[:500]
    return text[:500]


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    # Every request that reaches the proxy carries its feed entry here, so the
    # proxy code can close it without threading an argument through six layers.
    # None means "not a proxied request" (a 401, a bad body, a route miss).
    _feed: dict | None = None
    _request_model: str | None = None

    def log_message(self, fmt, *args):  # route stdlib noise through logging
        LOG.debug(fmt, *args)

    # --- helpers -------------------------------------------------------
    def _reply(self, code: int, payload, headers: dict | None = None):
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        if code >= 400:
            self.send_header("Connection", "close")  # request body may be unread
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        for name, value in cors_headers(self.headers.get("Origin")).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def _authorized(self) -> bool:
        expected = os.environ.get("GATEWAY_KEY", "")
        if not expected:
            return True  # keyless on loopback
        auth = self.headers.get("Authorization", "")
        return hmac.compare_digest(auth.removeprefix("Bearer "), expected)

    def _host_allowed(self) -> bool:
        """Keyless mode only answers loopback hostnames, which blocks DNS rebinding."""
        if os.environ.get("GATEWAY_KEY"):
            return True
        host = self.headers.get("Host", "")
        if not host.endswith("]") and ":" in host:
            host = host.rpartition(":")[0]  # strip the port
        if host in LOOPBACK_HOSTS:
            return True
        LOG.warning("rejected Host %r: set GATEWAY_KEY to allow other hostnames", host)
        return False

    def _proxy_body(self, body: bytes, stream: bool) -> None:
        """Try accounts in pool order; stream the winning response downstream."""
        last_error = None
        feed = self._feed
        # A request id the caller can quote back, like a native provider's. The feed
        # id is already unique per request, so it doubles as the traceable handle.
        request_id = f"gw-{feed['id']}" if feed and feed.get("id") else f"gw-{uuid.uuid4().hex[:12]}"
        url = MISTRAL_RESPONSES_URL if self.path in RESPONSES_ROUTES else MISTRAL_CHAT_URL
        for account in POOL.accounts_for():
            if feed is not None:
                feed["attempts"] = feed.get("attempts", 0) + 1
            try:
                upstream = upstream_request_with_retry(
                    url, account.key, account.name, body
                )
            except urllib.error.HTTPError as error:
                try:
                    detail = error.read()
                except OSError:
                    detail = b""
                error.close()
                last_error = (error.code, detail)
                LOG.info("key=%s rejected: %s %s", account.name, error.code, detail[:200])
                if error.code in (400, 422):
                    snapped_body = snap_reasoning_effort(body, detail)
                    if snapped_body:
                        return self._proxy_body(snapped_body, stream)
                    break
                if error.code in COOLDOWNS:
                    POOL.mark_down(account, f"HTTP {error.code}", COOLDOWNS[error.code])
                continue
            except OSError as error:
                LOG.warning("key=%s network error: %s", account.name, error)
                last_error = (502, str(error).encode())
                continue

            if not stream:
                # Read the full payload first: headers stay unsent, so a mid-read
                # upstream failure can still fall through to the next account.
                try:
                    payload = normalize_completion(upstream.read())
                except (OSError, http.client.HTTPException) as error:
                    LOG.warning("key=%s died mid-read: %s", account.name, error)
                    last_error = (502, str(error).encode())
                    continue
                finally:
                    upstream.close()
                completion = parse_event(b"data: " + payload) or {}
                usage = completion.get("usage") or {}
                record_usage(completion.get("model") or self._request_model, account.name, usage)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("X-Pool-Key", account.name)
                self.send_header("X-Request-Id", request_id)
                for name, value in cors_headers(self.headers.get("Origin")).items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(payload)
                LOG.info("served by key=%s", account.name)
                request_close(
                    self._feed,
                    key=account.name,
                    status="ok",
                    bytes=len(payload),
                    prompt_tokens=int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0),
                    completion_tokens=int(usage.get("completion_tokens") or usage.get("output_tokens") or 0),
                    cached_tokens=int(((usage.get("prompt_tokens_details") or {}).get("cached_tokens")) or 0),
                )
                return

            sent = 0
            last_write = 0.0
            usage_emitted = False
            # Declared before the try: the client-hangup branch below reads these, and
            # it can fire before the first upstream event ever arrives.
            pending = b""
            saw_tool_call = False
            stream_usage = None
            stream_model = None
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                # Chunked framing is what makes this behave like a native provider:
                # the end of the stream is marked by a zero-length chunk instead of
                # a socket close, so the connection survives between turns and any
                # proxy in front can pass events through as they arrive.
                self.send_header("Transfer-Encoding", "chunked")
                self.send_header("X-Accel-Buffering", "no")
                self.send_header("X-Request-Id", request_id)
                for name, value in read_ratelimit_headers(upstream).items():
                    self.send_header(f"X-Pool-{name}", f"{account.name}: {value}")
                self.send_header("X-Pool-Key", account.name)
                for name, value in cors_headers(self.headers.get("Origin")).items():
                    self.send_header(name, value)
                self.end_headers()

                def emit(event: bytes) -> None:
                    """Write one SSE event as an HTTP chunk and make it visible now."""
                    nonlocal sent, last_write, usage_emitted
                    event = finalize_usage_chunk(event)
                    self.wfile.write(sse_chunk(event))
                    self.wfile.flush()
                    sent += len(event)
                    last_write = time.monotonic()
                    if b'"usage"' in event:
                        usage_emitted = True

                pending = b""
                saw_tool_call = False
                stream_usage = None
                stream_model = None
                while True:
                    chunk = upstream.read1(8192)  # read() would hold events until 8 KB arrive
                    if not chunk:
                        break
                    pending += chunk
                    # SSE events end with a blank line; only complete lines
                    # are rewritten so a split JSON payload is never mangled.
                    while b"\n\n" in pending:
                        raw_event, pending = pending.split(b"\n\n", 1)
                        event, saw_tool_call = normalize_stream_event(raw_event + b"\n\n", saw_tool_call)
                        emit(event)
                        event_json = parse_event(event) or {}
                        event_json = event_json.get("response") or event_json
                        stream_model = event_json.get("model") or stream_model
                        stream_usage = event_json.get("usage") or stream_usage
                if pending and is_cut_event(pending):
                    LOG.warning("stream cut mid-event: key=%s dropped=%dB", account.name, len(pending))
                    pending = b""
                if pending:
                    tail_event, saw_tool_call = normalize_stream_event(pending, saw_tool_call)
                    emit(tail_event)
                    event_json = parse_event(tail_event) or {}
                    event_json = event_json.get("response") or event_json
                    stream_model = event_json.get("model") or stream_model
                    stream_usage = event_json.get("usage") or stream_usage

                # A client that dropped its socket leaves a half-finished turn on
                # the record unless it is closed here. This used to show up as a row
                # labelled jalan forever, or as a silent hole in the feed.
                if not usage_emitted:
                    LOG.info("stream ended without usage: key=%s", account.name)
                self.wfile.write(b"0\r\n\r\n")  # terminate the chunked body
                self.wfile.flush()
                LOG.info("stream complete: key=%s forwarded=%dB tool_calls=%s", account.name, sent, saw_tool_call)
                if stream_usage:
                    record_usage(stream_model or self._request_model, account.name, stream_usage)
                request_close(
                    self._feed,
                    key=account.name,
                    status="ok",
                    bytes=sent,
                    tool_calls=saw_tool_call,
                    prompt_tokens=int((stream_usage or {}).get("prompt_tokens") or 0),
                    completion_tokens=int((stream_usage or {}).get("completion_tokens") or 0),
                    cached_tokens=int((((stream_usage or {}).get("prompt_tokens_details") or {}).get("cached_tokens")) or 0),
                )
            except (BrokenPipeError, ConnectionResetError) as error:
                # The caller hung up. That is not an upstream fault, so it must not be
                # reported as one: it is its own status, and the quota already spent
                # on the tokens consumed so far is still recorded.
                LOG.info("client hung up: key=%s forwarded=%dB", account.name, sent)
                if stream_usage:
                    record_usage(stream_model or self._request_model, account.name, stream_usage)
                request_close(
                    self._feed, key=account.name, status="putus", bytes=sent, error="klien berhenti",
                    prompt_tokens=int((stream_usage or {}).get("prompt_tokens") or 0),
                    completion_tokens=int((stream_usage or {}).get("completion_tokens") or 0),
                )
            except (OSError, http.client.HTTPException) as error:
                LOG.warning("stream cut: key=%s forwarded=%dB error=%s", account.name, sent, error)
                request_close(self._feed, key=account.name, status="putus", bytes=sent, error=str(error))
            finally:
                upstream.close()
            return

        code, detail = last_error if last_error else (500, b"no keys available")
        message = upstream_error_message(code, detail, feed.get("model") if feed else None)
        request_close(self._feed, status="gagal", error=f"HTTP {code}: {message[:160]}")
        self._reply(code, {"error": {"message": message, "type": "upstream_error", "code": code}})

    # --- routes --------------------------------------------------------
    def do_OPTIONS(self):
        """Answer the CORS preflight a browser sends before a JSON POST.

        Without this, a page-based client cannot call the gateway at all: the
        preflight fails and the real request is never sent.
        """
        allowed = cors_headers(self.headers.get("Origin"))
        if not allowed:
            return self._reply(403, {"error": {"message": "origin not allowed"}})
        self.send_response(204)
        for name, value in allowed.items():
            self.send_header(name, value)
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        if not self._host_allowed():
            return self._reply(403, {"error": {"message": "forbidden host"}})
        route, _, query = self.path.partition("?")
        if route == "/health":
            if os.environ.get("GATEWAY_KEY") and not self._authorized():
                return self._reply(200, {"ok": True})
            return self._reply(200, {
                "ok": True,
                "version": VERSION,
                "accounts": len(POOL.accounts),
                "serving": len(POOL.accounts_for()),
            })
        if not self._authorized():
            return self._reply(401, {"error": {"message": "unauthorized"}})
        if route in ("/v1/models", "/models"):
            for account in POOL.accounts_for():
                try:
                    upstream = upstream_request_with_retry(
                        MISTRAL_MODELS_URL, account.key, account.name, None, method="GET"
                    )
                except urllib.error.HTTPError as error:
                    error.close()
                    LOG.info("models via key=%s failed: %s", account.name, error)
                    if error.code in COOLDOWNS:
                        POOL.mark_down(account, f"HTTP {error.code}", COOLDOWNS[error.code])
                    continue
                except OSError as error:
                    LOG.info("models via key=%s failed: %s", account.name, error)
                    continue
                try:
                    models = json.loads(upstream.read())
                except (OSError, http.client.HTTPException, ValueError) as error:
                    LOG.info("models read via key=%s failed: %s", account.name, error)
                    continue
                finally:
                    upstream.close()
                return self._reply(200, add_alias_models(keep_chat_models(models)))
            return self._reply(502, {"error": {"message": "all keys failed"}})
        if route == "/pool/status":
            now = time.time()
            accounts = []
            for account in POOL.accounts:
                down_until = POOL.down_until(account)
                accounts.append({
                    "name": account.name,
                    "cooling": now < down_until,
                    "down_remaining_s": max(0, int(down_until - now)),
                })
            return self._reply(200, {
                "accounts": accounts,
                "serving": [account.name for account in POOL.accounts_for()],
            })
        if route == "/requests":
            # Live feed of recent requests. Bounded to 200 entries in memory, so
            # this is a window on current traffic, not a historical log.
            params = urllib.parse.parse_qs(query)
            try:
                limit = max(1, min(200, int(params.get("limit", ["80"])[0])))
            except (ValueError, IndexError):
                limit = 80
            now = time.monotonic()
            with REQUEST_FEED_LOCK:
                entries = [dict(entry) for entry in list(REQUEST_FEED)[-limit:]][::-1]

            # A request whose client vanished mid-stream never reaches the close
            # path, so an entry can sit at "jalan" forever. Anything still open
            # after the read timeout is dead, not running.
            for entry in entries:
                if entry["status"] == "jalan" and now - entry["t"] > REQUEST_STALE_S:
                    entry["status"] = "putus"
                    entry["error"] = entry["error"] or "klien berhenti"

            for entry in entries:
                entry["age_ms"] = int((now - entry["t"]) * 1000)
                entry["t"] = round(entry["t"] - REQUEST_T0, 3)

            flying = [e for e in entries if e["status"] == "jalan"]
            done = [e for e in entries if e["status"] != "jalan"]
            recent_ms = [e["ms"] for e in done if e["ms"] is not None]
            last_min = [e for e in done if e["t"] >= (now - REQUEST_T0) - 60]

            # Split by pool, because the whole point of the gateway is that these
            # two budgets are not interchangeable: $150 against $15. A single
            # total would hide which one is being spent.
            by_pool = {}
            for e in entries:
                bucket = by_pool.setdefault(e.get("pool", "api"),
                                            {"requests": 0, "tokens_in": 0, "tokens_out": 0})
                bucket["requests"] += 1
                bucket["tokens_in"] += e.get("prompt_tokens") or 0
                bucket["tokens_out"] += e.get("completion_tokens") or 0
            # Money is not in this feed on purpose: the gateway has no per-token
            # price, only a quota percentage. Tokens here are what Mistral
            # reported, and cost stays the panel's differencing problem.
            return self._reply(200, {
                "now": round(now, 3),
                "uptime_s": int(now),
                "total_tracked": len(REQUEST_FEED),
                "requests": entries,
                "inflight": len(flying),
                "summary": {
                    "last_60s": len(last_min),
                    "ok": sum(1 for e in done if e["status"] == "ok"),
                    "failed": sum(1 for e in done if e["status"] in ("gagal", "putus")),
                    "p50_ms": sorted(recent_ms)[len(recent_ms) // 2] if recent_ms else None,
                    "tokens_in": sum(e["prompt_tokens"] for e in done),
                    "tokens_out": sum(e["completion_tokens"] for e in done),
                    "by_pool": by_pool,
                },
            })
        if route == "/quota":
            account = POOL.accounts[0]
            try:
                quota = read_quota(account.key)
            except urllib.error.HTTPError as error:
                error.close()
                return self._reply(502, {"error": {"message": f"Mistral billing answered HTTP {error.code}"}})
            except (OSError, ValueError) as error:
                return self._reply(502, {"error": {"message": f"Mistral billing: {error}"}})
            return self._reply(200, {"key": account.name, **quota})
        if route == "/usage":
            # Optional ?days=N limits the window; default is everything logged.
            params = urllib.parse.parse_qs(query)
            try:
                window_days = int(params["days"][0]) if "days" in params else 3650
                since = (datetime.date.today() - datetime.timedelta(days=window_days)).isoformat()
            except (ValueError, OverflowError):
                since = "0000-01-01"
            try:
                with USAGE_DB_LOCK:
                    with usage_db() as connection:
                        rows = connection.execute(
                            "SELECT day, model, account, requests, prompt_tokens,"
                            " cached_tokens, completion_tokens FROM usage"
                            " WHERE day >= ? ORDER BY day DESC, model, account",
                            (since,),
                        ).fetchall()
            except sqlite3.Error as error:
                return self._reply(500, {"error": {"message": f"usage db: {error}"}})
            columns = ("day", "model", "account", "requests", "prompt_tokens", "cached_tokens", "completion_tokens")
            return self._reply(200, {"usage": [dict(zip(columns, row)) for row in rows]})
        return self._reply(404, {"error": {"message": f"unknown route {self.path}"}})

    def do_POST(self):
        if not self._host_allowed():
            return self._reply(403, {"error": {"message": "forbidden host"}})
        if not self._authorized():
            return self._reply(401, {"error": {"message": "unauthorized"}})
        if self.path not in ("/v1/chat/completions", "/v1/chat/completions/", "/chat/completions") + RESPONSES_ROUTES:
            return self._reply(404, {"error": {"message": f"unknown route {self.path}"}})
        if "chunked" in self.headers.get("Transfer-Encoding", "").lower():
            # Some HTTP clients send the request body chunked rather than with a
            # length. A native provider accepts that, so this reads it instead of
            # answering 411 and forcing the caller to reshape its request.
            try:
                body = self._read_chunked_body()
            except (ValueError, OSError) as error:
                return self._reply(400, {"error": {"message": f"bad chunked body: {error}"}})
            chat_request = None
            try:
                chat_request = json.loads(body)
            except ValueError:
                chat_request = None
            if not isinstance(chat_request, dict):
                return self._reply(400, {"error": {"message": "invalid JSON body"}})
            return self._dispatch_chat(chat_request, body)
        # A charset suffix is legal on JSON and clients send it; matching the bare
        # MIME type with get_content_type() accepts both.
        if self.headers.get_content_type() != "application/json":
            return self._reply(415, {"error": {"message": "Content-Type must be application/json"}})
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0:
            return self._reply(400, {"error": {"message": "invalid Content-Length"}})
        if length > MAX_BODY_BYTES:
            return self._reply(413, {"error": {"message": f"body exceeds {MAX_BODY_BYTES} bytes"}})
        body = self.rfile.read(length)
        try:
            chat_request = json.loads(body)
        except ValueError:
            chat_request = None
        if not isinstance(chat_request, dict):
            return self._reply(400, {"error": {"message": "invalid JSON body"}})
        return self._dispatch_chat(chat_request, body)

    def _read_chunked_body(self) -> bytes:
        """Read a chunked request body into one buffer.

        Bounded by MAX_BODY_BYTES for the same reason the Content-Length path is:
        an unauthenticated loopback caller must not be able to make the gateway
        allocate without limit.
        """
        chunks = []
        total = 0
        while True:
            size_line = self.rfile.readline(65536).strip()
            if not size_line:
                raise ValueError("missing chunk size")
            size_text = size_line.split(b";", 1)[0]
            try:
                size = int(size_text, 16)
            except ValueError:
                raise ValueError(f"invalid chunk size {size_text[:16]!r}")
            if size == 0:
                # Trailer section, terminated by a blank line.
                while True:
                    trailer = self.rfile.readline(65536)
                    if trailer in (b"\r\n", b"\n", b""):
                        break
                break
            total += size
            if total > MAX_BODY_BYTES:
                raise ValueError("body too large")
            data = self.rfile.read(size)
            if len(data) != size:
                raise ValueError("short chunk")
            chunks.append(data)
            self.rfile.read(2)  # CRLF after each chunk
        return b"".join(chunks)

    def _dispatch_chat(self, chat_request: dict, body: bytes):
        # Set before any branch: the responses path returns early, and the chunked
        # body path re-enters here, so leaving this at the bottom recorded the
        # previous request's model against the current one.
        self._request_model = chat_request.get("model") or "unknown"
        aliased_model = MODEL_ALIASES.get(str(chat_request.get("model")))
        if aliased_model:
            chat_request["model"] = aliased_model
            body = json.dumps(chat_request).encode()
        # Mistral stores nothing: chat answers the field with 422, responses answers true with 400.
        if "store" in chat_request:
            del chat_request["store"]
            body = json.dumps(chat_request).encode()
        # Attributes the request to the Vibe CLI surface, so Mistral bills it to
        # the plan's Vibe budget instead of the per-account API budget.
        if apply_attribution(chat_request):
            body = json.dumps(chat_request).encode()
        stream = bool(chat_request.get("stream"))
        pool, attributed = pool_for(chat_request)
        # Registered here, not inside the proxy: a request that never reaches an
        # upstream account (rejected, malformed) still deserves to appear, and its
        # absence would otherwise look like the gateway dropped the traffic.
        self._feed = request_open(
            "POST",
            self.path,
            str(chat_request.get("model") or "unknown"),
            stream,
            client_label(self),
            pool,
            attributed,
        )
        if self.path in RESPONSES_ROUTES:
            # /v1/responses carries its conversation in "input" with a different
            # part shape, so the chat trimmer does not apply. Left untouched on
            # purpose rather than half-handled: an untrimmed request fails
            # loudly upstream, while a wrong trim would silently corrupt payloads.
            self._request_model = chat_request.get("model") or "unknown"
            return self._proxy_body(body, stream)
        changed = False
        if stream and "stream_options" not in chat_request:
            # Without include_usage the final usage chunk never arrives, and
            # clients that bill tokens show zero for every response.
            chat_request["stream_options"] = {"include_usage": True}
            changed = True
        # Mistral answers these OpenAI fields with 422.
        if "max_completion_tokens" in chat_request:
            max_completion_tokens = chat_request.pop("max_completion_tokens")
            if max_completion_tokens is not None:
                chat_request["max_tokens"] = max_completion_tokens
            changed = True
        if "seed" in chat_request:
            chat_request["random_seed"] = chat_request.pop("seed")
            changed = True
        if "user" in chat_request:
            del chat_request["user"]
            changed = True
        if "max_tokens" not in chat_request:
            # Mistral caps GLM completions at 4096 tokens when max_tokens is
            # absent; thinking alone eats that, so long-composition turns end
            # mid-reasoning with no visible text. GLM can think past 32768
            # too, so it gets its full 128K output limit.
            chat_request["max_tokens"] = 131072 if "glm" in str(chat_request.get("model")) else 32768
            changed = True
        messages = chat_request.get("messages")
        # Mistral 400s the whole request above 20 images, which silently breaks a
        # long agent session that keeps attaching screenshots. Trim here so the
        # turn still completes; the tooltip in the feed says how many were dropped.
        if trim_images(messages, IMAGE_LIMIT):
            changed = True
            if self._feed is not None:
                self._feed["images_trimmed"] = count_images(messages)
        if isinstance(messages, list):
            for message in messages:
                # Replies carry these fields, and Mistral 422s when a client sends a reply back as it came.
                for field in ("reasoning_content", "index"):
                    if isinstance(message, dict) and field in message:
                        del message[field]
                        changed = True
        if (
            "reasoning_effort" not in chat_request
            and "glm" in str(chat_request.get("model"))
            and chat_request.get("tools")
            and isinstance(messages, list)
            and messages
            and isinstance(messages[-1], dict)
            and messages[-1].get("role") == "tool"
        ):
            # GLM sometimes terminates tool-result composition turns with zero
            # visible text ("stop", completion_tokens 0) after a long reasoning
            # phase. Raising the effort to high counterintuitively avoids the
            # premature stop: the model finishes deliberating and composes.
            chat_request["reasoning_effort"] = "high"
            changed = True
        if changed:
            body = json.dumps(chat_request).encode()
        self._proxy_body(body, stream)


def main() -> int:
    os.environ.update(read_env_file(BASE_DIR / "gateway.env"))
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(message)s",
    )
    vibe_env = read_env_file(pathlib.Path(
        os.environ.get("VIBE_ENV_FILE", str(pathlib.Path.home() / ".vibe/.env"))))
    build_cooldowns()
    build_retries()

    global POOL
    POOL = KeyPool(load_accounts(vibe_env))
    for account in POOL.accounts:
        if account.name != "vibe":
            continue
        try:
            with upstream_request(MISTRAL_WHOAMI_URL, account.key, None, method="GET") as response:
                whoami = json.loads(response.read())
            LOG.info("vibe plan: %s (%s)", whoami.get("plan_name"), whoami.get("plan_type"))
        except (urllib.error.HTTPError, OSError, ValueError) as error:
            LOG.warning("vibe whoami failed (continuing anyway): %s", error)
        try:
            vibe_budget = read_quota(account.key)["budget"].get("vibe_budget") or {}
            LOG.info("vibe allowance: %.0f%% used, resets %s",
                     vibe_budget.get("usage_percentage", 0), vibe_budget.get("reset_at"))
        except (urllib.error.HTTPError, OSError, ValueError, AttributeError) as error:
            LOG.warning("vibe quota read failed (continuing anyway): %s", error)

    port = int(os.environ.get("PORT", "8788"))
    bind_address = os.environ.get("BIND", "127.0.0.1")
    server = ThreadingHTTPServer((bind_address, port), Handler)
    LOG.info("mistral gateway %s on %s:%d (keys: %s)", VERSION, bind_address, port,
             ", ".join(account.name for account in POOL.accounts))

    def shutdown(signum, frame):
        LOG.info("signal %s, shutting down", signum)
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    server.serve_forever(poll_interval=POLL_SLEEP)
    return 0


if __name__ == "__main__":
    sys.exit(main())
