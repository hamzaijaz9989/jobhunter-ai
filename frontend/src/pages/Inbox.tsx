import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { RefreshCw } from 'lucide-react'
import { api } from '../api'
import { fmtAgo, fmtTime, usePoll } from '../hooks'
import { useToast } from '../App'
import { StatusPill } from './Applications'

type Item = { id: number; from: string; subject: string; snippet: string | null; sent_at: string | null; classification: string; handled: boolean
  application_id: number | null; application: { id: number; status: string; title: string | null; company: string | null } | null }
type Msg = { id: number; from: string; to: string; subject: string; body: string; sent_at: string | null; classification: string; application_id: number | null; handled: boolean }

export const CLASS: Record<string, { label: string; cls: string }> = {
  interview: { label: 'Interview', cls: 'ok' }, rejection: { label: 'Rejection', cls: 'err' }, documents_request: { label: 'Documents requested', cls: 'warn' },
  acknowledgement: { label: 'Confirmation', cls: 'brand' }, job_alert: { label: 'Job alert', cls: '' }, recruiter: { label: 'Recruiter', cls: 'brand' }, other: { label: 'Other', cls: '' },
}

export default function Inbox() {
  const toast = useToast()
  const [cls, setCls] = useState('')
  const [sel, setSel] = useState<number | null>(null)
  const page = usePoll(() => api.get<{ items: Item[]; by_class: Record<string, number>; gmail: { connected: boolean; email?: string } }>(`/api/inbox${cls ? `?classification=${cls}` : ''}`), 10000, [cls])
  const apps = usePoll(() => api.get<{ items: { id: number; title: string | null; company: string | null; status: string }[] }>('/api/applications'))
  const [msg, setMsg] = useState<Msg | null>(null)
  useEffect(() => { if (sel) api.get<Msg>(`/api/inbox/${sel}`).then(setMsg); else setMsg(null) }, [sel])
  const by = page.data?.by_class ?? {}
  const patch = async (body: unknown, note: string) => {
    try { const m = await api.patch<Msg>(`/api/inbox/${sel}`, body); setMsg(m); page.reload(); toast.show(note) } catch (e) { toast.show((e as Error).message, true) }
  }
  return (
    <div className="stack">
      {toast.el}
      <div className="page-head">
        <div><h1>Gmail & Recruiter Inbox</h1><p>Job-related e-mails read from your Gmail (read-only), sorted and linked to your applications. Interview invitations and rejections update the application; job alerts become vacancies.</p></div>
        {page.data?.gmail.connected
          ? <button className="btn btn-primary" onClick={async () => { try { const r = await api.post<{ engine: string }>('/api/gmail/sync', { days: 14 }); toast.show(r.engine === 'running' ? 'Checking inbox' : 'Queued — runs after you press Start') } catch (e) { toast.show((e as Error).message, true) } }}><RefreshCw size={14} />Check inbox</button>
          : <Link className="btn btn-primary" to="/settings">Connect Gmail</Link>}
      </div>
      <div className="grid g-4">
        <div className="card stat"><div className="label">Interview invitations</div><div className="value">{by.interview ?? 0}</div></div>
        <div className="card stat"><div className="label">Documents requested</div><div className="value">{by.documents_request ?? 0}</div></div>
        <div className="card stat"><div className="label">Rejections</div><div className="value">{by.rejection ?? 0}</div></div>
        <div className="card stat"><div className="label">Job alerts read</div><div className="value">{by.job_alert ?? 0}</div><div className="hint">vacancies imported automatically</div></div>
      </div>
      <div className="row" style={{ gap: 8 }}>
        <select className="input" style={{ width: 220 }} value={cls} onChange={e => setCls(e.target.value)}>
          <option value="">All e-mails</option>
          {Object.entries(CLASS).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
        </select>
      </div>
      <div className="grid split" style={{ gridTemplateColumns: 'minmax(0, 1fr) minmax(0, 1.1fr)', alignItems: 'start' }}>
        <div className="card">
          <table className="tbl"><tbody>
            {(page.data?.items ?? []).map(m => <tr key={m.id} onClick={() => setSel(m.id)} style={{ cursor: 'pointer', background: sel === m.id ? 'var(--brand-2)' : undefined, opacity: m.handled ? 0.7 : 1 }}>
              <td style={{ width: 120 }}><span className={`pill ${CLASS[m.classification]?.cls ?? ''}`}>{CLASS[m.classification]?.label ?? m.classification}</span></td>
              <td><div style={{ fontWeight: 560 }}>{m.subject}</div><div className="faint" style={{ fontSize: 12 }}>{m.from} · {fmtAgo(m.sent_at)}{m.application ? ` · ${m.application.company}` : ''}</div></td>
            </tr>)}
          </tbody></table>
          {page.data && page.data.items.length === 0 && <div className="empty">{page.data.gmail.connected ? 'No job-related e-mails stored yet. Click “Check inbox”.' : 'Connect Gmail in Settings to see recruiter replies here.'}</div>}
        </div>
        {msg ? <div className="card">
          <div className="card-head"><h3>{msg.subject}</h3><span className={`pill ${CLASS[msg.classification]?.cls ?? ''}`}>{CLASS[msg.classification]?.label}</span></div>
          <div className="card-pad stack" style={{ gap: 8, fontSize: 13 }}>
            <div className="faint">{msg.from} → {msg.to} · {fmtTime(msg.sent_at)}</div>
            <div className="row wrap" style={{ gap: 6 }}>
              <select className="input" style={{ width: 260 }} value={msg.application_id ?? ''} onChange={e => e.target.value && patch({ application_id: Number(e.target.value) }, 'Linked to application')}>
                <option value="">Link to an application…</option>
                {(apps.data?.items ?? []).map(a => <option key={a.id} value={a.id}>{a.company} — {a.title}</option>)}
              </select>
              <select className="input" style={{ width: 190 }} value={msg.classification} onChange={e => patch({ classification: e.target.value }, 'Category changed')}>
                {Object.entries(CLASS).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
              </select>
              <button className="btn btn-sm" onClick={() => patch({ handled: !msg.handled }, msg.handled ? 'Marked open' : 'Marked done')}>{msg.handled ? 'Mark open' : 'Mark done'}</button>
              {msg.application_id && <Link className="btn btn-sm" to={`/applications?id=${msg.application_id}`}>Application</Link>}
            </div>
            {(() => { const a = page.data?.items.find(i => i.id === msg.id)?.application; return a ? <div>Application status: <StatusPill s={a.status} /></div> : null })()}
            <pre style={{ whiteSpace: 'pre-wrap', fontFamily: 'inherit', margin: 0, maxHeight: 520, overflow: 'auto' }}>{msg.body}</pre>
            <div className="faint" style={{ fontSize: 12 }}>Replies are written by you in Gmail. JobHunter never sends e-mails except an application you approved.</div>
          </div>
        </div> : <div />}
      </div>
    </div>
  )
}
