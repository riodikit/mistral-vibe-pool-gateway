# Fork notes — `mistral-vibe-pool-gateway`

This is a **personal fork** of [`Classic298/mistral-gateway`](https://github.com/Classic298/mistral-gateway),
extended so that other agents on the same machine (Hermes, OpenCode, OpenChamber, scripts)
draw from the **Vibe Code** allowance of a Mistral Education plan instead of the small
Studio/API allowance.

Read this file together with [`POOL.md`](POOL.md) — that one is the how-to, this one is
the *why* and the *evidence*.

> **License.** Upstream ships under the [PolyForm Noncommercial License 1.0.0](LICENSE),
> copyright Classic298. This fork keeps that license unchanged. Noncommercial,
> personal use only. Not affiliated with, endorsed by, or supported by Mistral AI.

---

## The two pools

An Education plan carries two separate monthly allowances, both resetting on the 1st
(UTC) of each month:

| pool | amount (EDU) | what spends it |
|---|---|---|
| **Vibe Code** | **$150** | requests that look like they come from the Vibe CLI surface |
| **Studio / API** | **$15** | everything else, including a plain `/v1/chat/completions` |

The API pool is 10× smaller, so it is the one that runs out first. That asymmetry is the
entire reason this fork exists.

Values are read live, never hardcoded:

```sh
curl -s -H "Authorization: Bearer $KEY" https://api.mistral.ai/v1/billing/budget
```

```json
{"vibe_budget": {"usage_percentage": 0.0189, "initial_budget": 150.0, ...},
 "api_budget":  {"usage_percentage": 50.5769, "initial_budget": 15.0, ...}}
```

Do not assume the amounts. A **Pro** plan carries $300/$30; this machine runs **EDU**,
which is $150/$15. `poolctl status` prints whatever the account actually has.

---

## What the fork changes

Three things, all small and auditable:

1. **Attribution marker.** Every proxied chat request gets
   `metadata.call_source = "vibe_code"` injected (`gateway.py`, in `do_POST`).
   Disable with `VIBE_ATTRIBUTION=0`.
2. **Keyring lookup.** Upstream reads the plan key only from `~/.vibe/.env`. Modern Vibe
   CLI releases (`3.x`) store it in the OS keyring instead and never write that file, so
   upstream refuses to start. `keyring_key()` adds the keyring as a fallback
   (`secret-tool` on Linux, `security` on macOS).
3. **`poolctl`.** A single-file CLI that installs the gateway as a service and rewires
   clients, so none of the above has to be done by hand. See [`POOL.md`](POOL.md).

Nothing else was touched. The proxy logic, model aliasing, retry/cooldown pool behaviour
and OpenAI↔Mistral translation are upstream's.

---

## What actually drives attribution (measured)

This is the part most projects get wrong. Several public write-ups claim that billing
follows the **key type**, or that a spoofed `User-Agent` / a `mistral-vibe-cli-*` model
name is what flips the pool. Those claims did not survive testing here.

Method: intercept the *real* request the official CLI sends, by wrapping
`httpx2.AsyncClient.send` inside the CLI process (`sitecustomize`), then replay variants
against `api.mistral.ai` and read `/v1/billing/budget` before and after.

The CLI's actual request to `/v1/chat/completions` carries:

```json
"metadata": {
  "call_source": "vibe_code",
  "call_type": "main_call",
  "client_name": "vibe_programmatic",
  "agent_version": "3.1.5",
  "user_plan": "Student",
  ...
}
```

`metadata.call_source` is the load-bearing field. Results, from
`tests/bill_attribution_probe.py` (identical ~6k-token prompts):

| case | vibe ($150) | api ($15) | verdict |
|---|---|---|---|
| A plain request | — | +$0.0011 | API pool |
| B Vibe `User-Agent` only | — | +$0.0025 | **UA alone does nothing** |
| C `metadata` without `call_source` | +$0.0011 | +$0.0021 | partial/noise |
| **D Vibe UA + full metadata** | **+$0.0011** | **—** | **Vibe pool** |
| E UA + `call_source` only | +$0.0011 | +$0.0026 | not reliable |

An independent A/B run with large prompts, two directions, two repetitions:

```
no metadata   : dvibe=$0.0000   dapi=$0.0157
with metadata : dvibe=$0.0168   dapi=$0.0066
no metadata   : dvibe=$0.0011   dapi=$0.0168
with metadata : dvibe=$0.0179   dapi=$0.0000
```

Practical rule: send the **full** metadata block, not just `call_source`. Case E shows
that the lone field is not dependable, while case D — a realistic Vibe request shape —
moves the whole charge to the Vibe pool and leaves the API pool flat.

### Two measurement traps

Both of these produced wrong conclusions before being caught:

- **Counters lag.** Budget counters update asynchronously, a few seconds behind the
  request. Without a ~5–6 s settle delay, one case's delta lands on the next and the
  table looks contradictory. The probe waits; so must any manual test.
- **Background traffic contaminates every reading.** Any other process using the same
  account — an editor daemon, the agent session itself — keeps incrementing both pools.
  On this machine, 40 s of *no* traffic still moved the pools by ~$0.01. Small deltas
  are meaningless unless background drift is measured in the same run and subtracted, or
  the other clients are stopped. Prefer one large request over five small ones: the
  signal must clear the counter's quantisation step.

---

## Why the keyring, and not `~/.vibe/.env`

After `vibe --setup` on this machine, `~/.vibe/` contained no `.env` at all — only a
19-byte `.env.save` holding `9;5uar9;5u9;5u9;5u`, which is not dotenv content. The key
was in the GNOME keyring:

```sh
secret-tool lookup service ai.mistral.vibe      # account: MISTRAL_API_KEY
```

Verify a key is a *plan* key and not a leftover Studio key before wiring anything:

```sh
curl -s -H "Authorization: Bearer $KEY" https://console.mistral.ai/api/vibe/whoami
# {"plan_type":"CHAT","plan_name":"EDU",...}
```

`plan_type: "CHAT"` plus a non-empty `vibe_budget` means the Vibe pool is reachable.
`plan_type: "API"` means it is not, whatever headers you send.

---

## Verification checklist

After any change, confirm each layer rather than trusting the config file:

```sh
poolctl status                                        # gateway up, both budgets visible
curl -s 127.0.0.1:8788/v1/models -H "Authorization: Bearer $(poolctl key)" | head -c 200
```

Then send one real request through the gateway and watch the pools:

```sh
# before
curl -s -H "Authorization: Bearer $VIBE_KEY" \
  https://api.mistral.ai/v1/billing/budget | jq '.vibe_budget.usage_percentage'
# send via gateway...
# after: vibe must rise, api must stay flat
```

If `api` rises instead, the request bypassed the gateway — see
[`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md), "stale client daemon".
