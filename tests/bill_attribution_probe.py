#!/usr/bin/env python3
"""Controlled bill-attribution probe: which request shape bills the Vibe budget?

Sends identical prompts with different headers/metadata and reports how the
Vibe ($150) and API ($15) monthly counters move. Read the README section
"Which budget does a request hit?" before trusting a single run: the billing
counters are updated asynchronously and lag a request by a few seconds.
"""
import json
import os
import subprocess
import sys
import time
import urllib.request

KEYRING_PY = os.path.expanduser("~/.local/share/uv/tools/mistral-vibe/bin/python")


def vibe_key() -> str:
    return subprocess.run(
        [KEYRING_PY, "-c",
         "import keyring;print(keyring.get_password('ai.mistral.vibe','MISTRAL_API_KEY'))"],
        capture_output=True, text=True, check=True).stdout.strip()


def budget(key: str) -> tuple[float, float]:
    request = urllib.request.Request(
        "https://api.mistral.ai/v1/billing/budget",
        headers={"Authorization": f"Bearer {key}"})
    data = json.load(urllib.request.urlopen(request, timeout=20))
    return (data["vibe_budget"]["usage_percentage"],
            data["api_budget"]["usage_percentage"])


def one(key: str, label: str, headers: dict, metadata: dict | None, words: int) -> None:
    body = {"model": "mistral-vibe-cli-latest", "max_tokens": 8,
            "messages": [{"role": "user", "content": "word " * words + " Say ok."}]}
    if metadata:
        body["metadata"] = metadata
    before = budget(key)
    request = urllib.request.Request(
        "https://api.mistral.ai/v1/chat/completions",
        data=json.dumps(body).encode(), method="POST",
        headers={"Authorization": f"Bearer {key}",
                 "Content-Type": "application/json", **headers})
    try:
        usage = json.load(urllib.request.urlopen(request, timeout=180)).get("usage", {})
        result = f"{usage.get('prompt_tokens')} in / {usage.get('completion_tokens')} out"
    except Exception as error:  # noqa: BLE001 - a probe reports, it does not crash
        result = f"FAILED {error}"
    time.sleep(6)  # billing counters lag; without this the deltas land on the next case
    after = budget(key)
    dv, da = after[0] - before[0], after[1] - before[1]
    print(f"{label:34s} {result}")
    print(f"{'':34s} vibe +${dv / 100 * 150:.4f} ({dv:.5f}%)   api +${da / 100 * 15:.4f} ({da:.5f}%)")


FULL_METADATA = {
    "agent_entrypoint": "programmatic", "agent_version": "3.1.5",
    "client_name": "vibe_programmatic", "client_version": "3.1.5",
    "os": "linux", "arch": "x86_64", "version": "3.1.5",
    "user_plan": "Student", "call_type": "main_call",
    "call_source": "vibe_code", "host_kind": "local",
}
VIBE_UA = {"User-Agent": "mistral-client-python/Mistral-Vibe/3.1.5"}


def main() -> int:
    key = vibe_key()
    words = 6000
    print(f"vibe key {key[:8]}… requests of ~{words} words each, 6s settle between cases\n")
    one(key, "A plain (no UA, no metadata)", {}, None, words)
    one(key, "B Vibe UA only", VIBE_UA, None, words)
    one(key, "C metadata only", {}, dict(FULL_METADATA), words)
    one(key, "D Vibe UA + full metadata", VIBE_UA, dict(FULL_METADATA), words)
    one(key, "E Vibe UA + call_source", VIBE_UA, {"call_source": "vibe_code"}, words)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
