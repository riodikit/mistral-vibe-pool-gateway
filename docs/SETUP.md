# My setup (as deployed)

Concrete record of the machine this fork was built on, so the next session does not have
to rediscover it. Values are deliberately incomplete — no keys, no tokens.

## Host

| item | value |
|---|---|
| OS | Arch Linux, kernel `7.3.4-arch1-1` |
| Desktop | KDE Plasma 6.8.2 on Wayland |
| Python | 3.14 (system) / 3.10+ is enough for the gateway |
| Vibe CLI | `3.1.5` at `~/.local/bin/vibe` (uv tool install) |

## Account

| item | value |
|---|---|
| Plan | **EDU** (`plan_type: CHAT`) |
| Vibe pool | **$150** / month |
| API pool | **$15** / month |
| Reset | 1st of month, 00:00 UTC |
| PAYG | disabled |

Not a Pro plan. Pro would be $300/$30. Always confirm with `/v1/billing/budget` rather
than assuming from the plan name.

## Key location

| item | value |
|---|---|
| Vibe plan key | GNOME keyring, `service=ai.mistral.vibe`, account `MISTRAL_API_KEY` |
| `~/.vibe/.env` | **absent** (Vibe 3.x does not write it) |
| `~/.vibe/.env.save` | 19-byte leftover, not dotenv content — ignore it |

This is why upstream fails to start unpatched and why `keyring_key()` exists.

## Files touched

| path | role |
|---|---|
| `~/mistral-gateway/` | this repo, running from a git checkout |
| `~/mistral-gateway/gateway.env` | `VIBE_KEY`, `GATEWAY_KEY`, `PORT=8788`, `BIND=127.0.0.1` (mode 600, gitignored) |
| `~/.config/systemd/user/mistral-gateway.service` | systemd user unit, enabled |
| `~/.hermes/config.yaml` | `model.base_url` → `http://127.0.0.1:8788/v1` |
| `~/.config/opencode/opencode.json` | provider `mvibe-pool` → gateway, default model rewritten |

## Services

```sh
systemctl --user status  mistral-gateway     # the pool gateway, :8788
systemctl --user status  hermes-gateway      # messaging integration, unrelated
```

`cloudflared` is also running on `:9119`, but that is the **Hermes dashboard**, not this
gateway. A `trycloudflare` tunnel pointing at a Mistral proxy is a separate, older path —
see the warning below.

## Endpoints in use

| endpoint | purpose |
|---|---|
| `http://127.0.0.1:8788/v1` | OpenAI-compatible base URL (gateway) |
| `http://127.0.0.1:8788/v1/chat/completions` | chat |
| `http://127.0.0.1:8788/v1/models` | 48 models, includes `max_context_length` |
| `http://127.0.0.1:8788/quota` | subscription + both budgets |
| `http://127.0.0.1:8788/usage` | local SQLite usage stats |
| `http://127.0.0.1:8788/health` | liveness |

Bind is loopback only. For LAN access set `BIND=0.0.0.0` and **keep `GATEWAY_KEY` set** —
the gateway refuses keyless requests from non-loopback hosts, which is what stops DNS
rebinding.

## Open question at time of writing

An older `trycloudflare` tunnel (`…trycloudflare.com/v1`) still answers `/health`, and
OpenCode's `mvibe` provider (the non-pool fallback) still points at it. It holds a
different key than the keyring one, so requests through it return `401` now. It is left
in place as a fallback but is an unmonitored second path — retire it, or confirm it is
still wanted, before assuming all traffic goes through the gateway.

## Health snapshot

Not a promise about today; re-run `poolctl status` instead of trusting these.

```
vibe_budget  ~0.02%   ($0.03 / $150)
api_budget  ~50.6%    ($7.59 / $15)   ← spent by another person's direct API use
gateway     4 requests since 1 Dec reset
```
