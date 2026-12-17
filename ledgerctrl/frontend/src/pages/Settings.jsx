// Delivery Settings: the MVP settings, grouped. Logistics Managers with access
// to every company and System Managers can edit and save
// (command_center_api.update_delivery_settings); everyone else sees them
// read-only. Below them, each company's own settings (Delivery Company
// Settings): active, warehouse, delivery contact. Frozen settings stay in desk.

import { useEffect, useRef, useState } from 'react'
import L from 'leaflet'
import { services } from '../lib/services'
import { Spinner, ErrorState } from '../components/ui'
import { fmtDateTime } from '../lib/format'
import { isValidLatLng, applyDefaultView, resetMapDefaults } from '../lib/geo'

const GROUPS = [
  {
    title: 'Delivery jobs',
    fields: [
      { key: 'auto_create_delivery_jobs', label: 'Create delivery jobs automatically', hint: 'When a Delivery Note marked "Deliver to customer" is submitted.' },
      { key: 'deliver_to_customer_by_default', label: 'Deliver to customer by default', hint: 'New Delivery Notes start with "Deliver to customer" ticked.' },
      { key: 'allow_multiple_active_deliveries', label: 'Allow multiple active deliveries per rider', hint: 'Off: a rider takes one single delivery at a time (runs are exempt).' },
    ],
  },
  {
    title: 'Proof of delivery',
    fields: [
      { key: 'require_otp', label: 'Require customer delivery code', hint: 'The customer reads out a code sent by SMS.' },
      { key: 'require_photograph', label: 'Require delivery photograph' },
      { key: 'require_signature', label: 'Require customer signature' },
    ],
  },
]
const EDITABLE = ['expiry_warning_days', 'auto_create_delivery_jobs', 'deliver_to_customer_by_default', 'allow_multiple_active_deliveries',
  'require_otp', 'require_photograph', 'require_signature', 'delivery_charge_item', 'default_delivery_fee',
  'store_latitude', 'store_longitude']

const norm = (k, v) => {
  if (k === 'store_latitude' || k === 'store_longitude' || k === 'default_delivery_fee') return v === '' || v == null ? null : Number(v)
  if (k === 'delivery_charge_item') return v || null
  if (k === 'expiry_warning_days') return v === '' || v == null ? null : Number(v)
  return v ? 1 : 0
}

export default function Settings() {
  const [data, setData] = useState(null)
  const [form, setForm] = useState(null)
  const [error, setError] = useState(null)
  const [saving, setSaving] = useState(false)
  const [msg, setMsg] = useState(null)

  const apply = res => {
    setData(res)
    const v = res.values
    setForm({ ...v, store_latitude: v.store_latitude ?? '', store_longitude: v.store_longitude ?? '', default_delivery_fee: v.default_delivery_fee ?? 0 })
  }
  useEffect(() => { services.deliverySettings().then(apply).catch(setError) }, [])

  if (error) return <div className="p-6"><ErrorState error={error} /></div>
  if (!data || !form) return <div className="flex h-full items-center justify-center"><Spinner size={24} /></div>

  const edit = data.can_edit
  const changed = EDITABLE.filter(k => norm(k, form[k]) !== norm(k, data.values[k]))
  const set = (k, v) => { setForm(f => ({ ...f, [k]: v })); setMsg(null) }

  const save = async () => {
    setSaving(true); setMsg(null)
    try {
      const values = Object.fromEntries(changed.map(k => [k, form[k] === '' ? null : form[k]]))
      // The server checks latitude and longitude together.
      if (changed.includes('store_latitude') || changed.includes('store_longitude')) {
        values.store_latitude = form.store_latitude === '' ? null : form.store_latitude
        values.store_longitude = form.store_longitude === '' ? null : form.store_longitude
      }
      const res = await services.updateDeliverySettings(values)
      apply(res)
      resetMapDefaults() // other maps centre on the new store
      setMsg({ ok: true, text: 'Saved.' })
    } catch (e) {
      setMsg({ ok: false, text: e.message })
    } finally { setSaving(false) }
  }

  const items = data.charge_item_options || []
  const itemMissing = form.delivery_charge_item && !items.some(i => i.name === form.delivery_charge_item)

  return (
    <div className="h-full overflow-y-auto">
      <div className="flex flex-wrap items-center gap-3 border-b border-slate-200 bg-white px-4 py-2.5">
        <div>
          <h2 className="text-sm font-semibold text-slate-900">Delivery Settings</h2>
          <p className="text-xs text-slate-400">
            {edit ? 'Changes apply to new deliveries in every company straight away.'
              : 'Read-only: these apply to every company. Only a logistics manager with access to all companies can change them.'}
          </p>
        </div>
        {edit && (
          <div className="ml-auto flex items-center gap-2">
            {msg && <span className={`max-w-md text-xs ${msg.ok ? 'text-emerald-700' : 'text-rose-700'}`}>{msg.text}</span>}
            <button onClick={save} disabled={saving || !changed.length}
              className="rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white disabled:opacity-40">
              {saving ? 'Saving…' : changed.length ? `Save ${changed.length} change${changed.length > 1 ? 's' : ''}` : 'Save'}
            </button>
          </div>
        )}
      </div>

      <div className="grid max-w-5xl grid-cols-1 gap-4 p-4 lg:grid-cols-2">
        {GROUPS.map(g => (
          <Group key={g.title} title={g.title}>
            {g.fields.map(f => (
              <label key={f.key} className={`flex items-start gap-3 rounded-md px-1 py-1.5 ${edit ? 'cursor-pointer' : ''}`}>
                <input type="checkbox" checked={!!form[f.key]} disabled={!edit} onChange={e => set(f.key, e.target.checked ? 1 : 0)} className="mt-0.5" />
                <span>
                  <span className="block text-sm text-slate-800">{f.label}</span>
                  {f.hint && <span className="block text-[11px] text-slate-400">{f.hint}</span>}
                </span>
              </label>
            ))}
          </Group>
        ))}

        <Group title="Delivery fee">
          <Labeled label="Delivery charge item" hint="A non-stock item added to the Delivery Note when a fee is charged.">
            <select value={form.delivery_charge_item || ''} disabled={!edit} onChange={e => set('delivery_charge_item', e.target.value)}
              className="h-8 w-full rounded-md border border-slate-200 bg-white px-2 text-xs disabled:bg-slate-50">
              <option value="">None (no delivery fee)</option>
              {itemMissing && <option value={form.delivery_charge_item}>{data.charge_item_name || form.delivery_charge_item}</option>}
              {items.map(i => <option key={i.name} value={i.name}>{i.item_name && i.item_name !== i.name ? `${i.item_name} (${i.name})` : i.name}</option>)}
            </select>
          </Labeled>
          <Labeled label="Default delivery fee" hint="Filled in when “Charge delivery fee” is ticked; can be changed per note.">
            <input type="number" min="0" step="0.01" value={form.default_delivery_fee} disabled={!edit}
              onChange={e => set('default_delivery_fee', e.target.value)}
              className="h-8 w-40 rounded-md border border-slate-200 px-2 text-xs disabled:bg-slate-50" />
          </Labeled>
        </Group>

        <Group title="Drivers and vehicles">
          <Labeled label="Expiry warning (days)" hint="Amber badge when a driving licence, vehicle insurance or inspection expires within this many days. Expired ones can't be assigned.">
            <input type="number" min="0" max="365" value={form.expiry_warning_days ?? ''} disabled={!edit}
              onChange={e => set('expiry_warning_days', e.target.value)}
              className="h-8 w-24 rounded-md border border-slate-200 px-2 text-xs disabled:bg-slate-50" />
          </Labeled>
        </Group>

        <Group title="Store location">
          <p className="text-[11px] text-slate-400">Where maps centre and run distances start.{edit ? ' Click the map to place the store.' : ''}</p>
          <div className="flex flex-wrap items-end gap-2">
            <Labeled label="Latitude">
              <input value={form.store_latitude} disabled={!edit} onChange={e => set('store_latitude', e.target.value)}
                placeholder="-1.2921" className="h-8 w-32 rounded-md border border-slate-200 px-2 text-xs disabled:bg-slate-50" />
            </Labeled>
            <Labeled label="Longitude">
              <input value={form.store_longitude} disabled={!edit} onChange={e => set('store_longitude', e.target.value)}
                placeholder="36.8219" className="h-8 w-32 rounded-md border border-slate-200 px-2 text-xs disabled:bg-slate-50" />
            </Labeled>
            {edit && <MyLocationButton onPick={(lat, lng) => { set('store_latitude', lat); set('store_longitude', lng) }} />}
            {edit && (form.store_latitude !== '' || form.store_longitude !== '') && (
              <button onClick={() => { set('store_latitude', ''); set('store_longitude', '') }}
                className="h-8 rounded-md border border-slate-200 px-2.5 text-xs text-slate-600 hover:bg-slate-50">Clear</button>
            )}
          </div>
          <StoreMap lat={form.store_latitude} lng={form.store_longitude} editable={edit}
            onPick={(lat, lng) => { set('store_latitude', lat); set('store_longitude', lng) }} />
        </Group>
      </div>

      <div className="max-w-5xl px-4 pb-2 text-[11px] text-slate-400">
        Last changed by {data.modified_by_name || data.modified_by || '—'} · {fmtDateTime(data.modified)}
      </div>

      <CompanySettings />
    </div>
  )
}

const COMPANY_KEYS = ['active', 'default_warehouse', 'delivery_contact_name', 'delivery_phone']

// One card per company the user can see (Delivery Company Settings).
function CompanySettings() {
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  useEffect(() => { services.companySettings().then(setData).catch(setError) }, [])
  if (error) return <div className="max-w-5xl px-4 pb-6"><ErrorState error={error} /></div>
  if (!data) return null
  return (
    <div className="max-w-5xl space-y-3 px-4 pb-6">
      <div>
        <h2 className="text-sm font-semibold text-slate-900">Companies</h2>
        <p className="text-xs text-slate-400">
          An inactive company's Delivery Notes create no delivery jobs, it gets no new jobs or runs, and it is hidden
          from company filters. Work already under way finishes normally. Logo and currency come from the Company in ERPNext.
        </p>
      </div>
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        {data.companies.map(c => <CompanyCard key={c.company} initial={c} canEdit={data.can_edit} />)}
      </div>
    </div>
  )
}

function CompanyCard({ initial, canEdit }) {
  const [row, setRow] = useState(initial)
  const [form, setForm] = useState(initial)
  const [saving, setSaving] = useState(false)
  const [msg, setMsg] = useState(null)
  const changed = COMPANY_KEYS.filter(k => (form[k] ?? '') !== (row[k] ?? ''))
  const set = (k, v) => { setForm(f => ({ ...f, [k]: v })); setMsg(null) }
  const save = async () => {
    setSaving(true); setMsg(null)
    try {
      const res = await services.updateCompanySettings(row.company, Object.fromEntries(changed.map(k => [k, form[k]])))
      setRow(res.company); setForm(res.company); setMsg({ ok: true, text: 'Saved.' })
    } catch (e) { setMsg({ ok: false, text: e.message }) } finally { setSaving(false) }
  }
  const input = 'h-8 w-full rounded-md border border-slate-200 px-2 text-xs disabled:bg-slate-50'
  return (
    <section className="space-y-2 rounded-lg border border-slate-200 bg-white p-4">
      <div className="flex items-center gap-3">
        {row.company_logo && <img src={row.company_logo} alt="" className="h-8 w-8 rounded object-contain" />}
        <div className="min-w-0">
          <h3 className="truncate text-sm font-semibold text-slate-800">{row.company_name || row.company}</h3>
          <p className="text-[11px] text-slate-400">Currency {row.default_currency || '—'}</p>
        </div>
        <span className={`ml-auto rounded-full px-2 py-0.5 text-[11px] font-medium ${row.active ? 'bg-emerald-50 text-emerald-700' : 'bg-slate-100 text-slate-500'}`}>
          {row.active ? 'Active' : 'Inactive'}
        </span>
      </div>
      <label className={`flex items-center gap-2 text-sm text-slate-800 ${canEdit ? 'cursor-pointer' : ''}`}>
        <input type="checkbox" checked={!!form.active} disabled={!canEdit} onChange={e => set('active', e.target.checked ? 1 : 0)} />
        Active (takes new deliveries)
      </label>
      <Labeled label="Default warehouse" hint="Where returned goods go back to (stored for now).">
        <select value={form.default_warehouse || ''} disabled={!canEdit} onChange={e => set('default_warehouse', e.target.value || null)}
          className={`${input} bg-white`}>
          <option value="">None</option>
          {row.warehouses.map(w => <option key={w} value={w}>{w}</option>)}
        </select>
      </Labeled>
      <div className="grid grid-cols-2 gap-2">
        <Labeled label="Delivery contact" hint="Shown to riders as who to call.">
          <input value={form.delivery_contact_name || ''} disabled={!canEdit} onChange={e => set('delivery_contact_name', e.target.value)} className={input} />
        </Labeled>
        <Labeled label="Delivery phone">
          <input value={form.delivery_phone || ''} disabled={!canEdit} onChange={e => set('delivery_phone', e.target.value)}
            placeholder="+254…" className={input} />
        </Labeled>
      </div>
      {canEdit && (
        <div className="flex items-center justify-end gap-2">
          {msg && <span className={`text-xs ${msg.ok ? 'text-emerald-700' : 'text-rose-700'}`}>{msg.text}</span>}
          <button onClick={save} disabled={saving || !changed.length}
            className="rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white disabled:opacity-40">
            {saving ? 'Saving…' : 'Save'}
          </button>
        </div>
      )}
    </section>
  )
}

function Group({ title, children }) {
  return (
    <section className="space-y-2 rounded-lg border border-slate-200 bg-white p-4">
      <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">{title}</h3>
      {children}
    </section>
  )
}

function Labeled({ label, hint, children }) {
  return (
    <label className="block">
      <span className="mb-0.5 block text-[11px] font-medium text-slate-500">{label}</span>
      {children}
      {hint && <span className="mt-0.5 block text-[11px] text-slate-400">{hint}</span>}
    </label>
  )
}

const round6 = v => Math.round(v * 1e6) / 1e6

function MyLocationButton({ onPick }) {
  const [state, setState] = useState(null)
  if (!navigator.geolocation) return null
  return (
    <button
      onClick={() => {
        setState('…')
        navigator.geolocation.getCurrentPosition(
          p => { setState(null); onPick(round6(p.coords.latitude), round6(p.coords.longitude)) },
          e => setState(e.message || 'Location unavailable'),
          { enableHighAccuracy: true, timeout: 10000 },
        )
      }}
      title={state && state !== '…' ? state : undefined}
      className="h-8 rounded-md border border-slate-200 px-2.5 text-xs text-slate-600 hover:bg-slate-50">
      {state === '…' ? 'Locating…' : state ? 'Location unavailable' : 'Use my location'}
    </button>
  )
}

// Preview of the store; when editable, a click sets the coordinates (not
// saved until Save).
function StoreMap({ lat, lng, editable, onPick }) {
  const ref = useRef(null)
  const mapRef = useRef(null)
  const markerRef = useRef(null)
  const pickRef = useRef(onPick)
  pickRef.current = onPick

  useEffect(() => {
    const map = L.map(ref.current, { zoomControl: true, attributionControl: false })
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 19 }).addTo(map)
    mapRef.current = map
    applyDefaultView(map, [])
    setTimeout(() => map.invalidateSize(), 50)
    return () => { map.remove(); mapRef.current = null }
  }, [])

  useEffect(() => {
    const map = mapRef.current
    if (!map) return
    const handler = e => pickRef.current(round6(e.latlng.lat), round6(e.latlng.lng))
    if (editable) map.on('click', handler)
    map.getContainer().style.cursor = editable ? 'crosshair' : ''
    return () => { map.off('click', handler) }
  }, [editable])

  const valid = isValidLatLng(lat, lng)
  useEffect(() => {
    const map = mapRef.current
    if (!map) return
    if (markerRef.current) { markerRef.current.remove(); markerRef.current = null }
    if (valid) {
      const p = [Number(lat), Number(lng)]
      markerRef.current = L.circleMarker(p, { radius: 7, color: '#fff', weight: 2, fillColor: '#6366f1', fillOpacity: 1 })
        .bindTooltip('Store').addTo(map)
      if (!map.getBounds().contains(p)) map.setView(p, Math.max(map.getZoom(), 13))
    }
  }, [lat, lng, valid])

  return (
    <div>
      <div ref={ref} className="h-56 w-full rounded-md border border-slate-200" />
      {!valid && <div className="mt-1 text-[11px] text-slate-400">No store location set: maps centre on Nairobi.</div>}
    </div>
  )
}
