import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api'
import { usePoll } from '../hooks'
import { JobDetail, JobTable, type JobPage } from '../components/jobs'

export default function Recommended() {
  const [fresh, setFresh] = useState(true)
  const [sel, setSel] = useState<number | null>(null)
  const qs = `recommended=true&status=active,saved&sort=score&limit=100${fresh ? '&freshness=new,fresh,aging' : ''}`
  const page = usePoll(() => api.get<JobPage>(`/api/jobs?${qs}`), 8000, [qs])
  useEffect(() => { if (sel === null && page.data?.items.length) setSel(page.data.items[0].id) }, [page.data, sel])
  return (
    <div className="stack">
      <div className="page-head">
        <div><h1>Recommended Jobs</h1><p>Open vacancies scoring at least {page.data?.threshold ?? '…'} (your lowest search-profile threshold). Scores only count skills and experience you have verified.</p></div>
        <label className="row" style={{ gap: 6 }}><input type="checkbox" checked={fresh} onChange={e => setFresh(e.target.checked)} />Hide stale (older than 30 days)</label>
      </div>
      <div className="grid split" style={{ gridTemplateColumns: 'minmax(0, 1.25fr) minmax(0, 1fr)', alignItems: 'start' }}>
        <JobTable page={page.data} sel={sel} onSel={setSel}
          empty="Nothing above your threshold yet. Run discovery, verify more profile facts, or adjust the threshold in Job Search Configuration." />
        {sel !== null ? <JobDetail id={sel} onChanged={page.reload} /> : <div className="card card-pad muted">Select a vacancy. <Link to="/discovery">All vacancies</Link></div>}
      </div>
    </div>
  )
}
