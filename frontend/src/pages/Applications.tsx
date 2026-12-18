import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { Archive, CheckCircle2, Download, ExternalLink, FileText, Globe, Lock, Mail, PenLine, RefreshCw, Search, Send, ShieldCheck, Trash2, X } from 'lucide-react'
import { api } from '../api'
import { fmtAgo, fmtTime, usePoll } from '../hooks'
import { useToast } from '../App'
import { TrustBadge, type RiskGate } from '../components/trust'

type Row = { id: number; job_id: number; status: string; method: string; target_url: string | null; title: string | null; company: string | null
  trust_level: string | null; created_at: string; updated_at: string; approved_at: string | null; submitted_at: string | null
  needs_you_reason: string | null; recipient: string | null; open_items: number
  location: string | null; marketplace: string | null; interview_at: string | null; archived: boolean }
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
  archived_documents: { kind: string; name: string; sha256: string; bytes: number }[]
  archived_at: string | null; notes: string | null; experiment_tag: string | null
  duplicates: { application_id: number; status: string; title: string; company: string; submitted_at: string | null; marketplace: string | null }[]
  record: FrozenRecord | null
}
type FrozenRecord = {
  frozen_at: string
  job: { id: number; title: string; company: string; location: string | null; work_arrangement: string | null; employment_type: string | null
    salary: string | null; url: string | null; apply_url: string | null; source: string; listings: { source: string; external_id: string; url: string | null }[]
    discovered_at: string | null; posted_at: string | null; match_score: number | null; description: string }
  company: { name: string; website: string | null; summary: string | null; trust_level: string | null; trust_reasons: string[] } | null
  application: { method: string; target_url: string | null; marketplace: string | null; recipient: string | null; submitted_at: string | null
    form_answers: { label: string; value: unknown; source: string | null }[] }
  versions: { resume: { version: number; template: string } | null; cover_letter: { version: number } | null }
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
        {a.duplicates.length > 0 && <div className="banner warn">Same company and title as {a.duplicates.map(d => <span key={d.application_id}><Link to={`/applications?id=${d.application_id}`}>application #{d.application_id}</Link> ({STATUS[d.status]?.label ?? d.status}{d.marketplace ? `, ${d.marketplace}` : ''}) </span>)}. You confirmed it is a different position.</div>}
        {a.status === 'manual_ready' && <div className="banner info">Your documents are ready. Open the listing{a.marketplace ? ` on ${a.marketplace}` : ''}, apply there yourself (download the files below), then record it with “I submitted it”. JobHunter does not automate marketplaces.</div>}
        {a.status === 'submission_unclear' && <div className="banner err">The website did not confirm the application. Check the result screenshot and your e-mail. Record it with “I submitted it” only if you are sure it arrived.</div>}
        {a.status === 'approved' && eng?.state !== 'running' && <div className="banner warn">Approved. Submission starts when you press Start (top right).</div>}
        <div className="row wrap" style={{ gap: 6 }}>
          {editable && <button className="btn btn-sm" onClick={() => run(() => api.post(`/api/applications/${id}/prepare`), 'Preparing again')}><RefreshCw size={13} />Prepare again</button>}
          {a.target_url && <button className="btn btn-sm" onClick={() => run(() => api.post(`/api/applications/${id}/open`), 'Opened in your Chrome')}><Globe size={13} />Open in my browser</button>}
          {a.status === 'approved' && <button className="btn btn-sm" onClick={() => run(() => api.del(`/api/applications/${id}/approve`), 'Approval withdrawn')}>Withdraw approval</button>}
          <a className="btn btn-sm" href={`/api/applications/${id}/export`}><Download size={13} />Download record (ZIP)</a>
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
          {a.archived_documents.length > 0 && <div className="stack" style={{ gap: 4, marginTop: 6, paddingTop: 8, borderTop: '1px solid var(--border)' }}>
            <div className="row" style={{ gap: 6, fontWeight: 560 }}><Lock size={13} />Archived copies of what was sent <span className="faint" style={{ fontWeight: 400, fontSize: 12 }}>read-only, frozen {fmtTime(a.archived_at)}</span></div>
            {a.archived_documents.map(d => <div key={d.name} className="row wrap" style={{ gap: 8 }}><Archive size={13} />
              <a href={`/api/applications/${id}/archived/${encodeURIComponent(d.name)}`}>{d.name}</a>
              <span className="faint" style={{ fontSize: 11.5 }}>{d.kind.replace('_', ' ')} · {(d.bytes / 1024).toFixed(0)} KB · sha256 {d.sha256.slice(0, 10)}…</span></div>)}
          </div>}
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
              <dt>Files sent</dt><dd>{(a.archived_documents.length ? a.archived_documents : a.submitted_documents ?? []).map(d => d.sha256 ? `${d.name} (sha256 ${d.sha256.slice(0, 10)}…)` : d.name).join(', ') || '—'}</dd>
              {a.approval_snapshot && <><dt>Approved</dt><dd>{fmtTime(a.approved_at)} · snapshot {a.approval_snapshot.hash.slice(0, 12)}</dd></>}
            </dl>
            {a.result_screenshot && <a href={`/api/applications/${id}/file/result?t=${stamp}`} target="_blank" rel="noreferrer">Page after submitting (screenshot)</a>}
            {a.interview_at && <div className="banner info">Interview: {fmtTime(a.interview_at)}</div>}
            <StatusUpdate onSave={(b) => run(() => api.post(`/api/applications/${id}/status`, b), 'Status updated')} />
          </div>
        </div>
      )}

      {a.record && <RecordCard r={a.record} />}
      <Notes key={id} id={id} initial={a.notes} />
      <Experiment key={'x' + id} id={id} initial={a.experiment_tag} />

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

function StatusUpdate({ onSave }: { onSave: (b: { status: string; note?: string; when?: string }) => void }) {
  const [s, setS] = useState(''); const [note, setNote] = useState(''); const [when, setWhen] = useState('')
  return (
    <div className="row wrap" style={{ gap: 6 }}>
      <select className="input" style={{ width: 200 }} value={s} onChange={e => setS(e.target.value)}>
        <option value="">Update status…</option>
        {['response_received', 'interview_scheduled', 'interview_completed', 'offer', 'rejected', 'withdrawn', 'listing_expired'].map(x => <option key={x} value={x}>{STATUS[x].label}</option>)}
      </select>
      {s === 'interview_scheduled' && <input className="input" type="datetime-local" style={{ width: 200 }} value={when} onChange={e => setWhen(e.target.value)} />}
      {s && <input className="input" style={{ flex: 1, minWidth: 160 }} placeholder="Note (optional), e.g. 'phone screen with HR'" value={note} onChange={e => setNote(e.target.value)} />}
      {s && <button className="btn btn-sm btn-primary" onClick={() => { onSave({ status: s, ...(note ? { note } : {}), ...(when ? { when: new Date(when).toISOString() } : {}) }); setS(''); setNote(''); setWhen('') }}>Save</button>}
    </div>
  )
}

function RecordCard({ r }: { r: FrozenRecord }) {
  const j = r.job
  return (
    <div className="card"><div className="card-head"><h3><Lock size={14} style={{ verticalAlign: -2 }} /> Frozen record</h3><span className="faint" style={{ fontSize: 12 }}>as it was when you applied · {fmtTime(r.frozen_at)}</span></div>
      <div className="card-pad stack" style={{ gap: 8, fontSize: 13 }}>
        <dl className="kv">
          <dt>Vacancy</dt><dd>{j.title} · {j.company}</dd>
          <dt>Location</dt><dd>{j.location ?? '—'}{j.work_arrangement ? ` · ${j.work_arrangement}` : ''}{j.employment_type ? ` · ${j.employment_type}` : ''}</dd>
          {j.salary && <><dt>Salary</dt><dd>{j.salary}</dd></>}
          <dt>Where</dt><dd>{r.application.marketplace ?? j.source}{j.listings.length > 0 && ` · listing id ${j.listings.map(l => `${l.source}: ${l.external_id}`).join(', ')}`}</dd>
          <dt>Links</dt><dd>{j.url ? <a href={j.url} target="_blank" rel="noreferrer noopener">original listing</a> : '—'}{j.apply_url && j.apply_url !== j.url && <> · <a href={j.apply_url} target="_blank" rel="noreferrer noopener">application page</a></>}</dd>
          <dt>Discovered</dt><dd>{fmtTime(j.discovered_at)}{j.posted_at ? ` · posted ${fmtTime(j.posted_at)}` : ''}</dd>
          <dt>Match</dt><dd>{j.match_score ?? '—'}</dd>
          <dt>Applied</dt><dd>{fmtTime(r.application.submitted_at)} · {METHOD[r.application.method] ?? r.application.method}{r.application.recipient ? ` · to ${r.application.recipient}` : ''}</dd>
          <dt>Documents</dt><dd>{r.versions.resume ? `Resume v${r.versions.resume.version} (${r.versions.resume.template})` : '—'}{r.versions.cover_letter ? ` · Cover letter v${r.versions.cover_letter.version}` : ''}</dd>
          {r.company && <><dt>Company</dt><dd>{r.company.name}{r.company.website && <> · <a href={r.company.website} target="_blank" rel="noreferrer noopener">{r.company.website}</a></>}{r.company.trust_level ? ` · trust: ${r.company.trust_level}` : ''}</dd></>}
        </dl>
        {r.company?.summary && <div className="faint" style={{ fontSize: 12.5 }}>{r.company.summary}</div>}
        {r.application.form_answers.length > 0 && <details><summary>Form answers sent ({r.application.form_answers.length})</summary>
          <table className="tbl"><tbody>{r.application.form_answers.map((f, i) => <tr key={i}><td style={{ width: '35%' }}>{f.label}</td><td>{String(f.value)}</td></tr>)}</tbody></table></details>}
        <details><summary>Original job description</summary><div style={{ whiteSpace: 'pre-wrap', fontSize: 12.5, marginTop: 6, maxHeight: 420, overflow: 'auto' }}>{j.description || '(not available)'}</div></details>
      </div>
    </div>
  )
}

function Notes({ id, initial }: { id: number; initial: string | null }) {
  const toast = useToast()
  const [v, setV] = useState<string | null>(null)
  return (
    <div className="card">{toast.el}<div className="card-head"><h3>Your notes</h3><span className="faint" style={{ fontSize: 12 }}>searchable · not part of the frozen record</span></div>
      <div className="card-pad stack" style={{ gap: 6 }}>
        <textarea className="input" rows={3} placeholder="e.g. recruiter name, phone call, salary discussed…" value={v ?? initial ?? ''} onChange={e => setV(e.target.value)} />
        {v !== null && v !== (initial ?? '') && <div><button className="btn btn-sm" onClick={async () => {
          try { await api.put(`/api/applications/${id}/notes`, { notes: v }); toast.show('Notes saved'); setV(null) } catch (e) { toast.show((e as Error).message, true) }
        }}>Save notes</button></div>}
      </div>
    </div>
  )
}

function Experiment({ id, initial }: { id: number; initial: string | null }) {
  const toast = useToast()
  const [v, setV] = useState<string | null>(null)
  const { data: tags } = usePoll(() => api.get<string[]>('/api/experiments/tags'))
  return (
    <div className="card">{toast.el}<div className="card-head"><h3>Experiment</h3><span className="faint" style={{ fontSize: 12 }}>label the approach you are testing — compared in Application Analytics</span></div>
      <div className="card-pad row" style={{ gap: 6 }}>
        <input className="input" list={`exp-tags-${id}`} maxLength={60} placeholder="e.g. short cover letter, applied same day" value={v ?? initial ?? ''} onChange={e => setV(e.target.value)} />
        <datalist id={`exp-tags-${id}`}>{(tags ?? []).map(t => <option key={t} value={t} />)}</datalist>
        {v !== null && v !== (initial ?? '') && <button className="btn btn-sm" onClick={async () => {
          try { await api.put(`/api/applications/${id}/experiment`, { tag: v }); toast.show('Saved'); setV(null) } catch (e) { toast.show((e as Error).message, true) }
        }}>Save</button>}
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

type Pipeline = Record<string, number>
const STAGES: { key: string; label: string; statuses?: string }[] = [
  { key: 'discovered', label: 'Discovered' }, { key: 'shortlisted', label: 'Shortlisted' },
  { key: 'awaiting_approval', label: 'Awaiting approval', statuses: 'draft,preparing,awaiting_approval,needs_you,manual_ready,submission_unclear' },
  { key: 'approved', label: 'Approved', statuses: 'approved,submitting' }, { key: 'submitted', label: 'Applied', statuses: 'submitted' },
  { key: 'response_received', label: 'Response', statuses: 'response_received' },
  { key: 'interview_scheduled', label: 'Interview scheduled', statuses: 'interview_scheduled' },
  { key: 'interview_completed', label: 'Interview done', statuses: 'interview_completed' },
  { key: 'offer', label: 'Offer', statuses: 'offer' }, { key: 'rejected', label: 'Rejected', statuses: 'rejected' },
  { key: 'withdrawn', label: 'Withdrawn', statuses: 'withdrawn' }, { key: 'listing_expired', label: 'Expired', statuses: 'listing_expired' },
]
type Filters = { q: string; company: string; title: string; location: string; marketplace: string; status: string; applied_from: string; applied_to: string; sort: string }
const EMPTY: Filters = { q: '', company: '', title: '', location: '', marketplace: '', status: '', applied_from: '', applied_to: '', sort: 'updated' }

function useDebounced<T>(v: T, ms = 350): T {
  const [d, setD] = useState(v)
  useEffect(() => { const h = setTimeout(() => setD(v), ms); return () => clearTimeout(h) }, [v, ms])
  return d
}

export default function Applications() {
  const [params, setParams] = useSearchParams()
  const [f, setF] = useState<Filters>(EMPTY)
  const [limit, setLimit] = useState(50)
  const df = useDebounced(f)
  const sel = params.get('id') ? Number(params.get('id')) : null
  const qs = new URLSearchParams()
  Object.entries(df).forEach(([k, v]) => { if (v) qs.set(k, k.startsWith('applied_') ? (k === 'applied_to' ? `${v}T23:59:59` : `${v}T00:00:00`) : v) })
  qs.set('limit', String(limit))
  const page = usePoll(() => api.get<{ items: Row[]; total: number; pipeline: Pipeline }>(`/api/applications?${qs}`), 6000, [qs.toString()])
  const { data: mks } = usePoll(() => api.get<{ key: string; label: string }[]>('/api/marketplaces'), 0)
  useEffect(() => { if (sel === null && page.data?.items.length) setParams({ id: String(page.data.items[0].id) }, { replace: true }) }, [page.data, sel, setParams])
  const pl = page.data?.pipeline ?? {}
  const set = (k: keyof Filters) => (e: { target: { value: string } }) => { setF({ ...f, [k]: e.target.value }); setLimit(50) }
  const active = JSON.stringify(f) !== JSON.stringify(EMPTY)
  return (
    <div className="stack">
      <div className="page-head">
        <div><h1>Application History</h1><p>Every application keeps its own permanent record: the vacancy as it was, the company check, your answers, and read-only copies of the exact documents sent. Nothing is submitted until you approve; marketplaces are never automated.</p></div>
      </div>
      <div className="card card-pad">
        <div className="row wrap" style={{ gap: 6 }}>
          {STAGES.map(s => {
            const on = s.statuses && f.status === s.statuses
            const n = pl[s.key] ?? 0
            const body = <><div style={{ fontSize: 18, fontWeight: 700, lineHeight: 1.1 }}>{n}</div><div className="faint" style={{ fontSize: 11 }}>{s.label}</div></>
            return s.statuses
              ? <button key={s.key} className={`btn btn-sm ${on ? 'btn-primary' : ''}`} style={{ flexDirection: 'column', alignItems: 'flex-start', minWidth: 92, height: 'auto', padding: '6px 10px' }}
                  onClick={() => setF({ ...f, status: on ? '' : s.statuses! })}>{body}</button>
              : <Link key={s.key} to={s.key === 'shortlisted' ? '/recommended' : '/discovery'} className="btn btn-sm" style={{ flexDirection: 'column', alignItems: 'flex-start', minWidth: 92, height: 'auto', padding: '6px 10px' }}>{body}</Link>
          })}
        </div>
      </div>
      <div className="card card-pad stack" style={{ gap: 8 }}>
        <div className="row" style={{ gap: 6 }}>
          <Search size={15} className="faint" />
          <input className="input" style={{ flex: 1 }} placeholder="Search company, job title, job description, your notes, recruiter e-mails…" value={f.q} onChange={set('q')} />
          {active && <button className="btn btn-sm btn-ghost" onClick={() => setF(EMPTY)}><X size={13} />Clear</button>}
        </div>
        <div className="row wrap" style={{ gap: 6 }}>
          <input className="input" style={{ width: 150 }} placeholder="Company" value={f.company} onChange={set('company')} />
          <input className="input" style={{ width: 150 }} placeholder="Job title" value={f.title} onChange={set('title')} />
          <input className="input" style={{ width: 130 }} placeholder="Location" value={f.location} onChange={set('location')} />
          <select className="input" style={{ width: 150 }} value={f.marketplace} onChange={set('marketplace')}>
            <option value="">All marketplaces</option>
            {(mks ?? []).map(m => <option key={m.key} value={m.key}>{m.label}</option>)}
            <option value="himalayas">Himalayas</option><option value="remotive">Remotive</option><option value="manual">Added by you</option>
          </select>
          <select className="input" style={{ width: 170 }} value={f.status} onChange={set('status')}>
            <option value="">All statuses</option>
            {STAGES.filter(s => s.statuses).map(s => <option key={s.key} value={s.statuses}>{s.label}</option>)}
          </select>
          <label className="faint row" style={{ gap: 4, fontSize: 12 }}>Applied from <input className="input" type="date" style={{ width: 140 }} value={f.applied_from} onChange={set('applied_from')} /></label>
          <label className="faint row" style={{ gap: 4, fontSize: 12 }}>to <input className="input" type="date" style={{ width: 140 }} value={f.applied_to} onChange={set('applied_to')} /></label>
          <select className="input" style={{ width: 150 }} value={f.sort} onChange={set('sort')}>
            <option value="updated">Recently updated</option><option value="applied">Date applied</option><option value="company">Company A–Z</option><option value="status">Status</option>
          </select>
        </div>
      </div>
      <div className="grid split" style={{ gridTemplateColumns: 'minmax(0, 1fr) minmax(0, 1.35fr)', alignItems: 'start' }}>
        <div className="stack" style={{ gap: 12 }}>
          <div className="card">
            <table className="tbl">
              <thead><tr><th>Vacancy</th><th>Status</th><th>Applied</th></tr></thead>
              <tbody>{(page.data?.items ?? []).map(r => (
                <tr key={r.id} onClick={() => setParams({ id: String(r.id) })} style={{ cursor: 'pointer', background: sel === r.id ? 'var(--brand-2)' : undefined }}>
                  <td><div style={{ fontWeight: 560 }}>{r.title}</div>
                    <div className="faint clamp-2" style={{ fontSize: 12 }}>{r.company}{r.marketplace ? ` · ${r.marketplace}` : ''}{r.location ? ` · ${r.location}` : ''}{r.open_items ? ` · ${r.open_items} open item(s)` : ''}</div></td>
                  <td><StatusPill s={r.status} />{r.archived && <Lock size={11} className="faint" style={{ marginLeft: 4 }} aria-label="record frozen" />}
                    {r.interview_at && <div className="faint" style={{ fontSize: 11 }}>{fmtTime(r.interview_at)}</div>}</td>
                  <td className="faint" style={{ fontSize: 12, whiteSpace: 'nowrap' }}>{r.submitted_at ? fmtTime(r.submitted_at).split(',')[0] : '—'}<div style={{ fontSize: 11 }}>upd. {fmtAgo(r.updated_at)}</div></td>
                </tr>))}</tbody>
            </table>
            {page.data && page.data.items.length === 0 && <div className="empty"><ShieldCheck size={16} /> {active ? 'No application matches these filters.' : 'No applications yet. Open a vacancy in Job Discovery and click “Apply”.'}</div>}
            {page.data && page.data.total > page.data.items.length && <div className="card-pad"><button className="btn btn-sm" onClick={() => setLimit(limit + 50)}>Show more ({page.data.total - page.data.items.length} left)</button></div>}
            {page.data && <div className="card-pad faint" style={{ fontSize: 12, paddingTop: 0 }}>{page.data.total} application(s){active ? ' match' : ''}</div>}
          </div>
          <SavedAnswers />
        </div>
        {sel !== null ? <Detail id={sel} onChanged={page.reload} /> : <div />}
      </div>
    </div>
  )
}
