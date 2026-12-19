import { Link } from 'react-router-dom'
import { BriefcaseBusiness, CheckCircle2, ExternalLink, Keyboard, Megaphone, RotateCcw, Search, UserSearch } from 'lucide-react'
import { api } from '../api'
import { usePoll } from '../hooks'
import { useToast } from '../App'

type S = { id: string; kind: 'posts' | 'jobs' | 'recruiters' | 'other'; label: string; query: string; url: string; note: string
  done_today: boolean; opened: number; captures: number; last_opened: string | null }
type Plan = { day: string; settings: { period: string; kinds: string[]; max_titles: number }; searches: S[]
  done_today: number; total: number; profiles: number; titles: number; titles_used: number }
type Cap = { id: number }

const KINDS: [S['kind'], string, typeof Search, string][] = [
  ['posts', 'Hiring posts', Megaphone, 'Recruiters and HR people posting "we are hiring" or "send your CV". Scroll the results and press Ctrl+Alt+Z on each good post.'],
  ['jobs', 'LinkedIn Jobs', BriefcaseBusiness, 'Job ads posted recently, newest first. Open the good ones and press Ctrl+Alt+Z on the job description, or apply on LinkedIn yourself.'],
  ['recruiters', 'Recruiters to follow', UserSearch, 'HR and talent people in your city and field. Follow the relevant ones once: LinkedIn then puts their hiring posts in your own feed every day.'],
  ['other', 'Also on Indeed', Search, 'The same searches on Indeed Pakistan.'],
]

export default function Find() {
  const toast = useToast()
  const plan = usePoll(() => api.get<Plan>('/api/finder'), 10000)
  const caps = usePoll(() => api.get<Cap[]>('/api/captures?status=new'), 5000)
  const p = plan.data
  const opened = async (s: S) => { try { await api.post(`/api/finder/${s.id}/opened`); plan.reload() } catch (e) { toast.show((e as Error).message, true) } }
  const openNext = () => {
    const next = p?.searches.find(s => !s.done_today && p.settings.kinds.includes(s.kind))
    if (!next) { toast.show('All of today\'s searches are done. Come back tomorrow, or start the list again.'); return }
    window.open(next.url, '_blank', 'noopener,noreferrer')
    void opened(next)
  }
  const setSettings = async (patch: Partial<Plan['settings']>) => {
    if (!p) return
    try { await api.put('/api/finder/settings', { ...p.settings, ...patch }); plan.reload() } catch (e) { toast.show((e as Error).message, true) }
  }
  const pct = p && p.total ? Math.round(100 * p.done_today / p.total) : 0
  return (
    <div className="stack">
      {toast.el}
      <div className="page-head">
        <div><h1>Find on LinkedIn</h1><p>Your daily searches, written for you from your job titles and cities. You open them in your own browser; JobHunter never contacts LinkedIn.</p></div>
        <div className="row">
          <button className="btn btn-primary" disabled={!p?.total} onClick={openNext}><ExternalLink size={14} />Open next search</button>
        </div>
      </div>
      {p && !p.profiles && <div className="banner warn">No search profile yet. <Link to="/search-config">Add your job titles and cities in Job Search Configuration</Link> and the searches appear here.</div>}
      {p && p.total > 0 && (
        <div className="card"><div className="card-pad stack" style={{ gap: 10 }}>
          <div className="row wrap" style={{ gap: 12 }}>
            <b>Today: {p.done_today} of {p.total} searches opened</b>
            <div style={{ flex: 1, minWidth: 160, height: 8, borderRadius: 4, background: 'var(--surface-2)' }}>
              <div style={{ width: `${pct}%`, height: 8, borderRadius: 4, background: 'var(--brand)' }} />
            </div>
            <Link to="/discovery" className="pill brand">{(caps.data ?? []).length} captured post{(caps.data ?? []).length === 1 ? '' : 's'} to review</Link>
          </div>
          <div className="muted" style={{ fontSize: 12.5 }}>
            <Keyboard size={13} style={{ verticalAlign: -2 }} /> How it works: click <b>Open next search</b>, scroll the results at your own pace, and press <b>Ctrl+Alt+Z</b> on every relevant post (switch the capture key on in Job Discovery once). JobHunter reads the post, scores it, and prepares your resume, cover letter and Gmail draft when you add it. Searches that found posts for you move up.
          </div>
          <div className="row wrap" style={{ gap: 8 }}>
            <select className="input" style={{ width: 170 }} value={p.settings.period} onChange={e => setSettings({ period: e.target.value })}>
              <option value="past-24h">Posted in the last 24 hours</option><option value="past-week">Posted in the last week</option>
            </select>
            <select className="input" style={{ width: 200 }} value={p.settings.max_titles} onChange={e => setSettings({ max_titles: Number(e.target.value) })}>
              {[...[6, 9, 15, 24, 45].filter(n => n < p.titles), Math.max(p.settings.max_titles, p.titles)].filter((n, i, a) => a.indexOf(n) === i).map(n => <option key={n} value={n}>{n >= p.titles ? `All ${p.titles} job titles` : `First ${n} of your ${p.titles} job titles`}</option>)}
            </select>
            {KINDS.map(([k, label]) => (
              <label key={k} className="row" style={{ gap: 5, fontSize: 13 }}>
                <input type="checkbox" checked={p.settings.kinds.includes(k)} onChange={e => setSettings({ kinds: e.target.checked ? [...p.settings.kinds, k] : p.settings.kinds.filter(x => x !== k) })} />{label}
              </label>
            ))}
            <div style={{ flex: 1 }} />
            <button className="btn btn-sm" onClick={async () => { await api.post('/api/finder/reset'); plan.reload() }}><RotateCcw size={13} />Start today&apos;s list again</button>
          </div>
        </div></div>
      )}
      {p && KINDS.filter(([k]) => p.settings.kinds.includes(k)).map(([k, label, Icon, help]) => {
        const rows = p.searches.filter(s => s.kind === k)
        if (!rows.length) return null
        return (
          <div key={k} className="card">
            <div className="card-head"><h3><Icon size={15} style={{ verticalAlign: -2 }} /> {label}</h3>
              <span className="faint" style={{ fontSize: 12 }}>{rows.filter(r => r.done_today).length} of {rows.length} opened today</span></div>
            <div className="card-pad stack" style={{ gap: 6 }}>
              <div className="muted" style={{ fontSize: 12.5 }}>{help}</div>
              {rows.map(s => (
                <div key={s.id} className="row wrap" style={{ gap: 8, padding: '6px 0', borderTop: '1px solid var(--border)', opacity: s.done_today ? 0.6 : 1 }}>
                  {s.done_today ? <CheckCircle2 size={15} color="var(--ok)" /> : <span style={{ width: 15 }} />}
                  <div style={{ flex: 1, minWidth: 260 }}>
                    <div style={{ fontSize: 13.5, fontWeight: 560 }}>{s.label}</div>
                    <div className="faint mono" style={{ fontSize: 11, overflowWrap: 'anywhere' }}>{s.query}</div>
                  </div>
                  {s.captures > 0 && <span className="pill ok">found {s.captures} post{s.captures === 1 ? '' : 's'}</span>}
                  {s.done_today && <button className="btn btn-sm" title="Mark as not opened" onClick={async () => { await api.post(`/api/finder/${s.id}/undo`); plan.reload() }}>Undo</button>}
                  <a className={`btn btn-sm ${s.done_today ? '' : 'btn-primary'}`} href={s.url} target="_blank" rel="noopener noreferrer" onClick={() => void opened(s)}><ExternalLink size={13} />Open</a>
                </div>
              ))}
            </div>
          </div>
        )
      })}
    </div>
  )
}
