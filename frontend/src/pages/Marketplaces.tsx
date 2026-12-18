import { useState } from 'react'
import { Link } from 'react-router-dom'
import { AlertTriangle, CheckCircle2, FlaskConical, Plus, Trash2, XCircle } from 'lucide-react'
import { api, type TaskRow } from '../api'
import { fmtAgo, usePoll } from '../hooks'
import { useToast } from '../App'
import { MarketplaceAccounts } from '../components/accounts'

type Field = { key: string; label: string; required: boolean; placeholder: string }
type Plugin = { kind: string; label: string; access: string; description: string; compliance: string; config_fields: Field[]; secrets: string[]; can_search: boolean; can_verify: boolean; addable?: boolean }
type Src = { id: number; key: string; kind: string; name: string; config: Record<string, string>; enabled: boolean; builtin: boolean; rate_limit_s: number; last_run_at: string | null; last_status: string | null; last_error: string | null; last_stats: Record<string, number> | null; plugin: Plugin | null; secrets_ok: boolean; listings: number; listed_now: number }

const GROUPS: [string, string, string[]][] = [
  ['Marketplace APIs', 'Searched automatically with your search profiles.', ['api']],
  ['Company career boards & feeds', "Employers' own openings via the public APIs their applicant-tracking systems publish.", ['public_board', 'feed']],
  ['Import-only marketplaces', 'No permitted automated access. Vacancies come from alert emails or listings you paste (Job Discovery → Import).', ['import_only']],
]
const ST: Record<string, string> = { ok: 'ok', error: 'err', blocked: 'err', not_configured: 'warn' }

function AddBoard({ plugins, onDone }: { plugins: Plugin[]; onDone: () => void }) {
  const toast = useToast()
  const addable = plugins.filter(p => p.addable)
  const [kind, setKind] = useState(addable[0]?.kind ?? '')
  const [name, setName] = useState('')
  const [cfg, setCfg] = useState<Record<string, string>>({})
  const p = addable.find(x => x.kind === kind)
  return (
    <div className="card card-pad stack" style={{ gap: 10 }}>
      {toast.el}
      <h3><Plus size={15} style={{ verticalAlign: -2 }} /> Add a company career board or feed</h3>
      <div className="row wrap" style={{ gap: 10, alignItems: 'flex-end' }}>
        <label className="field" style={{ width: 230 }}>Type
          <select className="input" value={kind} onChange={e => { setKind(e.target.value); setCfg({}) }}>
            {addable.map(x => <option key={x.kind} value={x.kind}>{x.label}</option>)}
          </select></label>
        <label className="field" style={{ width: 220 }}>Display name<input className="input" value={name} onChange={e => setName(e.target.value)} placeholder="Company name" /></label>
        {p?.config_fields.map(f => (
          <label key={f.key} className="field" style={{ minWidth: 220, flex: 1 }}>{f.label}{f.required ? '' : ' (optional)'}
            <input className="input" value={cfg[f.key] ?? ''} placeholder={f.placeholder} onChange={e => setCfg({ ...cfg, [f.key]: e.target.value })} /></label>
        ))}
        <button className="btn btn-primary btn-sm" onClick={async () => {
          try { await api.post('/api/sources', { kind, name, config: cfg }); setName(''); setCfg({}); toast.show('Source added'); onDone() }
          catch (e) { toast.show((e as Error).message, true) }
        }}>Add source</button>
      </div>
      {p && <div className="faint" style={{ fontSize: 12 }}>{p.description} {p.compliance}</div>}
    </div>
  )
}

function SourceCard({ s, test, onChange }: { s: Src; test: TaskRow | undefined; onChange: () => void }) {
  const toast = useToast()
  const act = async (fn: () => Promise<unknown>, msg: string) => { try { await fn(); toast.show(msg); onChange() } catch (e) { toast.show((e as Error).message, true) } }
  const p = s.plugin
  const st = s.last_stats
  const sample = (test?.result as { sample?: { title: string; company: string; location: string | null }[]; runs?: { would_store?: number; fetched: number; status: string; error?: string }[] } | null)
  return (
    <div className="card card-pad stack" style={{ gap: 8, opacity: s.enabled ? 1 : 0.65 }}>
      {toast.el}
      <div className="row" style={{ justifyContent: 'space-between', alignItems: 'flex-start' }}>
        <div>
          <div style={{ fontWeight: 600 }}>{s.name} <span className="faint mono" style={{ fontSize: 11 }}>{s.key}</span></div>
          <div className="muted" style={{ fontSize: 12.5 }}>{p?.description}</div>
        </div>
        <label className="row" style={{ gap: 6 }}><input type="checkbox" checked={s.enabled} onChange={e => act(() => api.patch(`/api/sources/${s.id}`, { enabled: e.target.checked }), e.target.checked ? 'Enabled' : 'Disabled')} />{s.enabled ? 'Enabled' : 'Disabled'}</label>
      </div>
      <div className="faint" style={{ fontSize: 11.5 }}>{p?.compliance}</div>
      {p && p.secrets.length > 0 && !s.secrets_ok && <div className="banner warn"><AlertTriangle size={14} />Needs {p.secrets.join(' + ')} — add them in <Link to="/settings">Settings → API keys</Link>.</div>}
      <div className="row wrap" style={{ gap: 14, fontSize: 12.5 }}>
        {p?.can_search && <span>Last run: {s.last_run_at ? <>{fmtAgo(s.last_run_at)} {s.last_status && <span className={`pill ${ST[s.last_status] ?? ''}`}>{s.last_status}</span>}</> : 'never'}</span>}
        {st && <span className="muted">{st.fetched ?? 0} fetched · {st.new ?? 0} new · {st.duplicates ?? 0} duplicates · {st.filtered ?? 0} filtered · {st.requests ?? 0} requests</span>}
        <span className="muted">{s.listings} stored listings{p?.can_search ? ` · ${s.listed_now} still listed` : ''}</span>
        {p?.can_search && <span className="muted">≥ {s.rate_limit_s}s between requests{p.can_verify ? ' · can re-verify listings' : ''}</span>}
      </div>
      {s.last_error && <div className="banner err"><XCircle size={14} />{s.last_error}</div>}
      {Object.keys(s.config).length > 0 && <div className="faint mono" style={{ fontSize: 11 }}>{Object.entries(s.config).map(([k, v]) => `${k}=${v}`).join('  ')}</div>}
      <div className="row">
        {p?.can_search && <button className="btn btn-sm" onClick={() => act(() => api.post(`/api/sources/${s.id}/test`), 'Test queued — results appear here (engine must be running)')}><FlaskConical size={13} />Test (dry run)</button>}
        {!s.builtin && <button className="btn btn-sm btn-ghost" onClick={() => {
          if (window.confirm(`Remove source "${s.name}"?`)) act(() => api.del(`/api/sources/${s.id}`), 'Source removed')
        }}><Trash2 size={13} />Remove</button>}
      </div>
      {test && ['queued', 'running'].includes(test.status) && <div className="banner info">Test #{test.id} {test.status}…</div>}
      {test?.status === 'failed' && <div className="banner err">Test failed: {test.error}</div>}
      {test?.status === 'completed' && sample?.runs?.[0] && (
        <div className="item-card" style={{ display: 'block', fontSize: 12.5 }}>
          {sample.runs[0].status === 'ok'
            ? <><CheckCircle2 size={13} color="var(--ok)" /> Dry run: {sample.runs[0].fetched} found, {sample.runs[0].would_store ?? 0} would be stored (nothing saved).</>
            : <><XCircle size={13} color="var(--err)" /> {sample.runs[0].status}: {sample.runs[0].error}</>}
          {(sample.sample ?? []).map((x, i) => <div key={i} className="muted">• {x.title} — {x.company}{x.location ? `, ${x.location}` : ''}</div>)}
        </div>
      )}
    </div>
  )
}

export default function Marketplaces() {
  const srcs = usePoll(() => api.get<Src[]>('/api/sources'), 8000)
  const plugins = usePoll(() => api.get<Plugin[]>('/api/sources/plugins'))
  const tasks = usePoll(() => api.get<TaskRow[]>('/api/tasks?limit=60'), 3000)
  const testFor = (key: string) => (tasks.data ?? []).find(t => t.agent === 'job_discovery' && (t.payload as { dry_run?: boolean; source_keys?: string[] })?.dry_run
    && (t.payload as { source_keys?: string[] }).source_keys?.[0] === key)
  return (
    <div className="stack">
      <div className="page-head"><div><h1>Job Marketplace Management</h1><p>Every source is a separate module with its own rate limit and status. Only public APIs and feeds are contacted; blocked access is reported, never circumvented.</p></div></div>
      <MarketplaceAccounts />
      {GROUPS.map(([title, sub, kinds]) => {
        const items = (srcs.data ?? []).filter(s => kinds.includes(s.plugin?.access ?? ''))
        return (
          <div key={title} className="stack" style={{ gap: 10 }}>
            <div><h2>{title}</h2><div className="muted" style={{ fontSize: 12.5 }}>{sub}</div></div>
            {title.startsWith('Company') && plugins.data && <AddBoard plugins={plugins.data} onDone={srcs.reload} />}
            <div className="grid g-2" style={{ alignItems: 'start' }}>
              {items.map(s => <SourceCard key={s.id} s={s} test={testFor(s.key)} onChange={() => { srcs.reload(); tasks.reload() }} />)}
            </div>
            {items.length === 0 && <div className="faint">None configured.</div>}
          </div>
        )
      })}
    </div>
  )
}
