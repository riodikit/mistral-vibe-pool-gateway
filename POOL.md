# Sharing the Mistral Vibe $150 allowance (EDU plan)

The Education plan includes two monthly pools:

| pool | amount | paid from |
|---|---|---|
| **Vibe Code** | $150 | requests shaped like the Vibe CLI |
| **Studio / API** | $15 | everything else, including plain `/v1/chat/completions` |

The goal here is to spend the **$150** pool from other agents (Hermes, OpenCode,
OpenChamber, scripts), not only from `vibe` itself. `poolctl` does that.

## How it works

```
agent (hermes / opencode / curl)
        │  OpenAI-compatible request
        ▼
mistral-gateway  (127.0.0.1:8788)      ← adds metadata.call_source="vibe_code"
        ▼
api.mistral.ai/v1/chat/completions  →  bills the $150 Vibe budget
```

`mistral-gateway` already speaks OpenAI to the client and Mistral on the other
side. The only missing piece was attribution: a plain request is billed to the
$15 API budget, a request carrying `metadata.call_source = "vibe_code"` is billed
to the $150 Vibe budget. The gateway adds that marker for every request it
proxies (disable with `VIBE_ATTRIBUTION=0` in `gateway.env`).

## Which budget does a request hit? (measured, not assumed)

`tests/bill_attribution_probe.py` sends identical ~6k-token prompts with different
header/metadata shapes and reads `/v1/billing/budget` before and after. One run:

| case | vibe ($150) | api ($15) |
|---|---|---|
| A plain request | — | +$0.0011 |
| B Vibe `User-Agent` only | — | +$0.0025 |
| C `metadata` only, no `call_source` | +$0.0011 | +$0.0021 |
| **D Vibe UA + full metadata** | **+$0.0011** | **—** |
| E UA + `call_source` only | +$0.0011 | +$0.0026 |

Takeaways:

- **`call_source` drives attribution.** The Vibe `User-Agent` alone does nothing.
- Counters update asynchronously and lag a request by a few seconds. Without a
  settle delay the delta of one case lands on the next. Always wait ~5-6s.
- A single sample is noisy because the provider's token accounting rolls into
  buckets. Run the probe twice before believing a surprising result.

## Quick start

```sh
./setup.sh                 # key + gateway service + every client + status
./setup.sh --system        # same, as a system service (root without a user session)
mis2a                      # live monitor: requests, TTFT, budget, usage
poolctl status             # gateway health, plan, remaining $150/$15
poolctl uninstall          # stop and remove the service (--purge: key + data too)
```

Or step by step:

```sh
poolctl install            # pull the Vibe key from the keyring, start the gateway
poolctl connect hermes     # point Hermes at the pool
poolctl connect opencode   # add an "mvibe-pool" provider to OpenCode
poolctl env                # OPENAI_* exports for any other client
```

`poolctl install` reads the Vibe plan key from the OS keyring entry
`ai.mistral.vibe / MISTRAL_API_KEY` (what `vibe --setup` writes). No key needs to
be copied by hand. If the keyring is unavailable it falls back to `~/.vibe/.env`,
then to `--key`.

## Clients

### Hermes

`poolctl connect hermes` does three things:

1. writes `HERMES_CUSTOM_MVIBE_API_KEY` (the gateway key) to `~/.hermes/.env`;
2. rewrites both `model.base_url` and `providers.mvibe.base_url` in
   `~/.hermes/config.yaml` to the gateway, keeping a `*.bak-pool-*` backup;
3. leaves every other provider untouched.

Hermes reads `~/.hermes/.env` on each run, so only a `base_url` change needs
`systemctl --user restart hermes-tunnel.service`.

### OpenCode / OpenChamber

`poolctl connect opencode` adds a provider named `mvibe-pool` with all 48 gateway
models, stores the gateway key in OpenCode's `credential` table (the same place
`opencode auth login` writes), and keeps a `.bak-pool-*` copy of `opencode.json`.

```sh
opencode -m mvibe-pool/deepseek-v4-1-flash-1017
```

### Anything else

```sh
eval "$(poolctl env)"     # exports OPENAI_BASE_URL / OPENAI_API_KEY
```

## Operational notes

- **Key rotation.** `vibe --setup` again, then `poolctl install --force`.
- **Budget guard.** When the $150 pool is spent, requests fail with HTTP 402 at the
  gateway. `poolctl status` shows the remaining amount. PAYG is off on this account.
- **Remote access.** The gateway binds `127.0.0.1`. To expose it, set `BIND=0.0.0.0`
  and keep `GATEWAY_KEY` set (it already is) — the gateway refuses keyless requests
  from non-loopback hosts.
- **Restart after edits.** `systemctl --user restart mistral-gateway`.

## Files

| path | purpose |
|---|---|
| `gateway.py` | the proxy (upstream project, plus keyring lookup + attribution) |
| `poolctl.py` | this tool: install / setup / uninstall / status / connect / key / models / env |
| `mis2a.py` | terminal monitor: request feed, TTFT, budget, usage |
| `gateway.env` | `VIBE_KEY`, `GATEWAY_KEY`, `PORT`, `BIND` (mode 600, gitignored) |
| `tests/test_poolctl.py` | offline unit tests (`python3 -m unittest discover -s tests`) |
| `tests/bill_attribution_probe.py` | live budget-attribution probe |

## Terms

Unofficial. Sharing a personal plan's allowance across your own tools is a gray
area — Mistral may treat automated/pooled use as outside the plan's intended use
and rate-limit or suspend the account. This is a personal tool; don't resell access.
