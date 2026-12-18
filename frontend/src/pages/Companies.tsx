import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { CheckCircle2, CircleDashed, ExternalLink, MinusCircle, RefreshCw, Search, XCircle } from 'lucide-react'
import { api } from '../api'
import { fmtAgo, usePoll } from '../hooks'
import { useToast } from '../App'
import { FlagList, LEVELS, TrustBadge, type RiskFlag, type RiskGate } from '../components/trust'

type Brief = { id: number; name: string; legal_name: string | null; website: string | null; domain: string | null; trust_level: string | null
  computed_level: string | null; override: string | null; research_status: string; researched_at: string | null; city: string | null
  open_jobs: number; best_score: number | null; high_risk_jobs: number; warnings: number }
type Page = { total: number; items: Brief[]; by_level: Record<string, number> }
type Evidence = { check: string; result: 'positive' | 'negative' | 'neutral' | 'unavailable'; detail: string; url: string | null; at: string }
type Full = Brief & { register_number: string | null; register_court: string | null; vat_id: string | null; lei: string | null; wikidata_id: string | null
  country: string | null; employees: number | null; founded: string | null; linkedin_url: string | null; website_source: string | null
  evidence: Evidence[]; flags: RiskFlag[]; reasons: string[]; summary: string | null; override_note: string | null; research_error: string | null
  manual_checks: { linkedin?: string; register_confirmed?: boolean; reviews_note?: string; reported_scam?: boolean; _updated_at?: string }
  manual_links: { label: string; url: string; hint: string }[]
  jobs: { id: number; title: string; location: string | null; status: string; match_score: number | null; trust_level: string | null; risk_flags: RiskFlag[]; risk_gate: RiskGate }[] }

const EV = { positive: { Icon: CheckCircle2, c: 'var(--ok)' }, negative: { Icon: XCircle, c: 'var(--err)' }, neutral: { Icon: MinusCircle, c: 'var(--text-3)' }, unavailable: { Icon: CircleDashed, c: 'var(--text-3)' } }

function Detail({ id, onChanged }: { id: number; onChanged: () => void }) {
  const toast = useToast()
  const { data: c, reload } = usePoll(() => api.get<Full>(`/api/companies/${id}`), 6000, [id])
  const [site, setSite] = useState<string | null>(null)
  const [ov, setOv] = useState({ level: '', note: '' })
  const [reviews, setReviews] = useState<string | null>(null)
  if (!c) return <div className="card empty">Loading…</div>
  const patch = async (body: unknown, msg: string) => {
    try { await api.patch(`/api/companies/${id}`, body); toast.show(msg); reload(); onChanged() } catch (e) { toast.show((e as Error).message, true) }
  }
  const mc = c.manual_checks
  return (
    <div className="stack" style={{ gap: 12 }}>
      {toast.el}
      <div className="card card-pad stack" style={{ gap: 8 }}>
        <div className="row" style={{ justifyContent: 'space-between', alignItems: 'flex-start' }}>
          <div>
            <h2>{c.name}</h2>
            {c.legal_name && c.legal_name !== c.name && <div className="muted">Registered as {c.legal_name}</div>}
            <div className="faint" style={{ fontSize: 12 }}>{c.researched_at ? `researched ${fmtAgo(c.researched_at)}${c.research_status === 'partial' ? ' (some sources unavailable)' : ''}` : 'not researched yet'}</div>
          </div>
          <div className="stack" style={{ alignItems: 'flex-end', gap: 6 }}>
            <TrustBadge level={c.trust_level} />
            <button className="btn btn-sm" onClick={async () => {
              try { const r = await api.post<{ engine: string }>(`/api/companies/${id}/research`, {}); toast.show(r.engine === 'running' ? 'Research queued' : 'Research queued — runs after you press Start') } catch (e) { toast.show((e as Error).message, true) }
            }}><RefreshCw size={13} />{c.researched_at ? 'Research again' : 'Research now'}</button>
          </div>
        </div>
        {c.trust_level && <div className="muted" style={{ fontSize: 12.5 }}>{LEVELS[c.trust_level].hint}</div>}
        {c.override && <div className="banner info" style={{ fontSize: 12.5 }}>You set this to “{LEVELS[c.override].label}” (computed: {c.computed_level ? LEVELS[c.computed_level].label : 'not assessed'}) — {c.override_note}</div>}
        {c.summary && <div style={{ fontSize: 13 }}>{c.summary}</div>}
        {c.research_error && <div className="banner err">Last research failed: {c.research_error}</div>}
      </div>

      {(c.flags.length > 0 || c.reasons.length > 0) && (
        <div className="card"><div className="card-head"><h3>Assessment</h3></div>
          <div className="card-pad stack" style={{ gap: 8 }}>
            {c.reasons.length > 0 && <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13 }}>{c.reasons.map(r => <li key={r}>{r}</li>)}</ul>}
            <FlagList flags={c.flags} />
          </div>
        </div>
      )}

      <div className="card"><div className="card-head"><h3>Identity</h3></div>
        <div className="card-pad">
          <dl className="kv">
            <dt>Website</dt><dd>{c.website ? <a href={c.website} target="_blank" rel="noreferrer noopener">{c.domain ?? c.website}</a> : '—'}{c.website_source === 'user' && <span className="faint"> (set by you)</span>}</dd>
            <dt>Commercial register</dt><dd>{c.register_number ?? '—'}{c.register_court ? `, Amtsgericht ${c.register_court}` : ''}</dd>
            <dt>VAT ID</dt><dd>{c.vat_id ?? '—'}</dd>
            <dt>LEI (GLEIF)</dt><dd>{c.lei ? <a href={`https://search.gleif.org/#/record/${c.lei}`} target="_blank" rel="noreferrer noopener">{c.lei}</a> : '—'}</dd>
            <dt>Registered seat</dt><dd>{c.city ? `${c.city}${c.country ? ` (${c.country})` : ''}` : '—'}</dd>
            {(c.employees || c.founded) && <><dt>Wikidata</dt><dd>{[c.employees && `~${c.employees.toLocaleString()} employees`, c.founded && `founded ${c.founded}`].filter(Boolean).join(', ')}{c.wikidata_id && <> · <a href={`https://www.wikidata.org/wiki/${c.wikidata_id}`} target="_blank" rel="noreferrer noopener">{c.wikidata_id}</a></>}</dd></>}
            <dt>LinkedIn</dt><dd>{c.linkedin_url ? <a href={c.linkedin_url} target="_blank" rel="noreferrer noopener">linked from the official website</a> : 'not linked from the website'}</dd>
          </dl>
          <div className="row" style={{ marginTop: 10, gap: 6 }}>
            <input className="input" style={{ flex: 1 }} placeholder="Official website, e.g. https://www.company.de" value={site ?? (c.website_source === 'user' ? c.website ?? '' : '')} onChange={e => setSite(e.target.value)} />
            <button className="btn btn-sm" disabled={site === null} onClick={() => { patch({ website: site }, site ? 'Website saved — re-research queued' : 'Website cleared'); setSite(null) }}>Set website</button>
          </div>
        </div>
      </div>

      <div className="card"><div className="card-head"><h3>Evidence</h3><span className="faint" style={{ fontSize: 12 }}>every finding links to its source</span></div>
        <div className="card-pad stack" style={{ gap: 6, fontSize: 12.5 }}>
          {c.evidence.length === 0 && <div className="muted">No research yet.</div>}
          {c.evidence.map((e, i) => {
            const s = EV[e.result]
            return <div key={i} className="row" style={{ alignItems: 'flex-start', gap: 8 }}>
              <s.Icon size={14} style={{ color: s.c, flex: 'none', marginTop: 2 }} />
              <div><b>{e.check}</b> — {e.detail} {e.url && <a href={e.url} target="_blank" rel="noreferrer noopener"><ExternalLink size={11} /></a>}</div>
            </div>
          })}
        </div>
      </div>

      <div className="card"><div className="card-head"><h3>Your checks</h3><span className="faint" style={{ fontSize: 12 }}>not automatable — no permitted access</span></div>
        <div className="card-pad stack" style={{ gap: 10, fontSize: 13 }}>
          <div className="stack" style={{ gap: 4 }}>
            {c.manual_links.map(l => <div key={l.label}><a href={l.url} target="_blank" rel="noreferrer noopener">{l.label} <ExternalLink size={11} /></a> <span className="faint">— {l.hint}</span></div>)}
          </div>
          <div className="row wrap" style={{ gap: 14 }}>
            <label>LinkedIn page{' '}
              <select className="input" style={{ width: 150, display: 'inline-block' }} value={mc.linkedin ?? 'not_checked'} onChange={e => patch({ manual_checks: { linkedin: e.target.value } }, 'Saved')}>
                <option value="not_checked">not checked</option><option value="found">found, looks real</option><option value="not_found">not found</option>
              </select>
            </label>
            <label><input type="checkbox" checked={!!mc.register_confirmed} onChange={e => patch({ manual_checks: { register_confirmed: e.target.checked } }, 'Saved')} /> I found it in the Handelsregister</label>
            <label style={{ color: 'var(--err)' }}><input type="checkbox" checked={!!mc.reported_scam} onChange={e => patch({ manual_checks: { reported_scam: e.target.checked } }, 'Saved')} /> This is a fake / fraudulent employer</label>
          </div>
          <div className="row" style={{ gap: 6 }}>
            <input className="input" style={{ flex: 1 }} placeholder="Notes from reviews or calls" value={reviews ?? mc.reviews_note ?? ''} onChange={e => setReviews(e.target.value)} />
            <button className="btn btn-sm" disabled={reviews === null} onClick={() => { patch({ manual_checks: { reviews_note: reviews } }, 'Note saved'); setReviews(null) }}>Save note</button>
          </div>
          <div className="row wrap" style={{ gap: 6 }}>
            <select className="input" style={{ width: 190 }} value={ov.level} onChange={e => setOv({ ...ov, level: e.target.value })}>
              <option value="">Override assessment…</option>
              {Object.entries(LEVELS).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
              {c.override && <option value="none">Remove my override</option>}
            </select>
            <input className="input" style={{ flex: 1, minWidth: 160 }} placeholder="Reason (required)" value={ov.note} onChange={e => setOv({ ...ov, note: e.target.value })} />
            <button className="btn btn-sm" disabled={!ov.level || (ov.level !== 'none' && ov.note.trim().length < 3)}
              onClick={() => { patch({ trust_override: ov.level, override_note: ov.note }, 'Assessment updated'); setOv({ level: '', note: '' }) }}>Apply</button>
          </div>
        </div>
      </div>

      <div className="card"><div className="card-head"><h3>Vacancies ({c.jobs.length})</h3></div>
        <table className="tbl"><tbody>
          {c.jobs.map(j => <tr key={j.id}>
            <td>{j.match_score ?? '—'}</td>
            <td><div style={{ fontWeight: 560 }}>{j.title}</div><div className="faint" style={{ fontSize: 12 }}>{j.location ?? ''} · {j.status}{j.risk_flags.filter(f => f.severity === 'critical' || f.severity === 'major').length ? ` · ${j.risk_flags.filter(f => f.severity === 'critical' || f.severity === 'major').map(f => f.title).join('; ')}` : ''}</div></td>
            <td><TrustBadge level={j.trust_level} small /></td>
          </tr>)}
        </tbody></table>
      </div>
    </div>
  )
}

export default function Companies() {
  const toast = useToast()
  const [params, setParams] = useSearchParams()
  const [q, setQ] = useState('')
  const [trust, setTrust] = useState('')
  const [scope, setScope] = useState('open')
  const sel = params.get('id') ? Number(params.get('id')) : null
  const qs = new URLSearchParams({ status: scope, ...(q ? { q } : {}), ...(trust ? { trust } : {}) }).toString()
  const page = usePoll(() => api.get<Page>(`/api/companies?${qs}`), 6000, [qs])
  useEffect(() => { if (sel === null && page.data?.items.length) setParams({ id: String(page.data.items[0].id) }, { replace: true }) }, [page.data, sel, setParams])
  const by = page.data?.by_level ?? {}
  const n = (...k: string[]) => k.reduce((a, x) => a + (by[x] ?? 0), 0)
  return (
    <div className="stack">
      {toast.el}
      <div className="page-head">
        <div><h1>Company Research</h1><p>Employers behind your open vacancies, checked against public sources before you apply. Every finding links to where it came from.</p></div>
        <button className="btn btn-primary" onClick={async () => {
          try { const r = await api.post<{ engine: string }>('/api/companies/research-pending', {}); toast.show(r.engine === 'running' ? 'Research queued' : 'Research queued — runs after you press Start') } catch (e) { toast.show((e as Error).message, true) }
        }}><Search size={14} />Research relevant companies</button>
      </div>
      <div className="grid g-4">
        <div className="card stat"><div className="label">Verified / appears legitimate</div><div className="value">{n('verified', 'appears_legitimate')}</div><div className="hint">{n('verified')} verified via official register</div></div>
        <div className="card stat"><div className="label">Need your verification</div><div className="value">{n('needs_verification')}</div><div className="hint">not enough public evidence</div></div>
        <div className="card stat"><div className="label">Suspicious / high risk</div><div className="value">{n('suspicious', 'high_risk')}</div><div className="hint">{n('high_risk')} high risk</div></div>
        <div className="card stat"><div className="label">Not researched yet</div><div className="value">{n('unassessed')}</div><div className="hint">researched automatically for relevant vacancies</div></div>
      </div>
      <div className="row wrap" style={{ gap: 8 }}>
        <input className="input" style={{ width: 240 }} placeholder="Search company or domain" value={q} onChange={e => setQ(e.target.value)} />
        <select className="input" style={{ width: 200 }} value={trust} onChange={e => setTrust(e.target.value)}>
          <option value="">Any trust level</option>
          {Object.entries(LEVELS).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
          <option value="unassessed">Not researched</option>
        </select>
        <select className="input" style={{ width: 210 }} value={scope} onChange={e => setScope(e.target.value)}>
          <option value="open">With open vacancies</option><option value="all">All companies</option>
        </select>
      </div>
      <div className="grid split" style={{ gridTemplateColumns: 'minmax(0, 1fr) minmax(0, 1.15fr)', alignItems: 'start' }}>
        <div className="card">
          <table className="tbl">
            <thead><tr><th>Company</th><th>Trust</th><th>Open</th><th>Best</th></tr></thead>
            <tbody>
              {(page.data?.items ?? []).map(c => (
                <tr key={c.id} onClick={() => setParams({ id: String(c.id) })} style={{ cursor: 'pointer', background: sel === c.id ? 'var(--brand-2)' : undefined }}>
                  <td><div style={{ fontWeight: 560 }}>{c.name}</div><div className="faint" style={{ fontSize: 12 }}>{c.domain ?? 'no website yet'}{c.city ? ` · ${c.city}` : ''}{c.high_risk_jobs ? ` · ${c.high_risk_jobs} high-risk vacanc${c.high_risk_jobs === 1 ? 'y' : 'ies'}` : ''}</div></td>
                  <td><TrustBadge level={c.trust_level} small /></td>
                  <td>{c.open_jobs}</td>
                  <td className="muted">{c.best_score ?? '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {page.data && page.data.items.length === 0 && <div className="empty">No companies yet — they appear as vacancies are discovered or imported.</div>}
        </div>
        {sel !== null ? <Detail id={sel} onChanged={page.reload} /> : <div />}
      </div>
    </div>
  )
}
