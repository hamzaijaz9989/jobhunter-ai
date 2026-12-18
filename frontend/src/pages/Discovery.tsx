import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { Copy, MailPlus, Megaphone, Play, Plus, RefreshCw, ShieldCheck, Upload, XCircle } from 'lucide-react'
import { api, type TaskRow } from '../api'
import { usePoll } from '../hooks'
import { useToast } from '../App'
import { JobDetail, JobTable, type JobPage } from '../components/jobs'

type Summary = { by_status: Record<string, number>; by_freshness: Record<string, number>; threshold: number; recommended: number; unscored: number; needs_description: number; profiles: number; schedule: { discovery_hours: number; freshness_hours: number }; engine: string }
type Src = { key: string; name: string; enabled: boolean }
const AGENTS = ['job_discovery', 'job_matching', 'job_freshness', 'duplicate_detection']

type PostAnalysis = {
  is_hiring: boolean; signals: string[]; titles: string[]; companies: { name: string; from: string }[]
  emails: string[]; links: string[]; locations: string[]; missing: string[]; warnings: string[]
}

function RecruiterPost({ onDone }: { onDone: () => void }) {
  const toast = useToast()
  const [text, setText] = useState('')
  const [url, setUrl] = useState('')
  const [a, setA] = useState<PostAnalysis | null>(null)
  const [f, setF] = useState({ poster: '', title: '', company: '', location: '', recipient: '' })
  const [notHiring, setNotHiring] = useState(false)
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setF({ ...f, [k]: e.target.value })
  const read = async () => {
    try {
      const r = await api.post<PostAnalysis>('/api/recruiter-posts/analyse', { text, post_url: url || null })
      setA(r)
      setF({ poster: f.poster, title: r.titles[0] ?? '', company: r.companies[0]?.name ?? '', location: r.locations.join(', '),
             recipient: r.emails.length === 1 ? r.emails[0] : '' })
    } catch (err) { toast.show((err as Error).message, true) }
  }
  return (
    <div className="stack" style={{ gap: 8 }}>
      <div className="muted" style={{ fontSize: 12.5 }}>Copy a hiring post (&quot;We&apos;re hiring&hellip; send your CV to&hellip;&quot;) from LinkedIn or anywhere and paste it here. JobHunter never opens LinkedIn itself and only uses an e-mail address that is written in the post.</div>
      <textarea className="input" rows={6} value={text} onChange={e => { setText(e.target.value); setA(null) }} placeholder="Paste the whole post" />
      <div className="row wrap">
        <input className="input" style={{ flex: 1, minWidth: 220 }} value={url} onChange={e => setUrl(e.target.value)} placeholder="Link to the post (optional)" />
        <button className="btn btn-sm" disabled={text.trim().length < 20} onClick={read}>Read post</button>
      </div>
      {a && (
        <div className="stack" style={{ gap: 8 }}>
          {!a.is_hiring && <div className="banner warn">No hiring wording found in this post.</div>}
          {a.warnings.map((w, i) => <div key={i} className="banner warn">{w}</div>)}
          {a.missing.length > 0 && <div className="banner info">Not in the post: {a.missing.join(', ')}. Fill in what you know; leave the address empty if there is none.</div>}
          {a.signals.length > 0 && <div className="muted" style={{ fontSize: 12 }}>Found: {a.signals.join(' · ')}{a.companies.some(c => c.from !== 'post text') ? ` · company ${a.companies.filter(c => c.from !== 'post text').map(c => `${c.name} (${c.from})`).join(', ')}` : ''}</div>}
          <div className="grid g-2" style={{ gap: 8 }}>
            <label className="field">Job title<input className="input" value={f.title} onChange={set('title')} /></label>
            <label className="field">Company<input className="input" value={f.company} onChange={set('company')} /></label>
            <label className="field">Location<input className="input" value={f.location} onChange={set('location')} /></label>
            <label className="field">Posted by (optional)<input className="input" value={f.poster} onChange={set('poster')} placeholder="Recruiter's name" /></label>
            <label className="field">Send application to
              <select className="input" value={f.recipient} onChange={set('recipient')}>
                <option value="">{a.emails.length ? '(choose an address from the post)' : '(no address in the post)'}</option>
                {a.emails.map(e => <option key={e} value={e}>{e}</option>)}
              </select>
            </label>
          </div>
          {!a.is_hiring && <label className="row" style={{ gap: 6, fontSize: 13 }}><input type="checkbox" checked={notHiring} onChange={e => setNotHiring(e.target.checked)} />It is a vacancy, add it anyway</label>}
          <div><button className="btn btn-primary btn-sm" disabled={f.title.trim().length < 2 || !f.company.trim() || (!a.is_hiring && !notHiring)} onClick={async () => {
            try {
              const r = await api.post<{ engine: string }>('/api/recruiter-posts', {
                text, post_url: url || null, poster: f.poster || null, title: f.title, company: f.company,
                location: f.location || null, recipient: f.recipient || null, confirm_not_hiring: notHiring })
              toast.show(r.engine === 'running' ? 'Adding the vacancy and researching the company' : 'Queued - press Start and it is added')
              onDone()
            } catch (err) { toast.show((err as Error).message, true) }
          }}>Add as vacancy</button></div>
        </div>
      )}
      {toast.el}
    </div>
  )
}

function ImportPanel({ onDone }: { onDone: (id?: number) => void }) {
  const toast = useToast()
  const file = useRef<HTMLInputElement>(null)
  const [manual, setManual] = useState(false)
  const [post, setPost] = useState(false)
  const [f, setF] = useState({ title: '', company: '', location: '', url: '', description: '' })
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => setF({ ...f, [k]: e.target.value })
  return (
    <div className="card">
      <div className="card-head"><h3><MailPlus size={15} style={{ verticalAlign: -2 }} /> Import from LinkedIn, Indeed, StepStone, XING, Wellfound or anywhere else</h3></div>
      <div className="card-pad stack" style={{ gap: 10 }}>
        <div className="muted" style={{ fontSize: 12.5 }}>These marketplaces offer no search API JobHunter may use, and it never scrapes or logs in to them. Upload a <b>job-alert email</b> they sent you (save it as <span className="mono">.eml</span>), or paste a listing. With Gmail connected, alert e-mails are imported automatically.</div>
        <div className="row wrap">
          <input ref={file} type="file" accept=".eml,.html,.htm,.txt" style={{ display: 'none' }} onChange={async e => {
            const fl = e.target.files?.[0]; if (!fl) return
            const fd = new FormData(); fd.append('file', fl)
            try {
              const r = await api.upload<{ marketplace: string; new: number; updated: number; duplicate: number }>('/api/jobs/import-alert', fd)
              toast.show(`${r.marketplace}: ${r.new} new, ${r.duplicate} already known from another source, ${r.updated} seen before`)
              onDone()
            } catch (err) { toast.show((err as Error).message, true) }
            e.target.value = ''
          }} />
          <button className="btn" onClick={() => file.current?.click()}><Upload size={14} />Upload alert email</button>
          <button className="btn" onClick={() => setManual(!manual)}><Plus size={14} />Paste a listing</button>
          <button className="btn" onClick={() => setPost(!post)}><Megaphone size={14} />Paste a recruiter post</button>
        </div>
        {post && <RecruiterPost onDone={() => { setPost(false); setTimeout(() => onDone(), 2500) }} />}
        {manual && (
          <div className="stack" style={{ gap: 8 }}>
            <div className="grid g-2" style={{ gap: 8 }}>
              <label className="field">Job title<input className="input" value={f.title} onChange={set('title')} /></label>
              <label className="field">Company<input className="input" value={f.company} onChange={set('company')} /></label>
              <label className="field">Location<input className="input" value={f.location} onChange={set('location')} /></label>
              <label className="field">Listing URL (marketplace is detected)<input className="input" value={f.url} onChange={set('url')} placeholder="https://" /></label>
            </div>
            <label className="field">Full description<textarea className="input" rows={6} value={f.description} onChange={set('description')} /></label>
            <div><button className="btn btn-primary btn-sm" onClick={async () => {
              try {
                const r = await api.post<{ id: number; outcome: string }>('/api/jobs', { ...f, location: f.location || null, url: f.url || null })
                toast.show(r.outcome === 'new' ? 'Vacancy added and scored' : `Matched an existing vacancy (${r.outcome})`)
                setManual(false); setF({ title: '', company: '', location: '', url: '', description: '' }); onDone(r.id)
              } catch (err) { toast.show((err as Error).message, true) }
            }}>Add vacancy</button></div>
          </div>
        )}
      </div>
      {toast.el}
    </div>
  )
}

export default function Discovery() {
  const toast = useToast()
  const [q, setQ] = useState('')
  const [status, setStatus] = useState('active,saved')
  const [source, setSource] = useState('')
  const [sort, setSort] = useState('score')
  const [trust, setTrust] = useState('')
  const [sel, setSel] = useState<number | null>(null)
  const qs = new URLSearchParams({ status, sort, limit: '100', ...(q ? { q } : {}), ...(source ? { source } : {}), ...(trust ? { trust } : {}) }).toString()
  const page = usePoll(() => api.get<JobPage>(`/api/jobs?${qs}`), 6000, [qs])
  const sum = usePoll(() => api.get<Summary>('/api/discovery/summary'), 6000)
  const srcs = usePoll(() => api.get<Src[]>('/api/sources'))
  const tasks = usePoll(() => api.get<TaskRow[]>('/api/tasks?limit=40'), 3000)
  useEffect(() => { if (sel === null && page.data?.items.length) setSel(page.data.items[0].id) }, [page.data, sel])
  const active = (tasks.data ?? []).filter(t => AGENTS.includes(t.agent) && ['queued', 'running'].includes(t.status))
  const lastDisc = (tasks.data ?? []).find(t => t.agent === 'job_discovery' && ['completed', 'failed'].includes(t.status))
  const run = async (path: string, body: unknown, msg: string) => {
    try { const r = await api.post<{ engine: string }>(path, body); toast.show(r.engine === 'running' ? msg : `${msg} — runs after you press Start`); tasks.reload() }
    catch (e) { toast.show((e as Error).message, true) }
  }
  const s = sum.data
  const runs = (lastDisc?.result as { runs?: { source: string; status: string; error?: string; new: number; duplicates: number }[] } | null)?.runs ?? []

  return (
    <div className="stack">
      {toast.el}
      <div className="page-head">
        <div><h1>Job Discovery</h1><p>Vacancies from your enabled sources, de-duplicated across marketplaces and scored against your verified profile.</p></div>
        <div className="row">
          <button className="btn btn-primary" disabled={!s?.profiles} onClick={() => run('/api/discovery/run', {}, 'Discovery queued')}><Play size={14} />Run discovery now</button>
        </div>
      </div>
      {s && !s.profiles && <div className="banner warn">No search profile yet. <Link to="/search-config">Create one in Job Search Configuration</Link> to start discovering vacancies.</div>}
      {s && (
        <div className="grid g-4">
          <div className="card stat"><div className="label">Open vacancies</div><div className="value">{(s.by_status.active ?? 0) + (s.by_status.saved ?? 0)}</div><div className="hint">{s.by_status.saved ?? 0} shortlisted</div></div>
          <div className="card stat"><div className="label">Recommended (score ≥ {s.threshold})</div><div className="value">{s.recommended}</div><div className="hint"><Link to="/recommended">view recommended</Link></div></div>
          <div className="card stat"><div className="label">Posted in the last 14 days</div><div className="value">{(s.by_freshness.new ?? 0) + (s.by_freshness.fresh ?? 0)}</div><div className="hint">{s.by_freshness.aging ?? 0} aging · {s.by_freshness.stale ?? 0} stale · {s.by_status.expired ?? 0} expired</div></div>
          <div className="card stat"><div className="label">Need your input</div><div className="value">{s.needs_description}</div><div className="hint">description missing{s.unscored ? ` · ${s.unscored} unscored` : ''}</div></div>
        </div>
      )}
      {active.map(t => <div key={t.id} className="banner info"><RefreshCw size={14} />{t.agent.replace('_', ' ')} #{t.id} is {t.status}{s?.engine !== 'running' ? ' (press Start)' : '…'}</div>)}
      {runs.some(r => r.status !== 'ok') && (
        <div className="banner warn" style={{ display: 'block' }}>Last discovery: {runs.filter(r => r.status !== 'ok').map(r => <div key={r.source}><XCircle size={12} /> <b>{r.source}</b>: {r.status} — {r.error}</div>)}</div>
      )}
      <ImportPanel onDone={id => { page.reload(); sum.reload(); if (id) setSel(id) }} />
      <div className="row wrap" style={{ gap: 8 }}>
        <input className="input" style={{ width: 240 }} placeholder="Search title, company, location" value={q} onChange={e => setQ(e.target.value)} />
        <select className="input" style={{ width: 170 }} value={status} onChange={e => setStatus(e.target.value)}>
          <option value="active,saved">Open</option><option value="saved">Shortlisted</option><option value="dismissed">Dismissed</option><option value="expired">Expired</option><option value="all">All</option>
        </select>
        <select className="input" style={{ width: 200 }} value={source} onChange={e => setSource(e.target.value)}>
          <option value="">All sources</option>{(srcs.data ?? []).map(x => <option key={x.key} value={x.key}>{x.name}</option>)}
        </select>
        <select className="input" style={{ width: 190 }} value={trust} onChange={e => setTrust(e.target.value)}>
          <option value="">Any trust level</option><option value="verified,appears_legitimate">Verified / legitimate</option>
          <option value="needs_verification,unassessed">Not yet confirmed</option><option value="suspicious,high_risk">Suspicious / high risk</option>
        </select>
        <select className="input" style={{ width: 150 }} value={sort} onChange={e => setSort(e.target.value)}>
          <option value="score">Best match</option><option value="posted">Newest posted</option><option value="seen">Recently seen</option>
        </select>
        <div style={{ flex: 1 }} />
        <button className="btn btn-sm" onClick={() => run('/api/jobs/maintenance/verify', {}, 'Freshness check queued')}><ShieldCheck size={13} />Verify freshness</button>
        <button className="btn btn-sm" onClick={() => run('/api/jobs/maintenance/rescore', {}, 'Re-scoring queued')}><RefreshCw size={13} />Re-score</button>
        <button className="btn btn-sm" onClick={() => run('/api/jobs/maintenance/dedupe', {}, 'Duplicate scan queued')}><Copy size={13} />Find duplicates</button>
      </div>
      <div className="faint" style={{ fontSize: 12 }}>{page.data ? `${page.data.total} vacancies` : ''}</div>
      <div className="grid split" style={{ gridTemplateColumns: 'minmax(0, 1.25fr) minmax(0, 1fr)', alignItems: 'start' }}>
        <JobTable page={page.data} sel={sel} onSel={setSel} empty="No vacancies match. Run discovery, import an alert email, or widen the filters." />
        {sel !== null ? <JobDetail id={sel} onChanged={() => { page.reload(); sum.reload() }} /> : <div />}
      </div>
    </div>
  )
}
