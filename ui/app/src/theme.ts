/** Theme lives on <html data-theme>, exactly as the classic panel does it.
 *
 * That is deliberate: the WebGL lens reads its colours with
 * getComputedStyle(document.documentElement), so the tokens must stay CSS
 * custom properties on the root to keep the shader alive. A React context would
 * work for the DOM but would not be visible to the shader.
 */

const KEY = "pool-panel-theme"
export type Theme = "dark" | "light"

export function readTheme(): Theme {
  try {
    const saved = localStorage.getItem(KEY)
    if (saved === "dark" || saved === "light") return saved
  } catch {
    /* private mode */
  }
  // dark is the default; the panel is meant to be dark
  return "dark"
}

export function applyTheme(theme: Theme) {
  document.documentElement.dataset.theme = theme
  try {
    localStorage.setItem(KEY, theme)
  } catch {
    /* ignore */
  }
}

export function cssVar(name: string, fallback: string): string {
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim()
  return v || fallback
}

export function prefersReducedTransparency(): boolean {
  return window.matchMedia("(prefers-reduced-transparency: reduce)").matches
}

export function prefersReducedMotion(): boolean {
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches
}
