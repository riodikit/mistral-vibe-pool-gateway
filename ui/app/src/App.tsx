import { useCallback, useEffect, useRef, useState } from "react"
import { api, ApiError, type Feed, type Model, type State } from "./api"
import { applyTheme, readTheme, type Theme } from "./theme"
import { usd, num, tok, pct, money } from "./format"
import { Rail, type SectionId } from "./components/Rail"
import { Gauge } from "./components/Gauge"
import { TokenCard, History, daysInRange, rangeTotals, rangeLabel, type Range } from "./components/History"
import { RequestFeed } from "./components/RequestFeed"
import { ModelCard } from "./components/ModelCard"
import { Config } from "./components/Config"
import { AttributionTest } from "./components/AttributionTest"
import { Icon } from "./components/Icon"

const RX_EVERY = 2000

export default function App() {
  const [theme, setTheme] = useState<Theme>(() => readTheme())
  const [section, setSection] = useState<SectionId>("ringkasan")
  const [state, setState] = useState<State | null>(null)
  const [models, setModels] = useState<Model[]>([])
  const [modelsLoading, setModelsLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [modelsError, setModelsError] = useState<string | null>(null)
  const [loadedAt, setLoadedAt] = useState<Date | null>(null)
  const [range, setRange] = useState<Range>("7")
  const [notice, setNotice] = useState<string | null>(null)

  const [feed, setFeed] = useState<Feed | null>(null)
  const [feedError, setFeedError] = useState<string | null>(null)
  const [paused, setPaused] = useState(false)
  const [live, setLive] = useState(false)

  const timer = useRef<number | null>(null)

  useEffect(() => {
    applyTheme(theme)
  }, [theme])

  const loadAll = useCallback(async () => {
    try {
      const s = await api.state()
      setState(s)
      setLoadError(null)
      setLoadedAt(new Date())
      try {
        const m = await api.models()
        if (m.models) setModels(m.models)
      } catch (err) {
        /* the model list failing must not blank the dashboard, but the card has
           to say so rather than claim the search found nothing */
        setModelsError((err as Error).message)
      } finally {
        setModelsLoading(false)
      }
    } catch (err) {
      setLoadError(err instanceof ApiError ? err.message : (err as Error).message)
    }
  }, [])

  const pollFeed = useCallback(async () => {
    try {
      const d = await api.feed(60)
      setFeed(d)
      if (!d.ok) {
        setLive(false)
        setFeedError(d.error ?? "gateway tidak menjawab")
      } else {
        setLive(true)
        setFeedError(null)
      }
    } catch (err) {
      setLive(false)
      setFeedError((err as Error).message)
    }
  }, [])

  useEffect(() => {
    loadAll()
  }, [loadAll])

  useEffect(() => {
    const slow = window.setInterval(() => {
      if (!document.hidden) loadAll()
    }, 15000)
    return () => window.clearInterval(slow)
  }, [loadAll])

  useEffect(() => {
    if (paused) return
    const start = () => {
      if (timer.current != null) window.clearInterval(timer.current)
      if (document.hidden) return
      pollFeed()
      timer.current = window.setInterval(pollFeed, RX_EVERY)
    }
    start()
    const onVis = () => {
      if (document.hidden) {
        if (timer.current != null) window.clearInterval(timer.current)
        timer.current = null
      } else {
        start()
      }
    }
    document.addEventListener("visibilitychange", onVis)
    return () => {
      document.removeEventListener("visibilitychange", onVis)
      if (timer.current != null) window.clearInterval(timer.current)
    }
  }, [paused, pollFeed])

  useEffect(() => {
    if (!notice) return
    const t = window.setTimeout(() => setNotice(null), 5000)
    return () => window.clearTimeout(t)
  }, [notice])

  const vibe = state?.pools?.vibe
  const apiPool = state?.pools?.api
  const monthVibe = vibe ? (vibe.usage_percentage / 100) * vibe.initial_budget : 0

  const resetLabel = (() => {
    const raw = vibe?.reset_at
    if (!raw) return "—"
    // reset_at is the start of next period; the period being reported is the one
    // before it. Showing reset_at as the period name put "Januari 2027" at the top
    // of a dashboard read in December 2026.
    const reset = new Date(raw)
    if (Number.isNaN(reset.getTime())) return "—"
    const start = new Date(reset)
    start.setMonth(start.getMonth() - 1)
    return start.toLocaleDateString("id-ID", { month: "long", year: "numeric" })
  })()

  const resetDate = (() => {
    const raw = vibe?.reset_at
    if (!raw) return "—"
    const d = new Date(raw)
    if (Number.isNaN(d.getTime())) return "—"
    return d.toLocaleDateString("id-ID", { day: "numeric", month: "short", year: "numeric" })
  })()

  /* The summary cards answer for the same range as the selector below them. */
  const rangeSummary = rangeTotals(daysInRange(state?.usage?.days ?? [], range))

  return (
    <div className="app">
      <Rail
        section={section}
        onSection={(id) => {
          setSection(id)
          const el = document.getElementById(id)
          el?.scrollIntoView({ behavior: "smooth", block: "start" })
        }}
        theme={theme}
        onTheme={() => setTheme((t) => (t === "dark" ? "light" : "dark"))}
        gatewayUp={Boolean(state?.gateway?.up)}
        serviceActive={Boolean(state?.service?.active)}
      />

      <main className="shell">
        <div className="page-head">
          <h1>Ringkasan</h1>
          <span className="period">{resetLabel}</span>
          <span className="spacer" />
          {loadError ? (
            <span className="pill off">
              <span className="d" /> gagal memuat
            </span>
          ) : (
            <span className="meta">
              {loadedAt ? `dimuat ${loadedAt.toLocaleTimeString("id-ID")}` : "memuat…"}
            </span>
          )}
          <button type="button" className="btn" onClick={loadAll}>
            <Icon name="refresh" /> Muat ulang
          </button>
        </div>

        {notice && <div className="verdict mt" data-v="vibe">
          <span className="tag">info</span>
          <span>{notice}</span>
        </div>}

        {loadError && (
          <div className="verdict" data-v="error" role="alert">
            <span className="tag">error</span>
            <span>
              Tidak bisa memuat status: {loadError}. Angka di bawah mungkin sudah usang.
            </span>
          </div>
        )}

        {!state && !loadError && <p className="muted">memuat…</p>}

        {state && (
          <div className="content">
            <section className="stats" aria-label="Ringkasan angka">
              <div className="stat">
                <div className="k">Vibe terpakai</div>
                <div className="v">{usd(monthVibe)}</div>
                <div className="sub">
                  dari ${vibe?.initial_budget.toFixed(0) ?? "—"} ·{" "}
                  {pct(vibe?.usage_percentage ?? null)}
                </div>
              </div>
              <div className="stat">
                <div className="k">API terpakai</div>
                <div className="v">
                  {usd(apiPool ? (apiPool.usage_percentage / 100) * apiPool.initial_budget : null)}
                </div>
                <div className="sub">
                  dari ${apiPool?.initial_budget.toFixed(0) ?? "—"} ·{" "}
                  {pct(apiPool?.usage_percentage ?? null)}
                </div>
              </div>
              <div className="stat">
                <div className="k">Request {rangeLabel(range)}</div>
                <div className="v">{num(rangeSummary.requests)}</div>
                <div className="sub">
                  {tok(rangeSummary.in)} token masuk
                  {rangeSummary.costDays ? ` · ${money(rangeSummary.costVibe + rangeSummary.costApi)}` : ""}
                </div>
              </div>
              <div className="stat">
                <div className="k">Model</div>
                <div className="v">{num(state.models.count)}</div>
                <div className="sub">
                  {state.models.vision} vision · ctx {tok(state.models.context_max)}
                </div>
              </div>
            </section>

            <div className="split">
              <section
                className="card"
                aria-labelledby="quota-h"
                style={!vibe && !apiPool ? { alignSelf: "start" } : undefined}
              >
                <div className="card-head">
                  <h2 id="quota-h">Kuota bulan ini</h2>
                  <span className="meta">reset {resetDate}</span>
                </div>
                {!vibe && !apiPool && (
                  // The quota API answers through the gateway. With the gateway down
                  // the card used to render as a 500px empty box, which reads as a
                  // rendering bug rather than "no data to have".
                  <p className="empty" role="status">
                    Kuota belum terbaca: gateway tidak menjawab. Angka akan muncul lagi
                    setelah gateway hidup.
                  </p>
                )}
                {vibe && (
                  <Gauge
                    name="Vibe"
                    budget={vibe.initial_budget}
                    usage={vibe.usage_percentage}
                  />
                )}
                {apiPool && (
                  <Gauge
                    name="API"
                    budget={apiPool.initial_budget}
                    usage={apiPool.usage_percentage}
                    threshold={85}
                    drained={apiPool.usage_percentage >= 100}
                  />
                )}
              </section>

              <div className="stack">
                <section className="card" aria-labelledby="tok-h">
                  <div className="card-head">
                    <h2 id="tok-h">Token &amp; biaya</h2>
                    <div className="seg" role="group" aria-label="Rentang">
                      {(["1", "7", "30", "all"] as Range[]).map((r) => (
                        <button
                          key={r}
                          type="button"
                          aria-pressed={range === r}
                          onClick={() => setRange(r)}
                        >
                          {r === "1" ? "Hari ini" : r === "all" ? "Semua" : `${r} hari`}
                        </button>
                      ))}
                    </div>
                  </div>
                  <TokenCard state={state} range={range} />
                </section>
              </div>
            </div>

            <History
              state={state}
              range={range}
              onGotoConfig={() => {
                setSection("konfigurasi")
                document.getElementById("konfigurasi")?.scrollIntoView({ behavior: "smooth" })
              }}
            />

            <div className="split">
              <div className="stack">
                <Config state={state} onSaved={loadAll} onNotice={setNotice} />
              </div>
              <AttributionTest models={models} onRan={loadAll} />
            </div>

            <section className="card" id="model" aria-labelledby="model-h">
              <div className="card-head">
                <h2 id="model-h">Model</h2>
                <span className="meta">{state.models.count} model</span>
              </div>
              <ModelCard
                models={models}
                theme={theme}
                contextMax={state.models.context_max}
                loading={modelsLoading}
              />
              {modelsError && (
                <p className="muted mt" role="status">
                  Daftar model gagal dimuat: {modelsError}
                </p>
              )}
            </section>

            <div id="request">
              <RequestFeed
                feed={feed}
                error={feedError}
                live={live}
                paused={paused}
                onTogglePause={() => setPaused((p) => !p)}
              />
            </div>
          </div>
        )}
      </main>
    </div>
  )
}
