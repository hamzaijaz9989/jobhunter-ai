import { Construction } from 'lucide-react'
import { api, type AgentInfo, type Section } from '../api'
import { usePoll } from '../hooks'

/** Honest placeholder: a section whose backend is not built yet shows no fake data. */
export default function Planned({ section }: { section: Section }) {
  const { data } = usePoll(() => api.get<{ agents: AgentInfo[] }>('/api/capabilities'))
  const related = (data?.agents ?? []).filter(a => a.phase === section.phase && !a.implemented)
  return (
    <div className="stack">
      <div className="page-head">
        <div><h1>{section.title}</h1><p>Scheduled for Phase {section.phase}.</p></div>
      </div>
      <div className="card empty" style={{ padding: 48 }}>
        <Construction size={34} />
        <h2 style={{ marginBottom: 6 }}>Not yet implemented</h2>
        <p className="muted" style={{ maxWidth: 520, margin: '0 auto' }}>
          This section is not connected to a working backend yet, so it shows no data rather than
          placeholder numbers. It will be built in Phase {section.phase}.
        </p>
      </div>
      {related.length > 0 && (
        <div className="card">
          <div className="card-head"><h3>Agents planned for this phase</h3></div>
          <table className="tbl"><tbody>
            {related.map(a => (
              <tr key={a.name}><td style={{ width: 260, fontWeight: 560 }}>{a.title}</td><td className="muted">{a.responsibility}</td>
                <td>{a.requires_approval && <span className="pill warn">needs your approval</span>}</td></tr>
            ))}
          </tbody></table>
        </div>
      )}
    </div>
  )
}
