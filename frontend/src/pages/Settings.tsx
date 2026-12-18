import { useState } from 'react'
import { KeyRound, Trash2 } from 'lucide-react'
import { api } from '../api'
import { usePoll } from '../hooks'
import { useToast } from '../App'
import { GmailCard } from '../components/accounts'

type Secret = { name: string; label: string; set: boolean }
type Models = {
  routing: { reasoning: string; extraction: string; classification: string; fallbacks: string[] }
  providers: Record<string, { configured: boolean; models?: string[] }>
}

function SecretRow({ s, onChange }: { s: Secret; onChange: () => void }) {
  const [val, setVal] = useState('')
  const toast = useToast()
  return (
    <tr>
      {toast.el}
      <td><div style={{ fontWeight: 560 }}>{s.label}</div><div className="mono faint">{s.name}</div></td>
      <td>{s.set ? <span className="pill ok"><span className="dot" />stored (encrypted)</span> : <span className="pill">not set</span>}</td>
      <td style={{ width: 380 }}>
        <div className="row">
          <input className="input" type="password" autoComplete="off" placeholder={s.set ? 'Replace value…' : 'Paste value…'} value={val} onChange={e => setVal(e.target.value)} />
          <button className="btn btn-sm btn-primary" disabled={!val} onClick={async () => {
            try { await api.put(`/api/settings/secrets/${s.name}`, { value: val }); setVal(''); onChange(); toast.show('Saved') } catch (e) { toast.show((e as Error).message, true) }
          }}>Save</button>
          {s.set && <button className="btn btn-sm" title="Remove" onClick={async () => {
            if (!confirm(`Remove ${s.label}?`)) return
            await api.del(`/api/settings/secrets/${s.name}`); onChange()
          }}><Trash2 size={13} /></button>}
        </div>
      </td>
    </tr>
  )
}

function ResearchContact() {
  const toast = useToast()
  const pref = usePoll(() => api.get<{ value: { wikimedia_contact?: string } | null }>('/api/settings/prefs/research'))
  const [v, setV] = useState<string | null>(null)
  const cur = pref.data?.value?.wikimedia_contact ?? ''
  return (
    <div className="card card-pad stack" style={{ gap: 8 }}>
      {toast.el}
      <h3>Company research</h3>
      <p className="muted" style={{ margin: 0 }}>Optional: Wikidata (company size, founding year, official website) is only queried when a contact is
        configured, because Wikimedia requires automated clients to identify themselves. The contact is sent only to wikidata.org, in the User-Agent header.
        Leave empty to skip Wikidata; all other checks still run.</p>
      <div className="row" style={{ gap: 6 }}>
        <input className="input" style={{ flex: 1 }} placeholder="e-mail address or URL" value={v ?? cur} onChange={e => setV(e.target.value)} />
        <button className="btn btn-sm" disabled={v === null} onClick={async () => {
          const val = (v ?? '').trim()
          if (val && !/^([^@\s]+@[^@\s]+\.[a-z]{2,}|https?:\/\/\S+)$/i.test(val)) { toast.show('Enter an e-mail address or a URL', true); return }
          try { await api.put('/api/settings/prefs/research', { value: { wikimedia_contact: val } }); setV(null); pref.reload(); toast.show(val ? 'Wikidata lookups enabled' : 'Wikidata lookups disabled') }
          catch (e) { toast.show((e as Error).message, true) }
        }}>Save</button>
      </div>
    </div>
  )
}

export default function Settings() {
  const toast = useToast()
  const secrets = usePoll(() => api.get<Secret[]>('/api/settings/secrets'))
  const models = usePoll(() => api.get<Models>('/api/settings/models'))
  const [routing, setRouting] = useState<Models['routing'] | null>(null)
  const r = routing ?? models.data?.routing

  return (
    <div className="stack">
      {toast.el}
      <div className="page-head"><div><h1>Settings</h1><p>Credentials are encrypted with Windows DPAPI for your user account and never leave this machine.</p></div></div>

      <div className="card">
        <div className="card-head"><h3><KeyRound size={15} style={{ verticalAlign: -2 }} /> API keys & credentials</h3></div>
        <table className="tbl"><tbody>
          {(secrets.data ?? []).filter(s => !['google_oauth_token', 'google_oauth_client'].includes(s.name)).map(s => <SecretRow key={s.name} s={s} onChange={secrets.reload} />)}
        </tbody></table>
      </div>

      <div className="card">
        <div className="card-head"><h3>AI model routing</h3>
          <div className="row">
            {models.data && Object.entries(models.data.providers).map(([n, p]) => (
              <span key={n} className={`pill ${p.configured ? 'ok' : ''}`}><span className="dot" />{n}</span>
            ))}
          </div>
        </div>
        {r && (
          <div className="card-pad grid g-2">
            {(['reasoning', 'extraction', 'classification'] as const).map(k => (
              <label key={k} className="field" style={{ textTransform: 'capitalize' }}>{k}
                <input className="input mono" value={r[k]} onChange={e => setRouting({ ...r, [k]: e.target.value })} />
              </label>
            ))}
            <label className="field">Fallback chain (comma separated)
              <input className="input mono" value={r.fallbacks.join(', ')} onChange={e => setRouting({ ...r, fallbacks: e.target.value.split(',').map(x => x.trim()).filter(Boolean) })} />
            </label>
            <div className="muted" style={{ fontSize: 12.5, gridColumn: '1 / -1' }}>
              Format <span className="mono">provider:model</span> — providers: anthropic, gemini, openai, ollama.
              Local Ollama models: {models.data?.providers.ollama.models?.join(', ') || 'none detected'}.
              Document extraction never uses the small local model (accuracy).
            </div>
            <div><button className="btn btn-primary" disabled={!routing} onClick={async () => {
              try { await api.put('/api/settings/models', routing); setRouting(null); models.reload(); toast.show('Model routing saved') } catch (e) { toast.show((e as Error).message, true) }
            }}>Save routing</button></div>
          </div>
        )}
      </div>

      <GmailCard />

      <ResearchContact />

      <Backups />

      <div className="card card-pad">
        <h3>Automation & autostart</h3>
        <p className="muted" style={{ marginBottom: 0 }}>JobHunter never starts with Windows. It runs only after you press START in the launcher and stops on STOP or shutdown.
          Applications and emails always require your explicit approval.</p>
      </div>
    </div>
  )
}

function Backups() {
  const toast = useToast()
  const { data, reload } = usePoll(() => api.get<{ folder: string; items: { name: string; size: number; created_at: string }[] }>('/api/system/backups'))
  const [busy, setBusy] = useState(false)
  return (
    <div className="card">{toast.el}
      <div className="card-head"><h3>Backups</h3><span className="faint" style={{ fontSize: 12 }}>{data?.folder}</span></div>
      <div className="card-pad stack" style={{ gap: 8, fontSize: 13 }}>
        <div className="muted">A verified ZIP of your database, uploads, generated documents and frozen application records. API keys, the Gmail connection and marketplace sign-ins are not included (re-enter them after a restore). Backups are never deleted automatically; restoring is a manual step described in CONFIGURATION.md.</div>
        <div><button className="btn btn-primary" disabled={busy} onClick={async () => {
          setBusy(true)
          try { const r = await api.post<{ name: string; size: number }>('/api/system/backup'); toast.show(`Saved ${r.name} (${(r.size / 1048576).toFixed(1)} MB)`); reload() } catch (e) { toast.show((e as Error).message, true) } finally { setBusy(false) }
        }}>{busy ? 'Backing up…' : 'Back up now'}</button></div>
        {(data?.items ?? []).slice(0, 8).map(b => <div key={b.name} className="row" style={{ gap: 10 }}>
          <a href={`/api/system/backups/${b.name}`}>{b.name}</a><span className="faint">{(b.size / 1048576).toFixed(1)} MB</span></div>)}
      </div>
    </div>
  )
}
