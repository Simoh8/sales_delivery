// Delivery equipment (Feature H): list with filters, Add asset (managers),
// and a detail panel with the actions and the full handover history.
// Every action goes through assets_api.asset_action (one history row each).
import { useEffect, useState, useCallback } from 'react'
import { services } from '../lib/services'
import { useFilters } from '../context/FiltersContext'
import { DataTable, ErrorState, Select, EmptyState, Badge, Modal, Spinner } from '../components/ui'
import { fmtDateTime } from '../lib/format'
import { Search } from 'lucide-react'

const FIELDS = 'name,asset_code,asset_name,asset_type,serial_number,status,condition,assigned_rider,assigned_vehicle,modified'
const PAGE_SIZE = 25

export const STATUS_TONES = {
  Available: 'border-emerald-200 bg-emerald-50 text-emerald-700',
  Assigned: 'border-sky-200 bg-sky-50 text-sky-700',
  Lost: 'border-rose-200 bg-rose-50 text-rose-700',
  Retired: 'border-slate-200 bg-slate-100 text-slate-500',
}
export const CONDITION_TONES = {
  Good: 'border-slate-200 bg-white text-slate-600',
  Damaged: 'border-amber-200 bg-amber-50 text-amber-800',
  'Under repair': 'border-violet-200 bg-violet-50 text-violet-700',
}

export default function Equipment() {
  const { refreshTick } = useFilters()
  const [opts, setOpts] = useState(null)
  const [rows, setRows] = useState([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [f, setF] = useState({ asset_type: '', status: '', condition: '', assigned_rider: '', assigned_vehicle: '' })
  const [q, setQ] = useState('')
  const [open, setOpen] = useState(null) // asset name
  const [adding, setAdding] = useState(false)

  useEffect(() => { services.assetOptions().then(setOpts).catch(() => setOpts({})) }, [])

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const filters = Object.fromEntries(Object.entries(f).filter(([, v]) => v))
      const like = q.trim() ? `%${q.trim()}%` : null
      const res = await services.listDoctype({
        doctype: 'Delivery Asset', filters, fields: FIELDS, orderBy: 'modified desc',
        orFilters: like ? { asset_name: ['like', like], asset_code: ['like', like], serial_number: ['like', like] } : undefined,
        start: page * PAGE_SIZE, limit: PAGE_SIZE,
      })
      setRows(res.data || []); setTotal(res.total || 0); setError(null)
    } catch (e) { setError(e) } finally { setLoading(false) }
  }, [f, q, page])
  useEffect(() => { setPage(0) }, [f, q])
  useEffect(() => { load() }, [load, refreshTick])

  const riderName = id => opts?.riders?.find(r => r.name === id)?.rider_name || id
  const set = (k, v) => setF(s => ({ ...s, [k]: v }))

  return (
    <div className="flex h-full flex-col">
      <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-slate-200 bg-white px-4 py-2.5">
        <h2 className="text-sm font-semibold text-slate-900">Equipment</h2>
        <span className="text-xs text-slate-400">{total.toLocaleString()} items</span>
        <div className="ml-auto flex flex-wrap items-center gap-2">
          <div className="relative">
            <Search size={13} className="absolute left-2 top-1/2 -translate-y-1/2 text-slate-400" />
            <input value={q} onChange={e => setQ(e.target.value)} placeholder="Search name / code / serial…"
              className="h-8 w-52 rounded-md border border-slate-200 pl-7 pr-2 text-xs outline-none focus:border-sky-400" />
          </div>
          <Select value={f.asset_type} onChange={v => set('asset_type', v)} options={opts?.asset_types || []} placeholder="All types" className="w-36" />
          <Select value={f.status} onChange={v => set('status', v)} options={opts?.statuses || []} placeholder="Any status" className="w-28" />
          <Select value={f.condition} onChange={v => set('condition', v)} options={opts?.conditions || []} placeholder="Any condition" className="w-32" />
          <Select value={f.assigned_rider} onChange={v => set('assigned_rider', v)} placeholder="Any rider" className="w-36"
            options={(opts?.riders || []).map(r => ({ value: r.name, label: r.rider_name }))} />
          <Select value={f.assigned_vehicle} onChange={v => set('assigned_vehicle', v)} placeholder="Any vehicle" className="w-32"
            options={(opts?.vehicles || []).map(v => ({ value: v.name, label: v.license_plate || v.name }))} />
          {opts?.can_create && (
            <button onClick={() => setAdding(true)} className="h-8 rounded-md bg-slate-900 px-3 text-xs font-medium text-white hover:bg-slate-700">Add asset</button>
          )}
        </div>
      </div>
      <div className="flex-1 overflow-y-auto p-4">
        {error ? <ErrorState error={error} onRetry={load} /> : (
          <DataTable
            columns={[
              { key: 'asset_name', label: 'Asset', render: r => (
                <div><div className="font-medium text-slate-800">{r.asset_name}</div><div className="font-mono text-[10px] text-slate-400">{r.asset_code}{r.serial_number ? ` · SN ${r.serial_number}` : ''}</div></div>
              ) },
              { key: 'asset_type', label: 'Type' },
              { key: 'status', label: 'Status', render: r => <Badge className={STATUS_TONES[r.status]}>{r.status}</Badge> },
              { key: 'condition', label: 'Condition', render: r => <Badge className={CONDITION_TONES[r.condition]}>{r.condition}</Badge> },
              { key: 'assigned_rider', label: 'With', render: r => [r.assigned_rider && riderName(r.assigned_rider), r.assigned_vehicle].filter(Boolean).join(' · ') || '—' },
              { key: 'modified', label: 'Last change', render: r => fmtDateTime(r.modified) },
            ]}
            rows={rows} loading={loading} total={total} page={page} pageSize={PAGE_SIZE} onPage={setPage}
            onRowClick={r => setOpen(r.name)}
            empty={<EmptyState title="No equipment found" hint={opts?.can_create ? 'Add trolleys, scanners, cool boxes and other delivery equipment.' : undefined} />}
          />
        )}
      </div>
      {open && <AssetPanel asset={open} opts={opts} onClose={() => { setOpen(null); load() }} />}
      {adding && <AssetForm opts={opts} onClose={() => setAdding(false)} onDone={a => { setAdding(false); load(); setOpen(a.name) }} />}
    </div>
  )
}

const input = 'h-8 w-full rounded-md border border-slate-200 bg-white px-2 text-xs'

function AssetForm({ opts, asset, onClose, onDone }) {
  const editing = !!asset
  const [v, setV] = useState({
    asset_code: asset?.asset_code || '', asset_name: asset?.asset_name || '', asset_type: asset?.asset_type || '',
    serial_number: asset?.serial_number || '', company: asset?.company || opts?.default_company || '', notes: asset?.notes || '',
  })
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const set = (k, val) => setV(s => ({ ...s, [k]: val }))
  const save = async () => {
    setBusy(true); setErr(null)
    try {
      const { asset_code, ...rest } = v
      const res = editing ? await services.updateAsset(asset.name, rest) : await services.createAsset(v)
      onDone(res.asset)
    } catch (e) { setErr(e.message) } finally { setBusy(false) }
  }
  return (
    <Modal open onClose={onClose} title={editing ? `Edit ${asset.asset_name}` : 'Add asset'} width="max-w-lg">
      <div className="grid grid-cols-1 gap-3 p-5 sm:grid-cols-2">
        <label className="block"><span className="mb-0.5 block text-[11px] text-slate-500">Asset code *</span>
          <input className={input} value={v.asset_code} disabled={editing} onChange={e => set('asset_code', e.target.value)} placeholder="e.g. TROL-01" /></label>
        <label className="block"><span className="mb-0.5 block text-[11px] text-slate-500">Type *</span>
          <select className={input} value={v.asset_type} onChange={e => set('asset_type', e.target.value)}>
            <option value="">Choose…</option>
            {(opts?.asset_types || []).map(t => <option key={t} value={t}>{t}</option>)}
          </select></label>
        <label className="block sm:col-span-2"><span className="mb-0.5 block text-[11px] text-slate-500">Name *</span>
          <input className={input} value={v.asset_name} onChange={e => set('asset_name', e.target.value)} /></label>
        <label className="block"><span className="mb-0.5 block text-[11px] text-slate-500">Serial number</span>
          <input className={input} value={v.serial_number} onChange={e => set('serial_number', e.target.value)} /></label>
        <label className="block"><span className="mb-0.5 block text-[11px] text-slate-500">Company</span>
          <select className={input} value={v.company} onChange={e => set('company', e.target.value)}>
            {(opts?.companies || []).map(c => <option key={c} value={c}>{c}</option>)}
          </select></label>
        <label className="block sm:col-span-2"><span className="mb-0.5 block text-[11px] text-slate-500">Notes</span>
          <textarea rows={2} className="w-full rounded-md border border-slate-200 px-2 py-1 text-xs" value={v.notes} onChange={e => set('notes', e.target.value)} /></label>
        {err && <div className="rounded-md bg-rose-50 px-3 py-2 text-xs text-rose-700 sm:col-span-2">{err}</div>}
        <div className="flex justify-end gap-2 sm:col-span-2">
          <button onClick={onClose} className="rounded-md border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-600">Cancel</button>
          <button onClick={save} disabled={busy} className="rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white disabled:opacity-40">{busy ? 'Saving…' : editing ? 'Save' : 'Add asset'}</button>
        </div>
      </div>
    </Modal>
  )
}

// What each action asks for.
const ACTION_FORM = {
  Assign: { holder: true, reason: false, hint: 'Hand the asset to a rider and/or a vehicle.' },
  Transfer: { holder: true, reason: false, hint: 'Move it to another rider and/or vehicle (replaces both).' },
  Return: { condition: true, reason: false, hint: 'Back at the store. Returning a lost asset records it as found.' },
  'Report damage': { reason: true, hint: 'It stays with its holder; condition becomes Damaged.' },
  'Report missing': { reason: true, hint: 'Status becomes Lost and it leaves its holder.' },
  'Send for repair': { reason: true, hint: 'It leaves its holder; condition becomes Under repair.' },
  'Repair complete': { reason: false, hint: 'Condition back to Good.' },
  Retire: { reason: true, hint: 'Out of use for good. This can\'t be undone here.' },
}

export function AssetPanel({ asset, opts, onClose }) {
  const [a, setA] = useState(null)
  const [action, setAction] = useState(null)
  const [editing, setEditing] = useState(false)
  const load = useCallback(() => services.getAsset(asset).then(r => setA(r.asset)).catch(() => onClose()), [asset]) // eslint-disable-line
  useEffect(() => { load() }, [load])
  if (!a) return <Modal open onClose={onClose} title="Equipment" width="max-w-2xl"><div className="flex justify-center p-8"><Spinner /></div></Modal>
  return (
    <Modal open onClose={onClose} title={null} width="max-w-2xl">
      <div className="border-b border-slate-200 bg-slate-50/60 px-5 py-4">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-base font-bold text-slate-900">{a.asset_name}</h2>
              <Badge className={STATUS_TONES[a.status]}>{a.status}</Badge>
              <Badge className={CONDITION_TONES[a.condition]}>{a.condition}</Badge>
            </div>
            <div className="mt-0.5 text-xs text-slate-500">
              <span className="font-mono">{a.asset_code}</span> · {a.asset_type}{a.serial_number ? ` · SN ${a.serial_number}` : ''}
            </div>
            <div className="mt-1 text-xs text-slate-700">
              With: {[a.assigned_rider_name || a.assigned_rider, a.assigned_vehicle].filter(Boolean).join(' · ') || 'the store'}
            </div>
          </div>
          {a.can_edit && <button onClick={() => setEditing(true)} className="rounded-md border border-slate-200 px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50">Edit details</button>}
        </div>
        {a.actions.length > 0 && (
          <div className="mt-3 flex flex-wrap gap-1.5">
            {a.actions.map(x => (
              <button key={x} onClick={() => setAction(x)}
                className={`rounded-md px-2.5 py-1 text-xs font-medium ${x === 'Assign' ? 'bg-slate-900 text-white' : x === 'Retire' || x === 'Report missing' ? 'border border-rose-200 text-rose-700 hover:bg-rose-50' : 'border border-slate-200 text-slate-700 hover:bg-slate-50'}`}>
                {x}
              </button>
            ))}
          </div>
        )}
      </div>
      <div className="max-h-[50vh] overflow-y-auto p-5">
        <div className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">Handover history</div>
        <ol className="relative ml-2 space-y-2.5 border-l border-slate-200 pl-5">
          {a.history.map(h => (
            <li key={h.name} className="text-xs">
              <div className="font-medium text-slate-800">{h.action}
                <span className="ml-2 font-normal text-slate-400">{fmtDateTime(h.timestamp)} · {h.handed_over_by_name || h.handed_over_by}</span>
              </div>
              <div className="text-[11px] text-slate-500">
                {holderLine(h)}{h.status ? ` · ${h.status}, ${h.condition}` : ''}
              </div>
              {h.reason && <div className="text-[11px] text-slate-600">{h.reason}</div>}
            </li>
          ))}
        </ol>
      </div>
      {action && <ActionDialog asset={a} action={action} opts={opts} onClose={() => setAction(null)} onDone={() => { setAction(null); load() }} />}
      {editing && <AssetForm asset={a} opts={opts} onClose={() => setEditing(false)} onDone={() => { setEditing(false); load() }} />}
    </Modal>
  )
}

function holderLine(h) {
  const who = (r, v) => [r, v].filter(Boolean).join(' · ')
  const from = who(h.from_rider_name || h.from_rider, h.from_vehicle)
  const to = who(h.to_rider_name || h.to_rider, h.to_vehicle)
  if (from && to && from !== to) return `${from} → ${to}`
  if (to) return `to ${to}`
  if (from) return `from ${from}`
  return 'at the store'
}

function ActionDialog({ asset, action, opts, onClose, onDone }) {
  const cfg = ACTION_FORM[action] || {}
  const [rider, setRider] = useState('')
  const [vehicle, setVehicle] = useState('')
  const [condition, setCondition] = useState('')
  const [reason, setReason] = useState('')
  const [confirmMsg, setConfirmMsg] = useState(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const submit = async (confirm = false) => {
    setBusy(true); setErr(null)
    try {
      const res = await services.assetAction(asset.name, action, { rider, vehicle, condition, reason: reason.trim(), confirm })
      if (res.needs_confirmation) setConfirmMsg(res.message)
      else onDone()
    } catch (e) { setErr(e.message) } finally { setBusy(false) }
  }
  return (
    <Modal open onClose={onClose} title={`${action}: ${asset.asset_name}`} width="max-w-md">
      <div className="space-y-3 p-5">
        <p className="text-xs text-slate-600">{cfg.hint}</p>
        {cfg.holder && (
          <div className="grid grid-cols-2 gap-2">
            <select className={input} value={rider} onChange={e => setRider(e.target.value)}>
              <option value="">No rider</option>
              {(opts?.riders || []).map(r => <option key={r.name} value={r.name}>{r.rider_name}</option>)}
            </select>
            <select className={input} value={vehicle} onChange={e => setVehicle(e.target.value)}>
              <option value="">No vehicle</option>
              {(opts?.vehicles || []).map(v => <option key={v.name} value={v.name}>{v.license_plate || v.name}</option>)}
            </select>
          </div>
        )}
        {cfg.condition && (
          <select className={input} value={condition} onChange={e => setCondition(e.target.value)}>
            <option value="">Condition unchanged ({asset.condition})</option>
            <option value="Good">Good</option>
            <option value="Damaged">Damaged</option>
          </select>
        )}
        <textarea value={reason} onChange={e => setReason(e.target.value)} rows={2}
          placeholder={cfg.reason ? 'Reason (required)' : 'Notes (optional)'}
          className="w-full rounded-md border border-slate-200 px-2 py-1.5 text-xs" />
        {confirmMsg && <div className="rounded-md bg-amber-50 px-3 py-2 text-xs text-amber-800">{confirmMsg}</div>}
        {err && <div className="rounded-md bg-rose-50 px-3 py-2 text-xs text-rose-700">{err}</div>}
        <div className="flex justify-end gap-2">
          <button onClick={onClose} className="rounded-md border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-600">Back</button>
          <button onClick={() => submit(!!confirmMsg)}
            disabled={busy || (cfg.reason && !reason.trim()) || (cfg.holder && !rider && !vehicle)}
            className="rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white disabled:opacity-40">
            {busy ? 'Saving…' : confirmMsg ? `${action} anyway` : action}
          </button>
        </div>
      </div>
    </Modal>
  )
}

/** Read-only list of equipment (snapshots, run page). */
export function EquipmentList({ items, empty = 'No equipment' }) {
  if (!items?.length) return <div className="text-xs text-slate-400">{empty}</div>
  return (
    <ul className="space-y-1">
      {items.map(e => (
        <li key={e.name} className="flex items-center justify-between gap-2 rounded-md border border-slate-200 px-2.5 py-1.5 text-xs">
          <span className="min-w-0 truncate"><span className="font-medium text-slate-800">{e.asset_name}</span> <span className="text-slate-400">· {e.asset_type}</span></span>
          {e.condition !== 'Good' && <Badge className={CONDITION_TONES[e.condition]}>{e.condition}</Badge>}
        </li>
      ))}
    </ul>
  )
}
