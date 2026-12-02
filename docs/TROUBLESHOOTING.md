# Troubleshooting

Symptom-first. Each entry names the cause I actually hit, not a hypothetical one.

---

## The API pool still drains while nothing is running

**Cause: a stale client daemon.** A long-lived process (an editor's background server,
`opencode serve`, an Electron app's helper) resolved its provider endpoints at startup
and keeps them in memory. If it started *before* the config pointed at the gateway, it
keeps talking to `api.mistral.ai` directly no matter what the file now says.

Confirm, don't guess:

```sh
ss -tnp | grep -E '104\.18\.|api\.mistral'
```

Any ESTAB line with a `pid=` that *also* holds a connection to `127.0.0.1:8788` is a
daemon on two paths at once — the worst case, because requests succeed and look fine:

```
127.0.0.1:51900 -> 127.0.0.1:8788      ← through the gateway, Vibe pool ✓
172.16.0.2:57888 -> 104.18.11.66:443   ← direct, API pool ✗
```

Fix: stop and start that daemon so it re-reads config. `poolctl connect` cannot help a
process that is already running.

Note which config the daemon is *actually* using — it is not always the obvious file:

```sh
tr '\0' '\n' < /proc/<pid>/environ | grep -i config
# OPENCODE_CONFIG=/home/riofer/.config/openchamber/opencode.managed.json
```

OpenChamber passes its own file there; editing `~/.config/opencode/opencode.json` does
nothing for a daemon launched that way.

### Proving the leak is gone

Stop the suspects, then measure — do not eyeball it:

```sh
# both numbers must stay identical across ~50s of idle
curl -s -H "Authorization: Bearer $KEY" \
  https://api.mistral.ai/v1/billing/budget | jq '.vibe_budget.usage_percentage, .api_budget.usage_percentage'
```

A frozen pair is the only convincing evidence. A "small" increase is not a rounding
artifact: background traffic from the agent session itself moves these counters.

---

## Gateway refuses to start: "no key found"

**Cause: the key is in the OS keyring, not `~/.vibe/.env`.** Vibe CLI 3.x does not write
that dotenv; upstream only reads the dotenv. Check what is actually there:

```sh
ls -la ~/.vibe/            # .env may be absent entirely
secret-tool lookup service ai.mistral.vibe
```

This fork's `keyring_key()` covers it. If it still fails, put the key in `gateway.env`:

```sh
./set-key.sh          # prompts, keeps it out of argv and shell history
```

`set-key.sh` was changed to stop taking the key as an argument — a key passed that way
lands in shell history and in `ps` output for every process.

---

## Requests return 401 from the gateway

Two different 401s, easy to confuse:

- **`401` on the gateway port** → the client's `GATEWAY_KEY` is missing or wrong. The
  gateway is *not* keyless when `GATEWAY_KEY` is set in `gateway.env`. Send it:
  `-H "Authorization: Bearer $(poolctl key)"`.
- **`401` attributed to the tunnel / a remote proxy** → that proxy holds a *different*
  key and it has been rotated. A tunnel being alive (`/health` → 200) says nothing about
  your key being accepted there.

---

## Images are rejected, but the model says `vision: true`

**Cause: the client drops the attachment before sending.** OpenAI-compatible clients
only forward images to models whose config declares them as multimodal. With no such
declaration the file is silently discarded — the request arrives with text only, so the
server never gets a chance to refuse it.

The model is fine. Verified against this gateway with a generated probe image:

| model | answer |
|---|---|
| `mistral-small-latest` | "a blue square and a red circle" ✓ |
| `deepseek-v4-1-flash-1017` | "a blue square with the text HERMES-77 and a red circle" ✓ |

**Payload shape matters too.** Two of four shapes work:

```
{"type":"image_url","image_url":{"url":"data:image/png;base64,..."}}   → 200  (OpenAI style)
{"type":"image_url","image_url":"data:image/png;base64,..."}           → 200  (Mistral style)
{"type":"image_base64","image_base64":"..."}                           → 422
{"type":"image","image_url":"..."}                                     → 422
```

If a hand-rolled script fails with `422 ... content.str`, it is the shape, not the model.

---

## Context window looks smaller than the model supports

**Cause: a hardcoded `limit` in the client config.** OpenCode's provider entries carry
`limit.context`. If a block was copied from a smaller model, every model in it inherits
the wrong number — on this machine 30 of 48 entries were pinned to `262144`, including
models that actually take 1048576.

The gateway does not send a `limit` field; it exposes the authoritative
`max_context_length`. Generate the client values from that instead of copying:

```sh
curl -s 127.0.0.1:8788/v1/models -H "Authorization: Bearer $(poolctl key)" \
  | python3 -c 'import json,sys
for m in json.load(sys.stdin)["data"]:
    print(m["id"], m.get("max_context_length"))'
```

Real spread on this account: 22 models at 1048576, 18 at 262144, 4 at 256000, 2 at
131072, 2 at 32768. Uniform numbers are a smell.

---

## Two different "keys" — do not mix them up

| key | where | used for |
|---|---|---|
| `GATEWAY_KEY` (~20 chars) | `gateway.env` | clients → gateway |
| Vibe plan key (`mstrl_…`, 45 chars) | OS keyring | gateway → `api.mistral.ai` |

Flow: `client → GATEWAY_KEY → gateway → Vibe key → api.mistral.ai`.

A client configured with the Vibe key works and is billed correctly, but leaks the plan
key into every client's config file — avoid it. Keep the plan key in one place: the
keyring.

---

## Model names in `/v1/models` that have no native counterpart

The gateway lists aliases (`gateway-only names → the model Mistral serves them as`) plus
`mistral-vibe-cli-*` surface names. Those are routing conveniences, not new models. If a
model 404s, resolve the alias before blaming the provider:

```sh
grep -n -A40 'MODEL_ALIASES' gateway.py
```
