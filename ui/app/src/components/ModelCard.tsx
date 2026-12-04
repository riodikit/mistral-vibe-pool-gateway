import { useEffect, useRef, useState } from "react"
import { tok } from "../format"
import type { Model } from "../api"

/* context size -> colour, a cold-to-brass ramp so the bands are readable */
function stops(theme: "dark" | "light") {
  return theme === "light"
    ? ([
        [34, 86, 96],
        [52, 132, 142],
        [124, 186, 182],
        [169, 105, 31],
      ] as const)
    : ([
        [22, 58, 66],
        [40, 110, 120],
        [92, 170, 168],
        [200, 146, 63],
      ] as const)
}

function contextColour(logT: number, theme: "dark" | "light"): [number, number, number] {
  const s = stops(theme)
  const c = Math.min(1, Math.max(0, logT))
  const seg = Math.min(s.length - 2, Math.floor(c * (s.length - 1)))
  const f = c * (s.length - 1) - seg
  const a = s[seg]
  const b = s[seg + 1]
  return [
    Math.round(a[0] + (b[0] - a[0]) * f),
    Math.round(a[1] + (b[1] - a[1]) * f),
    Math.round(a[2] + (b[2] - a[2]) * f),
  ]
}

const hex = (r: number, g: number, b: number) =>
  `#${[r, g, b].map((v) => v.toString(16).padStart(2, "0")).join("").toUpperCase()}`

/**
 * Context spectrum plus a 7x7 pixel loupe.
 *
 * Models cluster into only a few real context bands (32k / 256k / 1M), so
 * colouring each model individually produced flat blocks that read as an error.
 * Instead the bar carries a continuous scale with a hairline at each model
 * boundary — honest, and it scans as a ramp. The loupe samples the real canvas
 * pixels; nothing here is a faked colour.
 */
export function ModelCard({
  models,
  theme,
  contextMax,
  loading,
}: {
  models: Model[]
  theme: "dark" | "light"
  contextMax: number
  /** /api/models has not answered yet. Telling the reader "Tidak ada hasil"
   * before the list arrives is a lie about their filter. */
  loading: boolean
}) {
  const [filter, setFilter] = useState("")
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const wrapRef = useRef<HTMLDivElement | null>(null)
  const [loupe, setLoupe] = useState<{
    cells: string[]
    hex: string
    meta: string
    x: number
    y: number
    above: boolean
  } | null>(null)

  const sorted = [...models].sort((a, b) => (a.context || 0) - (b.context || 0))
  const ctxs = sorted.map((m) => m.context || 0).filter(Boolean)
  const minC = ctxs.length ? Math.min(...ctxs) : 0
  const maxC = ctxs.length ? Math.max(...ctxs) : 0
  const sortedKey = sorted.map((m) => m.id).join("|")

  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas || !sorted.length) return
    const w = Math.max(120, Math.round(canvas.clientWidth || 460))
    canvas.width = w
    canvas.height = 20
    const g = canvas.getContext("2d")
    if (!g) return
    g.imageSmoothingEnabled = false
    g.clearRect(0, 0, w, 20)

    const grad = g.createLinearGradient(0, 0, w, 0)
    for (let i = 0; i <= 8; i++) {
      const t = i / 8
      const rgb = contextColour(t, theme)
      grad.addColorStop(t, hex(rgb[0], rgb[1], rgb[2]))
    }
    g.fillStyle = grad
    g.fillRect(0, 0, w, 20)

    const sheen = g.createLinearGradient(0, 0, 0, 20)
    sheen.addColorStop(0, "rgba(255,255,255,.22)")
    sheen.addColorStop(0.45, "rgba(255,255,255,0)")
    sheen.addColorStop(1, "rgba(0,0,0,.18)")
    g.fillStyle = sheen
    g.fillRect(0, 0, w, 20)

    g.fillStyle = "rgba(0,0,0,.28)"
    sorted.forEach((_, i) => {
      const x = Math.round((i * w) / sorted.length)
      g.fillRect(x, 0, 1, 20)
    })
  }, [sortedKey, theme])

  function sample(clientX: number, clientY: number) {
    const canvas = canvasRef.current
    const wrap = wrapRef.current
    const spectrum = canvas?.parentElement
    if (!canvas || !wrap || !spectrum) return
    const g = canvas.getContext("2d")
    if (!g) return
    const rect = spectrum.getBoundingClientRect()
    const w = canvas.width
    const h = canvas.height
    let px = Math.floor(((clientX - rect.left) / rect.width) * w)
    let py = Math.floor(((clientY - rect.top) / rect.height) * h)
    px = Math.min(w - 1, Math.max(0, px))
    py = Math.min(h - 1, Math.max(0, py))

    const stepX = Math.max(1, Math.round(w / 300))
    const stepY = Math.max(1, Math.round(h / 12))
    const cells: string[] = []
    for (let dy = -3; dy <= 3; dy++) {
      for (let dx = -3; dx <= 3; dx++) {
        const sx = Math.min(w - 1, Math.max(0, px + dx * stepX))
        const sy = Math.min(h - 1, Math.max(0, py + dy * stepY))
        const d = g.getImageData(sx, sy, 1, 1).data
        cells.push(hex(d[0], d[1], d[2]))
      }
    }
    const centre = g.getImageData(px, py, 1, 1).data
    const idx = Math.min(
      sorted.length - 1,
      Math.max(0, Math.floor(((clientX - rect.left) / rect.width) * sorted.length)),
    )
    const m = sorted[idx]
    const wrapRect = wrap.getBoundingClientRect()
    const localY = clientY - wrapRect.top

    setLoupe({
      cells,
      hex: hex(centre[0], centre[1], centre[2]),
      meta: m ? `${tok(m.context)} · ${m.id}` : "",
      x: clientX - wrapRect.left,
      y: localY,
      above: localY > 170,
    })
  }

  const q = filter.trim().toLowerCase()
  const shown = models.filter((m) => !q || m.id.toLowerCase().includes(q))
  const ctxLabel = minC ? `${tok(minC)} → ${tok(maxC || contextMax)}` : "—"

  return (
    <>
      <div className="spectrum-wrap" ref={wrapRef}>
        <div className="spectrum-bar">
          <span className="lbl">konteks</span>
          <div
            className="spectrum"
            onMouseMove={(e) => sample(e.clientX, e.clientY)}
            onMouseLeave={() => setLoupe(null)}
          >
            <canvas ref={canvasRef} aria-hidden="true" />
          </div>
          <span className="lbl">{ctxLabel}</span>
        </div>
        {loupe && (
          <div
            className="loupe"
            style={{
              left: loupe.x,
              top: loupe.y,
              transform: loupe.above ? "translate(-50%,-100%)" : "translate(-50%,0)",
            }}
            aria-hidden="true"
          >
            <div className="grid">
              {loupe.cells.map((c, i) => (
                <i key={i} className={i === 24 ? "center" : undefined} style={{ background: c }} />
              ))}
            </div>
            <div className="cap">
              <span className="chip" style={{ background: loupe.hex }} />
              <span>{loupe.hex}</span>
              <span>{loupe.meta}</span>
            </div>
          </div>
        )}
      </div>

      <div className="field" style={{ maxWidth: 260 }}>
        <label htmlFor="model-filter">Cari model</label>
        <input
          id="model-filter"
          type="search"
          value={filter}
          placeholder="mis. deepseek"
          onChange={(e) => setFilter(e.target.value)}
        />
      </div>

      <div className="tbl-wrap scroll">
        <table>
          <thead>
            <tr>
              <th scope="col">Model</th>
              <th scope="col" className="num">
                Konteks
              </th>
              <th scope="col">Kemampuan</th>
            </tr>
          </thead>
          <tbody>
            {shown.length === 0 && (
              <tr>
                <td colSpan={3} className="empty">
                  {loading
                    ? "Memuat daftar model…"
                    : models.length === 0
                      ? "Daftar model tidak terbaca dari gateway."
                      : "Tidak ada model yang cocok dengan pencarian."}
                </td>
              </tr>
            )}
            {shown.map((m) => {
              const bits = [m.vision && "vision", m.tools && "tools"].filter(Boolean)
              return (
                <tr key={m.id}>
                  <td className="id">{m.id}</td>
                  <td className="num">{m.context ? tok(m.context) : "—"}</td>
                  <td style={{ color: "var(--txt-3)" }}>{bits.length ? bits.join(" · ") : "—"}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </>
  )
}
