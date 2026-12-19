import { useEffect, useState } from 'react'
import { NavLink, Navigate, Route, Routes, useLocation } from 'react-router-dom'
import {
  Activity, BarChart3, Bell, Briefcase, Building2, FileText, GraduationCap, Inbox, LayoutDashboard,
  Lightbulb, ListChecks, Play, Search, Settings as SettingsIcon, SlidersHorizontal, Square, Star, Store, UserCircle2, Radar } from 'lucide-react'
import { api, type EngineStatus, type Section } from './api'
import { fmtAgo, usePoll } from './hooks'
import Overview from './pages/Overview'
import Profile from './pages/Profile'
import Settings from './pages/Settings'
import ActivityPage from './pages/Activity'
import Planned from './pages/Planned'
import Resumes from './pages/Resumes'
import Discovery from './pages/Discovery'
import Find from './pages/Find'
import Recommended from './pages/Recommended'
import SearchConfig from './pages/SearchConfig'
import Marketplaces from './pages/Marketplaces'
import Companies from './pages/Companies'
import Applications from './pages/Applications'
import InboxPage from './pages/Inbox'
import Interviews from './pages/Interviews'
import Career from './pages/Career'
import Analytics from './pages/Analytics'

const ICONS: Record<string, typeof Activity> = {
  overview: LayoutDashboard, find: Radar, discovery: Search, recommended: Star, 'search-config': SlidersHorizontal,
  resumes: FileText, profile: UserCircle2, applications: ListChecks, companies: Building2, inbox: Inbox,
  interviews: GraduationCap, career: Lightbulb, analytics: BarChart3, marketplaces: Store,
  settings: SettingsIcon, activity: Activity,
}
const GROUPS: [string, string[]][] = [
  ['Workspace', ['overview', 'find', 'discovery', 'recommended', 'applications']],
  ['Intelligence', ['profile', 'resumes', 'companies', 'inbox', 'interviews', 'career', 'analytics']],
  ['Configure', ['search-config', 'marketplaces', 'settings', 'activity']],
]

export function useToast() {
  const [toast, setToast] = useState<{ msg: string; err?: boolean } | null>(null)
  useEffect(() => {
    if (!toast) return
    const id = setTimeout(() => setToast(null), 4000)
    return () => clearTimeout(id)
  }, [toast])
  const el = toast ? <div className={`toast ${toast.err ? 'err' : ''}`}>{toast.msg}</div> : null
  return { show: (msg: string, err = false) => setToast({ msg, err }), el }
}

function EngineControl() {
  const { data: st, reload, error } = usePoll(() => api.get<EngineStatus>('/api/system/engine'), 2500)
  const [busy, setBusy] = useState(false)
  const act = async (what: 'start' | 'stop') => {
    setBusy(true)
    try { await api.post(`/api/system/${what}`, what === 'stop' ? { reason: 'user' } : {}) } finally { setBusy(false); reload() }
  }
  if (error) return <span className="pill err"><span className="dot" />Backend unreachable</span>
  if (!st) return null
  const running = st.state === 'running'
  return (
    <div className="row">
      {running && <span className="pill ok pulse"><span className="dot" />Running · since {fmtAgo(st.started_at)}</span>}
      {st.state === 'stopping' && <span className="pill warn pulse"><span className="dot" />Stopping…</span>}
      {st.state === 'stopped' && <span className="pill"><span className="dot" />Stopped</span>}
      {running && st.running_tasks.length > 0 && (
        <span className="pill brand">{st.running_tasks.length} agent task{st.running_tasks.length > 1 ? 's' : ''} active</span>
      )}
      {running
        ? <button className="btn btn-stop" disabled={busy} onClick={() => act('stop')}><Square size={14} />Stop</button>
        : <button className="btn btn-start" disabled={busy || st.state === 'stopping'} onClick={() => act('start')}><Play size={14} />Start</button>}
    </div>
  )
}

function Notifications() {
  const [open, setOpen] = useState(false)
  const { data, reload } = usePoll(() => api.get<{ id: number; title: string; body: string | null; ts: string; read: boolean; kind: string }[]>('/api/notifications'), 15000)
  const unread = data?.filter(n => !n.read).length ?? 0
  return (
    <div style={{ position: 'relative' }}>
      <button className="btn btn-ghost" aria-label="Notifications" onClick={async () => {
        setOpen(!open)
        if (!open && unread) { await api.post('/api/notifications/read-all'); reload() }
      }}>
        <Bell size={17} />{unread > 0 && <span className="pill err" style={{ padding: '0 6px' }}>{unread}</span>}
      </button>
      {open && (
        <div className="card notif-panel">
          <div className="card-head"><h3>Notifications</h3></div>
          {(data ?? []).length === 0 && <div className="empty">No notifications yet.</div>}
          {(data ?? []).map(n => (
            <div key={n.id} style={{ padding: '10px 16px', borderBottom: '1px solid var(--border)' }}>
              <div style={{ fontWeight: 560 }}>{n.title}</div>
              {n.body && <div className="muted" style={{ fontSize: 12.5 }}>{n.body}</div>}
              <div className="faint" style={{ fontSize: 11.5 }}>{fmtAgo(n.ts)}</div>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

export default function App() {
  const { data: caps, error } = usePoll(() => api.get<{ sections: Section[] }>('/api/capabilities'))
  const loc = useLocation()
  const sections = caps?.sections ?? []
  const byId = Object.fromEntries(sections.map(s => [s.id, s]))
  const current = byId[loc.pathname.slice(1)]

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand"><div className="brand-mark"><Briefcase size={16} /></div>JobHunter AI</div>
        <nav className="nav">
          {GROUPS.map(([label, ids]) => (
            <div key={label}>
              <div className="nav-label">{label}</div>
              {ids.filter(id => byId[id]).map(id => {
                const s = byId[id]; const Icon = ICONS[id] ?? Activity
                return (
                  <NavLink key={id} to={`/${id}`} className={({ isActive }) => `${isActive ? 'active' : ''} ${s.implemented ? '' : 'planned'}`}>
                    <Icon size={16} />{s.title}{!s.implemented && <span className="phase">P{s.phase}</span>}
                  </NavLink>
                )
              })}
            </div>
          ))}
        </nav>
        <div style={{ marginTop: 'auto', padding: 16, fontSize: 11.5, color: '#6b7287' }}>Local only · 127.0.0.1</div>
      </aside>
      <div className="main">
        <header className="topbar">
          <div className="muted" style={{ fontWeight: 560 }}>{current?.title ?? ''}</div>
          <div className="spacer" />
          <EngineControl />
          <Notifications />
        </header>
        <div className="content">
          {error && (
            <div className="banner err" style={{ marginBottom: 16 }}>
              {error.includes('authenticated') ? 'Session not established. Open JobHunter from the launcher (START JOBHUNTER).' : `Cannot reach backend: ${error}`}
            </div>
          )}
          <Routes>
            <Route path="/" element={<Navigate to="/overview" replace />} />
            <Route path="/overview" element={<Overview />} />
            <Route path="/profile" element={<Profile />} />
            <Route path="/resumes" element={<Resumes />} />
            <Route path="/find" element={<Find />} />
            <Route path="/discovery" element={<Discovery />} />
            <Route path="/recommended" element={<Recommended />} />
            <Route path="/search-config" element={<SearchConfig />} />
            <Route path="/marketplaces" element={<Marketplaces />} />
            <Route path="/companies" element={<Companies />} />
            <Route path="/applications" element={<Applications />} />
            <Route path="/inbox" element={<InboxPage />} />
            <Route path="/interviews" element={<Interviews />} />
            <Route path="/career" element={<Career />} />
            <Route path="/analytics" element={<Analytics />} />
            <Route path="/settings" element={<Settings />} />
            <Route path="/activity" element={<ActivityPage />} />
            {sections.filter(s => !s.implemented).map(s => (
              <Route key={s.id} path={`/${s.id}`} element={<Planned section={s} />} />
            ))}
          </Routes>
        </div>
      </div>
    </div>
  )
}
