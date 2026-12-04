# Pool Panel — web UI

A local control panel for the gateway, so routine work does not require a terminal:
budgets, service start/stop, config, and a live attribution test.

```
http://127.0.0.1:8789
```

Runs as a systemd user service (`mistral-panel`), enabled at login.

## Why it exists

`poolctl` is good for one-shot setup and scripting, but the questions that come up daily
are the ones a CLI answers badly: *how much of the $150 is left, did the last change
actually move billing, which models are available, is the service even running.* All of
that is one screen here.

## Request feed

The `Request` tab watches traffic as it happens. The gateway keeps the last 200
requests in memory and exposes them at `/requests`; the panel polls that every
two seconds while the tab is visible, and stops entirely when it is hidden.

Each entry is opened when the request starts and closed when it finishes, so the
list shows in-flight requests rather than only completed ones — otherwise a slow
stream would look identical to an idle gateway. An in-flight row shows how long
it has been running, which updates on every poll.

```
Jam       Klien      Model                       Jalur    ms     in     out   Status
22:27:00  opencode   deepseek-v4-1-flash-1017    stream   2s     ·      ·     jalan
22:26:58  opencode   deepseek-v4-1-flash-1017    stream   3 150  49 823  610   ok
22:26:55  curl       mistral-small-latest        json     680    16      3    ok
```

Statuses: `ok`, `jalan` (in flight), `putus` (upstream or client dropped),
`gagal` (upstream rejected it). A failure carries its reason in the row tooltip.

Two deliberate limits:

- **Not persisted.** This is a window on current traffic, not a historical log.
  Restarting the gateway clears it. Durable history lives in `usage.db`.
- **No money in it.** The gateway has no per-token price, only a quota
  percentage, so cost is not shown here rather than guessed.

A request still open after 180 seconds is relabelled `putus` on read. Without
that, a client that vanished mid-stream would leave a row claiming to be running
forever.

## What it can do

| Panel | Action |
|---|---|
| Budget | Vibe ($150) and API ($15) usage, dollars spent, reset date |
| Service | start / stop / restart, autostart state, base URL, masked gateway key |
| Konfigurasi | edit `BIND`, `PORT`, toggle attribution, save to `gateway.env` |
| Tes atribusi | send one real request, read the budget before/after, name the pool |
| Pemakaian | per-day usage rows from the gateway's SQLite stats |
| Request | live feed of traffic — in-flight requests, latency, tokens, client |
| Model | all models with context length, vision and tool-calling flags, searchable |
| Rotate key | generate a new `GATEWAY_KEY` |

## The attribution test is the important one

Everything else is monitoring. This button answers the only question that matters:
*is billing actually going to the Vibe pool?* It reads the budget, sends a real
completion through the gateway, waits 6 s for the counter to settle, reads again, and
reports the delta per pool.

```
✓ masuk pool Vibe — atribusi bekerja     delta.vibe > 0, delta.api == 0
✗ masuk pool API — atribusi GAGAL        delta.api > 0, delta.vibe == 0
~ kedua pool bertambah — ada trafik latar
? tidak terdeteksi perubahan             request too small to clear quantisation
```

The 6-second wait is not padding. Budget counters update asynchronously; reading
immediately attributes one request's delta to the next and produces nonsense. If you
edit the timeout down, the test starts lying.

The `?` verdict means the delta rounded below the counter's step — use a bigger prompt
or a costlier model, not a shorter wait.

## Security posture

The panel can restart services and rewrite config, so it is treated as an admin surface:

- **binds `127.0.0.1` only.** For LAN access set `UI_BIND=0.0.0.0` *and* think about it
  first — there is no login on the panel itself. On a shared network put it behind a
  reverse proxy with auth, or reach it over SSH: `ssh -L 8789:127.0.0.1:8789 host`.
- **the Vibe plan key never reaches the browser.** Server-side calls use the real key;
  the UI only ever sees a mask (`kunci••••••••••3a  (20 chars)`).
- **`gateway.env` stays mode 600**, comments and unknown keys preserved on write.
- **systemd actions are whitelisted** (`start|stop|restart|is-active|is-enabled`);
  no request value is ever interpolated into a shell.
- **CSP `default-src 'self'`** — the page loads nothing from the network, so it works
  offline and cannot be turned into an exfiltration vector by a tampered response.
- no external fonts, no CDN, no build step. One HTML file, stdlib server.

## Files

```
ui/server.py     stdlib HTTP server, JSON API, 400 lines
ui/index.html    the whole UI: one file, no dependencies
```

## API

If you would rather script it than click it:

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/state` | everything on the dashboard |
| GET | `/api/models` | model list with capabilities |
| POST | `/api/test` | `{"model":"..."}` → run attribution test |
| POST | `/api/config` | `{"bind","port","attribution"}` → write gateway.env |
| POST | `/api/service/{action}` | `start` / `stop` / `restart` |
| POST | `/api/key/rotate` | new `GATEWAY_KEY` |

## Changing the port or bind

```ini
# ~/.config/systemd/user/mistral-panel.service
Environment="UI_BIND=127.0.0.1"
Environment="UI_PORT=8789"
```

then `systemctl --user daemon-reload && systemctl --user restart mistral-panel`.

## Known limits

- Config saves do **not** restart the gateway automatically; the panel says so rather
  than silently dropping your session. Use the Restart button.
- No login/auth of its own — see the security note above.
- Usage table shows the gateway's own counters; traffic that bypasses the gateway does
  not appear there, which is exactly why the budget numbers come from the API instead.
