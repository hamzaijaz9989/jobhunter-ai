// Thin typed client for the local backend. All requests are same-origin.

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function req<T>(method: string, path: string, body?: unknown, isForm = false): Promise<T> {
  const init: RequestInit = { method, credentials: 'same-origin', headers: {} }
  if (body !== undefined) {
    if (isForm) init.body = body as FormData
    else {
      init.body = JSON.stringify(body)
      ;(init.headers as Record<string, string>)['Content-Type'] = 'application/json'
    }
  }
  const r = await fetch(path, init)
  if (!r.ok) {
    let msg = r.statusText
    try {
      const j = await r.json()
      msg = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail)
    } catch { /* not json */ }
    throw new ApiError(r.status, msg)
  }
  return (r.status === 204 ? undefined : r.json()) as Promise<T>
}

export const api = {
  get: <T>(p: string) => req<T>('GET', p),
  post: <T>(p: string, b?: unknown) => req<T>('POST', p, b ?? {}),
  put: <T>(p: string, b: unknown) => req<T>('PUT', p, b),
  patch: <T>(p: string, b: unknown) => req<T>('PATCH', p, b),
  del: <T>(p: string) => req<T>('DELETE', p),
  upload: <T>(p: string, fd: FormData) => req<T>('POST', p, fd, true),
}

/** Exchange the one-time ?session= launch token for an HttpOnly cookie. */
export async function establishSession(): Promise<void> {
  const url = new URL(window.location.href)
  const tok = url.searchParams.get('session')
  if (!tok) return
  await api.post('/api/session/exchange', { token: tok })
  url.searchParams.delete('session')
  window.history.replaceState({}, '', url.toString())
}

// ------------------------------------------------------------------ types
export type EngineStatus = {
  state: 'stopped' | 'running' | 'stopping'
  run_id: number | null
  started_at: string | null
  running_tasks: { task_id: number; agent: string; started_at: string | null }[]
  task_counts: Record<string, number>
}
export type ServiceHealth = Record<string, { ok: boolean; optional?: boolean; configured?: boolean; error?: string; latency_ms?: number; note?: string; url?: string }>
export type Section = { id: string; title: string; phase: number; implemented: boolean }
export type AgentInfo = { name: string; title: string; responsibility: string; phase: number; implemented: boolean; requires_approval: boolean }
export type Activity = { id: number; ts: string; level: string; source: string; message: string; data: unknown; task_id: number | null }
export type TaskRow = { id: number; agent: string; status: string; attempts: number; max_attempts: number; error: string | null; result: Record<string, unknown> | null; payload: Record<string, unknown>; created_at: string; started_at: string | null; finished_at: string | null }
export type Doc = { id: number; filename: string; kind: string; size_bytes: number; uploaded_at: string; extraction_status: string; extraction_method: string | null; error: string | null; text_chars: number }
export type ProfileItem = { id: number; category: string; data: Record<string, unknown>; status: string; confidence: number; origin: string; source_document_id: number | null; source_excerpt: string | null; verified_at: string | null }
export type Issue = { id: number; kind: string; message: string; item_ids: number[]; status: string; created_at: string }
