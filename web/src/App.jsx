import React, { useEffect, useState } from 'react'
import { api, setToken } from './api.js'
import {
  Dashboard, Stock, Dispensing, Patients, Requisitions, Forecast, FacilityFinder, HealthChain,
} from './pages.jsx'

const PAGES = [
  { key: 'dashboard', label: 'Dashboard', el: Dashboard, roles: '*' },
  { key: 'stock', label: 'Stock', el: Stock, roles: ['store_officer', 'dispenser', 'district_pharmacist', 'central_pharmacist', 'admin'] },
  { key: 'dispensing', label: 'Dispensing', el: Dispensing, roles: ['dispenser', 'clinician', 'admin'] },
  { key: 'patients', label: 'Patients', el: Patients, roles: ['clinician', 'chw', 'dispenser', 'admin'] },
  { key: 'requisitions', label: 'Requisitions', el: Requisitions, roles: ['store_officer', 'dispenser', 'district_pharmacist', 'central_pharmacist', 'admin'] },
  { key: 'forecast', label: 'AI forecast', el: Forecast, roles: ['store_officer', 'dispenser', 'district_pharmacist', 'central_pharmacist', 'admin', 'auditor'] },
  { key: 'finder', label: 'Facility finder', el: FacilityFinder, roles: '*' },
  { key: 'chain', label: 'Health chain', el: HealthChain, roles: '*' },
]

function Login({ onLogin }) {
  const [form, setForm] = useState({ username: 'dispenser', password: 'openhealth' })
  const [err, setErr] = useState(null)
  const submit = async (e) => {
    e.preventDefault()
    try {
      const r = await api('/api/v1/auth/token', { method: 'POST', form })
      setToken(r.access_token)
      onLogin(r.user)
    } catch (ex) { setErr(ex.message) }
  }
  return (
    <form className="panel login" onSubmit={submit}>
      <h2>OpenHealth eLMIS</h2>
      {err && <div className="err">{err}</div>}
      <label>Username<input value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} /></label>
      <label>Password<input type="password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} /></label>
      <button type="submit">Sign in</button>
      <p className="muted">Demo users: admin, central, district, store, dispenser, clinician, chw, auditor, patient. Password: openhealth</p>
    </form>
  )
}

export default function App() {
  const [user, setUser] = useState(null)
  const [page, setPage] = useState('dashboard')
  const [facilities, setFacilities] = useState([])

  useEffect(() => {
    api('/api/v1/auth/me').then(setUser).catch(() => setToken(null))
    api('/api/v1/facilities').then(setFacilities).catch(() => {})
  }, [])

  if (!user) return <Login onLogin={setUser} />
  const allowed = PAGES.filter((p) => p.roles === '*' || p.roles.includes(user.role))
  const Current = (allowed.find((p) => p.key === page) || allowed[0]).el
  const ctx = { user, facilities, facilityId: user.facility_id || facilities.find((f) => f.level === 'hospital')?.id }

  return (
    <div className="layout">
      <nav className="side">
        <h1>OpenHealth eLMIS</h1>
        {allowed.map((p) => (
          <a key={p.key} href="#" className={p.key === page ? 'active' : ''}
             onClick={(e) => { e.preventDefault(); setPage(p.key) }}>{p.label}</a>
        ))}
        <div className="who">
          {user.full_name}<br />{user.role.replace('_', ' ')}<br />
          {facilities.find((f) => f.id === user.facility_id)?.name}<br /><br />
          <a href="#" style={{ padding: 0 }} onClick={(e) => { e.preventDefault(); setToken(null); setUser(null) }}>Sign out</a>
        </div>
      </nav>
      <main><Current {...ctx} /></main>
    </div>
  )
}
