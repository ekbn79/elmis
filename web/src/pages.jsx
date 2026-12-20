import React, { useEffect, useMemo, useRef, useState } from 'react'
import L from 'leaflet'
import { api } from './api.js'

const WIDE = ['district_pharmacist', 'central_pharmacist', 'admin', 'auditor']
const today = () => new Date().toISOString().slice(0, 10)

function useLoad(fn, deps) {
  const [state, setState] = useState({ data: null, error: null, loading: true })
  const reload = () => {
    setState((s) => ({ ...s, loading: true }))
    fn().then((data) => setState({ data, error: null, loading: false }))
      .catch((e) => setState({ data: null, error: e.message, loading: false }))
  }
  useEffect(reload, deps) // eslint-disable-line react-hooks/exhaustive-deps
  return { ...state, reload }
}

function Msg({ ok, err }) {
  return <>{err && <div className="err">{err}</div>}{ok && <div className="ok">{ok}</div>}</>
}

function Tag({ v }) { return v ? <span className={`tag ${v}`}>{String(v).replace('_', ' ')}</span> : null }

function FacilityPicker({ user, facilities, value, onChange, dispensingOnly }) {
  if (!WIDE.includes(user.role)) return null
  const list = facilities.filter((f) => !dispensingOnly || f.dispenses)
  return (
    <label style={{ maxWidth: 360 }}>Facility
      <select value={value || ''} onChange={(e) => onChange(Number(e.target.value))}>
        {list.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}
      </select>
    </label>
  )
}

function useFacility(props, dispensingOnly = false) {
  const [fid, setFid] = useState(props.facilityId)
  const picker = <FacilityPicker {...props} value={fid} onChange={setFid} dispensingOnly={dispensingOnly} />
  return [fid, picker]
}

function useProducts() {
  const { data } = useLoad(() => api('/api/v1/products'), [])
  return data || []
}

// ------------------------------------------------------------------ dashboard
export function Dashboard(props) {
  return props.user.role === 'patient' ? <PatientHome /> : <StaffDashboard {...props} />
}

function StaffDashboard(props) {
  const [fid, picker] = useFacility(props)
  const d = useLoad(() => api(`/api/v1/reports/dashboard/${fid}`), [fid])
  const alerts = useLoad(() => api(`/api/v1/stock/${fid}/alerts`), [fid])
  if (!fid) return <p>No facility selected.</p>
  return (
    <>
      <h2>{d.data?.facility || 'Dashboard'}</h2>
      {picker}
      <Msg err={d.error} />
      {d.data && (
        <div className="grid g4" style={{ marginBottom: 16 }}>
          <Kpi v={d.data.stocked_out} l="Products stocked out" />
          <Kpi v={d.data.low_stock} l="Below minimum" />
          <Kpi v={d.data.tracer_availability_pct != null ? `${d.data.tracer_availability_pct}%` : 'n/a'} l="Tracer medicines available" />
          <Kpi v={d.data.pending_prescriptions} l="Prescriptions waiting" />
          <Kpi v={d.data.dispenses_today} l="Dispenses today" />
          <Kpi v={d.data.appointments_today} l="Appointments today" />
          <Kpi v={d.data.encounters_today} l="Visits today" />
          <Kpi v={d.data.chain_blocks} l="Health chain blocks" />
        </div>
      )}
      <div className="panel">
        <h3 style={{ marginTop: 0 }}>Alerts</h3>
        {alerts.data?.length === 0 && <p className="muted">No alerts.</p>}
        <table><tbody>
          {alerts.data?.map((a, i) => <tr key={i}><td><Tag v={a.type} /></td><td>{a.message}</td></tr>)}
        </tbody></table>
      </div>
    </>
  )
}

function Kpi({ v, l }) { return <div className="kpi"><div className="v">{v}</div><div className="l">{l}</div></div> }

function PatientHome() {
  const s = useLoad(() => api('/api/v1/me/summary'), [])
  if (s.error) return <Msg err={s.error} />
  if (!s.data) return <p>Loading...</p>
  const { patient, prescriptions, dispenses, appointments } = s.data
  return (
    <>
      <h2>Welcome, {patient.given_name}</h2>
      <div className="panel"><h3 style={{ marginTop: 0 }}>My appointments</h3>
        <table><tbody>{appointments.map((a) => <tr key={a.id}><td>{new Date(a.scheduled_at).toLocaleString()}</td><td>{a.service}</td><td>{a.facility}</td><td><Tag v={a.status} /></td></tr>)}</tbody></table>
      </div>
      <div className="panel"><h3 style={{ marginTop: 0 }}>My medicines</h3>
        <table><thead><tr><th>Medicine</th><th className="num">Quantity</th><th>Date</th><th>Next refill</th></tr></thead>
          <tbody>{dispenses.map((d, i) => <tr key={i}><td>{d.product}</td><td className="num">{d.quantity}</td><td>{d.dispensed_at.slice(0, 10)}</td><td>{d.next_refill_date || ''}</td></tr>)}</tbody></table>
        {prescriptions.length > 0 && <p className="muted">{prescriptions.filter((p) => p.status !== 'dispensed').length} prescription(s) waiting at the pharmacy.</p>}
      </div>
    </>
  )
}

// ------------------------------------------------------------------ stock
export function Stock(props) {
  const [fid, picker] = useFacility(props)
  const products = useProducts()
  const soh = useLoad(() => api(`/api/v1/stock/${fid}`), [fid])
  const [msg, setMsg] = useState({})
  const [rc, setRc] = useState({ product_id: '', batch_number: '', expiry_date: '', quantity: '', gs1_code: '' })
  const [card, setCard] = useState(null)

  const receive = async (e) => {
    e.preventDefault()
    try {
      const body = { facility_id: fid, quantity: Number(rc.quantity) }
      if (rc.gs1_code) body.gs1_code = rc.gs1_code
      else Object.assign(body, { product_id: Number(rc.product_id), batch_number: rc.batch_number, expiry_date: rc.expiry_date })
      const r = await api('/api/v1/stock/receipts', { method: 'POST', body })
      setMsg({ ok: `Received batch ${r.batch_number}. New balance ${r.balance}.` })
      setRc({ product_id: '', batch_number: '', expiry_date: '', quantity: '', gs1_code: '' })
      soh.reload()
    } catch (ex) { setMsg({ err: ex.message }) }
  }
  const showCard = async (pid) => setCard(await api(`/api/v1/stock/${fid}/transactions?product_id=${pid}&limit=30`))

  return (
    <>
      <h2>Stock on hand</h2>
      {picker}
      <Msg {...msg} />
      <form className="panel" onSubmit={receive}>
        <h3 style={{ marginTop: 0 }}>Receive stock</h3>
        <div className="row">
          <label>GS1 scan (optional)<input placeholder="(01)...(17)...(10)..." value={rc.gs1_code} onChange={(e) => setRc({ ...rc, gs1_code: e.target.value })} /></label>
          <label>Product<select value={rc.product_id} disabled={!!rc.gs1_code} onChange={(e) => setRc({ ...rc, product_id: e.target.value })}>
            <option value="">Choose</option>{products.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
          <label>Batch<input value={rc.batch_number} disabled={!!rc.gs1_code} onChange={(e) => setRc({ ...rc, batch_number: e.target.value })} /></label>
          <label>Expiry<input type="date" value={rc.expiry_date} disabled={!!rc.gs1_code} onChange={(e) => setRc({ ...rc, expiry_date: e.target.value })} /></label>
          <label>Quantity<input type="number" min="1" value={rc.quantity} onChange={(e) => setRc({ ...rc, quantity: e.target.value })} /></label>
          <button type="submit" disabled={!rc.quantity}>Receive</button>
        </div>
      </form>
      <div className="panel">
        <table>
          <thead><tr><th>Product</th><th className="num">Stock on hand</th><th className="num">AMC</th><th className="num">Months of stock</th><th>Status</th><th>Batches (FEFO order)</th><th></th></tr></thead>
          <tbody>{soh.data?.map((r) => (
            <tr key={r.product_id}>
              <td>{r.product_name}</td><td className="num">{r.stock_on_hand.toLocaleString()}</td>
              <td className="num">{r.amc.toLocaleString()}</td><td className="num">{r.months_of_stock ?? ''}</td>
              <td><Tag v={r.status} /></td>
              <td className="muted">{r.lots.map((l) => `${l.batch_number} (${l.balance}, exp ${l.expiry_date}${l.expired ? ', EXPIRED' : ''})`).join('; ')}</td>
              <td><button className="ghost" onClick={() => showCard(r.product_id)}>Stock card</button></td>
            </tr>))}</tbody>
        </table>
      </div>
      {card && (
        <div className="panel"><h3 style={{ marginTop: 0 }}>Stock card (latest 30)</h3>
          <table><thead><tr><th>Date</th><th>Type</th><th>Batch</th><th className="num">Quantity</th><th className="num">Balance</th><th>Reference</th></tr></thead>
            <tbody>{card.map((t) => <tr key={t.id}><td>{t.date}</td><td>{t.type}</td><td>{t.batch_number}</td><td className="num">{t.quantity}</td><td className="num">{t.balance}</td><td>{t.reference || t.reason}</td></tr>)}</tbody></table>
        </div>)}
    </>
  )
}

// ------------------------------------------------------------------ dispensing
export function Dispensing(props) {
  const [fid, picker] = useFacility(props, true)
  const q = useLoad(() => api(`/api/v1/dispensing/queue?facility_id=${fid}`), [fid])
  const reg = useLoad(() => api(`/api/v1/dispensing/register?facility_id=${fid}`).catch(() => null), [fid])
  const [qty, setQty] = useState({})
  const [notes, setNotes] = useState({})
  const [msg, setMsg] = useState({})
  const canDispense = props.user.role === 'dispenser' || props.user.role === 'admin'

  const dispense = async (item) => {
    try {
      const r = await api('/api/v1/dispensing/dispense', { method: 'POST', body: {
        prescription_item_id: item.id, quantity: Number(qty[item.id] ?? item.quantity_remaining), counselling_notes: notes[item.id] || null } })
      const batches = r.dispenses.map((d) => `${d.quantity} from ${d.batch_number}`).join(', ')
      setMsg({ ok: `Dispensed ${item.product_name}: ${batches}.${r.next_refill_date ? ` Next refill ${r.next_refill_date}.` : ''}` })
      q.reload(); reg.reload()
    } catch (ex) { setMsg({ err: ex.message }) }
  }

  return (
    <>
      <h2>Dispensing queue</h2>
      {picker}
      <Msg {...msg} />
      {q.data?.length === 0 && <p className="muted">No prescriptions waiting.</p>}
      {q.data?.map((rx) => (
        <div className="panel" key={rx.id}>
          <div className="row" style={{ alignItems: 'baseline' }}>
            <div><strong>{rx.patient.name}</strong> <span className="muted">{rx.patient.mrn} · {rx.patient.sex} · born {rx.patient.birth_date || 'unknown'}</span></div>
            <div className="muted" style={{ textAlign: 'right' }}>{rx.source === 'emr' ? `From EMR ${rx.external_id}` : 'Local'} · {rx.prescriber_name}</div>
          </div>
          {rx.patient.allergies && <div className="err">Allergies: {rx.patient.allergies}</div>}
          <table><thead><tr><th>Medicine</th><th>Instructions</th><th className="num">Left to give</th><th className="num">In stock</th><th>Quantity</th><th>Counselling</th><th></th></tr></thead>
            <tbody>{rx.items.filter((i) => i.quantity_remaining > 0).map((i) => (
              <tr key={i.id}>
                <td>{i.product_name}</td><td>{i.dose_instructions}</td>
                <td className="num">{i.quantity_remaining} {i.unit}</td>
                <td className="num">{i.stock_available < i.quantity_remaining ? <Tag v="low" /> : null} {i.stock_available}</td>
                <td style={{ width: 90 }}><input type="number" min="1" max={i.quantity_remaining} value={qty[i.id] ?? i.quantity_remaining} onChange={(e) => setQty({ ...qty, [i.id]: e.target.value })} /></td>
                <td><input value={notes[i.id] || ''} onChange={(e) => setNotes({ ...notes, [i.id]: e.target.value })} /></td>
                <td><button disabled={!canDispense || i.stock_available <= 0} onClick={() => dispense(i)}>Dispense</button></td>
              </tr>))}</tbody></table>
        </div>
      ))}
      {reg.data && (
        <div className="panel"><h3 style={{ marginTop: 0 }}>Today's register: {reg.data.count} dispenses, {reg.data.total_units} units</h3>
          <table><tbody>{reg.data.rows.map((r, i) => <tr key={i}><td>{new Date(r.time).toLocaleTimeString()}</td><td>{r.patient_name}</td><td>{r.product}</td><td>{r.batch}</td><td className="num">{r.quantity}</td></tr>)}</tbody></table>
        </div>)}
    </>
  )
}

// ------------------------------------------------------------------ patients
const VITALS = [['temperature', 'Temp (°C)'], ['weight', 'Weight (kg)'], ['systolic_bp', 'Systolic'], ['diastolic_bp', 'Diastolic'], ['pulse', 'Pulse'], ['spo2', 'SpO2 (%)']]

export function Patients(props) {
  const [q, setQ] = useState('')
  const [list, setList] = useState([])
  const [sel, setSel] = useState(null)
  const [msg, setMsg] = useState({})
  const [reg, setReg] = useState({ given_name: '', family_name: '', sex: 'female', birth_date: '', national_id: '', phone: '' })
  const search = async (e) => { e?.preventDefault(); setList(await api(`/api/v1/patients?q=${encodeURIComponent(q)}`)) }
  useEffect(() => { search() }, [])
  const register = async (e) => {
    e.preventDefault()
    try {
      const body = { ...reg, birth_date: reg.birth_date || null, national_id: reg.national_id || null, phone: reg.phone || null }
      const p = await api('/api/v1/patients', { method: 'POST', body })
      setMsg({ ok: `Registered ${p.given_name} ${p.family_name}, ${p.mrn}` }); setSel(p.id); search()
    } catch (ex) { setMsg({ err: ex.message }) }
  }
  return (
    <>
      <h2>Patients</h2>
      <Msg {...msg} />
      <div className="grid g2">
        <div className="panel">
          <form className="row" onSubmit={search}><input placeholder="Name, MRN, national ID or phone" value={q} onChange={(e) => setQ(e.target.value)} /><button>Search</button></form>
          <table><tbody>{list.map((p) => (
            <tr key={p.id} onClick={() => setSel(p.id)} style={{ cursor: 'pointer', background: sel === p.id ? 'var(--brand-soft)' : '' }}>
              <td>{p.given_name} {p.family_name}</td><td className="muted">{p.mrn}</td><td className="muted">{p.sex}</td><td className="muted">{p.birth_date}</td></tr>))}</tbody></table>
        </div>
        <form className="panel" onSubmit={register}>
          <h3 style={{ marginTop: 0 }}>Register a patient</h3>
          <div className="grid g2">
            <label>Given name<input required value={reg.given_name} onChange={(e) => setReg({ ...reg, given_name: e.target.value })} /></label>
            <label>Family name<input required value={reg.family_name} onChange={(e) => setReg({ ...reg, family_name: e.target.value })} /></label>
            <label>Sex<select value={reg.sex} onChange={(e) => setReg({ ...reg, sex: e.target.value })}><option>female</option><option>male</option><option>other</option><option>unknown</option></select></label>
            <label>Date of birth<input type="date" value={reg.birth_date} onChange={(e) => setReg({ ...reg, birth_date: e.target.value })} /></label>
            <label>National ID<input value={reg.national_id} onChange={(e) => setReg({ ...reg, national_id: e.target.value })} /></label>
            <label>Phone<input value={reg.phone} onChange={(e) => setReg({ ...reg, phone: e.target.value })} /></label>
          </div>
          <button>Register</button>
        </form>
      </div>
      {sel && <PatientRecord id={sel} {...props} setMsg={setMsg} />}
    </>
  )
}

function PatientRecord({ id, user, facilityId, setMsg }) {
  const s = useLoad(() => api(`/api/v1/patients/${id}/summary`), [id])
  const products = useProducts()
  const [enc, setEnc] = useState({ chief_complaint: '', vitals: {}, icd: '', dx: '', rx: [] })
  const [line, setLine] = useState({ product_id: '', dose_instructions: '', quantity_prescribed: '', duration_days: '' })
  const canSee = ['clinician', 'chw', 'admin'].includes(user.role)
  const save = async (e) => {
    e.preventDefault()
    try {
      const vitals = Object.fromEntries(Object.entries(enc.vitals).filter(([, v]) => v !== '').map(([k, v]) => [k, Number(v)]))
      const r = await api('/api/v1/encounters', { method: 'POST', body: {
        patient_id: id, facility_id: facilityId, chief_complaint: enc.chief_complaint, vitals,
        diagnoses: enc.icd ? [{ icd10_code: enc.icd, description: enc.dx || enc.icd }] : [],
        prescription: enc.rx } })
      setMsg({ ok: `Visit saved.${r.prescription_id ? ' Prescription sent to the dispensing queue.' : ''}` })
      setEnc({ chief_complaint: '', vitals: {}, icd: '', dx: '', rx: [] }); s.reload()
    } catch (ex) { setMsg({ err: ex.message }) }
  }
  const addLine = () => {
    if (!line.product_id || !line.quantity_prescribed) return
    setEnc({ ...enc, rx: [...enc.rx, { product_id: Number(line.product_id), dose_instructions: line.dose_instructions || 'As directed',
      quantity_prescribed: Number(line.quantity_prescribed), duration_days: line.duration_days ? Number(line.duration_days) : null }] })
    setLine({ product_id: '', dose_instructions: '', quantity_prescribed: '', duration_days: '' })
  }
  if (!s.data) return null
  const p = s.data.patient
  const pname = (pid) => products.find((x) => x.id === pid)?.name
  return (
    <div className="grid g2">
      <div className="panel">
        <h3 style={{ marginTop: 0 }}>{p.given_name} {p.family_name} <span className="muted">{p.mrn}</span></h3>
        <h3>Visits</h3>
        {s.data.encounters.map((e) => (
          <div key={e.id} className="muted" style={{ marginBottom: 8 }}>
            <strong style={{ color: 'var(--ink)' }}>{e.started_at.slice(0, 10)}</strong> {e.facility}: {e.chief_complaint}<br />
            {e.vitals.map((v) => `${v.name} ${v.value} ${v.unit}`).join(' · ')}<br />
            {e.diagnoses.map((d) => `${d.code} ${d.description}`).join('; ')}
          </div>))}
        <h3>Medicines</h3>
        <table><tbody>{s.data.prescriptions.flatMap((rx) => rx.items.map((i, k) => (
          <tr key={`${rx.id}-${k}`}><td>{i.product}</td><td>{i.dose}</td><td className="num">{i.dispensed}/{i.prescribed}</td><td><Tag v={rx.status === 'dispensed' ? 'ok' : 'medium'} /></td></tr>)))}</tbody></table>
        <h3>Labs</h3>
        <table><tbody>{s.data.lab_orders.map((l) => <tr key={l.id}><td>{l.test}</td><td>{l.result || l.status}</td><td><Tag v={l.flag} /></td></tr>)}</tbody></table>
      </div>
      {canSee && (
        <form className="panel" onSubmit={save}>
          <h3 style={{ marginTop: 0 }}>New visit</h3>
          <label>Chief complaint<textarea rows="2" value={enc.chief_complaint} onChange={(e) => setEnc({ ...enc, chief_complaint: e.target.value })} /></label>
          <div className="grid g3">{VITALS.map(([k, l]) => (
            <label key={k}>{l}<input type="number" step="any" value={enc.vitals[k] ?? ''} onChange={(e) => setEnc({ ...enc, vitals: { ...enc.vitals, [k]: e.target.value } })} /></label>))}</div>
          <div className="grid g2">
            <label>ICD-10 code<input value={enc.icd} onChange={(e) => setEnc({ ...enc, icd: e.target.value })} placeholder="e.g. B54" /></label>
            <label>Diagnosis<input value={enc.dx} onChange={(e) => setEnc({ ...enc, dx: e.target.value })} /></label>
          </div>
          <h3>Prescription</h3>
          {enc.rx.map((r, i) => <div key={i} className="muted">{pname(r.product_id)}: {r.quantity_prescribed}, {r.dose_instructions}</div>)}
          <div className="row">
            <label>Medicine<select value={line.product_id} onChange={(e) => setLine({ ...line, product_id: e.target.value })}><option value="">Choose</option>{products.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></label>
            <label>Instructions<input value={line.dose_instructions} onChange={(e) => setLine({ ...line, dose_instructions: e.target.value })} /></label>
            <label>Qty<input type="number" min="1" value={line.quantity_prescribed} onChange={(e) => setLine({ ...line, quantity_prescribed: e.target.value })} /></label>
            <label>Days<input type="number" min="1" value={line.duration_days} onChange={(e) => setLine({ ...line, duration_days: e.target.value })} /></label>
            <button type="button" className="ghost" onClick={addLine}>Add</button>
          </div>
          <button>Save visit</button>
        </form>)}
    </div>
  )
}

// ------------------------------------------------------------------ requisitions
export function Requisitions(props) {
  const [fid, picker] = useFacility(props, true)
  const list = useLoad(() => api(`/api/v1/requisitions${fid ? `?facility_id=${fid}` : ''}`), [fid])
  const [open, setOpen] = useState(null)
  const [msg, setMsg] = useState({})
  const role = props.user.role
  const act = async (path, body) => {
    try { await api(path, { method: 'POST', body }); setMsg({ ok: 'Done.' }); list.reload() } catch (ex) { setMsg({ err: ex.message }) }
  }
  const generate = () => {
    const d = new Date(); const end = new Date(d.getFullYear(), d.getMonth(), 0); const start = new Date(end.getFullYear(), end.getMonth(), 1)
    const iso = (x) => `${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, '0')}-${String(x.getDate()).padStart(2, '0')}`
    act('/api/v1/requisitions/generate', { facility_id: fid, period_start: iso(start), period_end: iso(end) })
  }
  return (
    <>
      <h2>Requisitions</h2>
      {picker}
      <Msg {...msg} />
      <p><button onClick={generate}>Generate for last month (AI-filled)</button></p>
      {list.data?.map((r) => (
        <div className="panel" key={r.id}>
          <div className="row" style={{ alignItems: 'center' }}>
            <div><strong>{r.number}</strong> <span className="muted">{r.period_start} to {r.period_end}</span> <Tag v={r.status === 'received' ? 'ok' : 'medium'} /> {r.status}</div>
            <button className="ghost" onClick={() => setOpen(open === r.id ? null : r.id)}>{open === r.id ? 'Hide' : 'Lines'}</button>
            {r.status === 'draft' && <button onClick={() => act(`/api/v1/requisitions/${r.id}/submit`)}>Submit</button>}
            {r.status === 'submitted' && WIDE.includes(role) && <button onClick={() => act(`/api/v1/requisitions/${r.id}/approve`, [])}>Approve</button>}
            {r.status === 'approved' && ['store_officer', 'district_pharmacist', 'central_pharmacist', 'admin'].includes(role) && <button onClick={() => act(`/api/v1/requisitions/${r.id}/issue`)}>Issue</button>}
            {r.status === 'issued' && ['store_officer', 'dispenser', 'admin'].includes(role) && <button onClick={() => act(`/api/v1/requisitions/${r.id}/receive`)}>Receive</button>}
          </div>
          {open === r.id && (
            <table style={{ marginTop: 8 }}><thead><tr><th>Product</th><th className="num">Opening</th><th className="num">Received</th><th className="num">Consumed</th><th className="num">Closing</th><th className="num">Stock-out days</th><th className="num">AI forecast</th><th className="num">Requested</th><th className="num">Approved</th></tr></thead>
              <tbody>{r.lines.map((l) => <tr key={l.id}><td>{l.product_name}</td><td className="num">{l.opening_balance}</td><td className="num">{l.received}</td><td className="num">{l.consumed}</td><td className="num">{l.closing_balance}</td><td className="num">{l.stockout_days}</td><td className="num">{l.ai_forecast}</td><td className="num">{l.requested_quantity}</td><td className="num">{l.approved_quantity ?? ''}</td></tr>)}</tbody></table>)}
        </div>))}
    </>
  )
}

// ------------------------------------------------------------------ forecast
function ForecastChart({ f }) {
  const W = 760, H = 260, padL = 48, padB = 28, padT = 16
  const hist = f.history.slice(-18)
  const all = [...hist.map((h) => h.consumption), ...(f.upper || f.forecast)]
  const max = Math.max(1, ...all) * 1.1
  const n = hist.length + f.forecast.length
  const x = (i) => padL + (i / Math.max(1, n - 1)) * (W - padL - 16)
  const y = (v) => padT + (1 - v / max) * (H - padT - padB)
  const histPath = hist.map((h, i) => `${i ? 'L' : 'M'}${x(i)},${y(h.consumption)}`).join('')
  const fStart = hist.length - 1
  const fPts = [[fStart, hist.at(-1)?.consumption ?? 0], ...f.forecast.map((v, i) => [fStart + 1 + i, v])]
  const fPath = fPts.map(([i, v], k) => `${k ? 'L' : 'M'}${x(i)},${y(v)}`).join('')
  const band = f.lower ? [...f.upper.map((v, i) => `${i ? 'L' : 'M'}${x(fStart + 1 + i)},${y(v)}`), ...f.lower.map((v, i) => `L${x(fStart + f.lower.length - i)},${y(f.lower[f.lower.length - 1 - i])}`)].join('') + 'Z' : ''
  const labels = [...hist.map((h) => h.month), ...f.forecast_months]
  return (
    <svg viewBox={`0 0 ${W} ${H}`} style={{ width: '100%' }} role="img" aria-label="Consumption history and forecast">
      {[0, 0.5, 1].map((t) => <g key={t}><line x1={padL} x2={W - 16} y1={y(max * t)} y2={y(max * t)} stroke="#e5e9ee" /><text x={padL - 6} y={y(max * t) + 4} fontSize="11" textAnchor="end" fill="#5d6b7a">{Math.round(max * t)}</text></g>)}
      {band && <path d={band} fill="#0f6e7a" opacity="0.12" />}
      <path d={histPath} fill="none" stroke="#1c2430" strokeWidth="2" />
      <path d={fPath} fill="none" stroke="#0f6e7a" strokeWidth="2" strokeDasharray="5 4" />
      {hist.map((h, i) => h.stockout_days > 0 && <circle key={i} cx={x(i)} cy={y(h.consumption)} r="4" fill="#b42318" />)}
      {labels.map((m, i) => i % 3 === 0 && <text key={m} x={x(i)} y={H - 8} fontSize="11" textAnchor="middle" fill="#5d6b7a">{m}</text>)}
    </svg>
  )
}

export function Forecast(props) {
  const [fid, picker] = useFacility(props, true)
  const products = useProducts()
  const [pid, setPid] = useState(null)
  const [horizon, setHorizon] = useState(6)
  const summary = useLoad(() => api(`/api/v1/ai/forecast/${fid}`), [fid])
  const one = useLoad(() => (pid ? api(`/api/v1/ai/forecast/${fid}/${pid}?horizon=${horizon}`) : Promise.resolve(null)), [fid, pid, horizon])
  return (
    <>
      <h2>AI demand forecast</h2>
      {picker}
      <div className="panel">
        <div className="row">
          <label>Product<select value={pid || ''} onChange={(e) => setPid(Number(e.target.value))}><option value="">Choose a product</option>{products.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
          <label style={{ maxWidth: 140 }}>Months ahead<select value={horizon} onChange={(e) => setHorizon(Number(e.target.value))}>{[3, 6, 12].map((h) => <option key={h}>{h}</option>)}</select></label>
        </div>
        {one.data && (
          <>
            <ForecastChart f={one.data} />
            <p className="muted">Solid line: actual consumption (red dots: months with stock-outs). Dashed: forecast with 80% interval.</p>
            <p>{one.data.explanation}</p>
            <div className="grid g4">
              <Kpi v={one.data.stock_on_hand} l={`Stock on hand (${one.data.unit})`} />
              <Kpi v={one.data.months_of_stock ?? 'n/a'} l="Months of stock" />
              <Kpi v={one.data.recommended_order} l="Recommended order" />
              <Kpi v={<Tag v={one.data.stockout_risk} />} l="Stock-out risk" />
            </div>
            <p className="muted">Backtest error by model: {Object.entries(one.data.candidates).map(([k, v]) => `${k.replace('_', ' ')} ${Math.round(v * 100)}%`).join(', ')}</p>
          </>)}
      </div>
      <div className="panel"><h3 style={{ marginTop: 0 }}>All products, riskiest first</h3>
        <table><thead><tr><th>Product</th><th className="num">Stock</th><th className="num">Next month</th><th className="num">Months of stock</th><th className="num">Order</th><th>Risk</th><th>Model</th></tr></thead>
          <tbody>{summary.data?.map((r) => <tr key={r.product_id} onClick={() => setPid(r.product_id)} style={{ cursor: 'pointer' }}>
            <td>{r.product_name}</td><td className="num">{r.stock_on_hand}</td><td className="num">{r.forecast[0]}</td><td className="num">{r.months_of_stock ?? ''}</td><td className="num">{r.recommended_order}</td><td><Tag v={r.stockout_risk} /></td><td className="muted">{r.method.replace('_', ' ')}</td></tr>)}</tbody></table>
      </div>
    </>
  )
}

// ------------------------------------------------------------------ facility finder
const DEFAULT_POS = { lat: -13.90, lon: 33.80 }
export function FacilityFinder() {
  const products = useProducts()
  const [pid, setPid] = useState('')
  const [pos, setPos] = useState(DEFAULT_POS)
  const [radius, setRadius] = useState(30)
  const res = useLoad(() => api(`/api/v1/facilities/nearby?lat=${pos.lat}&lon=${pos.lon}&radius_km=${radius}${pid ? `&product_id=${pid}` : ''}`), [pos, radius, pid])
  const mapEl = useRef(null)
  const map = useRef(null)
  const layer = useRef(null)
  useEffect(() => {
    if (map.current) return
    map.current = L.map(mapEl.current).setView([pos.lat, pos.lon], 10)
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', { attribution: '© OpenStreetMap contributors' }).addTo(map.current)
    layer.current = L.layerGroup().addTo(map.current)
    map.current.on('click', (e) => setPos({ lat: +e.latlng.lat.toFixed(5), lon: +e.latlng.lng.toFixed(5) }))
  }, [])
  useEffect(() => {
    if (!layer.current || !res.data) return
    layer.current.clearLayers()
    L.circleMarker([pos.lat, pos.lon], { radius: 7, color: '#1c2430', fillOpacity: 1 }).bindTooltip('You').addTo(layer.current)
    const colour = { in_stock: '#067647', low: '#b54708', stocked_out: '#b42318' }
    res.data.results.forEach((f) => L.circleMarker([f.latitude, f.longitude], { radius: 9, color: colour[f.stock_status] || '#0f6e7a', fillOpacity: 0.7 })
      .bindPopup(`<strong>${f.name}</strong><br>${f.distance_km} km · ${f.opening_hours || ''}${f.stock_status ? `<br>Stock: ${f.stock_status.replace('_', ' ')}` : ''}`).addTo(layer.current))
  }, [res.data])
  const locate = () => navigator.geolocation?.getCurrentPosition((p) => setPos({ lat: +p.coords.latitude.toFixed(5), lon: +p.coords.longitude.toFixed(5) }))
  return (
    <>
      <h2>Find a facility</h2>
      <div className="panel">
        <div className="row">
          <label>Medicine (optional)<select value={pid} onChange={(e) => setPid(e.target.value)}><option value="">Any facility</option>{products.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
          <label style={{ maxWidth: 140 }}>Radius (km)<input type="number" value={radius} onChange={(e) => setRadius(Number(e.target.value) || 30)} /></label>
          <button className="ghost" onClick={locate}>Use my location</button>
        </div>
        <p className="muted">Click the map to search from another point. Ranking combines distance, stock and facility type.</p>
        <div ref={mapEl} className="map" />
      </div>
      <div className="panel">
        <table><thead><tr><th>Facility</th><th className="num">Distance</th><th>Stock</th><th>Hours</th><th className="num">Score</th></tr></thead>
          <tbody>{res.data?.results.map((f) => <tr key={f.facility_id}><td>{f.name}<div className="muted">{f.level.replace('_', ' ')} · {f.phone}</div></td><td className="num">{f.distance_km} km</td><td><Tag v={f.stock_status} /></td><td className="muted">{f.opening_hours}</td><td className="num">{f.score}</td></tr>)}</tbody></table>
      </div>
    </>
  )
}

// ------------------------------------------------------------------ health chain
export function HealthChain({ user }) {
  const v = useLoad(() => api('/api/v1/chain/verify'), [])
  const [batch, setBatch] = useState('')
  const [trace, setTrace] = useState(null)
  const [err, setErr] = useState(null)
  const canBlocks = ['auditor', 'central_pharmacist', 'district_pharmacist', 'admin'].includes(user.role)
  const blocks = useLoad(() => (canBlocks ? api('/api/v1/chain/blocks?limit=15') : Promise.resolve([])), [])
  const doTrace = async (e) => { e.preventDefault(); setErr(null); try { setTrace(await api(`/api/v1/chain/trace/${encodeURIComponent(batch)}`)) } catch (ex) { setErr(ex.message) } }
  return (
    <>
      <h2>Health chain</h2>
      <div className="panel">
        {v.data && (v.data.valid
          ? <div className="ok">Chain intact: {v.data.blocks_checked.toLocaleString()} blocks verified. Head hash <code>{v.data.head_hash}</code></div>
          : <div className="err">Chain broken at block {v.data.broken_at}: {v.data.reason}</div>)}
        <button className="ghost" onClick={v.reload}>Verify again</button>
      </div>
      <form className="panel" onSubmit={doTrace}>
        <h3 style={{ marginTop: 0 }}>Trace a batch</h3>
        <div className="row"><input placeholder="Batch number" value={batch} onChange={(e) => setBatch(e.target.value)} /><button>Trace</button></div>
        <Msg err={err} />
        {trace && (
          <>
            <p className="muted">{trace.event_count} events across facilities {trace.facilities.join(', ')}; {trace.units_dispensed_to_patients} units dispensed to patients.</p>
            <table><thead><tr><th>#</th><th>Event</th><th>Facility</th><th className="num">Quantity</th><th>When</th><th>Hash</th></tr></thead>
              <tbody>{trace.events.map((e) => <tr key={e.index}><td>{e.index}</td><td>{e.event_type}</td><td>{e.payload.facility_id}</td><td className="num">{e.payload.quantity}</td><td>{e.timestamp.slice(0, 19)}</td><td><code>{e.hash.slice(0, 16)}…</code></td></tr>)}</tbody></table>
          </>)}
      </form>
      {canBlocks && (
        <div className="panel"><h3 style={{ marginTop: 0 }}>Latest blocks</h3>
          <table><tbody>{blocks.data?.map((b) => <tr key={b.index}><td>{b.index}</td><td>{b.event_type}</td><td>{b.batch_number}</td><td><code>{b.hash.slice(0, 20)}…</code></td><td className="muted">prev <code>{b.previous_hash.slice(0, 12)}…</code></td></tr>)}</tbody></table>
        </div>)}
    </>
  )
}
