import { useState } from "react"
import { api } from "../api"
import { Icon } from "./Icon"
import type { State } from "../api"

type Props = {
  state: State
  onSaved: () => void
  onNotice: (msg: string) => void
}

export function Config({ state, onSaved, onNotice }: Props) {
  const [bind, setBind] = useState(state.config.bind)
  const [port, setPort] = useState(String(state.config.port))
  const [attr, setAttr] = useState(state.config.attribution)
  const [busy, setBusy] = useState(false)
  const [newKey, setNewKey] = useState<string | null>(null)
  const [copied, setCopied] = useState(false)

  const service = state.service

  async function save() {
    setBusy(true)
    try {
      const r = await api.saveConfig({ bind, port, attribution: attr })
      if (r.error) onNotice(r.error)
      else onNotice("Tersimpan. Restart gateway untuk menerapkan.")
      onSaved()
    } catch (err) {
      onNotice((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function serviceAction(action: "start" | "stop" | "restart") {
    setBusy(true)
    try {
      await api.service(action)
      onNotice(`Service: ${action} dikirim.`)
      onSaved()
    } catch (err) {
      onNotice((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function rotate() {
    if (!window.confirm("Buat GATEWAY_KEY baru? Semua klien harus diperbarui.")) return
    setBusy(true)
    setCopied(false)
    try {
      const r = await api.rotate()
      if (r.error) onNotice(r.error)
      else if (r.gateway_key) setNewKey(r.gateway_key)
      onSaved()
    } catch (err) {
      onNotice((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function copyKey() {
    if (!newKey) return
    try {
      await navigator.clipboard.writeText(newKey)
      setCopied(true)
    } catch {
      onNotice("Tidak bisa menyalin otomatis — salin manual dari kotak di atas.")
    }
  }

  return (
    <section className="card" id="konfigurasi" aria-labelledby="cfg-h">
      <div className="card-head">
        <h2 id="cfg-h">Konfigurasi</h2>
        <span className="meta">
          {service.active ? (service.enabled ? "aktif" : "aktif · manual") : "mati"}
        </span>
      </div>

      <div className="field">
        <label htmlFor="i-bind">BIND</label>
        <input
          id="i-bind"
          type="text"
          value={bind}
          spellCheck={false}
          onChange={(e) => setBind(e.target.value)}
        />
        <div className="hint">
          127.0.0.1 hanya mesin ini. 0.0.0.0 terbuka ke LAN dan wajib GATEWAY_KEY.
        </div>
      </div>

      <div className="field">
        <label htmlFor="i-port">PORT</label>
        <input
          id="i-port"
          type="number"
          min={1}
          max={65535}
          value={port}
          onChange={(e) => setPort(e.target.value)}
        />
      </div>

      <div className="row">
        <div>
          <div className="t" id="attr-label">
            Atribusi ke pool Vibe
          </div>
          <div className="d">Menyisipkan metadata.call_source saat request diteruskan</div>
        </div>
        <button
          type="button"
          className="switch"
          role="switch"
          aria-checked={attr}
          aria-labelledby="attr-label"
          onClick={() => setAttr((v) => !v)}
        />
      </div>

      <div className="btn-row mt">
        <button type="button" className="btn primary" onClick={save} disabled={busy}>
          Simpan
        </button>
        <span className="muted">perubahan butuh restart</span>
      </div>

      <div className="btn-row sep-top">
        <button type="button" className="btn" onClick={() => serviceAction("start")} disabled={busy}>
          <Icon name="play" /> Mulai
        </button>
        <button type="button" className="btn" onClick={() => serviceAction("stop")} disabled={busy}>
          <Icon name="stop" /> Hentikan
        </button>
        <button
          type="button"
          className="btn"
          onClick={() => serviceAction("restart")}
          disabled={busy}
        >
          <Icon name="restart" /> Restart
        </button>
        <button type="button" className="btn danger" onClick={rotate} disabled={busy}>
          <Icon name="key" /> Rotasi key
        </button>
      </div>

      {newKey && (
        <div className="sep-top key-reveal">
          <div className="verdict" data-v="vibe">
            <span className="tag">key baru</span>
            <span>Kunci ini hanya tampil sekali. Simpan sekarang.</span>
          </div>
          <div className="key-box">
            <code>{newKey}</code>
            <button type="button" className="btn" onClick={copyKey}>
              <Icon name={copied ? "check" : "copy"} /> {copied ? "Tersalin" : "Salin"}
            </button>
          </div>
          <p className="muted mt">
            Semua klien harus diperbarui. Panel tetap berjalan karena membaca gateway.env
            langsung dari disk.
          </p>
        </div>
      )}
    </section>
  )
}
