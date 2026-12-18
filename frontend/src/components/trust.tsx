import { useState } from 'react'
import { AlertOctagon, AlertTriangle, Info, ShieldAlert, ShieldCheck, ShieldQuestion } from 'lucide-react'
import { api } from '../api'
import { fmtTime } from '../hooks'

export type RiskFlag = { code: string; severity: 'critical' | 'major' | 'minor' | 'info'; title: string; detail: string; evidence?: string }
export type RiskGate = { allowed: boolean; requires_ack: boolean; acknowledged_at?: string | null; reasons?: string[] }

export const LEVELS: Record<string, { label: string; cls: string; hint: string }> = {
  verified: { label: 'Verified', cls: 'ok', hint: 'Official register entry and the company website confirm each other.' },
  appears_legitimate: { label: 'Appears legitimate', cls: 'ok', hint: 'Consistent public identity, but not tied to an official register entry.' },
  needs_verification: { label: 'Needs verification', cls: 'warn', hint: 'Not enough public evidence found automatically. Check it yourself before sending documents.' },
  suspicious: { label: 'Suspicious', cls: 'err', hint: 'Serious warning signs. Verify independently before applying.' },
  high_risk: { label: 'High risk', cls: 'err', hint: 'Typical fraud indicators. Applying is blocked until you review the warning.' },
}

export function TrustBadge({ level, small }: { level: string | null | undefined; small?: boolean }) {
  if (!level) return <span className="pill" title="Company not researched yet" style={small ? { fontSize: 11 } : undefined}><ShieldQuestion size={11} />not checked</span>
  const l = LEVELS[level]
  const Icon = level === 'verified' || level === 'appears_legitimate' ? ShieldCheck : level === 'needs_verification' ? ShieldQuestion : ShieldAlert
  return <span className={`pill ${l.cls}`} title={l.hint} style={small ? { fontSize: 11 } : undefined}><Icon size={11} />{l.label}</span>
}

const SEV = { critical: { cls: 'err', Icon: AlertOctagon }, major: { cls: 'err', Icon: AlertTriangle }, minor: { cls: 'warn', Icon: AlertTriangle }, info: { cls: 'info', Icon: Info } }

export function FlagList({ flags, empty }: { flags: RiskFlag[]; empty?: string }) {
  if (!flags.length) return empty ? <div className="muted" style={{ fontSize: 12.5 }}>{empty}</div> : null
  return (
    <div className="stack" style={{ gap: 6 }}>
      {flags.map((f, i) => {
        const s = SEV[f.severity]
        return (
          <div key={i} className={`banner ${s.cls}`} style={{ display: 'block', fontSize: 12.5 }}>
            <div><s.Icon size={13} style={{ verticalAlign: -2 }} /> <b>{f.title}</b> <span className="faint">({f.severity})</span></div>
            <div>{f.detail}</div>
            {f.evidence && <div className="mono" style={{ fontSize: 11.5, opacity: .85, marginTop: 2 }}>“{f.evidence}”</div>}
          </div>
        )
      })}
    </div>
  )
}

export function RiskReview({ jobId, gate, note, onDone }: { jobId: number; gate: RiskGate; note?: string | null; onDone: () => void }) {
  const [text, setText] = useState('')
  const [err, setErr] = useState<string | null>(null)
  if (!gate.requires_ack) return null
  if (gate.allowed) return (
    <div className="banner warn" style={{ display: 'block', fontSize: 12.5 }}>
      You reviewed this warning {gate.acknowledged_at ? fmtTime(gate.acknowledged_at) : ''}{note ? `: “${note}”` : ''}.{' '}
      <button className="btn btn-sm" onClick={async () => { await api.del(`/api/jobs/${jobId}/risk-ack`); onDone() }}>Withdraw</button>
    </div>
  )
  return (
    <div className="banner err stack" style={{ display: 'block', gap: 6 }}>
      <div><b>High risk — preparing an application is blocked.</b> {gate.reasons?.join('; ')}</div>
      <div style={{ fontSize: 12.5 }}>Only continue if you have confirmed the employer independently (official website, phone number from the register, not from this ad). Never pay fees or send ID or bank details to apply.</div>
      <textarea className="input" rows={2} value={text} onChange={e => setText(e.target.value)} placeholder="What did you check? (recorded in the audit log)" />
      {err && <div style={{ fontSize: 12 }}>{err}</div>}
      <div><button className="btn btn-sm" disabled={text.trim().length < 5} onClick={async () => {
        try { await api.post(`/api/jobs/${jobId}/risk-ack`, { note: text }); setText(''); onDone() } catch (e) { setErr((e as Error).message) }
      }}>I reviewed the warning</button></div>
    </div>
  )
}
