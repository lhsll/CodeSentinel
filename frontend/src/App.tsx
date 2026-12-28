import { Link, Route, Routes } from 'react-router-dom'
import { Layout } from './components/Layout'
import { AgentMonitorPage } from './pages/AgentMonitor'
import { AuditCenterPage } from './pages/AuditCenter'
import { DashboardPage } from './pages/Dashboard'
import { FindingsPage } from './pages/Findings'
import { ProjectsPage } from './pages/Projects'
import { RepairCenterPage } from './pages/RepairCenter'
import { ReportsPage } from './pages/Reports'
import { SettingsPage } from './pages/Settings'

function NotFound() {
  return (
    <div className="flex min-h-[50vh] flex-col items-center justify-center gap-2">
      <h1 className="text-2xl font-semibold">404</h1>
      <p className="text-sm text-slate-400">This page does not exist.</p>
      <Link className="link" to="/">Back to dashboard</Link>
    </div>
  )
}

export default function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route path="/" element={<DashboardPage />} />
        <Route path="/projects" element={<ProjectsPage />} />
        <Route path="/audits" element={<AuditCenterPage />} />
        <Route path="/audits/:taskId" element={<AuditCenterPage />} />
        <Route path="/findings" element={<FindingsPage />} />
        <Route path="/repairs" element={<RepairCenterPage />} />
        <Route path="/reports" element={<ReportsPage />} />
        <Route path="/agents" element={<AgentMonitorPage />} />
        <Route path="/settings" element={<SettingsPage />} />
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  )
}
