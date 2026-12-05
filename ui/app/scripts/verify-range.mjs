// Drive both panel front ends through every range and prove the summary
// figures follow the selection. Run from ui/app so playwright resolves.
import { chromium } from "playwright"

const base = process.argv[2] || "http://127.0.0.1:8792"
const failures = []
const check = (ok, label, detail) => {
  console.log(`${ok ? "ok  " : "FAIL"} ${label}${detail ? " — " + detail : ""}`)
  if (!ok) failures.push(label)
}

const browser = await chromium.launch()

async function classic() {
  const page = await browser.newPage({ viewport: { width: 1400, height: 1000 } })
  await page.goto(`${base}/`, { waitUntil: "networkidle" })
  const read = async () => ({
    k: await page.textContent("#s-req-k"),
    v: await page.textContent("#s-req"),
    sub: await page.textContent("#s-req-sub"),
    costK: await page.textContent("#t-cost-k"),
    costSub: await page.textContent("#t-cost-sub"),
    hist: await page.textContent("#hist-meta"),
  })
  const seen = {}
  for (const [label, range] of [["Hari ini", "1"], ["7 hari", "7"], ["30 hari", "30"], ["Semua", "all"]]) {
    await page.click(`#range button[data-range="${range}"]`)
    await page.waitForTimeout(400)
    seen[label] = await read()
    await page.screenshot({ path: `/tmp/opencode/ss-classic-${range}.png`, fullPage: false })
  }
  check(seen["Hari ini"].k === "Request hari ini", "classic label hari ini", seen["Hari ini"].k)
  check(seen["7 hari"].k === "Request 7 hari", "classic label 7 hari", seen["7 hari"].k)
  check(seen["30 hari"].k === "Request 30 hari", "classic label 30 hari", seen["30 hari"].k)
  check(seen["Semua"].k === "Request semua", "classic label semua", seen["Semua"].k)
  check(seen["7 hari"].costK === "Biaya 7 hari", "classic cost label", seen["7 hari"].costK)
  check(seen["Hari ini"].v !== seen["7 hari"].v || seen["Hari ini"].sub !== seen["7 hari"].sub,
        "classic figures change with the range",
        `${seen["Hari ini"].v}/${seen["Hari ini"].sub} vs ${seen["7 hari"].v}/${seen["7 hari"].sub}`)
  check(seen["Hari ini"].hist !== seen["7 hari"].hist,
        "classic table follows the range", `${seen["Hari ini"].hist} vs ${seen["7 hari"].hist}`)
  await page.close()
}

async function react() {
  const page = await browser.newPage({ viewport: { width: 1400, height: 1000 } })
  await page.goto(`${base}/app`, { waitUntil: "networkidle" })
  const stat = page.locator(".stats .stat").nth(2)
  const read = async () => {
    // One innerText snapshot: separate locator reads can straddle a React
    // commit and pair an old value with a new label.
    const [k, v, sub] = (await stat.innerText()).split("\n").map((line) => line.trim())
    return {
      k, v, sub,
      costK: await page.locator(".tok-row", { hasText: "Biaya" }).first().locator(".tok-k").textContent(),
    }
  }
  const seen = {}
  for (const [label, range] of [["Hari ini", "1"], ["7 hari", "7"], ["30 hari", "30"], ["Semua", "all"]]) {
    await page.getByRole("button", { name: label, exact: true }).click()
    await page.waitForTimeout(400)
    seen[label] = await read()
    await page.screenshot({ path: `/tmp/opencode/ss-react-${range}.png` })
  }
  check(seen["Hari ini"].k === "Request hari ini", "react label hari ini", seen["Hari ini"].k)
  check(seen["7 hari"].k === "Request 7 hari", "react label 7 hari", seen["7 hari"].k)
  check(seen["30 hari"].k === "Request 30 hari", "react label 30 hari", seen["30 hari"].k)
  check(seen["Semua"].k === "Request semua", "react label semua", seen["Semua"].k)
  check(seen["7 hari"].costK === "Biaya 7 hari", "react cost label", seen["7 hari"].costK)
  check(seen["Hari ini"].v !== seen["7 hari"].v || seen["Hari ini"].sub !== seen["7 hari"].sub,
        "react figures change with the range",
        `${seen["Hari ini"].v}/${seen["Hari ini"].sub} vs ${seen["7 hari"].v}/${seen["7 hari"].sub}`)
  await page.close()
}

await classic()
await react()
await browser.close()
console.log(failures.length ? `\n${failures.length} FAILURES` : "\nALL GREEN")
process.exit(failures.length ? 1 : 0)
