import { useState } from 'react'
import { RotateCcw, XCircle } from 'lucide-react'
import { api, type Activity, type AgentInfo, type TaskRow } from '../api'
import { fmtTime, usePoll } from '../hooks'

const STATUS_PILL: Record<string, string> = { completed: 'ok', failed: 'err', interrupted: 'warn', running: 'brand', queued: '', cancelled: '' }

export default function ActivityPage() {
  const [tab, setTab] = useState<'activity' | 'tasks' | 'agents' | 'audit' | 'runs'>('activity')
  const [level, setLevel] = useState('')
  const feed = usePoll(() => api.get<Activity[]>(`/api/activity?limit=300${level ? `&level=${level}` : ''}`), 3000, [level])
  const tasks = usePoll(() => api.get<TaskRow[]>('/api/tasks?limit=200'), 3000)
  const caps = usePoll(() => api.get<{ agents: AgentInfo[] }>('/api/capabilities'))
  const audit = usePoll(() => api.get<{ id: number; ts: string; actor: string; action: string; target: string | null }[]>('/api/audit?limit=300'), 10000)
  const runs = usePoll(() => api.get<{ id: number; started_at: string; stopped_at: string | null; status: string; stop_reason: string | null }[]>('/api/system/runs?limit=50'), 10000)

  return (
    <div className="stack">
      <div className="page-head"><div><h1>Agent Activity & Logs</h1><p>Everything the system does is recorded here. Logs are redacted of credentials.</p></div></div>
      <div className="tabs">
        {(['activity', 'tasks', 'agents', 'audit', 'runs'] as const).map(t => (
          <button key={t} className={tab === t ? 'active' : ''} onClick={() => setTab(t)} style={{ textTransform: 'capitalize' }}>
            {t === 'runs' ? 'Start/Stop history' : t === 'audit' ? 'Audit trail' : t}
          </button>
        ))}
      </div>

      {tab === 'activity' && (
        <div className="card">
          <div className="card-head"><h3>Live activity</h3>
            <select className="input" style={{ width: 140 }} value={level} onChange={e => setLevel(e.target.value)}>
              <option value="">All levels</option><option value="info">Info</option><option value="warning">Warnings</option><option value="error">Errors</option>
            </select>
          </div>
          {(feed.data ?? []).map(a => (
            <div key={a.id} className="log-line">
              <span className="faint mono">{fmtTime(a.ts)}</span>
              <span className={`pill ${a.level === 'error' ? 'err' : a.level === 'warning' ? 'warn' : ''}`}>{a.level}</span>
              <span className="mono muted">{a.source}{a.task_id ? ` #${a.task_id}` : ''}</span>
              <span>{a.message}</span>
            </div>
          ))}
          {feed.data?.length === 0 && <div className="empty">No activity.</div>}
        </div>
      )}

      {tab === 'tasks' && (
        <div className="card">
          <table className="tbl">
            <thead><tr><th>#</th><th>Agent</th><th>Status</th><th>Attempts</th><th>Created</th><th>Finished</th><th>Detail</th><th /></tr></thead>
            <tbody>
              {(tasks.data ?? []).map(t => (
                <tr key={t.id}>
                  <td className="mono">{t.id}</td><td className="mono">{t.agent}</td>
                  <td><span className={`pill ${STATUS_PILL[t.status] ?? ''}`}><span className="dot" />{t.status}</span></td>
                  <td>{t.attempts}/{t.max_attempts}</td><td className="faint">{fmtTime(t.created_at)}</td><td className="faint">{fmtTime(t.finished_at)}</td>
                  <td style={{ maxWidth: 360, fontSize: 12 }} className={t.error ? '' : 'muted'}>{t.error ?? (t.result ? JSON.stringify(t.result).slice(0, 140) : '')}</td>
                  <td>
                    {['failed', 'interrupted', 'cancelled'].includes(t.status) && <button className="btn btn-sm" title="Retry" onClick={async () => { await api.post(`/api/tasks/${t.id}/retry`); tasks.reload() }}><RotateCcw size={13} /></button>}
                    {t.status === 'queued' && <button className="btn btn-sm" title="Cancel" onClick={async () => { await api.post(`/api/tasks/${t.id}/cancel`); tasks.reload() }}><XCircle size={13} /></button>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {tasks.data?.length === 0 && <div className="empty">No tasks yet.</div>}
        </div>
      )}

      {tab === 'agents' && (
        <div className="card">
          <table className="tbl">
            <thead><tr><th>Agent</th><th>Responsibility</th><th>Phase</th><th>Status</th></tr></thead>
            <tbody>
              {(caps.data?.agents ?? []).map(a => (
                <tr key={a.name}>
                  <td style={{ fontWeight: 560, whiteSpace: 'nowrap' }}>{a.title}<div className="mono faint">{a.name}</div></td>
                  <td className="muted">{a.responsibility}</td><td>P{a.phase}</td>
                  <td className="row">{a.implemented ? <span className="pill ok">implemented</span> : <span className="pill">planned</span>}
                    {a.requires_approval && <span className="pill warn">approval-gated</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {tab === 'audit' && (
        <div className="card">
          <table className="tbl"><thead><tr><th>Time</th><th>Actor</th><th>Action</th><th>Target</th></tr></thead>
            <tbody>{(audit.data ?? []).map(a => (
              <tr key={a.id}><td className="faint">{fmtTime(a.ts)}</td><td>{a.actor}</td><td className="mono">{a.action}</td><td className="mono muted">{a.target}</td></tr>
            ))}</tbody></table>
        </div>
      )}

      {tab === 'runs' && (
        <div className="card">
          <table className="tbl"><thead><tr><th>Run</th><th>Started</th><th>Stopped</th><th>Status</th><th>Reason</th></tr></thead>
            <tbody>{(runs.data ?? []).map(r => (
              <tr key={r.id}><td className="mono">#{r.id}</td><td>{fmtTime(r.started_at)}</td><td>{fmtTime(r.stopped_at)}</td>
                <td><span className={`pill ${r.status === 'running' ? 'ok' : r.status === 'crashed' ? 'warn' : ''}`}>{r.status}</span></td><td className="muted">{r.stop_reason}</td></tr>
            ))}</tbody></table>
        </div>
      )}
    </div>
  )
}
