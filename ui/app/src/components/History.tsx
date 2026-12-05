import { useMemo } from "react"
import { money, num, tok, oneLine } from "../format"
import type { DayRow, State } from "../api"

export type Range = "1" | "7" | "30" | "all"

const RANGE_LABELS: Record<Range, string> = {
  "1": "hari ini",
  "7": "7 hari",
  "30": "30 hari",
  all: "semua",
}

export const rangeLabel = (range: Range): string => RANGE_LABELS[range] ?? `${range} hari`

const dayStamp = (d: string) => new Date(`${d}T00:00:00`).getTime()

export function daysInRange(all: DayRow[], range: Range): DayRow[] {
  if (!all.length) return []
  if (range === "all") return all
  const n = parseInt(range, 10)
  if (!Number.isFinite(n)) return all
  const newest = Math.max(...all.map((r) => dayStamp(r.day)))
  const cutoff = newest - (n - 1) * 86400000
  return all.filter((r) => dayStamp(r.day) >= cutoff)
}

export function rangeTotals(rows: DayRow[]) {
  return rows.reduce(
    (a, r) => {
      a.requests += r.requests || 0
      a.in += r.prompt_tokens || 0
      a.out += r.completion_tokens || 0
      a.cache += r.cached_tokens || 0
      a.costVibe += r.cost?.vibe || 0
      a.costApi += r.cost?.api || 0
      if (!r.cost?.baseline) a.costDays += 1
      return a
    },
    { requests: 0, in: 0, out: 0, cache: 0, costVibe: 0, costApi: 0, costDays: 0 },
  )
}

/**
 * Token and cost card.
 *
 * The range selector used to look like it governed the whole card, but the cost
 * figure ignored it and always showed month-to-date. Now the selection is carried
 * through: tokens, cache and the range cost all follow it, and month-to-date is
 * shown beside the range cost instead of replacing it.
 */
export function TokenCard({ state, range }: { state: State; range: Range }) {
  const rows = useMemo(() => daysInRange(state.usage?.days ?? [], range), [state, range])
  const t = useMemo(() => rangeTotals(rows), [rows])

  const cacheRate = t.in ? (t.cache / t.in) * 100 : 0
  const outRatio = t.in ? (t.out / t.in) * 100 : 0

  const vibe = state.pools?.vibe
  const api = state.pools?.api
  const monthVibe = vibe ? (vibe.usage_percentage / 100) * vibe.initial_budget : null
  const monthApi = api ? (api.usage_percentage / 100) * api.initial_budget : null
  const monthTotal = (monthVibe || 0) + (monthApi || 0)
  const rangeCost = t.costVibe + t.costApi

  return (
    <div className="tok-rows">
      <div className="tok-row">
        <span className="tok-k">Token masuk</span>
        <span className="tok-v">{tok(t.in)}</span>
        <span className="tok-s">
          {num(t.in)} token · {num(t.requests)} request
        </span>
      </div>
      <div className="tok-row">
        <span className="tok-k">Token keluar</span>
        <span className="tok-v">{tok(t.out)}</span>
        <span className="tok-s">
          {num(t.out)} token · {outRatio.toFixed(1)}% dari masuk
        </span>
      </div>
      <div className="tok-row">
        <span className="tok-k">Cache hit</span>
        <span className="tok-v">{t.in ? `${cacheRate.toFixed(0)}%` : "—"}</span>
        <span className="tok-s">{tok(t.cache)} token dihemat dari cache</span>
      </div>
      <div className="tok-row">
        <span className="tok-k">Biaya {rangeLabel(range)}</span>
        <span className="tok-v">{t.costDays ? money(rangeCost) : "—"}</span>
        <span className="tok-s">
          {t.costDays ? `${t.costDays} hari terukur` : "belum ada pembanding"}
        </span>
      </div>
      <div className="tok-row">
        <span className="tok-k">Biaya bulan ini</span>
        <span className="tok-v">{monthTotal > 0 ? money(monthTotal) : "—"}</span>
        <span className="tok-s">
          vibe {money(monthVibe || 0)} + api {money(monthApi || 0)}
        </span>
      </div>
      <p className="basis">
        {oneLine(
          "Bulan ini eksak dari persentase kuota. Biaya per hari dihitung dari selisih snapshot harian, bukan harga per token. Hari tanpa snapshot masuk ke hari berikutnya yang dibuka.",
        )}
      </p>
    </div>
  )
}

type HistoryProps = {
  state: State
  range: Range
  onGotoConfig: () => void
}

export function History({ state, range, onGotoConfig }: HistoryProps) {
  const rows = useMemo(() => daysInRange(state.usage?.days ?? [], range), [state, range])
  const maxReq = Math.max(...rows.map((r) => r.requests || 0), 1)
  const hasCost = rows.some((r) => r.cost && !r.cost.baseline)
  const span = state.usage?.span

  return (
    <section className="card" aria-labelledby="hist-h">
      <div className="card-head">
        <h2 id="hist-h">Hari terakhir</h2>
        <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
          <span className="meta">
            {rows.length} hari · {span?.first ?? "—"} → {span?.last ?? "—"}
          </span>
          <button type="button" className="btn" onClick={onGotoConfig}>
            Konfigurasi
          </button>
        </div>
      </div>

      <div className="tbl-wrap scroll">
        <table>
          <thead>
            <tr>
              <th scope="col">Tanggal</th>
              <th scope="col" className="num">
                Req
              </th>
              <th scope="col" className="num">
                Masuk
              </th>
              <th scope="col" className="num">
                Keluar
              </th>
              <th scope="col" className="num">
                Cache
              </th>
              {hasCost && (
                <th scope="col" className="num">
                  Biaya
                </th>
              )}
              {/* aria-label instead of an .sr-only span: an absolutely
                  positioned child of a table cell escapes the cell's containing
                  block in Blink/WebKit, lands on <body>, and pushed the document
                  18px wide on a 390px screen. */}
              <th scope="col" className="spark" aria-label="Relatif" />
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 && (
              <tr>
                <td colSpan={hasCost ? 7 : 6} className="empty">
                  Belum ada data untuk rentang ini.
                </td>
              </tr>
            )}
            {rows.map((r) => {
              const c = r.cost || { baseline: true, vibe: 0, api: 0 }
              const total = (c.vibe || 0) + (c.api || 0)
              return (
                <tr key={r.day}>
                  <td className="mono">{r.day.slice(5)}</td>
                  <td className="num">{num(r.requests)}</td>
                  <td className="num">{tok(r.prompt_tokens)}</td>
                  <td className="num">{tok(r.completion_tokens)}</td>
                  <td className="num">
                    {r.prompt_tokens
                      ? `${Math.round(((r.cached_tokens || 0) / r.prompt_tokens) * 100)}%`
                      : "—"}
                  </td>
                  {hasCost && (
                    <td
                      className={"num" + (c.baseline ? " base" : "")}
                      title={
                        c.baseline
                          ? "snapshot pertama, tidak ada pembanding"
                          : `vibe ${money(c.vibe)} · api ${money(c.api)}`
                      }
                    >
                      {c.baseline ? "—" : money(total)}
                    </td>
                  )}
                  <td className="spark">
                    <i style={{ width: `${Math.max(2, ((r.requests || 0) / maxReq) * 100)}%` }} />
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}
