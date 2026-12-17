// Riders and vehicles (Feature G): expiry badges and the Add/Edit forms.
// The server enforces every rule; these forms only collect the values.
import { useEffect, useState } from 'react'
import { Modal, Badge, Spinner } from './ui'
import { services } from '../lib/services'
import { fmtDate } from '../lib/format'

const TONES = {
  expired: 'border-rose-200 bg-rose-50 text-rose-700',
  soon: 'border-amber-200 bg-amber-50 text-amber-800',
  missing: 'border-slate-200 bg-slate-50 text-slate-500',
}

/** {state, date, days} from the server, or computed by expiryOf(). */
export function ExpiryBadge({ what, e, showOk = false }) {
  if (!e) return null
  if (e.state === 'ok') return showOk ? <Badge className="border-emerald-200 bg-emerald-50 text-emerald-700">{what} valid to {fmtDate(e.date)}</Badge> : null
  const text = e.state === 'expired' ? `${what} expired ${fmtDate(e.date)}`
    : e.state === 'soon' ? `${what} expires in ${e.days} day${e.days === 1 ? '' : 's'}`
      : `No ${what.toLowerCase()} date on file`
  return <Badge className={TONES[e.state]}>{text}</Badge>
}

/** Same rule as ledgerctrl.fleet.expiry_state, for list rows. */
export function expiryOf(date, warnDays = 30) {
  if (!date) return { state: 'missing', date: null, days: null }
  const today = new Date(); today.setHours(0, 0, 0, 0)
  const d = new Date(`${String(date).slice(0, 10)}T00:00:00`)
  const days = Math.round((d - today) / 86400000)
  return { state: days < 0 ? 'expired' : days <= warnDays ? 'soon' : 'ok', date, days }
}

export function useFleetOptions() {
  const [opts, setOpts] = useState(null)
  useEffect(() => { services.fleetOptions().then(setOpts).catch(() => setOpts({ can_edit: false, warning_days: 30 })) }, [])
  return opts
}

const input = 'h-8 w-full rounded-md border border-slate-200 bg-white px-2 text-xs disabled:bg-slate-50'

function F({ label, children, span = 1, hint }) {
  return (
    <label className={`block ${span === 2 ? 'sm:col-span-2' : ''}`}>
      <span className="mb-0.5 block text-[11px] font-medium text-slate-500">{label}</span>
      {children}
      {hint && <span className="mt-0.5 block text-[10px] text-slate-400">{hint}</span>}
    </label>
  )
}

function readFile(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader()
    r.onload = () => resolve(r.result)
    r.onerror = reject
    r.readAsDataURL(file)
  })
}

/** Add (rider undefined) or edit a rider. onDone(result) after saving. */
export function RiderForm({ rider, options, onClose, onDone }) {
  const editing = !!rider
  const [v, setV] = useState(() => editing ? {
    rider_name: rider.rider_name || '', mobile_number: rider.mobile_number || '', national_id: rider.national_id || '',
    licence_number: rider.licence_number || '', licence_class: rider.licence_class || '',
    licence_expiry: rider.licence_expiry || '', default_vehicle: rider.default_vehicle || '', status: rider.status || 'Active',
  } : {
    email: '', first_name: '', last_name: '', mobile_number: '', gender: '', date_of_birth: '',
    company: options?.default_company || '', national_id: '', licence_number: '', licence_class: '',
    licence_expiry: '', default_vehicle: '',
  })
  const [photo, setPhoto] = useState(undefined) // data URL, '' to remove, undefined = unchanged
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const [result, setResult] = useState(null)
  const set = (k, val) => setV(s => ({ ...s, [k]: val }))

  const save = async () => {
    setBusy(true); setErr(null)
    try {
      let values = { ...v }
      if (editing) {
        // Send only what changed.
        const orig = { rider_name: rider.rider_name || '', mobile_number: rider.mobile_number || '', national_id: rider.national_id || '',
          licence_number: rider.licence_number || '', licence_class: rider.licence_class || '', licence_expiry: rider.licence_expiry || '',
          default_vehicle: rider.default_vehicle || '', status: rider.status || 'Active' }
        values = Object.fromEntries(Object.entries(values).filter(([k, val]) => val !== orig[k]))
      }
      if (photo !== undefined) values.photo = photo
      const res = editing ? await services.updateRider(rider.rider, values) : await services.createRider(values)
      if (!editing && (res.temporary_password || res.warning)) setResult(res)
      else onDone(res)
    } catch (e) { setErr(e.message) } finally { setBusy(false) }
  }

  if (result) {
    return (
      <Modal open onClose={() => onDone(result)} title="Rider registered" width="max-w-md">
        <div className="space-y-3 p-5 text-sm">
          <p>{result.rider.rider_name} can sign in to the rider app as <span className="font-mono">{result.user}</span>.</p>
          {result.temporary_password && (
            <div className="rounded-md border border-amber-200 bg-amber-50 p-3 text-xs text-amber-800">
              Temporary password (shown once, developer mode): <span className="select-all font-mono text-sm font-semibold">{result.temporary_password}</span>
              <div className="mt-1">Give it to the rider; they should change it after signing in.</div>
            </div>
          )}
          {result.warning && <div className="rounded-md bg-amber-50 px-3 py-2 text-xs text-amber-800">{result.warning}</div>}
          <div className="flex justify-end"><button onClick={() => onDone(result)} className="rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white">Done</button></div>
        </div>
      </Modal>
    )
  }

  const statusChange = editing && v.status !== (rider.status || 'Active')
  return (
    <Modal open onClose={onClose} title={editing ? `Edit ${rider.rider_name}` : 'Add rider'} width="max-w-2xl">
      <div className="space-y-4 p-5">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          {editing ? (
            <>
              <F label="Name"><input className={input} value={v.rider_name} onChange={e => set('rider_name', e.target.value)} /></F>
              <F label="Email (sign-in)" hint="Change the sign-in email in desk."><input className={input} value={rider.email || ''} disabled /></F>
            </>
          ) : (
            <>
              <F label="Email (sign-in) *" span={2}><input type="email" className={input} value={v.email} onChange={e => set('email', e.target.value)} /></F>
              <F label="First name *"><input className={input} value={v.first_name} onChange={e => set('first_name', e.target.value)} /></F>
              <F label="Last name"><input className={input} value={v.last_name} onChange={e => set('last_name', e.target.value)} /></F>
              <F label="Gender *">
                <select className={input} value={v.gender} onChange={e => set('gender', e.target.value)}>
                  <option value="">Choose…</option>
                  {(options?.genders || []).map(g => <option key={g} value={g}>{g}</option>)}
                </select>
              </F>
              <F label="Date of birth *"><input type="date" className={input} value={v.date_of_birth} onChange={e => set('date_of_birth', e.target.value)} /></F>
              <F label="Company *">
                <select className={input} value={v.company} onChange={e => set('company', e.target.value)}>
                  <option value="">Choose…</option>
                  {(options?.companies || []).map(c => <option key={c} value={c}>{c}</option>)}
                </select>
              </F>
            </>
          )}
          <F label="Mobile"><input className={input} value={v.mobile_number} onChange={e => set('mobile_number', e.target.value)} placeholder="+2547…" /></F>
          <F label="National ID"><input className={input} value={v.national_id} onChange={e => set('national_id', e.target.value)} /></F>
          <F label="Default vehicle">
            <select className={input} value={v.default_vehicle} onChange={e => set('default_vehicle', e.target.value)}>
              <option value="">None</option>
              {(options?.vehicles || []).map(x => <option key={x.name} value={x.name}>{x.license_plate || x.name}{x.vehicle_type ? ` · ${x.vehicle_type}` : ''}</option>)}
            </select>
          </F>
        </div>

        <div>
          <div className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500">Driving licence</div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <F label="Licence number"><input className={input} value={v.licence_number} onChange={e => set('licence_number', e.target.value)} /></F>
            <F label="Class"><input className={input} value={v.licence_class} onChange={e => set('licence_class', e.target.value)} placeholder="e.g. A, B" /></F>
            <F label="Expiry" hint="Expired: can't be assigned."><input type="date" className={input} value={v.licence_expiry} onChange={e => set('licence_expiry', e.target.value)} /></F>
          </div>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <F label="Profile photo" hint="JPEG, PNG or WebP, up to 5 MB. Stored privately.">
            <input type="file" accept="image/jpeg,image/png,image/webp" className="text-xs"
              onChange={async e => { const f = e.target.files?.[0]; if (f) setPhoto(await readFile(f)) }} />
            {editing && rider.photo && photo === undefined && (
              <button type="button" onClick={() => setPhoto('')} className="mt-1 text-[11px] text-rose-600 hover:underline">Remove current photo</button>
            )}
          </F>
          {editing && (
            <F label="Status">
              <select className={input} value={v.status} onChange={e => set('status', e.target.value)}>
                {(options?.rider_statuses || ['Active', 'Inactive', 'Suspended', 'On Leave']).map(s => <option key={s} value={s}>{s}</option>)}
              </select>
            </F>
          )}
        </div>
        {statusChange && v.status !== 'Active' && (
          <div className="rounded-md bg-amber-50 px-3 py-2 text-xs text-amber-800">
            Their Assigned and Accepted deliveries go back to Pending Dispatch (and leave their runs), and they're set Off duty.
            Refused while they still hold goods. {v.status === 'Inactive' ? 'Inactive also disables their sign-in.' : 'They keep their sign-in, but the rider app refuses them.'}
          </div>
        )}
        {err && <div className="rounded-md bg-rose-50 px-3 py-2 text-xs text-rose-700">{err}</div>}
        <div className="flex justify-end gap-2">
          <button onClick={onClose} className="rounded-md border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-600">Cancel</button>
          <button onClick={save} disabled={busy} className="rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white disabled:opacity-40">
            {busy ? 'Saving…' : editing ? 'Save' : 'Register rider'}
          </button>
        </div>
      </div>
    </Modal>
  )
}

const VEHICLE_KEYS = ['license_plate', 'make', 'model', 'vehicle_type', 'company', 'last_odometer', 'fuel_type', 'uom',
  'capacity_kg', 'capacity_m3', 'insurance_company', 'policy_no', 'insurance_expiry', 'inspection_expiry', 'status']

function vehicleValues(d = {}) {
  return {
    license_plate: d.license_plate || '', make: d.make || '', model: d.model || '', vehicle_type: d.vehicle_type || '',
    company: d.company || '', last_odometer: d.last_odometer ?? 0, fuel_type: d.fuel_type || '', uom: d.uom || '',
    capacity_kg: d.custom_capacity_kg || '', capacity_m3: d.custom_capacity_m3 || '',
    insurance_company: d.insurance_company || '', policy_no: d.policy_no || '',
    insurance_expiry: d.end_date || '', inspection_expiry: d.custom_inspection_expiry || '',
    status: d.status || 'Available',
  }
}

/** Add (vehicle undefined) or edit a vehicle. */
export function VehicleForm({ vehicle, options, onClose, onDone }) {
  const editing = !!vehicle
  const orig = vehicleValues(vehicle)
  const [v, setV] = useState(editing ? orig : { ...orig, company: options?.default_company || '' })
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const set = (k, val) => setV(s => ({ ...s, [k]: val }))
  const onRun = editing && vehicle.on_run

  const save = async () => {
    setBusy(true); setErr(null)
    try {
      const values = Object.fromEntries(VEHICLE_KEYS
        .filter(k => !editing || (k !== 'license_plate' && String(v[k]) !== String(orig[k])))
        .map(k => [k, v[k]]))
      const res = editing ? await services.updateVehicle(vehicle.vehicle, values) : await services.createVehicle(values)
      onDone(res)
    } catch (e) { setErr(e.message) } finally { setBusy(false) }
  }

  return (
    <Modal open onClose={onClose} title={editing ? `Edit ${vehicle.license_plate || vehicle.vehicle}` : 'Add vehicle'} width="max-w-2xl">
      <div className="space-y-4 p-5">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <F label="Registration *" hint={editing ? "It's the vehicle's ID; rename in desk." : null}>
            <input className={input} value={v.license_plate} disabled={editing} onChange={e => set('license_plate', e.target.value.toUpperCase())} />
          </F>
          <F label="Type">
            <select className={input} value={v.vehicle_type} onChange={e => set('vehicle_type', e.target.value)}>
              <option value="">Choose…</option>
              {(options?.vehicle_types || []).map(t => <option key={t} value={t}>{t}</option>)}
            </select>
          </F>
          <F label="Status" hint={onRun ? `On run ${vehicle.on_run}: changes when the run ends.` : 'Assigned is set by Delivery Runs.'}>
            <select className={input} value={v.status} disabled={onRun} onChange={e => set('status', e.target.value)}>
              {v.status === 'Assigned' && <option value="Assigned">Assigned</option>}
              {(options?.vehicle_statuses || ['Available', 'Maintenance', 'Inactive']).map(s => <option key={s} value={s}>{s}</option>)}
            </select>
          </F>
          <F label="Make *"><input className={input} value={v.make} onChange={e => set('make', e.target.value)} /></F>
          <F label="Model *"><input className={input} value={v.model} onChange={e => set('model', e.target.value)} /></F>
          <F label="Company">
            <select className={input} value={v.company} onChange={e => set('company', e.target.value)}>
              <option value="">—</option>
              {(options?.companies || []).map(c => <option key={c} value={c}>{c}</option>)}
            </select>
          </F>
          <F label="Capacity (kg)"><input type="number" min="0" className={input} value={v.capacity_kg} onChange={e => set('capacity_kg', e.target.value)} /></F>
          <F label="Capacity (m³)" hint="Stored; runs check weight only."><input type="number" min="0" step="0.1" className={input} value={v.capacity_m3} onChange={e => set('capacity_m3', e.target.value)} /></F>
          <F label="Odometer (km)"><input type="number" min="0" className={input} value={v.last_odometer} onChange={e => set('last_odometer', e.target.value)} /></F>
          <F label="Fuel type" hint="Leave empty for bicycles.">
            <select className={input} value={v.fuel_type} onChange={e => set('fuel_type', e.target.value)}>
              <option value="">None</option>
              {(options?.fuel_types || []).map(t => <option key={t} value={t}>{t}</option>)}
            </select>
          </F>
          <F label="Fuel unit">
            <select className={input} value={v.uom} onChange={e => set('uom', e.target.value)}>
              <option value="">None</option>
              {(options?.uoms || []).map(u => <option key={u} value={u}>{u}</option>)}
            </select>
          </F>
        </div>
        <div>
          <div className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500">Insurance and inspection</div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-4">
            <F label="Insurer"><input className={input} value={v.insurance_company} onChange={e => set('insurance_company', e.target.value)} /></F>
            <F label="Policy no."><input className={input} value={v.policy_no} onChange={e => set('policy_no', e.target.value)} /></F>
            <F label="Insurance expiry"><input type="date" className={input} value={v.insurance_expiry} onChange={e => set('insurance_expiry', e.target.value)} /></F>
            <F label="Inspection expiry"><input type="date" className={input} value={v.inspection_expiry} onChange={e => set('inspection_expiry', e.target.value)} /></F>
          </div>
          <p className="mt-1 text-[11px] text-slate-400">An expired insurance or inspection blocks assigning and dispatching with this vehicle.</p>
        </div>
        {err && <div className="rounded-md bg-rose-50 px-3 py-2 text-xs text-rose-700">{err}</div>}
        <div className="flex justify-end gap-2">
          <button onClick={onClose} className="rounded-md border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-600">Cancel</button>
          <button onClick={save} disabled={busy} className="rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white disabled:opacity-40">
            {busy ? 'Saving…' : editing ? 'Save' : 'Add vehicle'}
          </button>
        </div>
      </div>
    </Modal>
  )
}

/** Loads a rider's details, then shows the edit form. */
export function EditRider({ riderName, options, onClose, onDone }) {
  const [rider, setRider] = useState(null)
  useEffect(() => { services.riderDetails(riderName).then(r => setRider(r.rider)).catch(() => onClose()) }, [riderName]) // eslint-disable-line
  if (!rider) return <Modal open onClose={onClose} title="Edit rider" width="max-w-md"><div className="flex justify-center p-8"><Spinner /></div></Modal>
  return <RiderForm rider={rider} options={options} onClose={onClose} onDone={onDone} />
}

/** Loads a vehicle's details, then shows the edit form. */
export function EditVehicle({ vehicleName, options, onClose, onDone }) {
  const [vehicle, setVehicle] = useState(null)
  useEffect(() => { services.vehicleDetails(vehicleName).then(r => setVehicle(r.vehicle)).catch(() => onClose()) }, [vehicleName]) // eslint-disable-line
  if (!vehicle) return <Modal open onClose={onClose} title="Edit vehicle" width="max-w-md"><div className="flex justify-center p-8"><Spinner /></div></Modal>
  return <VehicleForm vehicle={vehicle} options={options} onClose={onClose} onDone={onDone} />
}
