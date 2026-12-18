import { useRef, useState } from 'react'
import { AlertTriangle, Check, FileUp, Pencil, Plus, RefreshCw, X } from 'lucide-react'
import { api, type Doc, type Issue, type ProfileItem, type TaskRow } from '../api'
import { fmtAgo, usePoll } from '../hooks'
import { useToast } from '../App'

const CATS = ['personal', 'experience', 'education', 'skill', 'certification', 'language', 'project', 'achievement']
const TEMPLATES: Record<string, Record<string, unknown>> = {
  personal: { field: 'name', value: '' },
  experience: { employer: '', title: '', location: '', start: 'YYYY-MM', end: null, responsibilities: [], achievements: [], technologies: [] },
  education: { institution: '', degree: '', field: '', start: '', end: '' },
  skill: { name: '', kind: 'technical' },
  certification: { name: '', issuer: '', date: '' },
  language: { name: '', proficiency: 'B2' },
  project: { name: '', description: '', role: '', technologies: [], outcomes: [], url: '' },
  achievement: { text: '', context: '' },
}

function label(i: ProfileItem) {
  const d = i.data as Record<string, string>
  switch (i.category) {
    case 'personal': return `${d.field}: ${d.value}`
    case 'experience': return [d.title, d.employer].filter(Boolean).join(' · ')
    case 'education': return [d.degree, d.institution].filter(Boolean).join(' · ')
    case 'language': return `${d.name}${d.proficiency ? ` — ${d.proficiency}` : ''}`
    case 'achievement': return d.text
    default: return d.name ?? JSON.stringify(d)
  }
}

function ItemEditor({ initial, onSave, onCancel }: { initial: Record<string, unknown>; onSave: (d: Record<string, unknown>) => void; onCancel: () => void }) {
  const [text, setText] = useState(JSON.stringify(initial, null, 2))
  const [err, setErr] = useState<string | null>(null)
  return (
    <div className="stack" style={{ gap: 8, width: '100%' }}>
      <textarea className="input mono" rows={Math.min(14, text.split('\n').length + 1)} value={text} onChange={e => setText(e.target.value)} />
      {err && <div className="banner err">{err}</div>}
      <div className="row">
        <button className="btn btn-primary btn-sm" onClick={() => {
          try { onSave(JSON.parse(text)) } catch (e) { setErr('Invalid JSON: ' + (e as Error).message) }
        }}><Check size={13} />Save & verify</button>
        <button className="btn btn-sm" onClick={onCancel}>Cancel</button>
      </div>
    </div>
  )
}

export default function Profile() {
  const toast = useToast()
  const [tab, setTab] = useState<'review' | 'documents' | 'issues'>('review')
  const [cat, setCat] = useState<string>('all')
  const [editing, setEditing] = useState<number | 'new' | null>(null)
  const [newCat, setNewCat] = useState('skill')
  const [drag, setDrag] = useState(false)
  const fileRef = useRef<HTMLInputElement>(null)
  const docs = usePoll(() => api.get<Doc[]>('/api/profile/documents'), 4000)
  const items = usePoll(() => api.get<ProfileItem[]>('/api/profile/items'), 4000)
  const issues = usePoll(() => api.get<Issue[]>('/api/profile/issues'), 4000)
  const tasks = usePoll(() => api.get<TaskRow[]>('/api/tasks?limit=50'), 4000)
  const reloadAll = () => { docs.reload(); items.reload(); issues.reload(); tasks.reload() }

  const upload = async (files: FileList | null) => {
    if (!files) return
    for (const f of Array.from(files)) {
      const fd = new FormData(); fd.append('file', f)
      try {
        const r = await api.upload<{ duplicate: boolean }>('/api/profile/documents?kind=resume', fd)
        toast.show(r.duplicate ? `${f.name} was already uploaded` : `${f.name} uploaded — analysis queued`)
      } catch (e) { toast.show(`${f.name}: ${(e as Error).message}`, true) }
    }
    reloadAll()
  }
  const setStatus = async (id: number, status: string) => { await api.patch(`/api/profile/items/${id}`, { status }); reloadAll() }
  const all = items.data ?? []
  const shown = all.filter(i => cat === 'all' || i.category === cat)
  const pending = shown.filter(i => i.status === 'proposed')
  const docTask = (d: Doc) => (tasks.data ?? []).find(t => t.agent === 'profile_intelligence' && (t.payload as { document_id?: number }).document_id === d.id)

  return (
    <div className="stack">
      {toast.el}
      <div className="page-head">
        <div><h1>Master Professional Profile</h1>
          <p>Every fact is extracted with a verbatim source quote. Only facts you verify are ever used in applications.</p></div>
        <div className="row">
          <button className="btn" onClick={() => fileRef.current?.click()}><FileUp size={15} />Upload documents</button>
          <input ref={fileRef} type="file" multiple accept=".pdf,.docx,.txt,.md" hidden onChange={e => upload(e.target.files)} />
        </div>
      </div>

      <div className="tabs">
        <button className={tab === 'review' ? 'active' : ''} onClick={() => setTab('review')}>Profile facts ({all.length})</button>
        <button className={tab === 'documents' ? 'active' : ''} onClick={() => setTab('documents')}>Source documents ({docs.data?.length ?? 0})</button>
        <button className={tab === 'issues' ? 'active' : ''} onClick={() => setTab('issues')}>Issues to resolve ({issues.data?.length ?? 0})</button>
      </div>

      {tab === 'documents' && (
        <>
          <div className={`dropzone ${drag ? 'drag' : ''}`} onClick={() => fileRef.current?.click()}
            onDragOver={e => { e.preventDefault(); setDrag(true) }} onDragLeave={() => setDrag(false)}
            onDrop={e => { e.preventDefault(); setDrag(false); upload(e.dataTransfer.files) }}>
            <FileUp size={26} color="var(--brand)" />
            <div style={{ fontWeight: 600, marginTop: 6 }}>Drop resumes, certificates or project write-ups</div>
            <div className="muted" style={{ fontSize: 12.5 }}>PDF, DOCX, TXT or MD · max 15 MB · stored only on this computer</div>
          </div>
          <div className="card">
            <table className="tbl">
              <thead><tr><th>Document</th><th>Uploaded</th><th>Analysis</th><th>Method</th><th /></tr></thead>
              <tbody>
                {(docs.data ?? []).map(d => {
                  const t = docTask(d)
                  return (
                    <tr key={d.id}>
                      <td><a href={`/api/profile/documents/${d.id}/file`} target="_blank" rel="noreferrer" style={{ fontWeight: 560 }}>{d.filename}</a>
                        <div className="faint" style={{ fontSize: 12 }}>{(d.size_bytes / 1024).toFixed(0)} KB · {d.text_chars} chars of text</div></td>
                      <td className="muted">{fmtAgo(d.uploaded_at)}</td>
                      <td>
                        <span className={`pill ${d.extraction_status === 'analyzed' ? 'ok' : d.extraction_status === 'failed' ? 'err' : 'warn'}`}>
                          <span className="dot" />{t && t.status === 'queued' ? 'queued — press Start' : d.extraction_status}</span>
                        {t?.result && Array.isArray((t.result as { warnings?: string[] }).warnings) &&
                          ((t.result as { warnings: string[] }).warnings).map((w, i) => <div key={i} className="faint" style={{ fontSize: 12, marginTop: 4 }}>⚠ {w}</div>)}
                        {d.error && <div style={{ color: 'var(--err)', fontSize: 12 }}>{d.error}</div>}
                      </td>
                      <td className="mono faint">{d.extraction_method ?? '—'}</td>
                      <td><button className="btn btn-sm" title="Re-run analysis" onClick={async () => { await api.post(`/api/profile/documents/${d.id}/reanalyze`); reloadAll() }}><RefreshCw size={13} /></button></td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
            {docs.data?.length === 0 && <div className="empty">No documents yet. Upload your resume versions to build the profile.</div>}
          </div>
        </>
      )}

      {tab === 'issues' && (
        <div className="stack" style={{ gap: 10 }}>
          {(issues.data ?? []).length === 0 && <div className="card empty">No open issues.</div>}
          {(issues.data ?? []).map(x => (
            <div key={x.id} className="card card-pad row" style={{ alignItems: 'flex-start' }}>
              <AlertTriangle size={16} color={x.kind === 'conflict' ? 'var(--err)' : 'var(--warn)'} style={{ marginTop: 2 }} />
              <div style={{ flex: 1 }}>
                <div><span className={`pill ${x.kind === 'conflict' ? 'err' : 'warn'}`}>{x.kind}</span> {x.message}</div>
                {x.kind === 'conflict' && (
                  <div className="row wrap" style={{ marginTop: 8 }}>
                    {x.item_ids.map(id => {
                      const it = all.find(i => i.id === id)
                      return it ? <button key={id} className="btn btn-sm" onClick={async () => {
                        await api.patch(`/api/profile/issues/${x.id}`, { status: 'resolved', keep_item_id: id }); reloadAll()
                      }}>Keep: {JSON.stringify(it.data).slice(0, 80)}</button> : null
                    })}
                  </div>
                )}
              </div>
              <button className="btn btn-sm" onClick={async () => { await api.patch(`/api/profile/issues/${x.id}`, { status: 'dismissed' }); reloadAll() }}>Dismiss</button>
            </div>
          ))}
        </div>
      )}

      {tab === 'review' && (
        <>
          <div className="row wrap">
            {['all', ...CATS].map(c => (
              <button key={c} className={`btn btn-sm ${cat === c ? 'btn-primary' : ''}`} onClick={() => setCat(c)} style={{ textTransform: 'capitalize' }}>
                {c} <span style={{ opacity: .7 }}>{c === 'all' ? all.length : all.filter(i => i.category === c).length}</span>
              </button>
            ))}
            <div style={{ flex: 1 }} />
            {pending.length > 0 && (
              <button className="btn btn-sm" onClick={async () => {
                if (!confirm(`Mark ${pending.length} pending item(s) as verified? Only do this after reading them.`)) return
                await api.post('/api/profile/items/bulk', { ids: pending.map(i => i.id), status: 'verified' }); reloadAll()
              }}><Check size={13} />Verify all shown ({pending.length})</button>
            )}
            <select className="input" style={{ width: 150 }} value={newCat} onChange={e => setNewCat(e.target.value)}>
              {CATS.map(c => <option key={c}>{c}</option>)}
            </select>
            <button className="btn btn-sm" onClick={() => setEditing('new')}><Plus size={13} />Add fact</button>
          </div>

          {editing === 'new' && (
            <div className="card card-pad">
              <h3 style={{ marginBottom: 8 }}>New {newCat} (you confirm it's accurate → verified)</h3>
              <ItemEditor initial={TEMPLATES[newCat]} onCancel={() => setEditing(null)} onSave={async d => {
                try { await api.post('/api/profile/items', { category: newCat, data: d }); setEditing(null); reloadAll() } catch (e) { toast.show((e as Error).message, true) }
              }} />
            </div>
          )}

          <div className="stack" style={{ gap: 8 }}>
            {shown.length === 0 && <div className="card empty">No facts yet. Upload documents, press Start, then review what was extracted here.</div>}
            {shown.map(i => (
              <div key={i.id} className={`item-card ${i.status}`}>
                {editing === i.id ? (
                  <ItemEditor initial={i.data} onCancel={() => setEditing(null)} onSave={async d => {
                    await api.patch(`/api/profile/items/${i.id}`, { data: d, status: 'verified' }); setEditing(null); reloadAll()
                  }} />
                ) : (
                  <>
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div className="row wrap">
                        <span className="pill" style={{ textTransform: 'capitalize' }}>{i.category}</span>
                        <span style={{ fontWeight: 580 }}>{label(i)}</span>
                        {i.status === 'verified' ? <span className="pill ok">verified</span> : <span className="pill warn">needs review</span>}
                        {i.data.needs_structuring ? <span className="pill err">incomplete — edit to structure</span> : null}
                        <span className="faint" style={{ fontSize: 11.5 }}>{i.origin === 'user' ? 'entered by you' : `confidence ${Math.round(i.confidence * 100)}%`}</span>
                      </div>
                      {['experience', 'education', 'project', 'certification'].includes(i.category) && (
                        <div className="muted mono" style={{ fontSize: 11.5, marginTop: 4, whiteSpace: 'pre-wrap' }}>
                          {Object.entries(i.data).filter(([k]) => !['employer', 'title', 'degree', 'institution', 'name', 'needs_structuring'].includes(k))
                            .map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join('; ') : v ?? 'present'}`).join('   ')}
                        </div>
                      )}
                      {i.source_excerpt && <div className="excerpt">Source: “{i.source_excerpt}”</div>}
                    </div>
                    <div className="row">
                      {i.status !== 'verified' && <button className="btn btn-sm" title="Verify" onClick={() => setStatus(i.id, 'verified')}><Check size={13} /></button>}
                      <button className="btn btn-sm" title="Edit" onClick={() => setEditing(i.id)}><Pencil size={13} /></button>
                      <button className="btn btn-sm" title="Reject" onClick={() => setStatus(i.id, 'rejected')}><X size={13} /></button>
                    </div>
                  </>
                )}
              </div>
            ))}
          </div>
        </>
      )}
    </div>
  )
}
