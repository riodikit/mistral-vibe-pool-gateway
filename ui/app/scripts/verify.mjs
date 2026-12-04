// Programmatic checks that a screenshot cannot make.
//
// These run against a live server (default http://127.0.0.1:8792) and assert the
// things that made the classic panel wrong: a fallback bar that lies about its
// reading, controls below the 32px touch floor, and a second front end that
// silently stops talking to the API.
//
//   node scripts/verify.mjs http://127.0.0.1:8792
//
// Exits non-zero on the first failed gate so it can sit in CI or a pre-commit.

import { chromium } from "playwright"
import http from "node:http"
import { createHash } from "node:crypto"

const base = process.argv[2] || "http://127.0.0.1:8792"
const failures = []
const notes = []

const check = (ok, label, detail) => {
  if (ok) notes.push(`ok   ${label}${detail ? " — " + detail : ""}`)
  else failures.push(`FAIL ${label}${detail ? " — " + detail : ""}`)
}

const rawStatus = (path) =>
  new Promise((resolve, reject) => {
    const u = new URL(base)
    const req = http.request(
      { host: u.hostname, port: u.port, path, method: "GET" },
      (res) => {
        res.resume()
        res.on("end", () => resolve(res.statusCode))
      },
    )
    req.on("error", reject)
    req.end()
  })

const browser = await chromium.launch()

async function measure(page) {
  return page.evaluate(() => {
    const out = { controls: [], capsule: {}, fonts: {}, focus: [] }
    const sel = "button, input, select, [role=switch], a[href]"
    for (const el of document.querySelectorAll(sel)) {
      const r = el.getBoundingClientRect()
      if (r.width === 0 && r.height === 0) continue
      const label =
        el.getAttribute("aria-label") ||
        (el.id && document.querySelector(`label[for="${el.id}"]`)?.textContent) ||
        el.textContent?.trim().slice(0, 30) ||
        el.tagName
      out.controls.push({
        label,
        w: Math.round(r.width),
        h: Math.round(r.height),
        tag: el.tagName,
        aria: el.getAttribute("aria-label"),
        labelled:
          Boolean(el.getAttribute("aria-label")) ||
          Boolean(el.getAttribute("aria-labelledby")) ||
          (el.id && Boolean(document.querySelector(`label[for="${el.id}"]`))) ||
          Boolean(el.textContent?.trim()),
      })
    }
    const cap = document.querySelector(".capsule")
    if (cap) {
      const cover = cap.querySelector(".cover")
      const canvas = cap.querySelector("canvas")
      out.capsule = {
        coverWidth: cover ? Math.round(cover.getBoundingClientRect().width) : null,
        capWidth: Math.round(cap.getBoundingClientRect().width),
        hasCanvas: Boolean(canvas),
        glLive: Boolean(canvas && canvas.width > 1),
      }
    }
    const bodyFont = getComputedStyle(document.body).fontFamily
    const monoFont = getComputedStyle(document.querySelector(".stat .v") || document.body).fontFamily
    out.fonts = { bodyFont, monoFont }
    // the smallest rendered text size on the page
    let min = 999
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT)
    while (walker.nextNode()) {
      const n = walker.currentNode
      if (!n.textContent.trim()) continue
      const el = n.parentElement
      if (!el) continue
      const r = el.getBoundingClientRect()
      if (r.width === 0 || r.height === 0) continue
      const fs = parseFloat(getComputedStyle(el).fontSize)
      if (fs < min) min = fs
    }
    out.minFontSize = min
    return out
  })
}

try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
  const consoleErrors = []
  page.on("console", (m) => {
    if (m.type() === "error") consoleErrors.push(m.text())
  })
  page.on("pageerror", (e) => consoleErrors.push(String(e)))

  const res = await page.goto(`${base}/app`, { waitUntil: "networkidle" })
  check(res?.status() === 200, "GET /app answers 200", String(res?.status()))
  await page.waitForSelector(".capsule", { timeout: 10000 })

  // fonts actually load (they were declared-but-never-fetched in the classic panel)
  const fonts = await page.evaluate(async () => {
    await document.fonts.ready
    return {
      geist: document.fonts.check('13px "Geist"'),
      mono: document.fonts.check('13px "Geist Mono"'),
      loaded: [...document.fonts].map((f) => f.family + " " + f.weight + " " + f.status),
    }
  })
  check(fonts.geist, "Geist is loaded", fonts.loaded.join(", "))
  check(fonts.mono, "Geist Mono is loaded")

  const m = await measure(page)

  // every control the user can hit must be at least 32x32
  const small = m.controls.filter((c) => c.w < 32 || c.h < 32)
  check(small.length === 0, "every control is >= 32x32", small.map((c) => `${c.label} ${c.w}x${c.h}`).join(" | "))

  // no text below the 11px floor
  check(m.minFontSize >= 11, "no rendered text below 11px", `${m.minFontSize}px`)

  // The fallback capsule's cover must equal the reading. The old bug put the whole
  // gradient inside a 3%-wide element, so a 5% bar painted as a full rainbow;
  // the assertion is a ratio, not an eyeball.
  const vibePct = await page.evaluate(() => {
    const el = document.querySelector(".gauge .gauge-read .big")
    return parseFloat((el?.textContent || "0").replace("%", ""))
  })
  const revealed = 100 - (m.capsule.coverWidth / m.capsule.capWidth) * 100
  check(
    m.capsule.coverWidth != null && Math.abs(revealed - vibePct) < 2,
    "fallback reveals exactly the reading",
    `ramp visible ${revealed.toFixed(1)}% vs reading ${vibePct}%`,
  )

  // the shader must be live, not just present: a canvas with width 0 is the
  // fallback path, and the fallback is where the old rainbow bug lived
  check(
    m.capsule.hasCanvas && m.capsule.glLive,
    "WebGL2 lens is live",
    `canvas=${m.capsule.hasCanvas} drawn=${m.capsule.glLive}`,
  )

  // every form control has an accessible name
  const forms = await page.evaluate(() => {
    const out = []
    for (const el of document.querySelectorAll("input, select, textarea, [role=switch]")) {
      const named =
        Boolean(el.getAttribute("aria-label")) ||
        Boolean(el.getAttribute("aria-labelledby")) ||
        (el.id && Boolean(document.querySelector(`label[for="${el.id}"]`)))
      if (!named) out.push(el.id || el.tagName)
    }
    return out
  })
  check(forms.length === 0, "every form control has a label", forms.join(", "))

  // the shader must repaint on a theme switch. Reading the canvas pixels is the
  // only honest check: the tokens change in CSS, but the WebGL buffer does not
  // update by itself, and the bug was a bar that kept the previous theme's track.
  // readPixels comes back empty once the buffer is composited, so compare the
  // rendered pixels of the capsule itself instead.
  const capsuleShot = async () => {
    const buf = await page.locator(".capsule").first().screenshot()
    return createHash("sha1").update(buf).digest("hex")
  }
  const darkCanvas = await capsuleShot()

  // theme switch repaints without a reload and keeps the tokens on <html>
  const beforeBg = await page.evaluate(() => getComputedStyle(document.body).backgroundColor)
  await page.getByRole("button", { name: /mode terang/i }).click()
  await page.waitForTimeout(400)
  const afterBg = await page.evaluate(() => getComputedStyle(document.body).backgroundColor)
  const themeAttr = await page.evaluate(() => document.documentElement.dataset.theme)
  check(beforeBg !== afterBg && themeAttr === "light", "theme switch repaints", `${beforeBg} → ${afterBg}`)

  await page.waitForTimeout(350)
  const lightCanvas = await capsuleShot()
  check(
    darkCanvas !== lightCanvas,
    "shader repaints on theme switch",
    `${darkCanvas.slice(0, 8)} → ${lightCanvas.slice(0, 8)}`,
  )

  // and back
  await page.getByRole("button", { name: /mode gelap/i }).click()
  await page.waitForTimeout(300)

  // mobile: the page must not scroll horizontally
  await page.setViewportSize({ width: 390, height: 844 })
  await page.waitForTimeout(400)
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  )
  check(overflow <= 1, "no horizontal overflow at 390px", `${overflow}px`)

  const mMobile = await measure(page)
  const smallMobile = mMobile.controls.filter((c) => c.w < 32 || c.h < 32)
  check(smallMobile.length === 0, "every control is >= 32x32 on mobile", smallMobile.map((c) => c.label).join(" | "))

  await page.setViewportSize({ width: 1440, height: 900 })

  // ---- interaction: the range selector must drive the token figures
  // (this is the bug where "Hari ini / 7 hari / 30 hari" changed the labels but
  // the cost figure stayed month-to-date)
  const readTokens = () =>
    page.evaluate(() =>
      [...document.querySelectorAll(".tok-row")].map(
        (r) => r.querySelector(".tok-v")?.textContent?.trim() ?? "",
      ),
    )
  await page.getByRole("button", { name: "Hari ini", exact: true }).click()
  await page.waitForTimeout(250)
  const today = await readTokens()
  await page.getByRole("button", { name: "7 hari", exact: true }).click()
  await page.waitForTimeout(250)
  const week = await readTokens()
  check(
    today.join("|") !== week.join("|"),
    "range selector changes the token figures",
    `${today[0]} vs ${week[0]}`,
  )

  // ---- interaction: invalid config is refused without writing gateway.env
  const envBefore = await page.request.get(`${base}/api/state`).then((r) => r.json())
  await page.getByLabel("PORT").fill("99999")
  await page.getByRole("button", { name: "Simpan", exact: true }).click()
  await page.waitForTimeout(600)
  const shownError = await page.evaluate(() => document.body.textContent.includes("out of range"))
  check(shownError, "invalid PORT surfaces an error instead of saving")
  const envAfter = await page.request.get(`${base}/api/state`).then((r) => r.json())
  check(
    envBefore.config.port === envAfter.config.port,
    "invalid config did not touch gateway.env",
    `${envBefore.config.port} → ${envAfter.config.port}`,
  )
  await page.getByLabel("PORT").fill(String(envAfter.config.port))

  // ---- interaction: the attribution switch is a real switch
  const sw = page.getByRole("switch", { name: /atribusi/i })
  const before = await sw.getAttribute("aria-checked")
  await sw.click()
  const after = await sw.getAttribute("aria-checked")
  check(before !== after, "attribution switch toggles aria-checked", `${before} → ${after}`)
  await sw.click()

  // ---- interaction: pausing the feed stops the clock, resuming restarts it
  const pauseBtn = page.getByRole("button", { name: /^jeda$/i })
  await pauseBtn.click()
  await page.waitForTimeout(300)
  const pausedLabel = await page.evaluate(() => document.body.textContent.includes("dijeda"))
  check(pausedLabel, "feed pause is visible")
  await page.getByRole("button", { name: /lanjutkan/i }).click()
  await page.waitForTimeout(300)
  const resumed = await page.evaluate(() => document.body.textContent.includes("langsung"))
  check(resumed, "feed resumes")

  // ---- interaction: the loupe samples real pixels from the context spectrum
  await page.locator(".spectrum").scrollIntoViewIfNeeded()
  await page.waitForTimeout(200)
  const spectrum = await page.$(".spectrum")
  if (spectrum) {
    const box = await spectrum.boundingBox()
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)
    await page.waitForTimeout(200)
    const loupe = await page.evaluate(() => {
      const el = document.querySelector(".loupe")
      if (!el) return null
      const cells = [...el.querySelectorAll(".grid i")].map((i) => i.style.background)
      return { cells, distinct: new Set(cells).size, cap: el.querySelector(".cap")?.textContent }
    })
    check(
      loupe && loupe.cells.length === 49 && loupe.distinct > 0,
      "loupe renders 49 sampled cells",
      loupe ? `${loupe.distinct} distinct` : "no loupe element",
    )
    if (!loupe) {
      const dbg = await page.evaluate(() => {
        const sp = document.querySelector(".spectrum")
        const r = sp.getBoundingClientRect()
        return { rect: [r.x, r.y, r.width, r.height], scrollY: window.scrollY, models: document.querySelectorAll("table tbody tr").length }
      })
      notes.push("     debug " + JSON.stringify(dbg))
    }
    await page.mouse.move(0, 0)
  }

  // ---- the model list must be populated, and an empty filter must say the truth
  const modelRows = await page.locator("#model tbody tr").count()
  const modelText = await page.locator("#model").innerText()
  check(modelRows > 5, "model table is populated", `${modelRows} rows`)
  check(
    !modelText.includes("Tidak ada hasil") && !modelText.includes("Memuat"),
    "model card does not claim an empty search once loaded",
  )

  // a filter that matches nothing must say so, and say it differently
  await page.locator("#model-filter").fill("zzzz-no-such-model")
  await page.waitForFunction(
    () => {
      const card = document.querySelector("#model")
      return card?.textContent?.includes("Tidak ada model yang cocok") ?? false
    },
    undefined,
    { timeout: 5000 },
  ).catch(() => {})
  const filtered = await page.locator("#model").innerText()
  check(
    filtered.includes("Tidak ada model yang cocok"),
    "empty filter result is named as a filter result",
  )
  await page.locator("#model-filter").fill("")
  await page.waitForTimeout(250)

  // ---- the attribution test must be runnable once the model list arrives.
  // (The select was seeded from props at mount, so on a fresh load it stayed
  // empty and the button stayed disabled forever.)
  await page.locator(".rail").getByRole("button", { name: "Konfigurasi", exact: true }).click()
  await page.waitForTimeout(250)
  const runBtn = page.getByRole("button", { name: "Jalankan", exact: true })
  const disabled = await runBtn.isDisabled()
  const chosen = await page.locator("#test-model").inputValue()
  check(!disabled && chosen.length > 0, "attribution test is runnable with a model chosen", `model=${chosen} disabled=${disabled}`)

  // ---- the rail scrolls to each section and marks it current
  for (const label of ["Konfigurasi", "Model", "Request"]) {
    // scoped to the rail: the history card also has a "Konfigurasi" button
    await page.locator(".rail").getByRole("button", { name: label, exact: true }).click()
    await page.waitForTimeout(500)
    const current = await page.evaluate(() => {
      const el = document.querySelector('.rail-item[aria-current="true"]')
      return el?.textContent?.trim()
    })
    check(current?.startsWith(label), `rail marks ${label} as current`, current ?? "none")
  }

  // ---- the classic panel must still be served identically
  const classic = await page.request.get(`${base}/`)
  const body = await classic.text()
  check(
    classic.status() === 200 && body.includes("Pool Panel") && body.includes("Kuota bulan ini"),
    "classic / still serves index.html",
    String(classic.status()),
  )

  // CSRF: a cross-site JSON POST must be refused
  const csrf = await page.request.post(`${base}/api/service/is-active`, {
    headers: { "Content-Type": "application/json", "Sec-Fetch-Site": "cross-site" },
    data: {},
  })
  check(csrf.status() === 403, "cross-site POST is refused", String(csrf.status()))

  // a form-encoded POST (the classic CSRF vector) must be refused
  const form = await page.request.post(`${base}/api/config`, {
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    data: "port=1",
  })
  check(form.status() === 415, "form-encoded POST is refused", String(form.status()))

  // path traversal out of /app and /fonts. Sent over a raw socket because
  // Playwright's request API normalizes "../" before the server ever sees it,
  // which made this gate pass for the wrong reason.
  for (const p of [
    "/app/%2e%2e/server.py",
    "/fonts/%2e%2e/server.py",
    "/app/assets/%2e%2e/index.html",
    "/app/assets/..%2f..%2fserver.py",
  ]) {
    const status = await rawStatus(p)
    check(status === 404, `traversal ${p} is 404`, String(status))
  }

  check(consoleErrors.length === 0, "no console errors", consoleErrors.slice(0, 3).join(" | "))

  await page.close()
} finally {
  await browser.close()
}

for (const n of notes) console.log(n)
for (const f of failures) console.log(f)
console.log()
console.log(`${notes.length} passed, ${failures.length} failed`)
process.exit(failures.length ? 1 : 0)
