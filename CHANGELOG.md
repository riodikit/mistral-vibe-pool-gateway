<!--
Changelog conventions:
- Format follows Keep a Changelog (https://keepachangelog.com/en/1.1.0/) and Semantic Versioning (https://semver.org/).
- Only three sections are used, always in this order: Added, Fixed, Changed. Omit a section when it has no entries.
- Write every entry for users: what they notice or can now do, not how the code works.
- A release also sets `VERSION` in `gateway.py`.
-->

# Changelog

## [Unreleased]

### Fixed

- **The summary figures follow the range selector.** The "Request" card and the cost line used to answer for today or for the month whichever range was picked; they now show the same range as the table below them ("Hari ini", "7 hari", "30 hari", "Semua"), in both the classic panel and the React one.

### Fixed

- **Ringkasan angka ikut rentang yang dipilih.** Kartu "Request hari ini" di panel klasik dan React kini berubah menjadi "Request hari ini / 7 hari / 30 hari / semua" sesuai selector, lengkap dengan biaya rentang itu; baris Biaya juga menyebut rentangnya. Sebelumnya angka ringkasan selalu memakai total hari ini sementara selector berada di kartu lain.
- `scripts/verify-range.mjs`: pengecekan Playwright untuk kedua front end (label, angka, tabel, dan biaya mengikuti rentang).

## [1.1.1] - 2026-12-05

### Added

- **One command to set up.** `./setup.sh` installs the gateway service (taking the Vibe key from the keyring, `~/.vibe/.env` or `--key`), points every client at it and prints the status. `./setup.sh --no-clients` installs only, `./setup.sh uninstall [--purge]` removes it, `./setup.sh status` shows health and budget.
- **Uninstall as a command.** `poolctl uninstall` stops and removes the service; it keeps your key and local history, and `--purge` removes those too.
- **`mis2a`, a terminal monitor for the gateway.** A live screen, plus `once`, `usage`, `watch` and `json` views of the request feed (with TTFT and decode time), both budgets, the plan and per-day token usage. It only reads the gateway's endpoints.
- `poolctl.sh` and `mis2a.sh` now find their checkout wherever it lives, not only in `~/mistral-gateway`.

## [1.1.0] - 2026-12-05

### Added

- A second panel front end at `http://127.0.0.1:8789/app`, built with React and TypeScript. It shows the same budgets, feed, models and attribution test as the original page at `/`, which is unchanged and still the default. See `docs/PANEL-REACT.md`.
- The panel's JSON API now has contract tests (`tests/test_panel_api.py`), so a second client cannot silently drift from the server.
- **See where a slow turn spends its time.** The request feed and the panel API now report time to first event, time to first token, decode time, the p50/p95 gap between tokens, and reasoning tokens. A 400k-context turn that feels slow now shows whether it waited on Mistral, prefilled, or decoded slowly.
- **A visible queue instead of an invisible one.** Requests talking to Mistral at once are bounded (`MAX_CONCURRENCY`, default 8); the rest wait locally, where they show in the feed. More parallel turns no longer pile onto the account's own queue.
- **A bounded connection count.** `MAX_CONNECTIONS` (default 64) caps how many client connections are served at once, so a burst of sessions cannot grow threads and hold request bodies in memory without end.
- **`POOL_STRATEGY=round_robin`** spreads requests across serving keys. The default, `sticky`, keeps all traffic on one key so its prompt cache stays warm.
- **Per-model image caps.** Trimming uses the cap that model actually enforces (20 for `deepseek-v4-1-flash`, 8 elsewhere), so a session is only rewritten when the request would really be rejected.

### Fixed

- **Rotating the gateway key no longer loses the new key.** The endpoint used to return a masked value, so the only moment the key existed it was thrown away and every client had to be re-keyed blind. It now returns the key once; the panel shows it in a copyable box and warns that it will not be shown again.
- **The panel's write endpoints refuse requests from other websites.** A bare form POST — no body, no content type, any origin — used to be accepted, so any page you had open could restart the service or rewrite `gateway.env`. A write now needs `Content-Type: application/json`, a non-empty JSON object, and a same-origin request.
- Requests addressed to a public host name while the panel is bound to loopback are refused, which closes DNS rebinding.
- `?limit=` on the request feed is clamped, so an oversized value cannot make the panel copy the whole in-memory list on every poll.
- Self-hosted fonts are allowed by the Content Security Policy (`font-src 'self'`); without it a browser blocks them.
- The panel documentation described endpoints the server no longer behaved like; it now matches.
- **A stalled stream is abandoned after 120 s of silence** (`UPSTREAM_TIMEOUT`) instead of hanging the client for up to ten minutes and then failing with a 502.
- **A stream that dies mid-reply now ends properly:** the client receives an error event and the final chunk, so it stops waiting.
- **A stream that ends without usage or `[DONE]` is recorded as cut**, not as a success.
- **A cancelled request stops holding an upstream slot:** the gateway checks whether the client is gone before queuing, between retries, and per forwarded event.
- **A 429 honours `Retry-After`** and stops retrying once the caller has disconnected.
- **Upstream connections are reused between turns** instead of a fresh TLS handshake on every request.
- **A client that hangs up no longer prints a traceback** for every cancelled request.
- **Usage database connections are closed** after each read and write.
- **The request body is serialized once** per turn, and the parsed conversation is released before streaming, so an in-flight request holds one copy of a long conversation instead of three.

### Changed

- The version is 1.1.0.

## [1.0.7] - 2026-11-15

### Added

- See which release is running. The gateway logs its version at startup and `/health` shows it.

### Fixed

- Apps that send OpenAI's `store` setting no longer get an error from Mistral. Mistral refuses the setting on Chat Completions, and on the Responses API when it is switched on, so the gateway now leaves it out.

### Changed

- The model list only shows models that can chat. Embedding, OCR, moderation, transcription and speech models are left out, because the gateway cannot serve them, so the model selector in your app gets shorter.

## [1.0.6] - 2026-11-08

### Added

- See how much of your monthly Vibe allowance is used. The gateway logs it at startup, and `/quota` shows your plan, the share of the Vibe allowance and of the API budget you have used, and when both reset.

## [1.0.5] - 2026-11-07

### Added

- Easier model names. GLM models also answer to their dotted names, such as `glm-5.3-flash` and `zai-glm-5.3`. DeepSeek V4.1 Flash answers to `deepseek-v4.1-flash`, `deepseek-v4-1-flash` and `deepseek-v4-flash-1017`, the name Mistral's docs use. `mistral-large` and `mistral-large-latest` give you Mistral Large 4. The new names appear in the model list too, so apps can pick them.

### Changed

- `mistral-large-latest` now gives you Mistral Large 4 instead of the older Mistral Large 3 (`mistral-large-2512`). Use `mistral-large-2512` to keep the older model.

## [1.0.4] - 2026-10-28

### Added

- Support for the Responses API. Apps that use it, such as coding agents, now work with the same base URL, and the gateway passes their requests to Mistral's own Responses API. A reasoning level the model does not offer is swapped for the closest one it does, as on Chat Completions. Every model in the README table works through it with tool calls, and Mistral Large 4, GLM 5.3, GLM 5.3 Flash and DeepSeek V4.1 Flash were also tested with streaming and every reasoning level. Mistral does not store conversations there, so apps have to send the whole conversation each time.
- DeepSeek V4.1 Flash (`deepseek-v4-1-flash-1017`) is listed in the README model table. It works through the gateway like the other reasoning models, including tool calls and every reasoning level a chat app sends, and only thinks when the app sends a reasoning level.

### Fixed

- Apps that add the model's reply to the conversation exactly as they got it, as the OpenAI SDK does, no longer get an error from Mistral on the next turn. Mistral refuses two fields those replies carry, the model's reasoning and, on GLM, a message index, so the gateway now leaves them out. DeepSeek-aware apps hit this on every tool call, because DeepSeek's own API asks for the reasoning back.

## [1.0.3] - 2026-10-23

### Added

- GLM 5.3 Flash (`zai-glm-5-3-flash`) is listed in the README model table. It works through the gateway like GLM 5.3, including tool calls, images and every reasoning level a chat app sends.

### Fixed

- Long answers from GLM 5.3 and GLM 5.3 Flash no longer stop half way or come back empty when the chat app sets no length limit. GLM can spend more than 32768 tokens thinking on a long piece of writing, so the gateway now allows it the full 128K output Mistral offers for these models.

## [1.0.2] - 2026-10-06

### Added

- Support for Mistral Large 4. It only offers the reasoning levels none and high, so the gateway turns minimal and low into none and everything above into high, and any level a chat app sends works.
- Support for the models without reasoning: `mistral-large-latest`, Ministral, Codestral and Voxtral. Tool calls work on them now, and a reasoning level sent by a chat app is left out instead of causing an error.
- The README lists the chat models you can use through the gateway, with their other names, context size, image support and the reasoning levels each one accepts. Every model in it was tested with tool calls and every reasoning level.

### Fixed

- Chat apps set to a reasoning level that Mistral Medium, Mistral Small or GLM 5.3 does not offer now get an answer instead of an error. The gateway asks again with the closest level the model offers, leaning toward less reasoning for minimal and low and toward more for everything else.
- Mistral Medium and Small no longer keep calling a tool instead of answering with its result. The extra reasoning the gateway asks for on those turns is now limited to GLM, which it was meant for.
- Requests that include `max_completion_tokens`, `seed` or `user`, as newer OpenAI clients send them, no longer fail with an error.

## [1.0.1] - 2026-09-30

### Fixed

- Chat apps no longer break with a JSON error when a reply from Mistral ends part way through. The unfinished piece is now thrown away and the answer stops short, so whatever is reading it keeps running.

## [1.0.0] - 2026-09-23

### Added

- First release: a small local gateway that lets any OpenAI-compatible chat app (Open WebUI, editors, scripts) use the models in your Mistral Vibe subscription. It picks up the key from the official Vibe CLI login, streams answers live, shows reasoning models' thinking separately, handles tool calls, waits politely on rate limits, can fall back to a Mistral AI Studio key, records your daily token usage and only accepts requests from your own machine unless you set a gateway key.

[1.1.1]: https://github.com/riodikit/mistral-vibe-pool-gateway/releases/tag/v1.1.1
[1.1.0]: https://github.com/riodikit/mistral-vibe-pool-gateway/releases/tag/v1.1.0
[1.0.7]: https://github.com/Classic298/mistral-gateway/releases/tag/v1.0.7
[1.0.6]: https://github.com/Classic298/mistral-gateway/releases/tag/v1.0.6
[1.0.5]: https://github.com/Classic298/mistral-gateway/releases/tag/v1.0.5
[1.0.4]: https://github.com/Classic298/mistral-gateway/releases/tag/v1.0.4
[1.0.3]: https://github.com/Classic298/mistral-gateway/releases/tag/v1.0.3
[1.0.2]: https://github.com/Classic298/mistral-gateway/releases/tag/v1.0.2
[1.0.1]: https://github.com/Classic298/mistral-gateway/releases/tag/v1.0.1
[1.0.0]: https://github.com/Classic298/mistral-gateway/releases/tag/v1.0.0
