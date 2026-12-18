import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { CheckCircle2, ExternalLink, FileText, Globe, Mail, PenLine, RefreshCw, Send, ShieldCheck, Trash2 } from 'lucide-react'
import { api } from '../api'
import { fmtAgo, fmtTime, usePoll } from '../hooks'
import { useToast } from '../App'
import { TrustBadge, type RiskGate } from '../components/trust'

type Row = { id: number; job_id: number; status: string; method: string; target_url: string | null; title: string | null; company: string | null
  trust_level: string | null; created_at: string; updated_at: string; approved_at: string | null; submitted_at: string | null
  needs_you_reason: string | null; recipient: string | null; open_items: number }
type Field = { jid: string; kind: string; label: string; name?: string; required?: boolean; value: unknown; source: string | null
  status: string; options?: { value: string; text: string }[]; user_confirmed?: boolean }
type Full = Row & {
  job: { id: number; title: string; company: string; location: string | null; url: string | null; apply_url: string | null; match_score: number | null; risk_gate: RiskGate }
  company_info: { id: number; name: string; trust_level: string | null; website: string | null; domain: string | null; summary: string | null } | null
  fields: Field[]; recipient_source: string | null; email_subject: string | null; email_body: string | null; gmail_draft_id: string | null
  documents: { kind: string; id: number; name: string; sha256: string; version: number; checks?: string[] }[]
  submitted_documents: { kind: string; name: string; sha256: string }[] | null
  screenshot: boolean; result_screenshot: boolean; eml: boolean
  submission_evidence: { type: string; text?: string; url?: string; note?: string; message_id?: string; from?: string; subject?: string } | null
  approval_snapshot: { hash: string; note?: string } | null
  problems: string[]; recipient_warnings: string[]; vacancy_recipients: string[]
  events: { ts: string; kind: string; actor: string; message: string }[]
  emails: { id: number; direction: string; from: string | null; subject: string | null; sent_at: string | null; classification: string | null }[]
  marketplace: string | null
}

export const STATUS: Record<string, { label: string; cls: string }> = {
  draft: { label: 'Draft', cls: '' }, preparing: { label: 'Preparing…', cls: 'brand' },
  awaiting_approval: { label: 'Awaiting your approval', cls: 'warn' }, approved: { label: 'Approved — submitting soon', cls: 'brand' },
  submitting: { label: 'Submitting…', cls: 'brand' }, needs_you: { label: 'Needs you', cls: 'warn' },
  manual_ready: { label: 'Ready — apply yourself', cls: 'warn' }, submission_unclear: { label: 'Result unclear', cls: 'err' },
  submitted: { label: 'Submitted', cls: 'ok' }, response_received: { label: 'Response received', cls: 'ok' },
  interview_scheduled: { label: 'Interview scheduled', cls: 'ok' }, interview_completed: { label: 'Interview completed', cls: 'ok' },
  offer: { label: 'Offer', cls: 'ok' }, rejected: { label: 'Rejected', cls: '' }, withdrawn: { label: 'Withdrawn', cls: '' },
  listing_expired: { label: 'Listing expired', cls: '' }, failed: { label: 'Failed', cls: 'err' },
}
export const METHOD: Record<string, string> = { employer_form: "Employer's application form", email: 'E-mail via Gmail',
  marketplace_manual: 'On the marketplace (you apply)', manual: 'Other (you apply)' }
const SENT = ['submitted', 'response_received', 'interview_scheduled', 'interview_completed', 'offer', 'rejected']
const SRC = (s: string | null) => !s ? '' : s.startsWith('profile:') ? 'your verified profile' : s.startsWith('saved_answer:') ? 'your saved answer'
  : s.startsWith('resume:') ? 'generated resume' : s.startsWith('cover_letter:') ? 'generated cover letter' : s === 'user' ? 'you' : s

export function StatusPill({ s }: { s: string }) {
  const x = STATUS[s] ?? { label: s, cls: '' }
  return <span className={`pill ${x.cls}`}>{x.label}</span>
}

function FieldRow({ f, onSave }: { f: Field; onSave: (v: { value?: unknown; confirmed?: boolean }) => void }) {
  const [v, setV] = useState<string | null>(null)
  const cur = v ?? (f.value === null || f.value === undefined || typeof f.value === 'boolean' ? '' : String(f.value))
  if (f.status === 'declaration') {
    return <tr style={{ background: f.user_confirmed ? undefined : 'var(--warn-bg)' }}>
      <td colSpan={2}><div style={{ fontWeight: 560 }}>{f.label}</div>
        <div className="faint" style={{ fontSize: 12 }}>Declaration / consent — never ticked for you{f.required ? ' · required by the form' : ''}</div></td>
      <td style={{ whiteSpace: 'nowrap' }}>
        <button className={`btn btn-sm ${f.user_confirmed ? 'btn-primary' : ''}`} onClick={() => onSave({ confirmed: true })}>I agree</button>{' '}
        <button className="btn btn-sm" onClick={() => onSave({ confirmed: false })}>Leave unticked</button>
      </td>
    </tr>
  }
  const missing = f.required && (f.value === null || f.value === '' || f.value === undefined)
  return <tr style={{ background: missing ? 'var(--warn-bg)' : undefined }}>
    <td style={{ width: '32%' }}><div style={{ fontWeight: 560 }}>{f.label || f.name || '(unlabelled field)'}</div>
      <div className="faint" style={{ fontSize: 11.5 }}>{f.kind}{f.required ? ' · required' : ''}</div></td>
    <td>
      {f.kind === 'file' ? <span className="muted">{f.value ? String(f.value).split(/[\\/]/).pop() : 'no file'}</span>
        : f.kind === 'select' || f.kind === 'radio'
          ? <select className="input" value={cur} onChange={e => onSave({ value: e.target.value })}>
              <option value="">— choose —</option>{(f.options ?? []).map(o => <option key={o.value} value={o.value}>{o.text || o.value}</option>)}
            </select>
          : f.kind === 'checkbox'
            ? <label><input type="checkbox" checked={f.value === true} onChange={e => onSave({ value: e.target.checked })} /> tick</label>
            : f.kind === 'textarea'
              ? <textarea className="input" rows={f.value && String(f.value).length > 200 ? 6 : 2} value={cur} onChange={e => setV(e.target.value)} />
              : <input className="input" value={cur} onChange={e => setV(e.target.value)} />}
      {v !== null && <button className="btn btn-sm" style={{ marginTop: 4 }} onClick={() => { onSave({ value: v }); setV(null) }}>Save</button>}
    </td>
    <td className="faint" style={{ fontSize: 12, width: 150 }}>{SRC(f.source) || (missing ? 'needs your answer' : 'left empty')}</td>
  </tr>
}

function Detail({ id, onChanged }: { id: number; onChanged: () => void }) {
  const toast = useToast()
  const { data: a, reload } = usePoll(() => api.get<Full>(`/api/applications/${id}`), 4000, [id])
  const { data: eng } = usePoll(() => api.get<{ state: string }>('/api/system/engine'), 5000)
  const [ok, setOk] = useState(false)
  const [mail, setMail] = useState<{ recipient?: string; recipient_note?: string; email_subject?: string; email_body?: string }>({})
  const [confirmNote, setConfirmNote] = useState('')
  useEffect(() => { setOk(false); setMail({}); setConfirmNote('') }, [id])
  if (!a) return <div className="card empty">Loading…</div>
  const run = async (fn: () => Promise<unknown>, msg: string) => {
    try { await fn(); toast.show(msg); reload(); onChanged() } catch (e) { toast.show((e as Error).message, true) }
  }
  const sent = SENT.includes(a.status)
  const editable = !sent && !['submitting', 'withdrawn'].includes(a.status)
  const stamp = encodeURIComponent(a.updated_at)
  const canApprove = ['awaiting_approval', 'needs_you'].includes(a.status) && (a.method === 'employer_form' || a.method === 'email')
  return (
    <div className="stack" style={{ gap: 12 }}>
      {toast.el}
      <div className="card card-pad stack" style={{ gap: 8 }}>
        <div className="row" style={{ justifyContent: 'space-between', alignItems: 'flex-start' }}>
          <div>
            <h2>{a.job.title}</h2>
            <div className="muted clamp-2" title={a.job.location ?? undefined}>{a.job.company}{a.job.location ? ` · ${a.job.location}` : ''}{a.job.url && <> · <a href={a.job.url} target="_blank" rel="noreferrer noopener">original listing</a></>}</div>
            <div className="faint" style={{ fontSize: 12 }}>{METHOD[a.method]}{a.target_url && <> · <a href={a.target_url} target="_blank" rel="noreferrer noopener">{new URL(a.target_url).host} <ExternalLink size={10} /></a></>}</div>
          </div>
          <div className="stack" style={{ alignItems: 'flex-end', gap: 6 }}>
            <StatusPill s={a.status} />
            <TrustBadge level={a.company_info?.trust_level ?? a.trust_level} small />
          </div>
        </div>
        {a.needs_you_reason && ['needs_you'].includes(a.status) && <div className="banner warn">{a.needs_you_reason}</div>}
        {a.status === 'manual_ready' && <div className="banner info">Your documents are ready. Open the listing{a.marketplace ? ` on ${a.marketplace}` : ''}, apply there yourself (download the files below), then record it with “I submitted it”. JobHunter does not automate marketplaces.</div>}
        {a.status === 'submission_unclear' && <div className="banner err">The website did not confirm the application. Check the result screenshot and your e-mail. Record it with “I submitted it” only if you are sure it arrived.</div>}
        {a.status === 'approved' && eng?.state !== 'running' && <div className="banner warn">Approved. Submission starts when you press Start (top right).</div>}
        <div className="row wrap" style={{ gap: 6 }}>
          {editable && <button className="btn btn-sm" onClick={() => run(() => api.post(`/api/applications/${id}/prepare`), 'Preparing again')}><RefreshCw size={13} />Prepare again</button>}
          {a.target_url && <button className="btn btn-sm" onClick={() => run(() => api.post(`/api/applications/${id}/open`), 'Opened in your Chrome')}><Globe size={13} />Open in my browser</button>}
          {a.status === 'approved' && <button className="btn btn-sm" onClick={() => run(() => api.del(`/api/applications/${id}/approve`), 'Approval withdrawn')}>Withdraw approval</button>}
          {!['withdrawn', 'submitting'].includes(a.status) && <button className="btn btn-sm btn-ghost" onClick={() => { if (confirm('Mark this application as withdrawn?')) run(() => api.post(`/api/applications/${id}/status`, { status: 'withdrawn' }), 'Withdrawn') }}><Trash2 size={13} />Withdraw</button>}
        </div>
      </div>

      <div className="card"><div className="card-head"><h3>Documents</h3><span className="faint" style={{ fontSize: 12 }}>generated from your verified profile</span></div>
        <div className="card-pad stack" style={{ gap: 6, fontSize: 13 }}>
          {a.documents.length === 0 && <div className="muted">Created when the application is prepared.</div>}
          {a.documents.map(d => <div key={d.kind} className="row wrap" style={{ gap: 8 }}><FileText size={14} />
            <a href={`/api/applications/${id}/file/${d.kind}`}>{d.kind === 'resume' ? 'Resume' : 'Cover letter'} v{d.version}</a>
            <span className="faint" style={{ fontSize: 11.5 }}>{d.name} · sha256 {d.sha256?.slice(0, 10)}…</span>
            {(d.checks ?? []).length > 0 && <details style={{ marginLeft: 'auto', fontSize: 12 }}><summary className="faint">{d.checks!.length} note(s)</summary>
              {d.checks!.map((w, k) => <div key={k} className="faint">• {w}</div>)}</details>}</div>)}
          {a.eml && <div className="row" style={{ gap: 8 }}><Mail size={14} /><a href={`/api/applications/${id}/file/eml`}>application-email.eml</a><span className="faint" style={{ fontSize: 11.5 }}>to send from any mail program</span></div>}
        </div>
      </div>

      {a.method === 'employer_form' && a.fields.length > 0 && (
        <div className="card"><div className="card-head"><h3>Form answers</h3><span className="faint" style={{ fontSize: 12 }}>{a.fields.length} fields read from the employer's page</span></div>
          <table className="tbl"><tbody>
            {a.fields.map(f => <FieldRow key={f.jid} f={f} onSave={v => editable && run(() => api.patch(`/api/applications/${id}`, { fields: [{ jid: f.jid, ...v }] }), a.status === 'approved' ? 'Saved — approve again' : 'Saved')} />)}
          </tbody></table>
          {a.screenshot && <div className="card-pad"><div className="faint" style={{ fontSize: 12, marginBottom: 6 }}>Preview of the filled form (not submitted):</div>
            <a href={`/api/applications/${id}/file/screenshot?t=${stamp}`} target="_blank" rel="noreferrer"><img src={`/api/applications/${id}/file/screenshot?t=${stamp}`} alt="filled form" style={{ width: '100%', maxHeight: 420, objectFit: 'cover', objectPosition: 'top', border: '1px solid var(--border)', borderRadius: 8 }} /></a></div>}
        </div>
      )}

      {a.method === 'email' && (
        <div className="card"><div className="card-head"><h3>E-mail</h3>{a.gmail_draft_id && <span className="pill ok">draft in your Gmail</span>}</div>
          <div className="card-pad stack" style={{ gap: 8, fontSize: 13 }}>
            <label>To <input className="input" disabled={!editable} value={mail.recipient ?? a.recipient ?? ''} onChange={e => setMail({ ...mail, recipient: e.target.value })} /></label>
            <div className="faint" style={{ fontSize: 12 }}>{a.recipient_source === 'vacancy' ? 'Found in the vacancy text.' : a.recipient_source?.startsWith('user:') ? `Entered by you: ${a.recipient_source.slice(5)}` : a.recipient_source?.startsWith('reply:') ? 'Sender of an e-mail you received.' : 'No verified source yet.'}
              {a.vacancy_recipients.length > 1 && ` Addresses in the vacancy: ${a.vacancy_recipients.join(', ')}`}</div>
            {mail.recipient !== undefined && !a.vacancy_recipients.includes(mail.recipient.toLowerCase()) && mail.recipient &&
              <input className="input" placeholder="Where did you get this address? (required)" value={mail.recipient_note ?? ''} onChange={e => setMail({ ...mail, recipient_note: e.target.value })} />}
            {a.recipient_warnings.map(w => <div key={w} className="banner warn" style={{ fontSize: 12.5 }}>{w}</div>)}
            <label>Subject <input className="input" disabled={!editable} value={mail.email_subject ?? a.email_subject ?? ''} onChange={e => setMail({ ...mail, email_subject: e.target.value })} /></label>
            <label>Message <textarea className="input" rows={9} disabled={!editable} value={mail.email_body ?? a.email_body ?? ''} onChange={e => setMail({ ...mail, email_body: e.target.value })} /></label>
            <div className="faint" style={{ fontSize: 12 }}>Attachments: {a.documents.map(d => d.name).join(', ') || '—'}</div>
            {Object.keys(mail).length > 0 && <div><button className="btn btn-sm" onClick={() => run(() => api.patch(`/api/applications/${id}`, mail), a.status === 'approved' ? 'Saved — approve again' : 'Saved').then(() => setMail({}))}><PenLine size={13} />Save changes</button></div>}
          </div>
        </div>
      )}

      {canApprove && (
        <div className="card" style={{ borderColor: a.problems.length ? undefined : 'var(--brand)' }}><div className="card-head"><h3>Your approval</h3></div>
          <div className="card-pad stack" style={{ gap: 8, fontSize: 13 }}>
            {a.problems.length > 0 ? <>
              <div className="muted">Before you can approve:</div>
              <ul style={{ margin: 0, paddingLeft: 18 }}>{a.problems.map(p => <li key={p}>{p}</li>)}</ul>
            </> : <>
              <div>{a.method === 'email'
                ? <>JobHunter will send this e-mail with {a.documents.length} attachment(s) from your Gmail to <b>{a.recipient}</b>.</>
                : <>JobHunter will fill the form at <b>{a.target_url && new URL(a.target_url).host}</b> with exactly the answers above, attach {a.documents.length} file(s) and press its submit button. A CAPTCHA, sign-in or extra step is handed back to you.</>}</div>
              <label><input type="checkbox" checked={ok} onChange={e => setOk(e.target.checked)} /> I checked every answer, the recipient and the documents, and I approve submitting this application.</label>
              <div><button className="btn btn-primary" disabled={!ok} onClick={() => run(() => api.post(`/api/applications/${id}/approve`, { confirm: true }), eng?.state === 'running' ? 'Approved — submitting' : 'Approved — submits after you press Start').then(() => setOk(false))}><Send size={14} />Approve and submit</button></div>
              <div className="faint" style={{ fontSize: 12 }}>Any change after approving withdraws the approval automatically. Your approval is recorded in the audit log.</div>
            </>}
          </div>
        </div>
      )}

      {['manual_ready', 'needs_you', 'submission_unclear', 'awaiting_approval'].includes(a.status) && (
        <div className="card"><div className="card-head"><h3>Applied yourself?</h3></div>
          <div className="card-pad row" style={{ gap: 6 }}>
            <input className="input" style={{ flex: 1 }} placeholder="e.g. 'applied on LinkedIn with Easy Apply, confirmation shown'" value={confirmNote} onChange={e => setConfirmNote(e.target.value)} />
            <button className="btn btn-sm" disabled={confirmNote.trim().length < 3} onClick={() => run(() => api.post(`/api/applications/${id}/confirm-submitted`, { note: confirmNote }), 'Recorded as submitted')}><CheckCircle2 size={13} />I submitted it</button>
          </div>
        </div>
      )}

      {sent && (
        <div className="card"><div className="card-head"><h3>Submission record</h3></div>
          <div className="card-pad stack" style={{ gap: 8, fontSize: 13 }}>
            <dl className="kv">
              <dt>Submitted</dt><dd>{fmtTime(a.submitted_at)}</dd>
              <dt>Evidence</dt><dd>{a.submission_evidence?.type === 'confirmation_page' ? <>Employer page: “{a.submission_evidence.text}”</>
                : a.submission_evidence?.type === 'gmail_sent' ? <>Sent from Gmail (message {a.submission_evidence.message_id})</>
                : a.submission_evidence?.type === 'confirmation_email' ? <>Confirmation e-mail from {a.submission_evidence.from}: {a.submission_evidence.subject}</>
                : a.submission_evidence?.type === 'user_confirmed' ? <>Your note: {a.submission_evidence.note}</> : '—'}</dd>
              <dt>Files sent</dt><dd>{(a.submitted_documents ?? []).map(d => `${d.name} (sha256 ${d.sha256?.slice(0, 10)}…)`).join(', ') || '—'}</dd>
              {a.approval_snapshot && <><dt>Approved</dt><dd>{fmtTime(a.approved_at)} · snapshot {a.approval_snapshot.hash.slice(0, 12)}</dd></>}
            </dl>
            {a.result_screenshot && <a href={`/api/applications/${id}/file/result?t=${stamp}`} target="_blank" rel="noreferrer">Page after submitting (screenshot)</a>}
            <div className="row" style={{ gap: 6 }}>
              <select className="input" style={{ width: 240 }} value="" onChange={e => e.target.value && run(() => api.post(`/api/applications/${id}/status`, { status: e.target.value }), 'Status updated')}>
                <option value="">Update status…</option>
                {['response_received', 'interview_scheduled', 'interview_completed', 'offer', 'rejected', 'withdrawn', 'listing_expired'].map(s => <option key={s} value={s}>{STATUS[s].label}</option>)}
              </select>
            </div>
          </div>
        </div>
      )}

      {a.emails.length > 0 && (
        <div className="card"><div className="card-head"><h3>E-mails</h3><Link to="/inbox" className="faint" style={{ fontSize: 12 }}>Inbox</Link></div>
          <table className="tbl"><tbody>{a.emails.map(m => <tr key={m.id}>
            <td style={{ width: 90 }}>{m.direction === 'out' ? 'sent' : m.classification}</td>
            <td><div style={{ fontWeight: 560 }}>{m.subject}</div><div className="faint" style={{ fontSize: 12 }}>{m.from} · {fmtAgo(m.sent_at)}</div></td></tr>)}</tbody></table>
        </div>
      )}

      <div className="card"><div className="card-head"><h3>History</h3></div>
        <div className="card-pad stack" style={{ gap: 4, fontSize: 12.5 }}>
          {a.events.map((e, i) => <div key={i}><span className="faint">{fmtTime(e.ts)} · {e.actor}</span> — {e.message}</div>)}
        </div>
      </div>
    </div>
  )
}

type Answer = { id: number; question: string; keywords: string[]; answer: string }

function SavedAnswers() {
  const toast = useToast()
  const { data, reload } = usePoll(() => api.get<Answer[]>('/api/answers'))
  const [f, setF] = useState({ question: '', keywords: '', answer: '' })
  return (
    <div className="card">
      {toast.el}
      <div className="card-head"><h3>Your standard answers</h3><span className="faint" style={{ fontSize: 12 }}>used when a form field's label contains a keyword — never invented</span></div>
      <table className="tbl"><tbody>
        {(data ?? []).map(x => <tr key={x.id}><td><div style={{ fontWeight: 560 }}>{x.question}</div><div className="faint" style={{ fontSize: 12 }}>matches: {x.keywords.join(', ')}</div></td>
          <td>{x.answer}</td><td style={{ width: 40 }}><button className="btn btn-sm btn-ghost" aria-label="Delete" onClick={async () => { await api.del(`/api/answers/${x.id}`); reload() }}><Trash2 size={13} /></button></td></tr>)}
      </tbody></table>
      {data && data.length === 0 && <div className="empty">e.g. notice period, earliest start date, work permit, salary expectation, willingness to relocate.</div>}
      <div className="card-pad row wrap" style={{ gap: 6 }}>
        <input className="input" style={{ width: 200 }} placeholder="Question (e.g. Notice period)" value={f.question} onChange={e => setF({ ...f, question: e.target.value })} />
        <input className="input" style={{ width: 230 }} placeholder="Keywords, comma-separated (notice, kündigungsfrist)" value={f.keywords} onChange={e => setF({ ...f, keywords: e.target.value })} />
        <input className="input" style={{ flex: 1, minWidth: 160 }} placeholder="Your answer (e.g. 3 months)" value={f.answer} onChange={e => setF({ ...f, answer: e.target.value })} />
        <button className="btn btn-sm" disabled={!f.question || !f.keywords || !f.answer} onClick={async () => {
          try { await api.post('/api/answers', { ...f, keywords: f.keywords.split(',').map(k => k.trim()).filter(Boolean) }); setF({ question: '', keywords: '', answer: '' }); reload() } catch (e) { toast.show((e as Error).message, true) }
        }}>Add</button>
      </div>
    </div>
  )
}

export default function Applications() {
  const [params, setParams] = useSearchParams()
  const [filter, setFilter] = useState('')
  const sel = params.get('id') ? Number(params.get('id')) : null
  const page = usePoll(() => api.get<{ items: Row[]; by_status: Record<string, number> }>(`/api/applications${filter ? `?status=${filter}` : ''}`), 5000, [filter])
  useEffect(() => { if (sel === null && page.data?.items.length) setParams({ id: String(page.data.items[0].id) }, { replace: true }) }, [page.data, sel, setParams])
  const by = page.data?.by_status ?? {}
  const n = (...k: string[]) => k.reduce((s, x) => s + (by[x] ?? 0), 0)
  return (
    <div className="stack">
      <div className="page-head">
        <div><h1>Applications</h1><p>JobHunter prepares each application; nothing is submitted or sent until you approve exactly what goes out. Marketplaces (LinkedIn, Indeed, …) are never automated — you apply there with the prepared documents.</p></div>
      </div>
      <div className="grid g-4">
        <div className="card stat"><div className="label">Waiting for you</div><div className="value">{n('awaiting_approval', 'needs_you', 'manual_ready')}</div><div className="hint">{n('awaiting_approval')} to approve · {n('manual_ready')} to apply yourself</div></div>
        <div className="card stat"><div className="label">In progress</div><div className="value">{n('draft', 'preparing', 'approved', 'submitting')}</div><div className="hint">being prepared or submitted</div></div>
        <div className="card stat"><div className="label">Submitted</div><div className="value">{n(...SENT)}</div><div className="hint">{n('response_received', 'interview_scheduled', 'interview_completed', 'offer')} with a response</div></div>
        <div className="card stat"><div className="label">Unclear result</div><div className="value">{n('submission_unclear')}</div><div className="hint">no confirmation shown — check</div></div>
      </div>
      <div className="row wrap" style={{ gap: 8 }}>
        <select className="input" style={{ width: 240 }} value={filter} onChange={e => setFilter(e.target.value)}>
          <option value="">All applications</option>
          <option value="awaiting_approval,needs_you,manual_ready,submission_unclear">Waiting for you</option>
          <option value={SENT.join(',')}>Submitted</option>
          <option value="withdrawn,listing_expired">Closed</option>
        </select>
        <span className="faint" style={{ fontSize: 12.5 }}>Start an application from a vacancy (Job Discovery → Apply).</span>
      </div>
      <div className="grid split" style={{ gridTemplateColumns: 'minmax(0, 1fr) minmax(0, 1.35fr)', alignItems: 'start' }}>
        <div className="stack" style={{ gap: 12 }}>
          <div className="card">
            <table className="tbl">
              <thead><tr><th>Vacancy</th><th>Status</th><th>Updated</th></tr></thead>
              <tbody>{(page.data?.items ?? []).map(r => (
                <tr key={r.id} onClick={() => setParams({ id: String(r.id) })} style={{ cursor: 'pointer', background: sel === r.id ? 'var(--brand-2)' : undefined }}>
                  <td><div style={{ fontWeight: 560 }}>{r.title}</div><div className="faint" style={{ fontSize: 12 }}>{r.company} · {METHOD[r.method]}{r.open_items ? ` · ${r.open_items} open item(s)` : ''}</div></td>
                  <td><StatusPill s={r.status} /></td>
                  <td className="faint" style={{ fontSize: 12 }}>{fmtAgo(r.updated_at)}</td>
                </tr>))}</tbody>
            </table>
            {page.data && page.data.items.length === 0 && <div className="empty"><ShieldCheck size={16} /> No applications yet. Open a vacancy in Job Discovery and click “Apply”.</div>}
          </div>
          <SavedAnswers />
        </div>
        {sel !== null ? <Detail id={sel} onChanged={page.reload} /> : <div />}
      </div>
    </div>
  )
}
