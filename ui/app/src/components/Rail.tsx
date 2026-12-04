import { Icon, type IconName } from "./Icon"

export type SectionId = "ringkasan" | "konfigurasi" | "model" | "request"

const items: { id: SectionId; label: string; icon: IconName }[] = [
  { id: "ringkasan", label: "Ringkasan", icon: "pulse" },
  { id: "konfigurasi", label: "Konfigurasi", icon: "sliders" },
  { id: "model", label: "Model", icon: "box" },
  { id: "request", label: "Request", icon: "wave" },
]

type Props = {
  section: SectionId
  onSection: (id: SectionId) => void
  theme: "dark" | "light"
  onTheme: () => void
  gatewayUp: boolean
  serviceActive: boolean
}

/**
 * Navigation, merged into the page rather than floating over it.
 *
 * The reference keeps its sidebar in the layout with a real border; the classic
 * panel floated a 68px rail over the content, which is why content needed a
 * 100px margin-left and still read as detached. Here the grid does the work.
 */
export function Rail({ section, onSection, theme, onTheme, gatewayUp, serviceActive }: Props) {
  return (
    <nav className="rail" aria-label="Navigasi panel">
      <div className="rail-brand">
        <span className="rail-mark" aria-hidden="true">
          M
        </span>
        <div>
          <b>Pool Panel</b>
          <br />
          <span>mistral-gateway</span>
        </div>
      </div>

      <div className="rail-group" aria-hidden="true">
        PANEL
      </div>
      {items.map((item) => (
        <button
          key={item.id}
          type="button"
          className="rail-item"
          aria-current={section === item.id ? "true" : undefined}
          onClick={() => onSection(item.id)}
        >
          <Icon name={item.icon} />
          <span className="label">{item.label}</span>
          {/* decorative: without aria-hidden the button's accessible name becomes
              "Request live", which then fails an exact-name lookup and reads oddly
              to a screen reader */}
          {item.id === "request" && (
            <span className="count" aria-hidden="true">
              live
            </span>
          )}
        </button>
      ))}

      <div className="rail-foot">
        <div className="rail-status" title={gatewayUp ? "gateway aktif" : "gateway mati"}>
          <span className={"dot " + (gatewayUp ? "on" : "off")} />
          <span>gateway {gatewayUp ? "aktif" : "mati"}</span>
        </div>
        <div className="rail-status" title={serviceActive ? "service aktif" : "service mati"}>
          <span className={"dot " + (serviceActive ? "on" : "off")} />
          <span>service {serviceActive ? "aktif" : "mati"}</span>
        </div>
        <button
          type="button"
          className="rail-item"
          onClick={onTheme}
          aria-label={theme === "dark" ? "Ganti ke mode terang" : "Ganti ke mode gelap"}
        >
          <Icon name={theme === "dark" ? "sun" : "moon"} />
          <span className="label">{theme === "dark" ? "Mode terang" : "Mode gelap"}</span>
        </button>
      </div>
    </nav>
  )
}
