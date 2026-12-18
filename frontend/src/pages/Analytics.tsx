import { useState } from 'react'
import { Link } from 'react-router-dom'
import { FlaskConical, Info, Lightbulb } from 'lucide-react'
import { api } from '../api'
import { usePoll } from '../hooks'

type Row = { key: string; applied: number; responses: number; interviews: number; offers: number; rejections: number
  response_rate: number | null; interview_rate: number | null; enough_data: boolean }
type Report = {
  min_sample: number
  totals: { submitted: number; responses: number; interviews: number; offers: number; rejections: number
    response_rate: number | null; interview_rate: number | null; interview_conversion: number | null; median_days_to_response: number | null }
  dimensions: Record<string, string>; by: Record<string, Row[]>
  companies: { company: string; applied: number; responses: number; interviews: number; median_days_to_response: number | null }[]
  experiments: { dimension: string; label: string; verdict: string; text: string }[]
  follow_up: { application_id: number; company: string; title: string; days_since_applied: number }[]
  suggestions: string[]
}

const pct = (x: number | null) => x === null ? '—' : `${Math.round(x * 100)}%`

function Bar({ v, tone }: { v: number | null; tone: 'brand' | 'ok' }) {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
      <div style={{ flex: 1, height: 8, background: 'var(--surface-2)', borderRadius: 4, overflow: 'hidden', minWidth: 60 }}>
        <div style={{ width: `${Math.round((v ?? 0) * 100)}%`, height: '100%', background: tone === 'ok' ? 'var(--ok)' : 'var(--brand)', borderRadius: 4 }} />
      </div>
      <span style={{ width: 38, textAlign: 'right', fontVariantNumeric: 'tabular-nums' }}>{pct(v)}</span>
    </div>
  )
}

const VERDICT: Record<string, string> = { difference: 'ok', no_clear_difference: '', not_enough_data: 'warn', single_variant: '' }

export default function Analytics() {
  const { data: r } = usePoll(() => api.get<Report>('/api/analytics'), 30000)
  const [dim, setDim] = useState('resume_version')
  if (!r) return <div className="card empty">Loading…</div>
  const t = r.totals
  const rows = r.by[dim] ?? []
  return (
    <div className="stack">
      <div className="page-head">
        <div><h1>Application Analytics</h1><p>Real outcomes of the applications you submitted: which approaches lead to responses and interviews. A difference is only reported when each variant has at least {r.min_sample} applications. Nothing here changes your profile or documents.</p></div>
      </div>
      <div className="grid g-4">
        <div className="card stat"><div className="label">Submitted</div><div className="value">{t.submitted}</div><div className="hint">{t.offers} offer(s) · {t.rejections} rejection(s)</div></div>
        <div className="card stat"><div className="label">Response rate</div><div className="value">{pct(t.response_rate)}</div><div className="hint">{t.responses} response(s), incl. rejections</div></div>
        <div className="card stat"><div className="label">Interview rate</div><div className="value">{pct(t.interview_rate)}</div><div className="hint">{t.interviews} interview(s) · {pct(t.interview_conversion)} of responses</div></div>
        <div className="card stat"><div className="label">Time to first response</div><div className="value">{t.median_days_to_response ?? '—'}{t.median_days_to_response !== null && <span style={{ fontSize: 14 }}> days</span>}</div><div className="hint">median</div></div>
      </div>

      <div className="card"><div className="card-head"><h3><Lightbulb size={15} style={{ verticalAlign: -2 }} /> What the data says</h3></div>
        <div className="card-pad stack" style={{ gap: 6, fontSize: 13 }}>
          {r.suggestions.length === 0 && <div className="muted">No suggestions yet.</div>}
          {r.suggestions.map((s, i) => <div key={i} className="row" style={{ gap: 8, alignItems: 'flex-start' }}><Info size={14} style={{ marginTop: 2, flexShrink: 0 }} />{s}</div>)}
        </div>
      </div>

      <div className="card">
        <div className="card-head"><h3>Breakdown</h3><span className="faint" style={{ fontSize: 12 }}>rows with fewer than {r.min_sample} applications are shown faded</span></div>
        <div className="card-pad" style={{ paddingBottom: 0 }}>
          <div className="tabs">{Object.entries(r.dimensions).map(([k, v]) => <button key={k} className={dim === k ? 'active' : ''} onClick={() => setDim(k)}>{v}</button>)}</div>
        </div>
        <table className="tbl">
          <thead><tr><th>{r.dimensions[dim]}</th><th style={{ width: 70 }}>Applied</th><th style={{ width: 200 }}>Response rate</th><th style={{ width: 200 }}>Interview rate</th><th style={{ width: 60 }}>Offers</th></tr></thead>
          <tbody>{rows.map(x => <tr key={x.key} style={{ opacity: x.enough_data ? 1 : 0.6 }}>
            <td>{x.key}</td><td>{x.applied}</td><td><Bar v={x.response_rate} tone="brand" /></td><td><Bar v={x.interview_rate} tone="ok" /></td><td>{x.offers}</td></tr>)}</tbody>
        </table>
        {rows.length === 0 && <div className="empty">No submitted applications yet. Numbers appear once you record applications as submitted.</div>}
        {dim === 'experiment' && <div className="card-pad faint" style={{ fontSize: 12 }}>Label an application with the approach you are testing (e.g. “short cover letter”, “applied same day”) on its Application History page.</div>}
        {dim === 'industry' && <div className="card-pad faint" style={{ fontSize: 12 }}>Industry is detected from the vacancy and company text (keywords); “Other / unclear” when nothing matches.</div>}
      </div>

      <div className="card"><div className="card-head"><h3><FlaskConical size={15} style={{ verticalAlign: -2 }} /> Experiments</h3></div>
        <div className="card-pad stack" style={{ gap: 6, fontSize: 13 }}>
          {r.experiments.map(e => <div key={e.dimension} className="row" style={{ gap: 8, alignItems: 'flex-start' }}>
            <span className={`pill ${VERDICT[e.verdict] ?? ''}`} style={{ flexShrink: 0 }}>{e.verdict.replace(/_/g, ' ')}</span><span>{e.text}</span></div>)}
        </div>
      </div>

      <div className="grid split" style={{ gridTemplateColumns: 'minmax(0, 1fr) minmax(0, 1fr)', alignItems: 'start' }}>
        <div className="card"><div className="card-head"><h3>Company response patterns</h3></div>
          <table className="tbl"><thead><tr><th>Company</th><th>Applied</th><th>Responses</th><th>Interviews</th><th>Days to reply</th></tr></thead>
            <tbody>{r.companies.slice(0, 25).map(c => <tr key={c.company}><td>{c.company}</td><td>{c.applied}</td><td>{c.responses}</td><td>{c.interviews}</td><td>{c.median_days_to_response ?? '—'}</td></tr>)}</tbody></table>
          {r.companies.length === 0 && <div className="empty">No data yet.</div>}
        </div>
        <div className="card"><div className="card-head"><h3>No response for 14+ days</h3></div>
          <table className="tbl"><tbody>{r.follow_up.map(f => <tr key={f.application_id}><td><Link to={`/applications?id=${f.application_id}`}>{f.title}</Link><div className="faint" style={{ fontSize: 12 }}>{f.company}</div></td><td className="faint">{Math.round(f.days_since_applied)} days</td></tr>)}</tbody></table>
          {r.follow_up.length === 0 && <div className="empty">Nothing waiting that long.</div>}
        </div>
      </div>
    </div>
  )
}
