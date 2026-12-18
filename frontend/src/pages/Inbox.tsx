import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { RefreshCw, Send, Sparkles } from 'lucide-react'
import { api } from '../api'
import { fmtAgo, fmtTime, usePoll } from '../hooks'
import { useToast } from '../App'
import { StatusPill } from './Applications'

type Item = { id: number; from: string; subject: string; snippet: string | null; sent_at: string | null; classification: string; handled: boolean
  application_id: number | null; application: { id: number; status: string; title: string | null; company: string | null } | null }
type Msg = { id: number; from: string; to: string; subject: string; body: string; sent_at: string | null; classification: string; application_id: number | null; handled: boolean; direction: string }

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
          </div>
        </div> : <div />}
        {msg && <div style={{ gridColumn: '1 / -1' }}><Reply key={msg.id} msg={msg} /></div>}
      </div>
    </div>
  )
}

type Draft = { id: number; to: string; subject: string; body: string; attach_resume: boolean; generation_method: string
  qa_report: { ai_pending?: boolean; sentences_removed: number; issues?: { text: string; problems: string[] }[]; warnings?: string[]; asked?: string[]; answers_used?: string[] }
  status: string; approved: boolean; placeholders: string[]; error: string | null; sent_at: string | null }

function Reply({ msg }: { msg: Msg }) {
  const toast = useToast()
  const { data, reload } = usePoll(() => api.get<Draft[]>(`/api/inbox/${msg.id}/replies`), 5000, [msg.id])
  const d = (data ?? []).find(x => x.status !== 'discarded')
  const [edit, setEdit] = useState<{ subject: string; body: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const run = async (fn: () => Promise<unknown>, note: string) => {
    setBusy(true)
    try { await fn(); toast.show(note); setEdit(null); reload() } catch (e) { toast.show((e as Error).message, true) } finally { setBusy(false) }
  }
  if (msg.direction !== 'in') return null
  const v = edit ?? (d ? { subject: d.subject, body: d.body } : null)
  return (
    <div className="card">{toast.el}
      <div className="card-head"><h3>Reply</h3><span className="faint" style={{ fontSize: 12 }}>to the sender only · sent through Gmail after your approval</span></div>
      <div className="card-pad stack" style={{ gap: 8, fontSize: 13 }}>
        {!d && <div className="row" style={{ gap: 8 }}>
          <button className="btn btn-primary" disabled={busy} onClick={() => run(() => api.post(`/api/inbox/${msg.id}/reply`, { use_ai: true }), 'Draft ready - review it')}><Sparkles size={14} />Draft a reply</button>
          <span className="faint">Uses only your verified profile and standard answers; open questions become [placeholders] for you.</span></div>}
        {d && v && <>
          {d.status === 'sent' && <div className="banner ok">Sent {fmtTime(d.sent_at)} to {d.to}.</div>}
          {d.error && <div className="banner err">{d.error}</div>}
          {d.qa_report.ai_pending && <div className="banner info">The AI version is being written (it replaces this plain draft unless you edit it first; needs JobHunter started).</div>}
          {d.qa_report.warnings?.map((w, i) => <div key={i} className="banner warn">{w}</div>)}
          <div className="faint">To: <b>{d.to}</b> · {d.generation_method === 'template' ? 'plain reply' : d.generation_method}{d.qa_report.sentences_removed > 0 && ` · ${d.qa_report.sentences_removed} unsupported sentence(s) removed`}{d.qa_report.answers_used?.length ? ` · your answers used: ${d.qa_report.answers_used.join(', ')}` : ''}</div>
          <input className="input" value={v.subject} disabled={d.status === 'sent'} onChange={e => setEdit({ ...v, subject: e.target.value })} />
          <textarea className="input" rows={10} value={v.body} disabled={d.status === 'sent'} onChange={e => setEdit({ ...v, body: e.target.value })} />
          {d.placeholders.length > 0 && !edit && <div className="banner warn">Fill in before approving: {d.placeholders.join(' · ')}</div>}
          {(d.qa_report.issues?.length ?? 0) > 0 && <details><summary className="faint" style={{ cursor: 'pointer' }}>Removed sentences</summary>{d.qa_report.issues!.map((x, i) => <div key={i} className="muted">“{x.text}” — {x.problems.join('; ')}</div>)}</details>}
          {d.status !== 'sent' && <div className="row wrap" style={{ gap: 8 }}>
            <label className="row" style={{ gap: 4 }}><input type="checkbox" checked={d.attach_resume} disabled={busy} onChange={e => run(() => api.put(`/api/replies/${d.id}`, { attach_resume: e.target.checked }), 'Saved')} />attach the resume I sent</label>
            {edit && <button className="btn" disabled={busy} onClick={() => run(() => api.put(`/api/replies/${d.id}`, edit), 'Saved')}>Save changes</button>}
            {!edit && <button className="btn btn-primary" disabled={busy || d.placeholders.length > 0 || d.status === 'sending' || d.status === 'approved'}
              onClick={() => { if (window.confirm(`Send this reply to ${d.to}?`)) run(() => api.post(`/api/replies/${d.id}/approve`), 'Approved - sending') }}>
              <Send size={14} />{d.status === 'approved' || d.status === 'sending' ? 'Sending…' : 'Approve & send'}</button>}
            <button className="btn" disabled={busy} onClick={() => run(() => api.post(`/api/inbox/${msg.id}/reply`, { use_ai: true }), 'Drafted again')}>Draft again</button>
            <button className="btn" disabled={busy} onClick={() => run(() => api.post(`/api/replies/${d.id}/discard`), 'Discarded')}>Discard</button>
          </div>}
        </>}
      </div>
    </div>
  )
}
