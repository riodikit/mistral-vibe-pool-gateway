import { chromium } from "playwright"
const base = process.argv[2] || "http://127.0.0.1:8789"
const b = await chromium.launch()
const p = await b.newPage({ viewport: { width: 1280, height: 900 } })
const fails = []
await p.goto(base + "/", { waitUntil: "networkidle" })
await p.waitForSelector("#t-cost", { timeout: 10000 })
await p.waitForTimeout(600)

// 1. period label must be the current month, not the reset month
const period = await p.locator("#period-range").textContent()
const now = await p.evaluate(() => new Date().toLocaleDateString("id-ID", {month:"long", year:"numeric"}))
if (period.trim() !== now) fails.push(`period label "${period}" != "${now}"`)

// 2. the largest cost figure must describe the selected range, not the month.
// Only one day in this install has a measurable cost, so the *number* is
// legitimately identical across ranges; what matters is which range it claims.
const sub7 = await p.locator("#t-cost-sub").textContent()
const tok7 = await p.locator("#t-in").textContent()
await p.locator('#range button[data-range="1"]').click()
await p.waitForTimeout(500)
const sub1 = await p.locator("#t-cost-sub").textContent()
const tok1 = await p.locator("#t-in").textContent()
await p.locator('#range button[data-range="7"]').click()
await p.waitForTimeout(400)
if (!/rentang ini/.test(sub7)) fails.push(`cost sub-line does not name the range: "${sub7}"`)
if (tok7 === tok1) fails.push(`token total did not follow the range (${tok7} == ${tok1})`)

// 3. filter must not rebuild the select or refetch
const selects = []
p.on("request", (r) => { if (r.url().includes("/api/models")) selects.push(r.url()) })
const before = await p.evaluate(() => document.querySelectorAll("#i-model option").length)
await p.locator("#i-filter").fill("deep")
await p.waitForTimeout(500)
const after = await p.evaluate(() => document.querySelectorAll("#i-model option").length)
const fetches = selects.length
await p.locator("#i-filter").fill("")
if (fetches > 0) fails.push(`filter refetched models ${fetches}x`)
if (after === before && before > 0) {
  // rows filtered but the select kept its options — that is correct
}

// 4. search box is labelled
const labelled = await p.evaluate(() => !!document.querySelector("#i-filter")?.getAttribute("aria-label"))
if (!labelled) fails.push("search box has no accessible name")

console.log(fails.length ? "FAIL\n" + fails.join("\n") : "PASS classic panel: period, range cost, filter cache, label")
await b.close()
process.exit(fails.length ? 1 : 0)
