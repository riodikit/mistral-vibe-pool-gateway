import { useEffect, useState } from "react"
import { api } from "../api"
import type { Model, TestResult } from "../api"

export function AttributionTest({
  models,
  onRan,
}: {
  models: Model[]
  onRan: () => void
}) {
  const [model, setModel] = useState("")
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<TestResult | null>(null)
  const [error, setError] = useState<string | null>(null)

  // The model list arrives a moment after the first paint. Seeding useState from
  // props only at mount left the select empty and the button permanently disabled
  // on a fresh load, which reads as "the test is broken" rather than "not ready".
  useEffect(() => {
    if (models.length === 0) return
    setModel((current) =>
      current && models.some((m) => m.id === current)
        ? current
        : (models.find((m) => m.id === "mistral-small-latest")?.id ?? models[0].id),
    )
  }, [models])

  async function run() {
    if (!model) return
    setBusy(true)
    setError(null)
    setResult(null)
    try {
      const r = await api.test(model)
      setResult(r)
      onRan()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const verdictText: Record<string, string> = {
    vibe: "Pool API tidak bergerak — tagihan masuk Vibe",
    api: "Pool API bertambah — tagihan tidak masuk Vibe",
    error: "Request gagal",
  }

  return (
    <section className="card" aria-labelledby="test-h">
      <div className="card-head">
        <h2 id="test-h">Tes atribusi</h2>
        <span className="meta">satu request nyata</span>
      </div>

      <p className="muted" style={{ marginBottom: 12 }}>
        Mengukur drift saat idle, lalu mengirim satu request lewat gateway. Pool API yang tidak
        bergerak berarti tagihan masuk ke Vibe.
      </p>

      <div className="field">
        <label htmlFor="test-model">Model</label>
        <select id="test-model" value={model} onChange={(e) => setModel(e.target.value)}>
          {models.map((m) => (
            <option key={m.id} value={m.id}>
              {m.id}
            </option>
          ))}
        </select>
      </div>

      <div className="btn-row">
        <button type="button" className="btn primary" onClick={run} disabled={busy || !model}>
          {busy ? "Mengukur drift 11s…" : "Jalankan"}
        </button>
      </div>

      {error && (
        <div className="mt">
          <div className="verdict" data-v="error">
            <span className="tag">error</span>
            <span>{error}</span>
          </div>
        </div>
      )}

      {result && (
        <div className="mt">
          <div className="verdict" data-v={result.verdict}>
            <span className="tag">{result.verdict}</span>
            <span>{verdictText[result.verdict] ?? result.verdict}</span>
          </div>
          <div className="readout">
            {[
              `reply              ${result.ok ? result.reply : "ERROR"}`,
              result.error ? `error              ${result.error}` : null,
              `latency            ${result.latency_ms} ms`,
              "",
              `vibe sebelum       ${(result.before?.vibe ?? 0).toFixed(4)}%`,
              `vibe sesudah       ${(result.after?.vibe ?? 0).toFixed(4)}%`,
              `api  sebelum       ${(result.before?.api ?? 0).toFixed(4)}%`,
              `api  sesudah       ${(result.after?.api ?? 0).toFixed(4)}%`,
              "",
              `delta mentah       vibe ${(result.raw?.vibe ?? 0).toFixed(6)}  api ${(result.raw?.api ?? 0).toFixed(6)}`,
              `drift idle 11s     vibe ${(result.drift?.vibe ?? 0).toFixed(6)}  api ${(result.drift?.api ?? 0).toFixed(6)}`,
              `setelah koreksi    vibe ${(result.delta?.vibe ?? 0).toFixed(6)}  api ${(result.delta?.api ?? 0).toFixed(6)}`,
            ]
              .filter((x) => x !== null)
              .join("\n")}
          </div>
        </div>
      )}
    </section>
  )
}
