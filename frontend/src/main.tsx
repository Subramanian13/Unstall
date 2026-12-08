import { StrictMode, useEffect, useRef, useState, type FormEvent } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter, Link, NavLink, Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import {
  Activity, ArrowRight, ChartNoAxesCombined, ChevronRight, FlaskConical, LayoutDashboard,
  BriefcaseBusiness, Code2, Inbox, LogOut, Menu, Wifi, WifiOff, Workflow,
} from 'lucide-react'
import { SessionRoot, client, read, useSession } from './api'
import { Button } from './components/ui/button'
import { Failure, Toasts } from './components/common'
import { BusinessOverview, Developer, Jobs, Reports } from './product/workspace'
import { ActionInbox } from './product/decisions'
import { JobDetail } from './product/job-detail'
import { Investigations, InvestigationDetail } from './screens/investigations'
import { Plans, PlanDetail } from './screens/plans'
import { Approvals } from './screens/approvals'
import { Executions, ExecutionDetail } from './screens/executions'
import { Evaluation } from './screens/evaluation'
import { Demo } from './screens/demo'
import { ChatLayout } from './chat/chat'
import { ChatDiagnostics } from './chat/diagnostics'
import './styles.css'

const NAV = [
  {title: 'Overview', to: '/overview', icon: LayoutDashboard},
  {title: 'Jobs', to: '/jobs', icon: BriefcaseBusiness},
  {title: 'Action Inbox', to: '/action-inbox', icon: Inbox},
  {title: 'Reports', to: '/reports', icon: ChartNoAxesCombined},
]
const technicalPaths = ['/developer', '/investigations', '/recovery-plans', '/approvals', '/executions', '/evaluation']
function Brand() {
  return <div className="brand"><span className="brand-mark"><Workflow size={21} strokeWidth={2.25}/></span><span>Unstall</span></div>
}
export function Login({ connect }: {connect: (token: string) => Promise<void>}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>()
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError(undefined)
    setBusy(true)
    const form = event.currentTarget
    const credential = String(new FormData(form).get('credential') ?? '')
    form.reset()
    try { await connect(credential) }
    catch (cause) { setError(cause) }
    finally { setBusy(false) }
  }
  return <main className="login-layout">
    <section className="login-intro"><Brand/><div><span className="environment"><FlaskConical size={14}/> Sandbox workspace</span>
      <h1>Recruitment operations</h1><p>See what’s holding up your jobs, decide what to do next, and track what changes.</p>
    </div></section>
    <section className="login-card"><div><h2>Connect to Unstall</h2><p className="muted">Enter the sign-in credential for your recruiting workspace.</p></div>
      <form onSubmit={submit}><label htmlFor="credential">Sandbox credential</label>
        <input id="credential" type="password" name="credential" required autoComplete="off" spellCheck={false} autoFocus />
        {!!error && <Failure error={error}/>}
        <Button type="submit" disabled={busy}>{busy ? 'Connecting…' : 'Connect'} <ArrowRight size={16}/></Button>
      </form><p className="muted small">The credential stays in memory for this tab.</p>
    </section>
  </main>
}
function Shell() {
  const { actor, logout } = useSession()
  const location = useLocation()
  const [menu, setMenu] = useState(false)
  const menuButton = useRef<HTMLButtonElement>(null)
  const nav = useRef<HTMLElement>(null)
  useEffect(() => { if (!location.hash) window.scrollTo(0,0) }, [location.pathname, location.hash])
  useEffect(() => {
    if (!menu) return
    nav.current?.querySelector('a')?.focus()
    function dismiss(event: KeyboardEvent) {
      if (event.key === 'Escape') { setMenu(false); menuButton.current?.focus() }
    }
    window.addEventListener('keydown',dismiss)
    return () => window.removeEventListener('keydown',dismiss)
  },[menu])
  const connection = useQuery({ queryKey: ['connection'], queryFn: () => read(client().GET('/ready')), refetchInterval: 30_000 })
  const current = NAV.find(item => location.pathname.startsWith(item.to))
  const inDeveloper = technicalPaths.some(path=>location.pathname===path||location.pathname.startsWith(path+'/'))
  const isDetail = location.pathname.split('/').filter(Boolean).length > 1
  return <div className="app-shell">
    <a href="#content" className="skip-link">Skip to content</a>
    <aside className={'sidebar ' + (menu ? 'sidebar-open' : '')}>
      <Link to="/overview" className="brand-link" onClick={() => setMenu(false)}><Brand/></Link>
      <div className="workspace"><span className="workspace-icon">{actor.agency_name.slice(0, 2).toUpperCase()}</span><div><strong>{actor.agency_name}</strong><span>Agency workspace</span></div></div>
      <div className="nav-label">Workspace</div>
      <nav id="workspace-navigation" ref={nav} aria-label="Main navigation">{NAV.map(({ title, to, icon: Icon }) =>
        <NavLink key={to} to={to} onClick={() => setMenu(false)}><Icon size={18}/>{title}</NavLink>)}</nav>
      <nav className="sidebar-demo secondary-navigation" aria-label="Secondary navigation">
        <Link className={inDeveloper?'active':undefined} to="/developer" onClick={()=>setMenu(false)}><Code2 size={17}/>Developer Console</Link>
        <NavLink to="/chat" onClick={()=>setMenu(false)}><ArrowRight size={17}/> Recruitment assistant</NavLink>
        {actor.demo && <NavLink to="/demo" onClick={()=>setMenu(false)}><FlaskConical size={17}/>Sandbox controls</NavLink>}
      </nav>
      <div className="sidebar-footer"><div className="actor-avatar">{actor.actor.slice(0, 2).toUpperCase()}</div><div><strong>{actor.actor}</strong><span>{actor.scopes.includes('approve') ? 'Approver' : actor.scopes.includes('write') ? 'Operator' : 'Reader'}</span></div>
        <button type="button" aria-label="Switch credential" title="Switch credential" onClick={logout}><LogOut size={17}/></button></div>
    </aside>
    {menu && <button aria-label="Close navigation" className="nav-scrim" onClick={() => setMenu(false)}/>}
    <div className="shell-main">
      <header className="topbar"><div className="breadcrumbs"><button className="mobile-menu" ref={menuButton} aria-expanded={menu} aria-controls="workspace-navigation" aria-label="Open navigation" onClick={() => setMenu(!menu)}><Menu size={21}/></button><span>Workspace</span><ChevronRight size={14}/>
        {current && isDetail ? <><Link to={current.to}>{current.title}</Link><ChevronRight size={14}/><strong>Details</strong></> : inDeveloper && location.pathname!=='/developer' ? <Link to="/developer">Developer Console</Link> : <strong>{current?.title ?? (inDeveloper?'Developer Console':'Sandbox controls')}</strong>}</div>
        <div className="topbar-status"><span className={'connection ' + (connection.isError ? 'offline' : '')}
          title={connection.isError ? 'Connection unavailable' : connection.isPending ? 'Connecting' : 'Connected'}>
          <i/>{connection.isError ? <WifiOff size={14}/> : connection.isPending ? <Activity size={14}/> : <Wifi size={14}/>}
          {connection.isError ? 'Connection unavailable' : connection.isPending ? 'Connecting' : 'Connected'}</span><span className="environment"><FlaskConical size={14}/> Sandbox workspace</span></div>
      </header>
      <main id="content" className="main-content"><Routes>
        <Route path="/overview" element={<BusinessOverview/>}/><Route path="/jobs" element={<Jobs/>}/><Route path="/jobs/:jobId" element={<JobDetail/>}/>
        <Route path="/action-inbox" element={<ActionInbox/>}/><Route path="/reports" element={<Reports/>}/><Route path="/developer" element={<Developer/>}/><Route path="/developer/chat" element={<ChatDiagnostics/>}/>
        <Route path="/investigations" element={<Investigations/>}/>
        <Route path="/investigations/:investigationId" element={<InvestigationDetail/>}/>
        <Route path="/recovery-plans" element={<Plans/>}/><Route path="/recovery-plans/:planId" element={<PlanDetail/>}/>
        <Route path="/approvals" element={<Approvals/>}/><Route path="/executions" element={<Executions/>}/>
        <Route path="/executions/:executionId" element={<ExecutionDetail/>}/><Route path="/evaluation" element={<Evaluation/>}/>
        <Route path="/demo" element={actor.demo ? <Demo/> : <Navigate to="/overview" replace/>}/>
        <Route path="*" element={<Navigate to="/overview" replace/>}/>
      </Routes></main>
    </div>
  </div>
}
createRoot(document.getElementById('root')!).render(<StrictMode><BrowserRouter>
  <SessionRoot login={connect => <Login connect={connect}/>}><Toasts><Routes><Route path="/" element={<Navigate to="/chat" replace/>}/><Route path="/chat/*" element={<ChatLayout/>}/><Route path="*" element={<Shell/>}/></Routes></Toasts></SessionRoot>
</BrowserRouter></StrictMode>)
