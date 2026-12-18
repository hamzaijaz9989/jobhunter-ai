import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Award, Languages, Sparkles, Target, TrendingUp } from 'lucide-react'
import { api } from '../api'
import { fmtTime, usePoll } from '../hooks'
import { useToast } from '../App'

type Skill = { key: string; skill: string; required_in: number; preferred_in: number; share: number; in_profile: boolean
  examples: { job_id: number; title: string; company: string }[] }
type Rec = { type: string; title: string; why: string; action: string; evidence: string[]; priority: string }
type Data = {
  evidence: {
    generated_at: string; window_days: number; jobs_analysed: number; note: string | null
    missing_skills: Skill[]; matched_skills: Skill[]
    experience: { your_years: number; jobs_stating_years: number; median_years_required: number | null; jobs_above_your_years: number; seniority: Record<string, number> }
    certifications: { key: string; name: string; mentioned_in: number }[]
    languages: { key: string; language: string; mentioned_in: number; in_profile: boolean }[]
    rejection_feedback: { rejections: number; missing_requirements: { skill: string; count: number }[] }
  }
  baseline: Rec[]
  advice: { generated_at: string; method: string; recommendations: Rec[]; dropped_without_evidence: string[]; warning: string | null; jobs_analysed: number } | null
}
const PRIO: Record<string, string> = { high: 'warn', medium: 'brand', low: '' }

export default function Career() {
  const toast = useToast()
  const [days, setDays] = useState(60)
  const { data, reload } = usePoll(() => api.get<Data>(`/api/career?days=${days}`), 15000, [days])
  if (!data) return <div className="card empty">Loading…</div>
  const ev = data.evidence
  const recs = data.advice?.recommendations?.length ? data.advice.recommendations : data.baseline
  const n = ev.jobs_analysed || 1
  return (
    <div className="stack">
      {toast.el}
      <div className="page-head">
        <div><h1>Career Recommendations</h1><p>What relevant vacancies ask for that your verified profile does not show yet — counted from real job descriptions, not guesses. Nothing is added to your profile automatically: add a skill only once you really have it.</p></div>
        <div className="row" style={{ gap: 6 }}>
          <select className="input" style={{ width: 150 }} value={days} onChange={e => setDays(Number(e.target.value))}>
            {[30, 60, 90, 180].map(d => <option key={d} value={d}>last {d} days</option>)}
          </select>
          <button className="btn btn-primary" onClick={async () => {
            try { const r = await api.post<{ engine: string }>('/api/career/advice', { days }); toast.show(r.engine === 'running' ? 'Generating advice…' : 'Queued - runs when you press Start'); setTimeout(reload, 8000) } catch (e) { toast.show((e as Error).message, true) }
          }}><Sparkles size={14} />Generate AI advice</button>
        </div>
      </div>
      {ev.note && <div className="banner warn">{ev.note}</div>}

      <div className="card"><div className="card-head"><h3><Target size={15} style={{ verticalAlign: -2 }} /> Recommendations</h3>
        <span className="faint" style={{ fontSize: 12 }}>{data.advice?.recommendations?.length ? `AI advice (${data.advice.method}) · ${fmtTime(data.advice.generated_at)}` : 'evidence-based, without AI'}</span></div>
        <div className="card-pad stack" style={{ gap: 10, fontSize: 13 }}>
          {data.advice?.warning && <div className="banner warn">{data.advice.warning}</div>}
          {recs.length === 0 && <div className="muted">No gaps found in the analysed vacancies.</div>}
          {recs.map((r, i) => <div key={i} className="stack" style={{ gap: 3, paddingBottom: 8, borderBottom: '1px solid var(--border)' }}>
            <div className="row" style={{ gap: 8 }}><span className={`pill ${PRIO[r.priority] ?? ''}`}>{r.priority}</span><span className="pill">{r.type}</span><b>{r.title}</b></div>
            <div className="muted">{r.why}</div>
            <div>{r.action}</div>
            <div className="faint" style={{ fontSize: 11.5 }}>evidence: {r.evidence.join(', ')}</div>
          </div>)}
          {(data.advice?.dropped_without_evidence?.length ?? 0) > 0 && <div className="faint" style={{ fontSize: 12 }}>Dropped {data.advice!.dropped_without_evidence.length} AI suggestion(s) that cited no evidence: {data.advice!.dropped_without_evidence.join('; ')}</div>}
        </div>
      </div>

      <div className="card">
        <div className="card-head"><h3><TrendingUp size={15} style={{ verticalAlign: -2 }} /> Most requested skills you don't show yet</h3><span className="faint" style={{ fontSize: 12 }}>{ev.jobs_analysed} relevant vacancies · last {ev.window_days} days</span></div>
        <table className="tbl">
          <thead><tr><th>Skill / tool</th><th style={{ width: 220 }}>Share of vacancies</th><th>Required</th><th>Nice to have</th><th>Examples</th></tr></thead>
          <tbody>{ev.missing_skills.map(m => <tr key={m.key}>
            <td style={{ fontWeight: 560 }}>{m.skill}</td>
            <td><div className="row" style={{ gap: 8 }}><div style={{ flex: 1, height: 8, background: 'var(--surface-2)', borderRadius: 4 }}><div style={{ width: `${Math.round(m.share * 100)}%`, height: '100%', background: 'var(--brand)', borderRadius: 4 }} /></div><span style={{ width: 36, textAlign: 'right' }}>{Math.round(m.share * 100)}%</span></div></td>
            <td>{m.required_in}</td><td>{m.preferred_in}</td>
            <td className="faint" style={{ fontSize: 12 }}>{m.examples.map(x => <div key={x.job_id}><Link to={`/discovery?id=${x.job_id}`}>{x.title}</Link> · {x.company}</div>)}</td></tr>)}</tbody>
        </table>
        {ev.missing_skills.length === 0 && <div className="empty">No frequently requested skill is missing from your verified profile.</div>}
        {ev.matched_skills.length > 0 && <div className="card-pad" style={{ fontSize: 12.5 }}><span className="faint">Requested skills you already have: </span>{ev.matched_skills.map(m => <span key={m.key} className="pill ok" style={{ margin: 2 }}>{m.skill} · {m.required_in + m.preferred_in}</span>)}</div>}
      </div>

      <div className="grid g-3">
        <div className="card"><div className="card-head"><h3>Experience level</h3></div>
          <div className="card-pad stack" style={{ gap: 6, fontSize: 13 }}>
            <div>Your verified experience: <b>{ev.experience.your_years} years</b></div>
            <div>{ev.experience.jobs_stating_years} vacancies state years; median <b>{ev.experience.median_years_required ?? '—'}</b>; {ev.experience.jobs_above_your_years} ask for more than you have.</div>
            <div className="faint" style={{ fontSize: 12 }}>Seniority: {Object.entries(ev.experience.seniority).map(([k, v]) => `${k} ${Math.round(v / n * 100)}%`).join(' · ')}</div>
          </div>
        </div>
        <div className="card"><div className="card-head"><h3><Award size={14} style={{ verticalAlign: -2 }} /> Certifications mentioned</h3></div>
          <table className="tbl"><tbody>{ev.certifications.map(c => <tr key={c.key}><td>{c.name}</td><td className="faint">{c.mentioned_in}×</td></tr>)}</tbody></table>
          {ev.certifications.length === 0 && <div className="empty">None mentioned repeatedly.</div>}
        </div>
        <div className="card"><div className="card-head"><h3><Languages size={14} style={{ verticalAlign: -2 }} /> Languages required</h3></div>
          <table className="tbl"><tbody>{ev.languages.map(l => <tr key={l.key}><td>{l.language}</td><td className="faint">{l.mentioned_in}×</td><td>{l.in_profile ? <span className="pill ok">you have it</span> : <span className="pill">not in profile</span>}</td></tr>)}</tbody></table>
          {ev.languages.length === 0 && <div className="empty">No language requirements detected.</div>}
        </div>
      </div>

      <div className="card"><div className="card-head"><h3>Feedback from rejections</h3></div>
        <div className="card-pad" style={{ fontSize: 13 }}>
          {ev.rejection_feedback.rejections === 0 ? <span className="muted">No rejections recorded yet.</span> : <>
            {ev.rejection_feedback.rejections} rejection(s). Requirements you were missing in those vacancies: {ev.rejection_feedback.missing_requirements.map(m => `${m.skill} (${m.count})`).join(', ') || 'none recorded'}.
          </>}
        </div>
      </div>
    </div>
  )
}
