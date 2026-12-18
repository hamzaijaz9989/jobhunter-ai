import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { GraduationCap, Mic, RefreshCw, Sparkles } from 'lucide-react'
import { api } from '../api'
import { fmtTime, usePoll } from '../hooks'
import { useToast } from '../App'

type Item = { application_id: number; title: string; company: string; status: string; interview_at: string | null
  eligible: boolean; reason: string | null; prep: { id: number; version: number; created_at: string; generation_method: string; questions: number } | null }
type Q = { id: string; category: string; question: string; why: string; answer: { text: string; source_ids: number[] }[]
  talking_points: { text: string; source_id: number }[]; note: string | null }
type Feedback = { words: number; strengths: string[]; improvements: string[] }
type AIFeedback = { score?: number | null; strengths?: string[]; improvements?: string[]; follow_up_question?: string | null; model?: string; error?: string }
type Attempt = { id: number; question: string; answer: string; feedback: Feedback; ai_feedback: AIFeedback | null; created_at: string }
type Detail = { application_id: number; eligible: boolean; reason: string | null; status: string; interview_at: string | null; pending: boolean
  prep: null | { id: number; version: number; trigger: string | null; generation_method: string; created_at: string
    qa_report: { sentences_checked: number; sentences_removed: number; warnings?: string[] }
    content: { job: { title: string; company: string; source: string; description: string }
      company: null | { name: string; website: string | null; summary: string | null; trust_level: string; evidence: { check: string; detail: string; url?: string }[] }
      resume: { archived_files: string[]; version: number | null; template: string | null; experience: { title: string; employer: string; start: string; end: string | null }[] }
      analysis: { seniority?: string; years_required?: number | null; required_skills?: string[]; preferred_skills?: string[] }
      questions: Q[]; questions_to_ask: { question: string; why: string }[] }
    attempts: Attempt[] } }

const CATS: Record<string, string> = { motivation: 'Motivation', role: 'Role & requirements', technical: 'Technical / practical', behavioral: 'Behavioural', gap: 'Gaps — answer honestly' }

function Mock({ aid, questions, attempts, reload }: { aid: number; questions: Q[]; attempts: Attempt[]; reload: () => void }) {
  const toast = useToast()
  const [i, setI] = useState(0)
  const [ans, setAns] = useState('')
  const [fb, setFb] = useState<Feedback | null>(null)
  const [ai, setAi] = useState(true)
  const q = questions[i]
  if (!q) return null
  return (
    <div className="card">{toast.el}
      <div className="card-head"><h3><Mic size={15} style={{ verticalAlign: -2 }} /> Mock interview</h3><span className="faint" style={{ fontSize: 12 }}>question {i + 1} of {questions.length}</span></div>
      <div className="card-pad stack" style={{ gap: 8 }}>
        <div className="row" style={{ gap: 8 }}><span className="pill">{CATS[q.category] ?? q.category}</span><b style={{ fontSize: 15 }}>{q.question}</b></div>
        <textarea className="input" rows={6} placeholder="Type your answer as you would say it…" value={ans} onChange={e => setAns(e.target.value)} />
        <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
          <button className="btn btn-primary" disabled={!ans.trim()} onClick={async () => {
            try { const r = await api.post<{ feedback: Feedback; engine: string }>(`/api/interviews/${aid}/mock`, { question_id: q.id, question: q.question, answer: ans, ai }); setFb(r.feedback)
              if (ai) toast.show(r.engine === 'running' ? 'Coach feedback on its way…' : 'Coach feedback queued - runs when you press Start')
              reload(); if (ai) setTimeout(reload, 9000) } catch (e) { toast.show((e as Error).message, true) }
          }}>Get feedback</button>
          <button className="btn" onClick={() => { setI((i + 1) % questions.length); setAns(''); setFb(null) }}>Next question</button>
          <button className="btn" onClick={() => { setI(Math.floor(Math.random() * questions.length)); setAns(''); setFb(null) }}>Random</button>
          <label className="row faint" style={{ gap: 4, fontSize: 12 }}><input type="checkbox" checked={ai} onChange={e => setAi(e.target.checked)} />also ask the AI coach</label>
        </div>
        {fb && <div className="grid g-2" style={{ fontSize: 13 }}>
          <div><b>Good</b>{fb.strengths.length ? fb.strengths.map((s, k) => <div key={k} style={{ color: 'var(--ok)' }}>✓ {s}</div>) : <div className="faint">—</div>}</div>
          <div><b>Improve</b>{fb.improvements.length ? fb.improvements.map((s, k) => <div key={k}>• {s}</div>) : <div className="faint">Nothing obvious.</div>}</div>
        </div>}
        {attempts.length > 0 && <details><summary className="faint" style={{ cursor: 'pointer', fontSize: 12.5 }}>Previous practice ({attempts.length})</summary>
          <div className="stack" style={{ gap: 10, marginTop: 8 }}>{attempts.map(a => <div key={a.id} style={{ fontSize: 12.5, borderLeft: '3px solid var(--border)', paddingLeft: 10 }}>
            <div className="faint">{fmtTime(a.created_at)} · {a.question}</div>
            <div style={{ whiteSpace: 'pre-wrap', margin: '4px 0' }}>{a.answer}</div>
            {a.feedback.improvements.map((s, k) => <div key={k} className="muted">• {s}</div>)}
            {a.ai_feedback && (a.ai_feedback.error ? <div className="faint">{a.ai_feedback.error}</div> : <div style={{ marginTop: 4 }}>
              <b>Coach{a.ai_feedback.score ? ` · ${a.ai_feedback.score}/5` : ''}</b>
              {a.ai_feedback.strengths?.map((s, k) => <div key={'s' + k} style={{ color: 'var(--ok)' }}>✓ {s}</div>)}
              {a.ai_feedback.improvements?.map((s, k) => <div key={'i' + k}>• {s}</div>)}
              {a.ai_feedback.follow_up_question && <div className="faint">Likely follow-up: {a.ai_feedback.follow_up_question}</div>}
            </div>)}
          </div>)}</div></details>}
      </div>
    </div>
  )
}

function Prep({ aid }: { aid: number }) {
  const toast = useToast()
  const { data: d, reload } = usePoll(() => api.get<Detail>(`/api/interviews/${aid}`), 6000, [aid])
  if (!d) return <div className="card empty">Loading…</div>
  const prepare = async () => {
    try { const r = await api.post<{ engine: string }>(`/api/interviews/${aid}/prepare`, { use_ai: true }); toast.show(r.engine === 'running' ? 'Preparing…' : 'Queued - runs when you press Start'); reload() } catch (e) { toast.show((e as Error).message, true) }
  }
  if (!d.eligible) return <div className="card card-pad muted">{d.reason}</div>
  const p = d.prep
  if (!p) return <div className="card card-pad stack" style={{ gap: 8 }}>{toast.el}
    <div>{d.pending ? 'Preparation is queued or running…' : 'No preparation yet.'}</div>
    {!d.pending && <div><button className="btn btn-primary" onClick={prepare}><Sparkles size={14} />Prepare interview</button></div>}</div>
  const c = p.content
  const groups = Object.keys(CATS).map(k => [k, c.questions.filter(q => q.category === k)] as const).filter(([, qs]) => qs.length)
  return (
    <div className="stack">{toast.el}
      <div className="card card-pad stack" style={{ gap: 6 }}>
        <div className="row" style={{ justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 }}>
          <div><h2 style={{ margin: 0 }}>{c.job.title}</h2><div className="muted">{c.job.company}{d.interview_at && <> · interview {fmtTime(d.interview_at)}</>}</div></div>
          <button className="btn btn-sm" onClick={prepare} disabled={d.pending}><RefreshCw size={13} />{d.pending ? 'Preparing…' : 'Prepare again'}</button>
        </div>
        <div className="faint" style={{ fontSize: 12 }}>v{p.version} · {p.generation_method === 'deterministic' ? 'without AI (talking points from your verified facts)' : p.generation_method} · {fmtTime(p.created_at)}{p.trigger && ` · ${p.trigger}`}
          {p.qa_report.sentences_checked > 0 && ` · fact check: ${p.qa_report.sentences_removed} of ${p.qa_report.sentences_checked} answer sentences removed as unsupported`}</div>
        {p.qa_report.warnings?.map((w, k) => <div key={k} className="banner warn">{w}</div>)}
      </div>

      <div className="grid g-3" style={{ alignItems: 'start' }}>
        <div className="card"><div className="card-head"><h3>The role</h3></div><div className="card-pad stack" style={{ gap: 6, fontSize: 12.5 }}>
          <div className="faint">Source: {c.job.source}</div>
          {c.analysis.seniority && <div>Level: {c.analysis.seniority}{c.analysis.years_required ? ` · ${c.analysis.years_required}+ years` : ''}</div>}
          {!!c.analysis.required_skills?.length && <div>Required: {c.analysis.required_skills.join(', ')}</div>}
          {!!c.analysis.preferred_skills?.length && <div className="muted">Nice to have: {c.analysis.preferred_skills.join(', ')}</div>}
          <details><summary className="faint" style={{ cursor: 'pointer' }}>Full job description</summary><div style={{ whiteSpace: 'pre-wrap', maxHeight: 300, overflow: 'auto', marginTop: 6 }}>{c.job.description}</div></details>
        </div></div>
        <div className="card"><div className="card-head"><h3>The company</h3></div><div className="card-pad stack" style={{ gap: 6, fontSize: 12.5 }}>
          {!c.company ? <span className="muted">No company research yet.</span> : <>
            <div>{c.company.summary || <span className="muted">No summary yet.</span>}</div>
            {c.company.website && <a href={c.company.website} target="_blank" rel="noreferrer">{c.company.website}</a>}
            <div className="faint">Trust: {c.company.trust_level}</div>
          </>}
        </div></div>
        <div className="card"><div className="card-head"><h3>What you sent</h3></div><div className="card-pad stack" style={{ gap: 6, fontSize: 12.5 }}>
          {c.resume.archived_files.length ? c.resume.archived_files.map(f => <div key={f}>📄 {f}</div>) : <span className="muted">No archived resume.</span>}
          {c.resume.experience.map((e, k) => <div key={k} className="muted">{e.title} · {e.employer} ({e.start} – {e.end || 'present'})</div>)}
        </div></div>
      </div>

      {groups.map(([cat, qs]) => <div key={cat} className="card"><div className="card-head"><h3>{CATS[cat]}</h3><span className="faint" style={{ fontSize: 12 }}>{qs.length}</span></div>
        <div className="card-pad stack" style={{ gap: 12 }}>{qs.map(q => <div key={q.id} className="stack" style={{ gap: 4, paddingBottom: 10, borderBottom: '1px solid var(--border)' }}>
          <b>{q.question}</b>
          {q.why && <div className="faint" style={{ fontSize: 12 }}>{q.why}</div>}
          {q.answer.length > 0 && <div style={{ fontSize: 13, background: 'var(--surface-2)', borderRadius: 6, padding: '8px 10px' }}><span className="faint" style={{ fontSize: 11.5 }}>Suggested answer (only your verified facts): </span>{q.answer.map(s => s.text).join(' ')}</div>}
          {q.talking_points.length > 0 && <div style={{ fontSize: 12.5 }}><span className="faint">Talking points from your profile:</span>{q.talking_points.map((t, k) => <div key={k}>• {t.text}</div>)}</div>}
          {q.note && <div className="muted" style={{ fontSize: 12.5 }}>💡 {q.note}</div>}
        </div>)}</div></div>)}

      <div className="card"><div className="card-head"><h3>Questions you can ask them</h3></div>
        <div className="card-pad stack" style={{ gap: 6, fontSize: 13 }}>{c.questions_to_ask.map((a, k) => <div key={k}>• {a.question} <span className="faint" style={{ fontSize: 12 }}>— {a.why}</span></div>)}</div></div>

      <Mock aid={aid} questions={c.questions} attempts={p.attempts} reload={reload} />
    </div>
  )
}

export default function Interviews() {
  const [params, setParams] = useSearchParams()
  const { data: page } = usePoll(() => api.get<{ items: Item[]; waiting: number }>('/api/interviews'), 15000)
  const data = page?.items
  const sel = Number(params.get('app')) || null
  const active = (data ?? []).filter(x => x.eligible)
  const waiting = page?.waiting ?? 0
  useEffect(() => { if (!sel && active.length) setParams({ app: String(active[0].application_id) }, { replace: true }) }, [sel, active.length]) // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <div className="stack">
      <div className="page-head"><div><h1>Interview Preparation</h1><p>Starts automatically when an application gets a response or an interview invitation. Uses the exact job description and resume you sent, the company research and your verified profile — suggested answers are fact-checked and never invent experience.</p></div></div>
      <div className="grid split" style={{ alignItems: 'start' }}>
        <div className="card">
          <div className="card-head"><h3><GraduationCap size={15} style={{ verticalAlign: -2 }} /> Active</h3><span className="faint" style={{ fontSize: 12 }}>{active.length}</span></div>
          <table className="tbl"><tbody>{active.map(x => <tr key={x.application_id} className={sel === x.application_id ? 'sel' : ''} style={{ cursor: 'pointer' }} onClick={() => setParams({ app: String(x.application_id) })}>
            <td><div style={{ fontWeight: 560 }}>{x.title}</div><div className="faint" style={{ fontSize: 12 }}>{x.company} · {x.status.replace(/_/g, ' ')}{x.interview_at && ` · ${fmtTime(x.interview_at)}`}</div></td>
            <td>{x.prep ? <span className="pill ok">{x.prep.questions} questions</span> : <span className="pill">not prepared</span>}</td></tr>)}</tbody></table>
          {active.length === 0 && <div className="empty">No application has received a response yet — preparation stays inactive until one does.</div>}
          {waiting > 0 && <div className="card-pad faint" style={{ fontSize: 12 }}>{waiting} submitted application(s) still waiting for a response.</div>}
        </div>
        <div>{sel ? <Prep key={sel} aid={sel} /> : <div className="card empty">Select an application.</div>}</div>
      </div>
    </div>
  )
}
