/** The frozen contract. Mirrors ui/server.py; change both or neither. */

export type PoolBudget = {
  usage_percentage: number
  initial_budget: number
  currency?: string
  reset_at?: string
  payg_enabled?: boolean
}

export type State = {
  gateway: {
    up: boolean
    version?: string | null
    accounts?: number | null
    serving?: string | null
    base_url?: string | null
  }
  service: { active: boolean; enabled: boolean }
  plan: Record<string, unknown> | null
  pools: { vibe: PoolBudget | null; api: PoolBudget | null }
  usage: {
    today: string | null
    totals: {
      requests: number
      prompt_tokens: number
      completion_tokens: number
      cached_tokens: number
    }
    days: DayRow[]
    span: { first: string | null; last: string | null; count: number }
    cost_basis?: string
  }
  models: { count: number; vision: number; context_max: number }
  config: {
    bind: string
    port: string | number
    attribution: boolean
    gateway_key?: string
    has_key?: boolean
    has_vibe_key?: boolean
  }
}

export type DayRow = {
  day: string
  requests: number
  prompt_tokens: number
  completion_tokens: number
  cached_tokens: number
  models: number
  accounts: string[]
  cost: { baseline: boolean; vibe: number; api: number }
}

export type Model = {
  id: string
  name: string
  context: number | null
  vision: boolean
  tools: boolean
}

export type FeedRequest = {
  id?: string | number
  ts?: string
  client?: string
  model?: string
  pool?: "vibe" | "api"
  attributed?: boolean
  stream?: boolean
  attempts?: number
  status?: "ok" | "jalan" | "putus" | "gagal" | string
  ms?: number | null
  age_ms?: number | null
  prompt_tokens?: number | null
  completion_tokens?: number | null
  error?: string | null
}

export type Feed = {
  ok: boolean
  requests?: FeedRequest[]
  summary?: {
    by_pool?: { vibe?: { requests?: number }; api?: { requests?: number } }
    last_60s?: number | null
    p50_ms?: number | null
    failed?: number | null
    tokens_in?: number | null
    tokens_out?: number | null
  }
  inflight?: number
  total_tracked?: number
  uptime_s?: number | null
  error?: string
}

export type TestResult = {
  ok: boolean
  reply: string | null
  error: string | null
  latency_ms: number
  verdict: "vibe" | "api" | "error" | string
  before?: { vibe: number | null; api: number | null }
  after?: { vibe: number | null; api: number | null }
  drift?: { vibe: number; api: number }
  raw?: { vibe: number; api: number }
  delta?: { vibe: number; api: number }
}

export type RotateResult = {
  rotated?: boolean
  gateway_key?: string
  note?: string
  error?: string
}

export class ApiError extends Error {
  status: number
  constructor(message: string, status: number) {
    super(message)
    this.status = status
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    cache: "no-store",
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  })
  const text = await res.text()
  let body: unknown = null
  try {
    body = text ? JSON.parse(text) : null
  } catch {
    body = text
  }
  if (!res.ok) {
    const msg =
      body && typeof body === "object" && "error" in body
        ? String((body as { error: unknown }).error)
        : `HTTP ${res.status}`
    throw new ApiError(msg, res.status)
  }
  return body as T
}

export const api = {
  state: () => request<State>("/api/state"),
  models: () => request<{ models?: Model[]; error?: string }>("/api/models"),
  feed: (limit = 60) => request<Feed>(`/api/requests?limit=${limit}`),
  test: (model: string) =>
    request<TestResult>("/api/test", {
      method: "POST",
      body: JSON.stringify({ model }),
    }),
  saveConfig: (body: { bind: string; port: string; attribution: boolean }) =>
    request<{ saved?: Record<string, string>; error?: string; restart_required?: boolean }>(
      "/api/config",
      { method: "POST", body: JSON.stringify(body) },
    ),
  service: (action: "start" | "stop" | "restart") =>
    request<{ ok: boolean; result?: string; state?: { active: boolean; enabled: boolean } }>(
      `/api/service/${action}`,
      { method: "POST", body: "{}" },
    ),
  rotate: () =>
    request<RotateResult>("/api/key/rotate", { method: "POST", body: "{}" }),
}
