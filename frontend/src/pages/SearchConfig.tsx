import { useState } from 'react'
import { Clock, Pencil, Plus, Trash2, X } from 'lucide-react'
import { api } from '../api'
import { usePoll } from '../hooks'
import { useToast } from '../App'

type Profile = { id: number; name: string; keywords: string[]; locations: string[]; radius_km: number; remote: string; exclude_keywords: string[]; max_age_days: number; min_score: number; source_keys: string[]; enabled: boolean }
type Src = { key: string; name: string; enabled: boolean; plugin: { can_search: boolean; access: string } | null }
const EMPTY: Omit<Profile, 'id'> = { name: '', keywords: [], locations: [], radius_km: 30, remote: 'any', exclude_keywords: [], max_age_days: 30, min_score: 60, source_keys: [], enabled: true }

function Chips({ label, value, onChange, placeholder }: { label: string; value: string[]; onChange: (v: string[]) => void; placeholder: string }) {
  const [t, setT] = useState('')
  const add = () => { const v = t.trim(); if (v && !value.includes(v)) onChange([...value, v]); setT('') }
  return (
    <label className="field">{label}
      <div className="row wrap" style={{ gap: 4, marginBottom: 4 }}>
        {value.map(v => <span key={v} className="pill brand">{v} <X size={11} style={{ cursor: 'pointer' }} onClick={e => { e.preventDefault(); onChange(value.filter(x => x !== v)) }} /></span>)}
      </div>
      <input className="input" value={t} placeholder={placeholder} onChange={e => setT(e.target.value)}
        onKeyDown={e => { if (e.key === 'Enter' || e.key === ',') { e.preventDefault(); add() } }} onBlur={add} />
    </label>
  )
}

function Editor({ init, srcs, onDone }: { init: Profile | null; srcs: Src[]; onDone: () => void }) {
  const toast = useToast()
  const [p, setP] = useState<Omit<Profile, 'id'>>(init ?? EMPTY)
  const upd = (k: keyof typeof p, v: unknown) => setP({ ...p, [k]: v })
  const searchable = srcs.filter(s => s.plugin?.can_search)
  return (
    <div className="card card-pad stack" style={{ gap: 12 }}>
      {toast.el}
      <div className="grid g-2" style={{ gap: 12 }}>
        <label className="field">Profile name<input className="input" value={p.name} onChange={e => upd('name', e.target.value)} placeholder="e.g. Backend roles in Berlin" /></label>
        <label className="field">Work mode
          <select className="input" value={p.remote} onChange={e => upd('remote', e.target.value)}>
            <option value="any">Any</option><option value="remote">Remote preferred</option><option value="hybrid">Hybrid</option><option value="onsite">On-site</option>
          </select></label>
        <Chips label="Job titles / keywords (Enter to add)" value={p.keywords} onChange={v => upd('keywords', v)} placeholder="Backend Engineer" />
        <Chips label="Locations" value={p.locations} onChange={v => upd('locations', v)} placeholder="Berlin" />
        <Chips label="Exclude if title/description contains" value={p.exclude_keywords} onChange={v => upd('exclude_keywords', v)} placeholder="Werkstudent" />
        <div className="grid g-3" style={{ gap: 8 }}>
          <label className="field">Radius km<input className="input" type="number" min={0} max={200} value={p.radius_km} onChange={e => upd('radius_km', Number(e.target.value))} /></label>
          <label className="field">Max age (days)<input className="input" type="number" min={1} max={120} value={p.max_age_days} onChange={e => upd('max_age_days', Number(e.target.value))} /></label>
          <label className="field">Recommend from score<input className="input" type="number" min={0} max={100} value={p.min_score} onChange={e => upd('min_score', Number(e.target.value))} /></label>
        </div>
      </div>
      <div className="field">Sources to search <span className="faint">(none selected = all enabled)</span>
        <div className="row wrap" style={{ gap: 12, marginTop: 6 }}>
          {searchable.map(s => (
            <label key={s.key} className="row" style={{ gap: 5, opacity: s.enabled ? 1 : 0.5 }}>
              <input type="checkbox" checked={p.source_keys.includes(s.key)}
                onChange={e => upd('source_keys', e.target.checked ? [...p.source_keys, s.key] : p.source_keys.filter(k => k !== s.key))} />
              {s.name}{!s.enabled && ' (disabled)'}
            </label>
          ))}
        </div>
      </div>
      <label className="row" style={{ gap: 6 }}><input type="checkbox" checked={p.enabled} onChange={e => upd('enabled', e.target.checked)} />Active (used by scheduled discovery)</label>
      <div className="row">
        <button className="btn btn-primary btn-sm" onClick={async () => {
          try {
            if (init) await api.put(`/api/search-profiles/${init.id}`, p); else await api.post('/api/search-profiles', p)
            onDone()
          } catch (e) { toast.show((e as Error).message, true) }
        }}>Save profile</button>
        <button className="btn btn-sm" onClick={onDone}>Cancel</button>
      </div>
    </div>
  )
}

function Schedule() {
  const toast = useToast()
  const cur = usePoll(() => api.get<{ schedule: { discovery_hours: number; freshness_hours: number } }>('/api/discovery/summary'))
  const [v, setV] = useState<{ discovery_hours: number; freshness_hours: number } | null>(null)
  const val = v ?? cur.data?.schedule
  if (!val) return null
  return (
    <div className="card card-pad stack" style={{ gap: 10 }}>
      {toast.el}
      <h3><Clock size={15} style={{ verticalAlign: -2 }} /> Schedule while JobHunter is running</h3>
      <div className="muted" style={{ fontSize: 12.5 }}>Runs only between Start and Stop — never in the background or at Windows startup. 0 turns a job off.</div>
      <div className="row wrap" style={{ gap: 12, alignItems: 'flex-end' }}>
        <label className="field" style={{ width: 200 }}>Discovery every (hours)<input className="input" type="number" min={0} max={168} step={0.5} value={val.discovery_hours} onChange={e => setV({ ...val, discovery_hours: Number(e.target.value) })} /></label>
        <label className="field" style={{ width: 200 }}>Freshness check every (hours)<input className="input" type="number" min={0} max={168} step={1} value={val.freshness_hours} onChange={e => setV({ ...val, freshness_hours: Number(e.target.value) })} /></label>
        <button className="btn btn-sm" onClick={async () => { await api.put('/api/settings/prefs/schedule', { value: val }); toast.show('Schedule saved'); cur.reload() }}>Save schedule</button>
      </div>
    </div>
  )
}

export default function SearchConfig() {
  const toast = useToast()
  const list = usePoll(() => api.get<Profile[]>('/api/search-profiles'))
  const srcs = usePoll(() => api.get<Src[]>('/api/sources'))
  const [edit, setEdit] = useState<Profile | 'new' | null>(null)
  const name = (k: string) => srcs.data?.find(s => s.key === k)?.name ?? k
  return (
    <div className="stack">
      {toast.el}
      <div className="page-head">
        <div><h1>Job Search Configuration</h1><p>Search profiles say what to look for. Discovery runs every active profile against its sources and scores results against your verified profile.</p></div>
        {!edit && <button className="btn btn-primary" onClick={() => setEdit('new')}><Plus size={14} />New search profile</button>}
      </div>
      {edit && <Editor init={edit === 'new' ? null : edit} srcs={srcs.data ?? []} onDone={() => { setEdit(null); list.reload() }} />}
      {(list.data ?? []).map(p => (
        <div key={p.id} className="card card-pad row" style={{ alignItems: 'flex-start', justifyContent: 'space-between', opacity: p.enabled ? 1 : 0.6 }}>
          <div className="stack" style={{ gap: 4 }}>
            <div style={{ fontWeight: 600 }}>{p.name} {!p.enabled && <span className="pill">paused</span>}</div>
            <div className="row wrap" style={{ gap: 4 }}>{p.keywords.map(k => <span key={k} className="pill brand">{k}</span>)}</div>
            <div className="muted" style={{ fontSize: 12.5 }}>
              {p.locations.length ? `${p.locations.join(', ')} +${p.radius_km} km` : 'any location'} · {p.remote} · max {p.max_age_days} days · recommend ≥ {p.min_score}
              {p.exclude_keywords.length > 0 && ` · excluding ${p.exclude_keywords.join(', ')}`}
            </div>
            <div className="faint" style={{ fontSize: 12 }}>Sources: {p.source_keys.length ? p.source_keys.map(name).join(', ') : 'all enabled'}</div>
          </div>
          <div className="row">
            <button className="btn btn-sm" onClick={() => setEdit(p)}><Pencil size={13} />Edit</button>
            <button className="btn btn-sm btn-ghost" onClick={async () => {
              if (!window.confirm(`Delete search profile "${p.name}"? Stored vacancies are kept.`)) return
              try { await api.del(`/api/search-profiles/${p.id}`); list.reload() } catch (e) { toast.show((e as Error).message, true) }
            }}><Trash2 size={13} /></button>
          </div>
        </div>
      ))}
      {list.data?.length === 0 && !edit && <div className="card empty">No search profiles yet. Create one to start discovering vacancies.</div>}
      <Schedule />
    </div>
  )
}
