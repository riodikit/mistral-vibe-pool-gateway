/** Number formatting, shared so every figure on the page reads the same.

 * Thousands are joined with "_" rather than a thin space or an Indonesian ".":
 * in a column of mono tabular figures, "112 244" reads as two values and
 * "5.916" reads as a decimal. Underscore is the one familiar separator nobody
 * misreads mid-number, and it is what code already uses.
 */

export const pct = (n: number | null | undefined) =>
  n == null ? "—" : `${n.toFixed(2)}%`

export const usd = (n: number | null | undefined) =>
  n == null ? "—" : `$${n.toFixed(2)}`

export function money(n: number): string {
  if (n >= 1) return `$${n.toFixed(2)}`
  return `$${n.toFixed(n < 0.01 ? 4 : 3)}`
}

export function tok(n: number | null | undefined): string {
  if (n == null) return "—"
  if (n >= 1e6) return `${(n / 1e6).toFixed(1)}M`
  if (n >= 1e3) return `${Math.round(n / 1e3)}k`
  return String(n)
}

export function num(n: number | null | undefined): string {
  if (n == null) return "—"
  return Math.round(n)
    .toString()
    .replace(/\B(?=(\d{3})+(?!\d))/g, "_")
}

export function uptime(s: number | null | undefined): string {
  if (s == null) return "—"
  if (s < 60) return `${s} detik`
  if (s < 3600) return `${Math.floor(s / 60)} menit`
  if (s < 86400)
    return `${Math.floor(s / 3600)} jam ${Math.floor((s % 3600) / 60)} mnt`
  return `${Math.floor(s / 86400)} hari`
}

export function clockTime(ts?: string): string {
  if (!ts) return "—"
  return ts
}

export const oneLine = (s: string) => s.replace(/\s+/g, " ").trim()
