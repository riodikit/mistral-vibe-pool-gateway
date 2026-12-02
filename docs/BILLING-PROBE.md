# `bill_attribution_probe.py` — what it measures and how to read it

A live probe: it sends the same prompt several times with different request shapes and
reads `/v1/billing/budget` before and after each case, so you can see which pool a shape
actually charges. It answers one question — **does this request bill the $150 Vibe pool
or the $15 API pool?**

This costs real money (fractions of a cent per case) and touches your live account. It is
not part of the offline test suite.

## Run it

```sh
export MISTRAL_API_KEY=$(secret-tool lookup service ai.mistral.vibe)
python3 tests/bill_attribution_probe.py
```

Offline tests are separate and free:

```sh
python3 -m unittest discover -s tests
```

## Reading the output

A sample run, from [`../POOL.md`](../POOL.md):

| case | vibe ($150) | api ($15) |
|---|---|---|
| A plain request | — | +$0.0011 |
| B Vibe `User-Agent` only | — | +$0.0025 |
| C `metadata` without `call_source` | +$0.0011 | +$0.0021 |
| D Vibe UA + full metadata | +$0.0011 | — |
| E UA + `call_source` only | +$0.0011 | +$0.0026 |

Conclusions:

- A spoofed `User-Agent` changes **nothing** (B). This kills the common claim that the
  pool follows the client fingerprint.
- The lone `call_source` field is **not** sufficient (E). It still charged the API pool.
- The reliable shape is a realistic Vibe request: UA **and** the full metadata block (D),
  which moved the charge entirely onto the Vibe pool.

So the gateway injects the whole metadata block, not just `call_source`.

## Rules for trusting a result

1. **Wait for the counters.** They update asynchronously, a few seconds after the
   request. Comparing immediately attributes case *N*'s delta to case *N+1*. The probe
   sleeps ~5–6 s; keep that if you edit it.
2. **One sample is noise.** Token accounting rolls into buckets, so deltas quantise.
   Send a large prompt, or run the probe twice, before believing a surprising row.
3. **Other clients pollute the reading.** Any process on the same account — an editor
   daemon, the agent session itself — increments both pools in the background. With ~40 s
   of idle traffic on the test machine the pools still moved ~$0.01. Measure background
   drift in the same run and subtract it, or stop the other clients first.
4. **Prefer one big request to five small ones.** The signal has to clear the counter's
   quantisation step.

## A/B result obtained independently

Two directions, two repetitions, large prompts:

```
no metadata   : dvibe=$0.0000   dapi=$0.0157
with metadata : dvibe=$0.0168   dapi=$0.0066
no metadata   : dvibe=$0.0011   dapi=$0.0168
with metadata : dvibe=$0.0179   dapi=$0.0000
```

The pattern reverses cleanly with the presence of metadata, which is the strongest form
of this evidence — a one-directional result could always be explained by drift.

## How the marker was found

Not from documentation. The official CLI's real request was intercepted at the HTTP
boundary by wrapping `httpx2.AsyncClient.send` inside the CLI process (`sitecustomize`
injected via `PYTHONPATH`), which revealed:

```json
"metadata": {"call_source": "vibe_code", "call_type": "main_call",
             "client_name": "vibe_programmatic", "agent_version": "3.1.5",
             "user_plan": "Student", ...}
```

Replaying that shape reproduced the billing change; replaying `User-Agent` alone did not.
