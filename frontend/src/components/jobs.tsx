import { useState } from 'react'
import { Link } from 'react-router-dom'
import { AlertTriangle, Bookmark, CheckCircle2, CircleSlash, Copy, ExternalLink, FileText, XCircle } from 'lucide-react'
import { api } from '../api'
import { fmtAgo, fmtTime, usePoll } from '../hooks'
import { useToast } from '../App'
import { FlagList, RiskReview, TrustBadge, type RiskFlag, type RiskGate } from './trust'
import { ApplyBox } from './apply'

export type Comp = { key: string; label: string; weight: number; score: number; points: number; detail: string }
export type MatchReport = {
  components?: Comp[]; matched_required?: string[]; missing_required?: string[]; matched_preferred?: string[]
  missing_preferred?: string[]; excluded_by?: string[]; note?: string; confidence?: string; seniority?: string
  years_required?: number | null; language?: string; computed_at?: string
}
export type JobRow = {
  id: number; title: string; company: string; location: string | null; url: string | null; apply_url: string | null
  source: string; sources?: string[]; language: string | null; created_at: string; posted_at: string | null
  last_seen_at: string | null; last_verified_at: string | null; status: string; freshness: string | null
  remote: string | null; employment_type: string | null; salary: string | null; match_score: number | null
  needs_description: boolean; company_id: number | null; trust_level: string | null; risk_count: number; match_summary: { matched_required: string[]; missing_required: string[]; excluded_by?: string[]; note?: string; confidence?: string } | null
}
export type Listing = { source: string; source_name: string; external_id: string; url: string | null; first_seen_at: string; last_seen_at: string; still_listed: boolean | null; duplicate_reason: string | null; posted_at: string | null }
export type CompanyInfo = { id: number; name: string; trust_level: string | null; computed_level: string | null; override: string | null; summary: string | null; website: string | null; research_status: string; researched_at: string | null; flags: RiskFlag[]; reasons: string[] }
export type JobFull = JobRow & { description: string; match_report: MatchReport | null; listings: Listing[]; merged_into_id: number | null; resumes: { id: number; version: number; template: string; status: string }[]
  risk_flags: RiskFlag[]; risk_gate: RiskGate; risk_ack_note: string | null; company_info: CompanyInfo | null }
export type JobPage = { total: number; items: JobRow[]; threshold: number }

const FRESH: Record<string, string> = { new: 'ok', fresh: 'ok', aging: 'warn', stale: 'err', expired: 'err', unknown: '' }

export function ScorePill({ s, thr = 60 }: { s: number | null; thr?: number }) {
  if (s === null) return <span className="pill" title="Not scored - verify your profile">—</span>
  return <span className={`pill ${s >= Math.max(thr, 75) ? 'ok' : s >= thr ? 'brand' : s >= thr - 20 ? 'warn' : 'err'}`}>{s}</span>
}

export function FreshPill({ f }: { f: string | null }) {
  return f ? <span className={`pill ${FRESH[f] ?? ''}`}>{f}</span> : null
}

export function JobTable({ page, sel, onSel, empty }: { page: JobPage | null; sel: number | null; onSel: (id: number) => void; empty: string }) {
  return (
    <div className="card">
      <table className="tbl">
        <thead><tr><th>Score</th><th>Vacancy</th><th>Location</th><th>Trust</th><th>Sources</th><th>Freshness</th><th>Posted</th></tr></thead>
        <tbody>
          {(page?.items ?? []).map(j => (
            <tr key={j.id} onClick={() => onSel(j.id)} style={{ cursor: 'pointer', background: sel === j.id ? 'var(--brand-2)' : undefined }}>
              <td><ScorePill s={j.match_score} thr={page?.threshold} /></td>
              <td>
                <div style={{ fontWeight: 560 }}>{j.title} {j.status === 'saved' && <Bookmark size={12} />}</div>
                <div className="muted" style={{ fontSize: 12.5 }}>{j.company}{j.needs_description && <span className="pill warn" style={{ marginLeft: 6 }}>description needed</span>}</div>
              </td>
              <td className="muted">{j.location ?? '—'}{j.remote && j.remote !== 'onsite' ? ` · ${j.remote}` : ''}</td>
              <td><TrustBadge level={j.trust_level} small /></td>
              <td><div className="row wrap" style={{ gap: 3 }}>{(j.sources ?? [j.source]).map(s => <span key={s} className="pill" style={{ fontSize: 11 }}>{s}</span>)}</div></td>
              <td><FreshPill f={j.freshness} /></td>
              <td className="faint">{j.posted_at ? fmtAgo(j.posted_at) : '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {page && page.items.length === 0 && <div className="empty">{empty}</div>}
    </div>
  )
}

function Bar({ v }: { v: number }) {
  return <div style={{ height: 6, background: 'var(--line, #e5e7eb)', borderRadius: 4, overflow: 'hidden' }}>
    <div style={{ width: `${Math.round(v * 100)}%`, height: '100%', background: v >= 0.7 ? 'var(--ok)' : v >= 0.4 ? 'var(--warn, #d97706)' : 'var(--err)' }} />
  </div>
}

const JOB_BOARDS = ['himalayas.app', 'remotive.com']
const onBoard = (u: string | null) => { try { const h = new URL(u ?? '').hostname; return JOB_BOARDS.some(d => h === d || h.endsWith('.' + d)) } catch { return false } }

/** The employer's own application page, when the listing is on a job board. JobHunter can fill that form for you. */
function EmployerLink({ job, onSaved }: { job: JobFull; onSaved: () => void }) {
  const toast = useToast()
  const [v, setV] = useState('')
  const [edit, setEdit] = useState(false)
  const own = job.apply_url && !onBoard(job.apply_url) ? job.apply_url : null
  if (!onBoard(job.url) && !onBoard(job.apply_url) && !edit) return null
  const save = async (url: string) => {
    try { await api.patch(`/api/jobs/${job.id}`, { apply_url: url }); toast.show(url ? 'Employer page saved' : 'Cleared'); setEdit(false); setV(''); onSaved() }
    catch (e) { toast.show((e as Error).message, true) }
  }
  return (
    <div className="banner stack" style={{ gap: 6, alignItems: 'stretch' }}>
      {toast.el}
      {own && !edit ? (
        <div className="row wrap" style={{ gap: 8 }}>
          <span>Employer's application page: <a href={own} target="_blank" rel="noreferrer noopener">{new URL(own).hostname}</a></span>
          <button className="btn btn-sm" onClick={() => { setV(own); setEdit(true) }}>Change</button>
          <button className="btn btn-sm" onClick={() => save('')}>Clear</button>
        </div>
      ) : (<>
        <div style={{ fontSize: 13 }}>This vacancy is listed on a job board. If you find the employer's own application page (open the listing → Apply), paste it here and JobHunter can fill that form for you, still only sending after your approval.</div>
        <div className="row" style={{ gap: 6 }}>
          <input className="input" placeholder="https://jobs.lever.co/company/…" value={v} onChange={e => setV(e.target.value)} />
          <button className="btn btn-sm btn-primary" disabled={!/^https?:\/\/\S+\.\S+/.test(v.trim())} onClick={() => save(v.trim())}>Save</button>
        </div>
      </>)}
    </div>
  )
}

export function JobDetail({ id, onChanged }: { id: number; onChanged: () => void }) {
  const toast = useToast()
  const { data: j, reload } = usePoll(() => api.get<JobFull>(`/api/jobs/${id}`), 8000, [id])
  const [desc, setDesc] = useState('')
  const [showDesc, setShowDesc] = useState(false)
  if (!j) return <div className="card empty">Loading…</div>
  const rep = j.match_report
  const act = async (fn: () => Promise<unknown>, msg: string) => {
    try { await fn(); toast.show(msg); reload(); onChanged() } catch (e) { toast.show((e as Error).message, true) }
  }
  return (
    <div className="stack" style={{ gap: 12 }}>
      {toast.el}
      <div className="card card-pad stack" style={{ gap: 10 }}>
        <div className="row" style={{ alignItems: 'flex-start', justifyContent: 'space-between' }}>
          <div>
            <h2>{j.title}</h2>
            <div className="muted">{j.company} · {j.location ?? 'location not stated'}{j.remote ? ` · ${j.remote}` : ''}{j.employment_type ? ` · ${j.employment_type}` : ''}</div>
            {j.salary && <div className="muted" style={{ fontSize: 12.5 }}>Salary: {j.salary}</div>}
            <div className="faint" style={{ fontSize: 12 }}>
              posted {j.posted_at ? fmtTime(j.posted_at) : 'unknown'} · last seen {j.last_seen_at ? fmtAgo(j.last_seen_at) : '—'} · verified {j.last_verified_at ? fmtAgo(j.last_verified_at) : 'never'}
            </div>
          </div>
          <div style={{ textAlign: 'right' }}><div style={{ fontSize: 30, fontWeight: 700, lineHeight: 1 }}>{j.match_score ?? '—'}</div><div className="faint" style={{ fontSize: 11 }}>match</div></div>
        </div>
        {j.status === 'merged' && <div className="banner warn"><AlertTriangle size={14} />Merged into vacancy #{j.merged_into_id} (same job on another source).</div>}
        {j.status === 'expired' && <div className="banner err"><XCircle size={14} />No source lists this vacancy any more.</div>}
        <div className="row wrap">
          {j.url && <a className="btn btn-sm" href={j.url} target="_blank" rel="noreferrer noopener"><ExternalLink size={13} />Original listing</a>}
          {j.apply_url && j.apply_url !== j.url && <a className="btn btn-sm" href={j.apply_url} target="_blank" rel="noreferrer noopener"><ExternalLink size={13} />Employer page</a>}
          {j.status !== 'saved' && j.status !== 'merged' && <button className="btn btn-sm btn-primary" onClick={() => act(() => api.patch(`/api/jobs/${id}`, { status: 'saved' }), 'Saved to shortlist')}><Bookmark size={13} />Shortlist</button>}
          {j.status === 'saved' && <button className="btn btn-sm" onClick={() => act(() => api.patch(`/api/jobs/${id}`, { status: 'active' }), 'Removed from shortlist')}>Unshortlist</button>}
          {j.status !== 'dismissed' && j.status !== 'merged' && <button className="btn btn-sm" onClick={() => act(() => api.patch(`/api/jobs/${id}`, { status: 'dismissed' }), 'Dismissed')}><CircleSlash size={13} />Not interested</button>}
          {j.status === 'dismissed' && <button className="btn btn-sm" onClick={() => act(() => api.patch(`/api/jobs/${id}`, { status: 'active' }), 'Restored')}>Restore</button>}
          {!j.needs_description && j.risk_gate.allowed && <Link className="btn btn-sm" to={`/resumes?job=${id}`}><FileText size={13} />Tailored resume</Link>}
        </div>
        {j.status !== 'merged' && <EmployerLink job={j} onSaved={() => { reload(); onChanged() }} />}
        {j.status !== 'merged' && !j.needs_description && <ApplyBox jobId={id} allowed={j.risk_gate.allowed} />}
        {j.resumes.length > 0 && <div className="faint" style={{ fontSize: 12 }}>Resumes for this vacancy: {j.resumes.map(r => `v${r.version} (${r.template}, ${r.status})`).join(', ')}</div>}
      </div>

      <div className="card">
        <div className="card-head"><h3>Employer check</h3><TrustBadge level={j.trust_level} /></div>
        <div className="card-pad stack" style={{ gap: 8, fontSize: 13 }}>
          <RiskReview jobId={id} gate={j.risk_gate} note={j.risk_ack_note} onDone={() => { reload(); onChanged() }} />
          <FlagList flags={j.risk_flags.filter(f => f.severity !== 'minor' || j.risk_flags.length < 4)} />
          {j.company_info ? (
            <div className="stack" style={{ gap: 4 }}>
              {j.company_info.research_status === 'pending'
                ? <div className="muted">{j.company_info.name} has not been researched yet. It runs automatically for relevant vacancies after discovery.</div>
                : <div>{j.company_info.summary}</div>}
              <div><Link to={`/companies?id=${j.company_info.id}`}>Company research: evidence, manual checks{j.company_info.research_status === 'pending' ? ', research now' : ''} →</Link></div>
            </div>
          ) : <div className="muted">No employer named — nothing can be verified.</div>}
        </div>
      </div>

      {j.needs_description && (
        <div className="card card-pad stack" style={{ gap: 8 }}>
          <div className="banner warn"><AlertTriangle size={14} />Only title and link are known (alert or snippet import). JobHunter does not fetch this marketplace's pages — open the listing and paste the full text to get an accurate score and a tailored resume.</div>
          <textarea className="input" rows={6} value={desc} onChange={e => setDesc(e.target.value)} placeholder="Paste the complete vacancy text…" />
          <div><button className="btn btn-sm btn-primary" disabled={desc.trim().length < 50}
            onClick={() => act(() => api.patch(`/api/jobs/${id}`, { description: desc }), 'Description saved and re-scored')}>Save description</button></div>
        </div>
      )}

      <div className="card">
        <div className="card-head"><h3>Why this score</h3><span className="faint" style={{ fontSize: 12 }}>{rep?.confidence ? `confidence: ${rep.confidence}` : ''}</span></div>
        <div className="card-pad stack" style={{ gap: 10, fontSize: 13 }}>
          {rep?.note && <div className="banner info">{rep.note}</div>}
          {(rep?.components ?? []).map(c => (
            <div key={c.key}>
              <div className="row" style={{ justifyContent: 'space-between' }}><b>{c.label}</b><span className="mono">{c.points} / {c.weight}</span></div>
              <Bar v={c.score} />
              <div className="muted" style={{ fontSize: 12 }}>{c.detail}</div>
            </div>
          ))}
          {rep?.components && (
            <div className="stack" style={{ gap: 6 }}>
              <div><b>Required skills you have</b> <span className="row wrap" style={{ gap: 4, display: 'inline-flex' }}>{(rep.matched_required ?? []).map(s => <span key={s} className="pill ok">{s}</span>)}{!rep.matched_required?.length && <span className="faint">none</span>}</span></div>
              <div><b>Required, not in your verified profile</b> <span className="row wrap" style={{ gap: 4, display: 'inline-flex' }}>{(rep.missing_required ?? []).map(s => <span key={s} className="pill err">{s}</span>)}{!rep.missing_required?.length && <span className="faint">none</span>}</span></div>
              {!!rep.missing_preferred?.length && <div><b>Nice-to-have gaps</b> <span className="row wrap" style={{ gap: 4, display: 'inline-flex' }}>{rep.missing_preferred.map(s => <span key={s} className="pill warn">{s}</span>)}</span></div>}
            </div>
          )}
        </div>
      </div>

      <div className="card">
        <div className="card-head"><h3>{j.listings.length ? `Seen on ${j.listings.length} source${j.listings.length === 1 ? '' : 's'}` : 'Source'}</h3></div>
        <div className="card-pad">
          {j.listings.length === 0 && <div className="muted" style={{ fontSize: 12.5 }}>Entered manually before source tracking existed (Phase 3).</div>}
          {j.listings.map(l => (
            <div key={`${l.source}-${l.external_id}`} className="svc">
              <div className="row">{l.still_listed === false ? <XCircle size={14} color="var(--err)" /> : <CheckCircle2 size={14} color="var(--ok)" />}
                <span>{l.source_name}</span>{l.url && <a href={l.url} target="_blank" rel="noreferrer noopener" className="faint"><ExternalLink size={12} /></a>}</div>
              <span className="muted" style={{ fontSize: 12 }}>{l.duplicate_reason ? <><Copy size={11} /> {l.duplicate_reason}</> : 'first seen here'} · {fmtAgo(l.first_seen_at)}{l.still_listed === false ? ' · no longer listed' : ''}</span>
            </div>
          ))}
        </div>
      </div>

      {j.description && (
        <div className="card">
          <div className="card-head"><h3>Original description</h3><button className="btn btn-sm btn-ghost" onClick={() => setShowDesc(!showDesc)}>{showDesc ? 'Collapse' : 'Show all'}</button></div>
          <div className="card-pad" style={{ whiteSpace: 'pre-wrap', fontSize: 13, maxHeight: showDesc ? undefined : 260, overflow: 'hidden' }}>{j.description}</div>
        </div>
      )}
    </div>
  )
}
