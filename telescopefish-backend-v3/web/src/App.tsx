import type { ReactNode } from 'react'
import { Navigate, Route, Routes } from 'react-router-dom'
import { session } from './api/client'
import type { Role } from './api/types'
import Login from './pages/Login'
import ElderApp from './pages/ElderApp'
import GuardianApp from './pages/GuardianApp'
import WorkerLayout from './pages/worker/Layout'
import Elders from './pages/worker/Elders'
import ElderDetail from './pages/worker/ElderDetail'
import Cases from './pages/worker/Cases'
import RiskMap from './pages/worker/RiskMap'

const HOME: Record<Role, string> = { worker: '/worker/elders', admin: '/worker/elders', guardian: '/guardian', elder: '/elder' }

function Guard({ roles, children }: { roles: Role[]; children: ReactNode }) {
  const me = session.get()
  if (!me) return <Navigate to="/login" replace />
  return roles.includes(me.role) ? children : <Navigate to={HOME[me.role]} replace />
}

function Home() {
  const me = session.get()
  return <Navigate to={me ? HOME[me.role] : '/login'} replace />
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route path="/worker" element={<Guard roles={['worker', 'admin']}><WorkerLayout /></Guard>}>
        <Route index element={<Navigate to="elders" replace />} />
        <Route path="elders" element={<Elders />} />
        <Route path="elders/:id" element={<ElderDetail />} />
        <Route path="cases" element={<Cases />} />
        <Route path="cases/:id" element={<Cases />} />
        <Route path="map" element={<RiskMap />} />
      </Route>
      <Route path="/guardian" element={<Guard roles={['guardian']}><GuardianApp /></Guard>} />
      <Route path="/elder" element={<Guard roles={['elder']}><ElderApp /></Guard>} />
      <Route path="*" element={<Home />} />
    </Routes>
  )
}
