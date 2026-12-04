import { num, tok, uptime, clockTime } from "../format"
import type { Feed, FeedRequest } from "../api"

const statusLabel: Record<string, string> = {
  ok: "ok",
  jalan: "jalan",
  putus: "putus",
  gagal: "gagal",
}

function Row({ r }: { r: FeedRequest }) {
  const cls =
    r.status === "jalan" ? "flying" : r.status === "gagal" || r.status === "putus" ? "failed" : undefined
  const pool = r.pool === "vibe" ? "vibe" : "api"
  const status = statusLabel[r.status ?? "ok"] ?? r.status

  return (
    <tr className={cls}>
      <td className="mono">{clockTime(r.ts)}</td>
      <td title={r.client || ""}>{r.client || "—"}</td>
      <td className="mono" title={r.model || ""}>
        {r.model || "—"}
      </td>
      <td>
        <span
          className={"badge " + pool + (r.attributed ? "" : " un")}
          title={
            r.attributed
              ? "metadata.call_source=vibe_code — masuk kuota Vibe ($150)"
              : "tanpa atribusi — jatuh ke kuota API ($15)"
          }
        >
          {pool}
        </span>
      </td>
      <td className="mono">
        {r.stream ? "stream" : "json"}
        {r.attempts && r.attempts > 1 ? ` ×${r.attempts}` : ""}
      </td>
      <td className="num">
        {r.ms != null
          ? num(r.ms)
          : r.status === "jalan" && r.age_ms != null
            ? `${num(Math.round(r.age_ms / 1000))}s`
            : "—"}
      </td>
      <td className="num">{r.prompt_tokens ? num(r.prompt_tokens) : "·"}</td>
      <td className="num">{r.completion_tokens ? num(r.completion_tokens) : "·"}</td>
      <td>
        <span className={"rx-st " + (status ?? "ok")} title={r.error || undefined}>
          <span className="d" />
          {status}
        </span>
      </td>
    </tr>
  )
}

type Props = {
  feed: Feed | null
  error: string | null
  live: boolean
  paused: boolean
  onTogglePause: () => void
}

/**
 * Live traffic. The feed is an in-memory read on the gateway, so it is polled
 * every two seconds and only while this tab is visible — never folded into the
 * slow /api/state call, which reads the billing API.
 */
export function RequestFeed({ feed, error, live, paused, onTogglePause }: Props) {
  const s = feed?.summary ?? {}
  const byPool = s.by_pool ?? {}
  const vibeN = byPool.vibe?.requests ?? 0
  const apiN = byPool.api?.requests ?? 0
  const totalN = vibeN + apiN
  const rows = feed?.requests ?? []

  return (
    <section className="card" aria-labelledby="req-h">
      <div className="card-head">
        <h2 id="req-h">Request</h2>
        <div className="rx-head">
          <span className={"pill " + (live ? "on" : "off")}>
            <span className="d" />
            {paused ? "dijeda" : live ? "langsung" : "terputus"}
          </span>
          <button
            type="button"
            className="btn"
            aria-pressed={paused}
            onClick={onTogglePause}
          >
            {paused ? "Lanjutkan" : "Jeda"}
          </button>
        </div>
      </div>

      <div className="rx-stats">
        <div className="rx-stat">
          <span className="k">Pool</span>
          <span className="v">
            {totalN ? (
              <>
                <span className="pool-v">v {vibeN}</span>
                <span className="sep">/</span>
                <span style={{ color: apiN > vibeN ? "var(--bad)" : "var(--txt-2)" }}>a {apiN}</span>
              </>
            ) : (
              "—"
            )}
          </span>
        </div>
        <div className="rx-stat">
          <span className="k">Dalam proses</span>
          <span className="v">{feed?.inflight ?? "—"}</span>
        </div>
        <div className="rx-stat">
          <span className="k">60 detik</span>
          <span className="v">
            {s.last_60s ?? "—"}
            {s.last_60s != null ? "/mnt" : ""}
          </span>
        </div>
        <div className="rx-stat">
          <span className="k">p50</span>
          <span className="v">{s.p50_ms != null ? `${num(s.p50_ms)} ms` : "—"}</span>
        </div>
        <div className="rx-stat">
          <span className="k">Gagal</span>
          <span className="v">{s.failed ?? 0}</span>
        </div>
        <div className="rx-stat">
          <span className="k">Token in / out</span>
          <span className="v">
            {s.tokens_in != null ? (
              <>
                {tok(s.tokens_in)}
                <span className="sep">/</span>
                {tok(s.tokens_out)}
              </>
            ) : (
              "—"
            )}
          </span>
        </div>
      </div>

      <div className="tbl-wrap scroll">
        <table>
          <thead>
            <tr>
              <th scope="col">Jam</th>
              <th scope="col">Klien</th>
              <th scope="col">Model</th>
              <th scope="col">Pool</th>
              <th scope="col">Jalur</th>
              <th scope="col" className="num">
                ms
              </th>
              <th scope="col" className="num">
                in
              </th>
              <th scope="col" className="num">
                out
              </th>
              <th scope="col">Status</th>
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 && (
              <tr>
                <td colSpan={9} className="empty">
                  {error ?? "Belum ada request masuk."}
                </td>
              </tr>
            )}
            {rows.map((r, i) => (
              <Row key={`${r.ts}-${i}`} r={r} />
            ))}
          </tbody>
        </table>
      </div>

      <p className="foot">
        {error
          ? // "Tidak bisa menghubungi gateway: gateway tidak berjalan" doubled the
            // same sentence; the server already names the cause plainly.
            error
          : feed?.ok
            ? `Feed di memori gateway · ${feed.total_tracked ?? 0} entri tersimpan · uptime ${uptime(feed.uptime_s)}`
            : "Menunggu gateway."}
      </p>
    </section>
  )
}
