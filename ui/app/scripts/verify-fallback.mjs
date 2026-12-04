// Force the no-WebGL2 path and check the classic capsule reads its number.
import { chromium } from "playwright"
const base = process.argv[2] || "http://127.0.0.1:8789"
const b = await chromium.launch()
const p = await b.newPage({ viewport: { width: 1280, height: 900 } })
await p.addInitScript(() => {
  const orig = HTMLCanvasElement.prototype.getContext
  HTMLCanvasElement.prototype.getContext = function (type, ...rest) {
    if (String(type).startsWith("webgl")) return null
    return orig.call(this, type, ...rest)
  }
})
await p.goto(base + "/", { waitUntil: "networkidle" })
await p.waitForSelector("#vibe-pct", { timeout: 10000 })
await p.waitForTimeout(800)
const out = await p.evaluate(() => {
  const cap = document.querySelector("#cap-vibe")
  const cover = cap.querySelector(".fallback > b")
  const track = cap.querySelector(".fallback > i")
  const read = parseFloat(document.querySelector("#vibe-pct").textContent)
  return {
    reading: read,
    coverPct: +((cover.getBoundingClientRect().width / cap.getBoundingClientRect().width) * 100).toFixed(1),
    revealedPct: +(100 - (cover.getBoundingClientRect().width / cap.getBoundingClientRect().width) * 100).toFixed(1),
    hasTrack: !!track,
    glClass: cap.classList.contains("gl"),
  }
})
console.log(JSON.stringify(out, null, 2))
const ok = Math.abs(out.revealedPct - out.reading) < 2 && out.hasTrack && !out.glClass
console.log(ok ? "PASS fallback reveals the reading" : "FAIL fallback does not match the reading")
await p.locator("#cap-vibe").screenshot({ path: "/tmp/opencode/classic-fallback.png" })
await b.close()
process.exit(ok ? 0 : 1)
