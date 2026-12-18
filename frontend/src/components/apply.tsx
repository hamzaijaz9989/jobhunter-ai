import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { Send } from 'lucide-react'
import { api } from '../api'
import { usePoll } from '../hooks'
import { useToast } from '../App'
import { METHOD, StatusPill } from '../pages/Applications'

type Suggest = { method: string; target_url: string | null; recipients: string[]; marketplace: string | null }

/** "Apply" on a vacancy: choose the channel, then JobHunter prepares everything for your approval. */
export function ApplyBox({ jobId, allowed }: { jobId: number; allowed: boolean }) {
  const toast = useToast()
  const nav = useNavigate()
  const { data: apps } = usePoll(() => api.get<{ items: { id: number; status: string; method: string }[] }>(`/api/applications?job_id=${jobId}`), 0, [jobId])
  const [open, setOpen] = useState(false)
  const [sug, setSug] = useState<Suggest | null>(null)
  const [f, setF] = useState({ method: '', target_url: '', recipient: '', recipient_note: '' })
  const current = apps?.items.find(a => !['withdrawn', 'listing_expired'].includes(a.status))
  if (current) {
    return <div className="row" style={{ gap: 8, fontSize: 13 }}>Application: <StatusPill s={current.status} /> <Link to={`/applications?id=${current.id}`}>open</Link></div>
  }
  if (!allowed) return null
  if (!open) {
    return <button className="btn btn-sm btn-primary" onClick={async () => {
      const s = await api.get<Suggest>(`/api/applications/suggest/${jobId}`)
      setSug(s); setF({ method: s.method, target_url: s.target_url ?? '', recipient: s.recipients[0] ?? '', recipient_note: '' }); setOpen(true)
    }}><Send size={13} />Apply</button>
  }
  const offVacancy = f.method === 'email' && f.recipient && !(sug?.recipients ?? []).includes(f.recipient.toLowerCase())
  return (
    <div className="card card-pad stack" style={{ gap: 8, fontSize: 13, width: '100%' }}>
      {toast.el}
      <b>Apply via</b>
      <select className="input" value={f.method} onChange={e => setF({ ...f, method: e.target.value })}>
        {Object.entries(METHOD).map(([k, v]) => <option key={k} value={k}>{v}{k === sug?.method ? ' (suggested)' : ''}</option>)}
      </select>
      {f.method === 'employer_form' && <input className="input" placeholder="Employer's application form (https://…)" value={f.target_url} onChange={e => setF({ ...f, target_url: e.target.value })} />}
      {f.method === 'marketplace_manual' && <div className="faint">You apply on {sug?.marketplace ?? 'the marketplace'} yourself; JobHunter prepares the resume and cover letter and records the application.</div>}
      {f.method === 'email' && <>
        <input className="input" placeholder="Recipient e-mail" value={f.recipient} onChange={e => setF({ ...f, recipient: e.target.value })} />
        {sug?.recipients.length ? <div className="faint">In the vacancy: {sug.recipients.join(', ')}</div> : <div className="faint">No e-mail address in the vacancy text.</div>}
        {offVacancy && <input className="input" placeholder="Where did you get this address? (required)" value={f.recipient_note} onChange={e => setF({ ...f, recipient_note: e.target.value })} />}
      </>}
      <div className="row" style={{ gap: 6 }}>
        <button className="btn btn-sm btn-primary" onClick={async () => {
          try {
            const body: Record<string, unknown> = { job_id: jobId, method: f.method }
            if (f.method === 'employer_form' && f.target_url) body.target_url = f.target_url
            if (f.method === 'email' && f.recipient) { body.recipient = f.recipient; if (f.recipient_note) body.recipient_note = f.recipient_note }
            let r: { id: number; engine: string }
            try { r = await api.post<{ id: number; engine: string }>('/api/applications', body) }
            catch (e) {
              const msg = (e as Error).message
              if (!msg.includes('possible duplicate')) throw e
              if (!confirm(`${msg.replace(/\(confirm_different_position\)/, '')}\n\nApply anyway because it is a different position?`)) return
              r = await api.post<{ id: number; engine: string }>('/api/applications', { ...body, confirm_different_position: true })
            }
            nav(`/applications?id=${r.id}`)
          } catch (e) { toast.show((e as Error).message, true) }
        }}>Prepare application</button>
        <button className="btn btn-sm btn-ghost" onClick={() => setOpen(false)}>Cancel</button>
      </div>
      <div className="faint" style={{ fontSize: 12 }}>Nothing is sent now: you review and approve everything first.</div>
    </div>
  )
}
