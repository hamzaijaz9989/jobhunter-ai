import { useEffect, useState } from 'react'
import { AlertTriangle, CheckCircle2, Download, FilePlus2, RefreshCw, ShieldCheck, Sparkles, XCircle } from 'lucide-react'
import { api, type EngineStatus, type TaskRow } from '../api'
import { fmtAgo, fmtTime, usePoll } from '../hooks'
import { useToast } from '../App'

type Analysis = { method: string; language: string; seniority: string; years_required: number | null; required_skills: string[]; preferred_skills: string[] }
type Job = { id: number; title: string; company: string; location: string | null; url: string | null; created_at: string; analysis: Analysis | null; description?: string }
type Tpl = { key: string; label: string; description: string }
type ResumeRow = { id: number; job_id: number | null; version: number; template: string; language: string; filename_base: string; generation_method: string; ats_score: number | null; qa_passed: boolean | null; status: string; created_at: string; profile_hash: string; job: { title: string; company: string } | null }
type Check = { name: string; ok: boolean; weight: number; detail: string }
type Coverage = { required_present: string[]; required_missing_but_in_profile: string[]; required_missing_gaps: string[]; preferred_present: string[]; required_coverage_pct: number | null; preferred_coverage_pct: number | null; required_total: number; preferred_total: number }
type QAIssue = { location: string; text: string; problems: string[] }
type ResumeFull = ResumeRow & {
  ats_report: { score: number; pages: number; checks: Check[]; coverage: Coverage; note: string }
  qa_report: { passed: boolean; sentences_checked: number; issues_found: number; tailored_sentences_reverted: number; issues: QAIssue[]; warnings: string[]; recheck?: { at: string; stale: QAIssue[] } }
  pdf_sha256: string
}

const scoreCls = (s: number | null) => s === null ? '' : s >= 80 ? 'ok' : s >= 60 ? 'warn' : 'err'

function Chips({ items, cls }: { items: string[]; cls: string }) {
  if (!items.length) return <span className="faint">none</span>
  return <div className="row wrap" style={{ gap: 4 }}>{items.map(k => <span key={k} className={`pill ${cls}`}>{k}</span>)}</div>
}

function NewVacancy({ onCreated, onCancel }: { onCreated: (j: Job) => void; onCancel: () => void }) {
  const [f, setF] = useState({ title: '', company: '', location: '', url: '', description: '' })
  const [err, setErr] = useState<string | null>(null)
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => setF({ ...f, [k]: e.target.value })
  return (
    <div className="stack" style={{ gap: 10 }}>
      <div className="grid g-2" style={{ gap: 10 }}>
        <label className="field">Job title<input className="input" value={f.title} onChange={set('title')} /></label>
        <label className="field">Company<input className="input" value={f.company} onChange={set('company')} /></label>
        <label className="field">Location<input className="input" value={f.location} onChange={set('location')} /></label>
        <label className="field">Original URL (optional)<input className="input" value={f.url} onChange={set('url')} placeholder="https://" /></label>
      </div>
      <label className="field">Full job description (stored permanently)
        <textarea className="input" rows={8} value={f.description} onChange={set('description')} placeholder="Paste the complete vacancy text…" /></label>
      {err && <div className="banner err">{err}</div>}
      <div className="row">
        <button className="btn btn-primary btn-sm" onClick={async () => {
          try { onCreated(await api.post<Job>('/api/jobs', { ...f, location: f.location || null, url: f.url || null })) } catch (e) { setErr((e as Error).message) }
        }}>Save vacancy</button>
        <button className="btn btn-sm" onClick={onCancel}>Cancel</button>
      </div>
    </div>
  )
}

function Generator({ onQueued }: { onQueued: () => void }) {
  const toast = useToast()
  const jobs = usePoll(() => api.get<{ items: Job[] }>('/api/jobs?status=active,saved&sort=created&limit=200')
    .then(r => r.items.filter(j => !(j as Job & { needs_description?: boolean }).needs_description)))
  const tpls = usePoll(() => api.get<Tpl[]>('/api/resumes/templates'))
  const eng = usePoll(() => api.get<EngineStatus>('/api/system/engine'), 4000)
  const models = usePoll(() => api.get<{ providers: Record<string, { configured: boolean }> }>('/api/settings/models'))
  const [jobId, setJobId] = useState<number | ''>(() => Number(new URLSearchParams(window.location.search).get('job')) || '')
  const [tpl, setTpl] = useState('modern')
  const [lang, setLang] = useState<'' | 'en' | 'de'>('')
  const [ai, setAi] = useState(true)
  const [adding, setAdding] = useState(false)
  const aiReady = !!models.data && ['anthropic', 'gemini', 'openai'].some(p => models.data!.providers[p]?.configured)
  const job = jobs.data?.find(j => j.id === jobId)

  return (
    <div className="card">
      <div className="card-head"><h3><FilePlus2 size={15} style={{ verticalAlign: -2 }} /> Create a tailored resume</h3>
        {eng.data?.state !== 'running' && <span className="pill warn">Engine stopped — generation runs after Start</span>}</div>
      <div className="card-pad stack" style={{ gap: 14 }}>
        {adding ? <NewVacancy onCancel={() => setAdding(false)} onCreated={j => { setAdding(false); jobs.reload(); setJobId(j.id) }} /> : (
          <div className="row" style={{ alignItems: 'flex-end' }}>
            <label className="field" style={{ flex: 1 }}>Target vacancy
              <select className="input" value={jobId} onChange={e => setJobId(e.target.value ? Number(e.target.value) : '')}>
                <option value="">General resume (no specific vacancy)</option>
                {(jobs.data ?? []).map(j => <option key={j.id} value={j.id}>{j.company} — {j.title}</option>)}
              </select></label>
            <button className="btn" onClick={() => setAdding(true)}>+ Add vacancy</button>
          </div>
        )}
        {job?.analysis && (
          <div className="muted" style={{ fontSize: 12.5 }}>
            Last analysis ({job.analysis.method}): {job.analysis.seniority}{job.analysis.years_required ? `, ${job.analysis.years_required}+ yrs` : ''} · required: {job.analysis.required_skills.join(', ') || '—'}
          </div>
        )}
        <div className="grid g-3" style={{ gap: 10 }}>
          {(tpls.data ?? []).map(t => (
            <button key={t.key} className="card card-pad" onClick={() => setTpl(t.key)}
              style={{ textAlign: 'left', cursor: 'pointer', borderColor: tpl === t.key ? 'var(--brand)' : undefined, boxShadow: tpl === t.key ? '0 0 0 2px #c7cbff' : undefined }}>
              <div style={{ fontWeight: 600 }}>{t.label}</div><div className="muted" style={{ fontSize: 12.5 }}>{t.description}</div>
            </button>
          ))}
        </div>
        <div className="row wrap" style={{ gap: 16 }}>
          <label className="field" style={{ width: 200 }}>Language
            <select className="input" value={lang} onChange={e => setLang(e.target.value as '' | 'en' | 'de')}>
              <option value="">Auto (from vacancy)</option><option value="en">English</option><option value="de">Deutsch</option>
            </select></label>
          <label className="row" style={{ gap: 6, marginTop: 18 }}>
            <input type="checkbox" checked={ai} onChange={e => setAi(e.target.checked)} />
            <Sparkles size={14} /> AI tailoring {aiReady ? '' : <span className="faint">(no AI key — deterministic ranking will be used)</span>}
          </label>
          <div style={{ flex: 1 }} />
          <button className="btn btn-primary" style={{ marginTop: 18 }} onClick={async () => {
            try {
              const r = await api.post<{ created: boolean; note: string | null }>('/api/resumes/generate',
                { job_id: jobId || null, template: tpl, language: lang || null, use_ai: ai, force_new_version: false })
              toast.show(r.created ? 'Resume generation queued' : (r.note ?? 'Already generated'))
              onQueued()
            } catch (e) { toast.show((e as Error).message, true) }
          }}>Generate resume</button>
        </div>
        <div className="faint" style={{ fontSize: 12 }}>Only verified profile facts are used. Every AI-written sentence is fact-checked against them; unsupported text is replaced with your original wording.</div>
      </div>
      {toast.el}
    </div>
  )
}

function Detail({ id, onChanged }: { id: number; onChanged: () => void }) {
  const toast = useToast()
  const { data: r, reload } = usePoll(() => api.get<ResumeFull>(`/api/resumes/${id}`), 0, [id])
  const [tab, setTab] = useState<'ats' | 'qa'>('ats')
  if (!r) return <div className="card empty">Loading…</div>
  const cov = r.ats_report.coverage
  const act = async (fn: () => Promise<unknown>, msg: string) => { try { await fn(); toast.show(msg); reload(); onChanged() } catch (e) { toast.show((e as Error).message, true) } }
  const stale = r.qa_report.recheck?.stale ?? []
  return (
    <div className="grid split" style={{ gridTemplateColumns: 'minmax(0, 1.15fr) minmax(0, 1fr)', alignItems: 'start' }}>
      {toast.el}
      <div className="card" style={{ overflow: 'hidden' }}>
        <iframe title="Resume preview" src={`/api/resumes/${id}/file?format=pdf`} style={{ width: '100%', height: 820, border: 0, display: 'block' }} />
      </div>
      <div className="stack" style={{ gap: 12 }}>
        <div className="card card-pad stack" style={{ gap: 10 }}>
          <div>
            <h2>{r.job ? `${r.job.company} — ${r.job.title}` : 'General resume'}</h2>
            <div className="muted" style={{ fontSize: 12.5 }}>v{r.version} · {r.template} · {r.language.toUpperCase()} · {r.generation_method} · {fmtTime(r.created_at)}</div>
            <div className="mono faint" style={{ fontSize: 11 }}>{r.filename_base} · profile {r.profile_hash} · pdf sha256 {r.pdf_sha256.slice(0, 12)}</div>
          </div>
          <div className="row wrap">
            <a className="btn btn-sm" href={`/api/resumes/${id}/file?format=pdf&download=true`}><Download size={13} />PDF</a>
            <a className="btn btn-sm" href={`/api/resumes/${id}/file?format=docx`}><Download size={13} />DOCX (editable)</a>
            {r.status !== 'approved' && <button className="btn btn-sm btn-primary" onClick={() => act(() => api.patch(`/api/resumes/${id}`, { status: 'approved' }), 'Marked approved')}><CheckCircle2 size={13} />Approve</button>}
            {r.status !== 'archived' && <button className="btn btn-sm" onClick={() => act(() => api.patch(`/api/resumes/${id}`, { status: 'archived' }), 'Archived')}>Archive</button>}
            <button className="btn btn-sm" onClick={() => act(() => api.post(`/api/resumes/${id}/recheck`), 'Fact re-check queued')}><ShieldCheck size={13} />Re-check facts</button>
            <button className="btn btn-sm" onClick={() => act(() => api.post('/api/resumes/generate', { job_id: r.job_id, template: r.template, language: r.language, use_ai: true, force_new_version: true }), 'New version queued')}><RefreshCw size={13} />New version</button>
          </div>
          {stale.length > 0 && <div className="banner err"><AlertTriangle size={15} />{stale.length} sentence(s) no longer supported by your verified profile — generate a new version before using this resume.</div>}
        </div>

        <div className="card">
          <div className="tabs" style={{ padding: '0 12px', marginBottom: 0 }}>
            <button className={tab === 'ats' ? 'active' : ''} onClick={() => setTab('ats')}>ATS check <span className={`pill ${scoreCls(r.ats_score)}`}>{r.ats_score}</span></button>
            <button className={tab === 'qa' ? 'active' : ''} onClick={() => setTab('qa')}>Fact check {r.qa_passed ? <span className="pill ok">passed</span> : <span className="pill err">attention</span>}</button>
          </div>
          {tab === 'ats' && (
            <div className="card-pad stack" style={{ gap: 12 }}>
              <div>{r.ats_report.checks.map(c => (
                <div key={c.name} className="svc">
                  <div className="row">{c.ok ? <CheckCircle2 size={15} color="var(--ok)" /> : <XCircle size={15} color="var(--err)" />}<span>{c.name}</span></div>
                  <span className="muted" style={{ fontSize: 12 }}>{c.detail}</span>
                </div>))}</div>
              {cov && cov.required_total !== undefined && (
                <div className="stack" style={{ gap: 8, fontSize: 13 }}>
                  <div><b>Required keywords present</b> ({cov.required_coverage_pct ?? '—'}%)<Chips items={cov.required_present} cls="ok" /></div>
                  <div><b>Missing — but in your verified profile</b> <span className="faint">(consider a version that surfaces them)</span><Chips items={cov.required_missing_but_in_profile} cls="warn" /></div>
                  <div><b>Genuine gaps</b> <span className="faint">(not in your profile — never added)</span><Chips items={cov.required_missing_gaps} cls="err" /></div>
                  <div><b>Preferred present</b> ({cov.preferred_coverage_pct ?? '—'}%)<Chips items={cov.preferred_present} cls="brand" /></div>
                </div>
              )}
              <div className="faint" style={{ fontSize: 11.5 }}>{r.ats_report.note}</div>
            </div>
          )}
          {tab === 'qa' && (
            <div className="card-pad stack" style={{ gap: 10, fontSize: 13 }}>
              <div className="muted">{r.qa_report.sentences_checked} sentences checked · {r.qa_report.issues_found} issue(s) found · {r.qa_report.tailored_sentences_reverted} AI sentence(s) replaced by your verified wording</div>
              {[...r.qa_report.issues, ...stale].map((i, k) => (
                <div key={k} className="item-card" style={{ display: 'block' }}>
                  <div className="faint" style={{ fontSize: 11.5 }}>{i.location}</div>
                  <div style={{ textDecoration: 'line-through', color: 'var(--text-2)' }}>{i.text}</div>
                  <div style={{ color: 'var(--err)', fontSize: 12 }}>{i.problems.join(' · ')}</div>
                </div>
              ))}
              {r.qa_report.warnings.map((w, k) => <div key={k} className="banner warn"><AlertTriangle size={14} />{w}</div>)}
              {r.qa_report.issues.length === 0 && r.qa_report.warnings.length === 0 && stale.length === 0 && <div className="banner info"><ShieldCheck size={14} />Every sentence traces back to a verified profile fact.</div>}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

export default function Resumes() {
  const list = usePoll(() => api.get<ResumeRow[]>('/api/resumes'), 4000)
  const tasks = usePoll(() => api.get<TaskRow[]>('/api/tasks?limit=30'), 3000)
  const [sel, setSel] = useState<number | null>(null)
  useEffect(() => { if (sel === null && list.data?.length) setSel(list.data[0].id) }, [list.data, sel])
  const active = (tasks.data ?? []).filter(t => t.agent === 'resume_architect' && ['queued', 'running'].includes(t.status))
  const failed = (tasks.data ?? []).filter(t => t.agent === 'resume_architect' && t.status === 'failed').slice(0, 2)

  return (
    <div className="stack">
      <div className="page-head"><div><h1>Resume Library</h1><p>Tailored, ATS-checked resumes. Every file is immutable and traceable to its vacancy and profile version.</p></div></div>
      <Generator onQueued={() => { tasks.reload(); list.reload() }} />
      {active.map(t => <div key={t.id} className="banner info"><RefreshCw size={14} />Resume task #{t.id} is {t.status}…</div>)}
      {failed.map(t => <div key={t.id} className="banner err"><XCircle size={14} />Task #{t.id} failed: {t.error}</div>)}
      <div className="card">
        <table className="tbl">
          <thead><tr><th>Target</th><th>Version</th><th>Template</th><th>ATS</th><th>Facts</th><th>Method</th><th>Status</th><th>Created</th></tr></thead>
          <tbody>
            {(list.data ?? []).map(r => (
              <tr key={r.id} onClick={() => setSel(r.id)} style={{ cursor: 'pointer', background: sel === r.id ? 'var(--brand-2)' : undefined }}>
                <td style={{ fontWeight: 560 }}>{r.job ? `${r.job.company} — ${r.job.title}` : 'General resume'}</td>
                <td>v{r.version}</td><td style={{ textTransform: 'capitalize' }}>{r.template} · {r.language.toUpperCase()}</td>
                <td><span className={`pill ${scoreCls(r.ats_score)}`}>{r.ats_score ?? '—'}</span></td>
                <td>{r.qa_passed ? <span className="pill ok">verified</span> : <span className="pill err">check</span>}</td>
                <td className="mono faint">{r.generation_method}</td>
                <td><span className={`pill ${r.status === 'approved' ? 'ok' : ''}`}>{r.status}</span></td>
                <td className="faint">{fmtAgo(r.created_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {list.data?.length === 0 && <div className="empty">No resumes yet. Verify your profile facts, add a vacancy and generate your first tailored resume.</div>}
      </div>
      {sel !== null && <Detail id={sel} onChanged={list.reload} />}
    </div>
  )
}
