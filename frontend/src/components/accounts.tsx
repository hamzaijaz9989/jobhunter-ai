import { useState } from 'react'
import { CheckCircle2, Globe, LogIn, Plus, Trash2 } from 'lucide-react'
import { api } from '../api'
import { fmtAgo, usePoll } from '../hooks'
import { useToast } from '../App'

type Mk = { key: string; label: string; domains: string[]; job_url_pattern: string | null; alert_senders: string[]; login_url: string | null
  builtin: boolean; batch: number; account_status: string; account_checked_at: string | null; can_check_cookie: boolean; listings: number; applications: number }
type Browser = { installed: boolean; channel: string; running: boolean; last_error: string | null }

const BATCH: Record<number, string> = { 1: 'First batch', 2: 'Second batch', 3: 'Your marketplaces' }

function MarketCard({ m, onChange }: { m: Mk; onChange: () => void }) {
  const toast = useToast()
  const run = async (fn: () => Promise<unknown>, msg: string) => { try { await fn(); toast.show(msg); onChange() } catch (e) { toast.show((e as Error).message, true) } }
  const on = m.account_status === 'connected'
  return (
    <div className="card card-pad stack" style={{ gap: 8 }}>
      {toast.el}
      <div className="row" style={{ justifyContent: 'space-between' }}>
        <h3>{m.label}</h3>
        <span className={`pill ${on ? 'ok' : ''}`}>{on ? <><CheckCircle2 size={11} />signed in</> : 'not signed in'}</span>
      </div>
      <div className="faint" style={{ fontSize: 12 }}>{m.domains.join(', ')} · {m.listings} vacancies · {m.applications} applications{m.account_checked_at ? ` · checked ${fmtAgo(m.account_checked_at)}` : ''}</div>
      <div className="row wrap" style={{ gap: 6 }}>
        <button className="btn btn-sm" onClick={() => run(() => api.post(`/api/marketplaces/${m.key}/sign-in`), `${m.label} opened in the JobHunter browser window — sign in there yourself`)}><LogIn size={13} />Open sign-in</button>
        {m.can_check_cookie
          ? <button className="btn btn-sm" onClick={() => run(() => api.post(`/api/marketplaces/${m.key}/check`), 'Checked')}>Check</button>
          : <button className="btn btn-sm" onClick={() => run(() => api.put(`/api/marketplaces/${m.key}/account`, { connected: !on }), on ? 'Marked as signed out' : 'Marked as signed in')}>{on ? 'Mark signed out' : "I'm signed in"}</button>}
        {!m.builtin && <button className="btn btn-sm btn-ghost" aria-label="Delete" onClick={() => run(() => api.del(`/api/marketplaces/${m.key}`), 'Deleted')}><Trash2 size={13} /></button>}
      </div>
    </div>
  )
}

function AddMarketplace({ onDone }: { onDone: () => void }) {
  const toast = useToast()
  const [f, setF] = useState({ label: '', key: '', domains: '', example_url: '', job_url_pattern: '', alert_senders: '', login_url: '' })
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value })
  return (
    <div className="card card-pad stack" style={{ gap: 8 }}>
      {toast.el}
      <h3><Plus size={15} style={{ verticalAlign: -2 }} /> Add a job marketplace</h3>
      <div className="muted" style={{ fontSize: 12.5 }}>JobHunter will recognise its job links in listings you paste and in its alert e-mails, and you can sign in to it in JobHunter's browser window. It is never searched or automated.</div>
      <div className="grid g-2" style={{ gap: 8 }}>
        <input className="input" placeholder="Name (e.g. Jobware)" value={f.label} onChange={e => setF({ ...f, label: e.target.value, key: f.key || '' })} />
        <input className="input" placeholder="Short key (e.g. jobware)" value={f.key} onChange={set('key')} />
        <input className="input" placeholder="Domains, comma-separated (jobware.de)" value={f.domains} onChange={set('domains')} />
        <input className="input" placeholder="Example job link (https://…)" value={f.example_url} onChange={set('example_url')} />
        <input className="input mono" placeholder="Optional: job-id pattern, e.g. jobware\.de/job/.*-(\d+)\.html" value={f.job_url_pattern} onChange={set('job_url_pattern')} />
        <input className="input" placeholder="Alert e-mail sender domains (optional)" value={f.alert_senders} onChange={set('alert_senders')} />
        <input className="input" placeholder="Sign-in page (optional, https://…)" value={f.login_url} onChange={set('login_url')} />
      </div>
      <div><button className="btn btn-sm btn-primary" disabled={!f.label || !f.key || !f.domains} onClick={async () => {
        const split = (s: string) => s.split(',').map(x => x.trim()).filter(Boolean)
        try {
          await api.post('/api/marketplaces', { key: f.key, label: f.label, domains: split(f.domains), alert_senders: split(f.alert_senders),
            job_url_pattern: f.job_url_pattern || null, example_url: f.example_url || null, login_url: f.login_url || null })
          setF({ label: '', key: '', domains: '', example_url: '', job_url_pattern: '', alert_senders: '', login_url: '' }); toast.show('Marketplace added'); onDone()
        } catch (e) { toast.show((e as Error).message, true) }
      }}>Add marketplace</button></div>
    </div>
  )
}

export function MarketplaceAccounts() {
  const mk = usePoll(() => api.get<Mk[]>('/api/marketplaces'), 10000)
  const br = usePoll(() => api.get<Browser>('/api/browser/status'), 10000)
  const batches = [...new Set((mk.data ?? []).map(m => m.batch))].sort()
  return (
    <div className="stack" style={{ gap: 10 }}>
      <div><h2><Globe size={17} style={{ verticalAlign: -3 }} /> Marketplace accounts</h2>
        <div className="muted" style={{ fontSize: 12.5 }}>Sign in yourself in JobHunter's own browser window ({br.data?.channel === 'msedge' ? 'Microsoft Edge' : br.data?.channel === 'chrome' ? 'Google Chrome' : br.data?.channel ?? '…'}, separate profile; your passwords are never seen or stored by JobHunter).
          When you apply on a marketplace, JobHunter opens the listing there with your documents ready — you click “Apply” yourself.
          {br.data && !br.data.installed && <b> Browser automation is not installed: run scripts/setup.ps1.</b>}
          {br.data?.last_error && <span style={{ color: 'var(--err)' }}> Last browser error: {br.data.last_error}</span>}</div></div>
      {batches.map(b => <div key={b} className="stack" style={{ gap: 8 }}>
        <div className="faint" style={{ fontSize: 12, fontWeight: 600 }}>{BATCH[b] ?? `Batch ${b}`}</div>
        <div className="grid g-3" style={{ alignItems: 'start' }}>{(mk.data ?? []).filter(m => m.batch === b).map(m => <MarketCard key={m.key} m={m} onChange={mk.reload} />)}</div>
      </div>)}
      <AddMarketplace onDone={mk.reload} />
    </div>
  )
}

type GmailSt = { connected: boolean; client_configured: boolean; email?: string; scopes?: string[]; scopes_requested: string[]; redirect_uri: string; last_message_stored_at: string | null }

export function GmailCard() {
  const toast = useToast()
  const st = usePoll(() => api.get<GmailSt>('/api/gmail/status'), 8000)
  const [json, setJson] = useState('')
  const g = st.data
  const run = async (fn: () => Promise<unknown>, msg: string) => { try { await fn(); toast.show(msg); st.reload() } catch (e) { toast.show((e as Error).message, true) } }
  return (
    <div className="card">
      {toast.el}
      <div className="card-head"><h3>Gmail</h3>{g && <span className={`pill ${g.connected ? 'ok' : ''}`}>{g.connected ? `connected · ${g.email}` : 'not connected'}</span>}</div>
      <div className="card-pad stack" style={{ gap: 8, fontSize: 13 }}>
        <div className="muted">Reads job-related e-mails (recruiter replies, job alerts) and creates drafts. Sending happens only after you approve an application. Permissions requested: read + compose — no delete, no settings. Your Google password is never seen; the access token is stored encrypted on this PC.</div>
        {g && !g.client_configured && <div className="stack" style={{ gap: 6 }}>
          <div><b>Step 1 — your Google OAuth client.</b> Create it once in Google Cloud (see CONFIGURATION.md, “Gmail”): application type <i>Desktop app</i>, Gmail API enabled, your address added as test user. Then choose the downloaded file <span className="mono">client_secret_….json</span>:</div>
          <div><input type="file" accept=".json,application/json" onChange={async e => {
            const f = e.target.files?.[0]; if (!f) return
            const text = await f.text(); e.target.value = ''
            run(() => api.put('/api/gmail/client', { client_json: text }), 'OAuth client saved (encrypted)')
          }} /></div>
          <div className="faint" style={{ fontSize: 12 }}>or paste its contents:</div>
          <textarea className="input mono" rows={4} placeholder='{"installed": {"client_id": "….apps.googleusercontent.com", …}}' value={json} onChange={e => setJson(e.target.value)} />
          <div><button className="btn btn-sm" disabled={json.length < 20} onClick={() => run(() => api.put('/api/gmail/client', { client_json: json }).then(() => setJson('')), 'OAuth client saved (encrypted)')}>Save client</button></div>
        </div>}
        {g && g.client_configured && !g.connected && <div className="row" style={{ gap: 6 }}>
          <button className="btn btn-primary btn-sm" onClick={async () => {
            try { const r = await api.post<{ auth_url: string }>('/api/gmail/connect'); window.open(r.auth_url, '_blank', 'noopener') } catch (e) { toast.show((e as Error).message, true) }
          }}>Connect Gmail</button>
          <span className="faint" style={{ fontSize: 12 }}>Opens Google's own sign-in page; you approve there. Redirect: {g.redirect_uri}</span>
        </div>}
        {g?.connected && <div className="row wrap" style={{ gap: 6 }}>
          <button className="btn btn-sm" onClick={() => run(() => api.post('/api/gmail/sync', { days: 14 }), 'Inbox check queued')}>Check inbox now</button>
          <button className="btn btn-sm btn-ghost" onClick={() => { if (confirm('Disconnect Gmail? The access token is revoked and deleted.')) run(() => api.post('/api/gmail/disconnect'), 'Gmail disconnected') }}>Disconnect</button>
          <span className="faint" style={{ fontSize: 12 }}>last e-mail stored {fmtAgo(g.last_message_stored_at)}</span>
        </div>}
      </div>
    </div>
  )
}
