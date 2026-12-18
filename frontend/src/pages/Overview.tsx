import { Link } from 'react-router-dom'
import { CheckCircle2, CircleAlert, CircleDashed, XCircle } from 'lucide-react'
import { api, type Activity, type EngineStatus, type ServiceHealth } from '../api'
import { fmtAgo, usePoll } from '../hooks'

type OverviewData = {
  metrics: Record<string, number | null>
  profile: { documents: number; items_verified: number; items_pending: number; open_issues: number }
  engine: EngineStatus
}

const METRICS: [string, string][] = [
  ['jobs_discovered', 'Jobs discovered'], ['relevant_jobs', 'Relevant jobs'], ['shortlisted', 'Shortlisted'],
  ['awaiting_approval', 'Awaiting approval'], ['applications_submitted', 'Applications submitted'],
  ['responses', 'Responses received'], ['interviews', 'Interviews scheduled'], ['offers', 'Offers received'],
  ['rejections', 'Rejections'],
]

export function ServiceRow({ name, s }: { name: string; s: ServiceHealth[string] }) {
  const icon = s.ok ? <CheckCircle2 size={16} color="var(--ok)" />
    : s.optional ? <CircleDashed size={16} color="var(--text-3)" /> : <XCircle size={16} color="var(--err)" />
  const label = s.ok ? (s.latency_ms !== undefined ? `online · ${s.latency_ms} ms` : 'configured')
    : s.note ?? (s.configured === false ? 'not configured' : s.error ?? 'offline')
  return (
    <div className="svc">
      <div className="row">{icon}<span style={{ fontWeight: 550, textTransform: 'capitalize' }}>{name}</span>
        {s.optional && <span className="faint" style={{ fontSize: 11.5 }}>optional</span>}</div>
      <span className="muted" style={{ fontSize: 12.5 }}>{label}</span>
    </div>
  )
}

export default function Overview() {
  const { data } = usePoll(() => api.get<OverviewData>('/api/overview'), 5000)
  const { data: status } = usePoll(() => api.get<{ services: ServiceHealth }>('/api/system/status'), 15000)
  const { data: feed } = usePoll(() => api.get<Activity[]>('/api/activity?limit=8'), 5000)
  const p = data?.profile

  return (
    <div className="stack">
      <div className="page-head">
        <div><h1>Overview</h1><p>Your job search at a glance. Figures are only shown for features that are live.</p></div>
      </div>

      {data?.engine.state === 'stopped' && (
        <div className="banner info"><CircleAlert size={16} />The engine is stopped. Agents only work after you press Start; uploads and settings still work.</div>
      )}

      <div className="grid g-4">
        {METRICS.map(([k, label]) => {
          const v = data?.metrics[k]
          return (
            <div key={k} className="card stat">
              <div className="label">{label}</div>
              {v === null || v === undefined
                ? <><div className="value na">Not available yet</div><div className="hint">Job pipeline arrives in Phase 4–7</div></>
                : <div className="value">{v}</div>}
            </div>
          )
        })}
      </div>

      <div className="grid g-3">
        <div className="card">
          <div className="card-head"><h3>Master profile</h3><Link to="/profile" className="btn btn-sm">Open</Link></div>
          <div className="card-pad">
            <dl className="kv">
              <dt>Source documents</dt><dd>{p?.documents ?? '…'}</dd>
              <dt>Verified facts</dt><dd>{p?.items_verified ?? '…'}</dd>
              <dt>Awaiting your review</dt><dd>{p?.items_pending ?? '…'}</dd>
              <dt>Open issues</dt><dd>{p?.open_issues ?? '…'}</dd>
            </dl>
            {p && p.items_verified === 0 && (
              <p className="muted" style={{ fontSize: 12.5, marginBottom: 0 }}>
                Upload your resumes and verify the extracted facts — documents are only ever generated from verified facts.
              </p>
            )}
          </div>
        </div>
        <div className="card">
          <div className="card-head"><h3>System health</h3></div>
          <div className="card-pad" style={{ paddingTop: 4, paddingBottom: 4 }}>
            {status ? Object.entries(status.services).map(([n, s]) => <ServiceRow key={n} name={n} s={s} />) : <div className="faint">Checking…</div>}
          </div>
        </div>
        <div className="card">
          <div className="card-head"><h3>Recent activity</h3><Link to="/activity" className="btn btn-sm">All logs</Link></div>
          <div>
            {(feed ?? []).map(a => (
              <div key={a.id} style={{ padding: '8px 20px', borderBottom: '1px solid var(--border)', fontSize: 12.5 }}>
                <span className={`pill ${a.level === 'error' ? 'err' : a.level === 'warning' ? 'warn' : ''}`} style={{ marginRight: 6 }}>{a.source}</span>
                {a.message}<div className="faint" style={{ fontSize: 11.5 }}>{fmtAgo(a.ts)}</div>
              </div>
            ))}
            {feed?.length === 0 && <div className="empty">No activity yet.</div>}
          </div>
        </div>
      </div>
    </div>
  )
}
