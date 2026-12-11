// Shared pieces for Delivery Run screens (run editor, run page, Dispatch Board).
import { useState, useCallback, useMemo } from 'react'
import { Modal, Badge } from './ui'
import { fmtMoney, fmtNum, fmtDate } from '../lib/format'
import { AlertTriangle } from 'lucide-react'

export function NoAddressBadge() {
  return <Badge className="border-rose-200 bg-rose-50 text-rose-700">No address</Badge>
}

/** Stops, items, weight vs capacity, amount to collect, distance. */
export function RunSummary({ summary }) {
  if (!summary) return null
  const qty = Object.entries(summary.qty_by_uom || {}).map(([u, q]) => `${fmtNum(q, q % 1 ? 2 : 0)} ${u}`).join(', ')
  const cap = summary.capacity_kg
  const pct = cap ? Math.min(100, Math.round((summary.weight_kg / cap) * 100)) : null
  const unknownCodes = [...new Set((summary.weight_unknown_items || []).map(u => u.item_code))]
  return (
    <div className="rounded-lg border border-slate-200 bg-white p-3 text-xs">
      <div className="grid grid-cols-2 gap-x-4 gap-y-2 sm:grid-cols-4">
        <Stat label="Stops" value={summary.stops} />
        <Stat label="Items" value={`${summary.item_lines} line(s)`} hint={qty || '—'} />
        <Stat label="Amount to collect" value={fmtMoney(summary.cod_total)} />
        <Stat label="Distance" value={summary.distance_km != null ? `${fmtNum(summary.distance_km, 1)} km` : '—'}
          hint={summary.distance_kind === 'straight_line' ? 'straight-line estimate' : summary.distance_kind === 'estimated' ? 'from job estimates' : null} />
      </div>
      <div className="mt-3">
        <div className="flex items-baseline justify-between">
          <span className="text-[10px] font-medium uppercase tracking-wide text-slate-400">Weight</span>
          <span className={summary.over_capacity ? 'font-semibold text-rose-700' : 'text-slate-700'}>
            {summary.weight_unknown_count ? 'at least ' : ''}{fmtNum(summary.weight_kg, 1)} kg
            {cap ? ` of ${fmtNum(cap, 0)} kg` : ' · no vehicle capacity set'}
          </span>
        </div>
        {cap ? (
          <div className="mt-1 h-1.5 w-full overflow-hidden rounded bg-slate-100">
            <div className={`h-full ${summary.over_capacity ? 'bg-rose-500' : pct > 85 ? 'bg-amber-500' : 'bg-emerald-500'}`} style={{ width: `${pct}%` }} />
          </div>
        ) : null}
        {summary.weight_unknown_count > 0 && (
          <div className="mt-1 text-[11px] text-amber-700">
            Weight unknown for {summary.weight_unknown_count} item line(s): {unknownCodes.join(', ')}
          </div>
        )}
        {summary.over_capacity && (
          <div className="mt-1 text-[11px] font-medium text-rose-700">Over the vehicle's capacity: dispatch will be refused.</div>
        )}
      </div>
    </div>
  )
}

function Stat({ label, value, hint }) {
  return (
    <div>
      <div className="text-[10px] font-medium uppercase tracking-wide text-slate-400">{label}</div>
      <div className="text-sm font-semibold text-slate-800">{value}</div>
      {hint && <div className="text-[10px] text-slate-400">{hint}</div>}
    </div>
  )
}

/**
 * Run an action that may answer {needs_confirmation, warnings}: show the
 * warnings, and on "Go ahead" call it again with confirm=true.
 * act(confirm) must return the server response.
 */
export function useConfirmedAction() {
  const [pending, setPending] = useState(null) // {warnings, title, label, act, resolve, reject}
  const [busy, setBusy] = useState(false)

  const run = useCallback((act, { title = 'Check before continuing', label = 'Go ahead' } = {}) =>
    new Promise((resolve, reject) => {
      act(false).then(res => {
        if (res?.needs_confirmation) setPending({ warnings: res.warnings || [], title, label, act, resolve, reject })
        else resolve(res)
      }).catch(reject)
    }), [])

  const dialog = pending ? (
    <Modal open onClose={() => { if (!busy) { pending.resolve(null); setPending(null) } }} title={pending.title} width="max-w-md">
      <div className="space-y-3 p-5">
        <ul className="space-y-2">
          {pending.warnings.map((w, i) => (
            <li key={i} className={`flex gap-2 rounded-md px-3 py-2 text-xs ${w.code === 'no_address' ? 'bg-rose-50 text-rose-700' : 'bg-amber-50 text-amber-800'}`}>
              <AlertTriangle size={13} className="mt-0.5 shrink-0" /> <span>{w.message}</span>
            </li>
          ))}
        </ul>
        <div className="flex justify-end gap-2">
          <button disabled={busy} onClick={() => { pending.resolve(null); setPending(null) }}
            className="rounded-md border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-600">Back</button>
          <button disabled={busy}
            onClick={async () => {
              setBusy(true)
              try { pending.resolve(await pending.act(true)) } catch (e) { pending.reject(e) } finally { setBusy(false); setPending(null) }
            }}
            className="rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white disabled:opacity-40">
            {busy ? 'Working…' : pending.label}
          </button>
        </div>
      </div>
    </Modal>
  ) : null

  return { run, dialog }
}

/** Filter Pending Dispatch candidates by search text, date and city (area). */
export function useCandidateFilters(jobs) {
  const [q, setQ] = useState('')
  const [date, setDate] = useState('')
  const [city, setCity] = useState('')
  const cities = useMemo(() => [...new Set((jobs || []).map(j => j.city).filter(Boolean))].sort(), [jobs])
  const dates = useMemo(() => [...new Set((jobs || []).map(j => j.scheduled_date).filter(Boolean))].sort(), [jobs])
  const filtered = useMemo(() => {
    const needle = q.trim().toLowerCase()
    return (jobs || []).filter(j =>
      (!date || j.scheduled_date === date)
      && (!city || j.city === city)
      && (!needle || [j.name, j.customer_name, j.customer, j.delivery_note, j.address_display]
        .some(v => (v || '').toLowerCase().includes(needle))))
  }, [jobs, q, date, city])
  const controls = (
    <div className="flex flex-wrap gap-1.5">
      <input value={q} onChange={e => setQ(e.target.value)} placeholder="Search job / customer / DN…"
        className="h-7 min-w-0 flex-1 rounded border border-slate-200 px-2 text-[11px] outline-none focus:border-sky-400" />
      <select value={date} onChange={e => setDate(e.target.value)} className="h-7 rounded border border-slate-200 px-1 text-[11px]">
        <option value="">Any date</option>
        {dates.map(d => <option key={d} value={d}>{fmtDate(d)}</option>)}
      </select>
      <select value={city} onChange={e => setCity(e.target.value)} className="h-7 rounded border border-slate-200 px-1 text-[11px]">
        <option value="">Any area</option>
        {cities.map(c => <option key={c} value={c}>{c}</option>)}
      </select>
    </div>
  )
  return { filtered, controls }
}

/** One Pending Dispatch job in a picker list. */
export function CandidateRow({ j, checked, onToggle }) {
  return (
    <label className="flex cursor-pointer gap-2 rounded-md border border-slate-200 bg-white p-2 hover:border-sky-300">
      <input type="checkbox" checked={!!checked} onChange={onToggle} className="mt-0.5" />
      <div className="min-w-0 flex-1">
        <div className="flex items-center justify-between gap-1">
          <span className="font-mono text-[11px] font-semibold text-slate-800">{j.name}</span>
          {j.no_address && <NoAddressBadge />}
        </div>
        <div className="truncate text-[11px] text-slate-600">{j.customer_name || j.customer}</div>
        <div className="truncate text-[10px] text-slate-400">
          {fmtDate(j.scheduled_date)}{j.city ? ` · ${j.city}` : ''}{j.delivery_note ? ` · DN ${j.delivery_note}` : ''}
          {j.cod_expected ? ` · collect ${fmtMoney(j.cod_expected)}` : ''}
        </div>
      </div>
    </label>
  )
}
