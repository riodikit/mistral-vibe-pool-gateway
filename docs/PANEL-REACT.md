# Pool Panel — the React front end

`ui/index.html` is the classic panel and still answers `/`. This directory is a
second front end that answers `/app`, built with Vite + React + TypeScript. Both
talk to the same `ui/server.py` JSON API; nothing in `gateway.py` is involved.

The classic page was never modified to make room for this.

## Why it exists

The classic panel is one 2 000-line HTML file with a WebGL shader in it. That was
the right call for a panel nobody should need a toolchain to run. It stopped being
the right call once the panel grew a live feed, a range selector, a loupe and a
shader: every change touched the same global scope, and a second consumer of the
API was about to appear anyway.

So: same API, same theme mechanism (`data-theme` on `<html>` + CSS custom
properties, which the shader reads with `getComputedStyle`), same numbers, rebuilt
as components with types.

## Run it

Deployment needs nothing but Python — `dist/` is committed on purpose.

```bash
python3 ui/server.py          # panel at http://127.0.0.1:8789
                              # classic  /
                              # react    /app
```

To change the UI:

```bash
cd ui/app
npm ci
npm run dev        # hot reload on :5174, proxies /api to :8789
npm run build      # writes ui/app/dist, picked up on the next page load
npm run verify     # 26 gates against a running server (needs playwright)
```

`npm run build` writes straight into `dist/`, and asset names are content-hashed,
so a rebuild is visible on reload without restarting the Python server.

## What was carried over unchanged

- **The lens.** `components/useLens.ts` is the same fragment shader as the classic
  panel: rounded-rect SDF → surface normal → convex-lens UV displacement with
  per-channel dispersion, over an analytically drawn gauge. It is not a CSS
  imitation and it is not a dependency.
- **The contract.** `src/api.ts` mirrors `ui/server.py` field for field. If an
  endpoint changes, both change — `tests/test_panel_api.py` pins the shape.
- **The decisions that were already right.** One shared colour ramp for both quota
  bars; underscores as thousands separators; hiding the cost column until a day
  has a real measurement; the feed polled at 2 s and never folded into the slow
  `/api/state` call; both `prefers-reduced-motion` and
  `prefers-reduced-transparency` honoured.

## What changed, and why

Measured against `glisse.kelvinzhang.com`, which is a reference for discipline
rather than a skin.

| Thing | Classic | Here | Why |
|---|---|---|---|
| Surface vs bg | `#1a1a1d` on `#131315` = **1.07:1** | `#232325` on `#0a0a0b` = **1.26:1** | cards were invisible without a shadow |
| Shadow on cards | yes | **none** | the 1px line already carries 1.26:1; the shadow was patching a contrast hole |
| Type ladder | 8 · 9.5 · 10 · 11 · 11.5 · 12 · 13 · 14 · 15 · 22 · 26 | **11 · 13 · 15 · 22** | four rungs, no floor below 11px |
| Radii | 9 different values | **8 / 14 / 20 / pill** | three |
| Hover | 4 durations, 3 easings | **one duration, one easing** | the reference uses one curve everywhere |
| Fonts | `Inter` + `JetBrains Mono`, never loaded | **Geist + Geist Mono, self-hosted, ~76 KB** | honest, and the mono holds the numeric columns |
| Range buttons | 36 × **14** px | **≥ 32 × 32** | a 14px target is not clickable |
| Gateways rail | floated over content, 100px margin | **in the grid, inset content** | the content no longer has to dodge it |
| API 100% | red bar, no words | red bar + **"habis"** tag | the one thing worth saying plainly |
| Fallback bar | full ramp inside a 3%-wide element | **cover hangs off the right edge** | a 3% reading rendered as a rainbow |

Contrast was re-measured after each change; the worst pair on the page is now the
`--txt-3` label at **4.89:1**, above AA for 11px text. `--bad` had to move from
`#e5484d` (4.01:1 as text on `--surface`) to `#f07070` **for text only** — the
solid alarm colour is kept as `--bad-solid` for fills.

## Bugs fixed here (and in the classic panel)

The Python fixes apply to both front ends, because they are in `ui/server.py`:

1. **`POST /api/key/rotate` returned a masked key.** The one moment the raw key
   existed, it was thrown away. It now returns the key once, and the UI shows it
   in a copyable box with a warning that it will not be shown again.
2. **CSRF on every admin endpoint.** A bare `<form>` POST was accepted — no body,
   no content type, any origin. Now a POST requires `Content-Type:
   application/json`, a non-empty JSON object body, and a same-origin
   `Sec-Fetch-Site`/`Origin`. Verified with `curl` before and after.
3. **DNS rebinding.** When bound to loopback, a request whose `Host` is not a
   loopback name is refused.
4. **Unbounded feed limit.** `?limit=` is clamped to 500.
5. **`font-src` was missing from the CSP** — self-hosted fonts would have been
   blocked.
6. **The period label showed the reset date, not the period** — a dashboard read in
   December 2026 said "Januari 2027". It now derives the period from `reset_at`
   minus one month.

In the React front end specifically:

7. **The cost card ignored the range selector** and always showed month-to-date.
   Tokens and the range cost now both follow the selection, and month-to-date is
   shown beside it rather than replacing it.
8. **`.crit` was set in JS but never existed in CSS**, so a 100% API pool had no
   state of its own.
9. **`#i-filter` had no label.** Every control now has one, and `npm run verify`
   fails if that stops being true.

## Verification

`npm run verify` runs 26 gates against a live server. The ones worth knowing:

- every interactive control is ≥ 32 × 32 at 1440px and at 390px
- no rendered text is below 11px
- the fallback capsule reveals exactly the reading (a ratio, not an eyeball)
- the WebGL2 lens is live, not the fallback
- the range selector changes the token figures
- an invalid port surfaces an error and does **not** write `gateway.env`
- the attribution switch toggles `aria-checked`
- pausing the feed is visible and resuming restarts it
- the loupe samples 49 real pixels
- `/` still serves the classic panel
- cross-site POST → 403, form-encoded POST → 415
- path traversal out of `/app` and `/fonts` → 404, sent over a raw socket because
  Playwright normalises `../` before the server sees it

`python3 -m unittest discover -s tests` runs 108 tests: the 88 that existed before
plus `tests/test_panel_api.py` (20), which pins the endpoints' shape, the CSRF
rules, the raw-key rotation and the font-src policy.

## Layout

```
ui/
  index.html            classic panel, untouched, still serves /
  server.py             +3 branches (/app, /app/assets, /fonts), +transport guards
  fonts/                6 woff2 files, ~76 KB
  app/
    src/
      App.tsx           shell, polling, theme
      api.ts            the frozen contract
      tokens.css        every design decision, in one file
      format.ts         number formatting shared by every figure
      components/
        Rail Gauge useLens RequestFeed History ModelCard Config AttributionTest Icon
    scripts/verify.mjs  26 gates, headless
    dist/               committed
tests/
  test_panel_api.py     the contract, the CSRF rules, the key rotation
```

## Deliberate limits

- **`dist/` is committed.** Every UI change is a diff of a few hashed files. That
  is the price of `python3 ui/server.py` being enough to deploy. Revisit if the
  diffs become noisy; nothing else has to change.
- **No router.** The rail scrolls; it does not change the URL. One screen, one
  scroll, same as the classic panel.
- **The classic panel got the correctness fixes, not the visual ones.** Both front
  ends now agree on what the numbers mean: the fallback bar reveals the reading
  instead of squeezing a rainbow into it, the period label names the period rather
  than its reset date, the cost figure follows the range selector, a drained API
  pool says "habis", the search box has an accessible name, and typing in the
  filter no longer re-fetches the model list or resets the test model. Still
  untouched there: the 8px rail caption, the 36x14 range buttons, the missing
  `color-scheme`, and the unloaded `Inter`/`JetBrains Mono`. Those are the visible
  changes and they live in `/app` only, on purpose — one screen, one owner.

`npm run verify:classic` and `npm run verify:fallback` gate the classic page, and
`npm run check` runs all three suites.
- **`/app` is not linked from `/`** and `/` is not linked from `/app`. Adding a
  link either way is a one-line change once a preference is decided.
