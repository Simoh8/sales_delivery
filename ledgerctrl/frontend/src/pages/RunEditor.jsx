// Build or edit a Draft Delivery Run: date, rider, vehicle, then stops picked
// from Pending Dispatch jobs and put in order (up/down or drag). Saving keeps
// the jobs reserved for the run; dispatching happens on the run's page.
import { useEffect, useState, useMemo, useRef } from 'react'
import { useNavigate, useParams, useSearchParams, Link } from 'react-router-dom'
import { services } from '../lib/services'
import { Spinner, ErrorState, EmptyState } from '../components/ui'
import { sortRiderOptions, riderOptionLabel } from '../lib/riders'
import { fmtMoney, fmtNum, todayStr } from '../lib/format'
import RunMap from '../components/map/RunMap'
import { RunSummary, NoAddressBadge, useCandidateFilters, CandidateRow } from '../components/runs'
import { ArrowUp, ArrowDown, X, GripVertical, ArrowLeft } from 'lucide-react'
import { isValidLatLng } from '../lib/geo'

// " — insurance expired" / " — inspection expires in 5 days" for the vehicle dropdown.
function vehicleExpiryNote(v) {
  for (const [key, what] of [['insurance', 'insurance'], ['inspection', 'inspection']]) {
    const e = v[key]
    if (e?.state === 'expired') return ` — ${what} expired`
    if (e?.state === 'soon') return ` — ${what} expires in ${e.days} day${e.days === 1 ? '' : 's'}`
  }
  return ''
}

export default function RunEditor() {
  const { name } = useParams() // editing a Draft when set
  const [searchParams] = useSearchParams()
  const navigate = useNavigate()
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [options, setOptions] = useState({ riders: [], vehicles: [] })
  const [candidates, setCandidates] = useState([])
  const [date, setDate] = useState(todayStr())
  const [rider, setRider] = useState('')
  const [vehicle, setVehicle] = useState('')
  const [notes, setNotes] = useState('')
  const [stops, setStops] = useState([]) // job rows in order
  const [picked, setPicked] = useState({})
  const [summary, setSummary] = useState(null)
  const [saving, setSaving] = useState(false)
  const [msg, setMsg] = useState(null)
  const dragFrom = useRef(null)

  useEffect(() => {
    let alive = true
    setLoading(true)
    Promise.all([services.runOptions(name), services.runCandidates(), name ? services.getRun(name) : null])
      .then(([opts, cand, existing]) => {
        if (!alive) return
        setOptions({ riders: opts.riders || [], vehicles: opts.vehicles || [] })
        const jobs = cand.jobs || []
        setCandidates(jobs)
        if (existing) {
          const r = existing.run
          if (r.status !== 'Draft') { navigate(`/batches/${encodeURIComponent(r.name)}`, { replace: true }); return }
          setDate(r.batch_date || todayStr())
          setRider(r.rider || '')
          setVehicle(r.vehicle?.vehicle || '')
          setNotes(r.notes || '')
          setStops(r.stops || [])
        } else {
          const want = (searchParams.get('jobs') || '').split(',').filter(Boolean)
          setStops(want.map(n => jobs.find(j => j.name === n)).filter(Boolean))
        }
        setError(null)
      })
      .catch(e => alive && setError(e))
      .finally(() => alive && setLoading(false))
    return () => { alive = false }
  }, [name]) // eslint-disable-line

  // Summary for the current stops and vehicle (not saved).
  const stopNames = stops.map(s => s.name).join(',')
  useEffect(() => {
    if (!stops.length) { setSummary(null); return }
    const t = setTimeout(() => {
      services.previewRun(stops.map(s => s.name), vehicle).then(r => setSummary(r.summary)).catch(() => {})
    }, 250)
    return () => clearTimeout(t)
  }, [stopNames, vehicle]) // eslint-disable-line

  const inRun = useMemo(() => new Set(stops.map(s => s.name)), [stops])
  const available = useMemo(() => candidates.filter(j => !inRun.has(j.name)), [candidates, inRun])
  const { filtered, controls } = useCandidateFilters(available)
  const pickedNames = Object.keys(picked).filter(k => picked[k] && !inRun.has(k))

  const addPicked = () => {
    const add = available.filter(j => picked[j.name])
    setStops(s => [...s, ...add])
    setPicked({})
  }
  const move = (from, to) => setStops(s => {
    if (to < 0 || to >= s.length || from === to) return s
    const next = [...s]
    const [row] = next.splice(from, 1)
    next.splice(to, 0, row)
    return next
  })
  const remove = (n) => {
    const row = stops.find(s => s.name === n)
    setStops(s => s.filter(x => x.name !== n))
    // Back in the list of jobs that can be added.
    if (row && !candidates.some(c => c.name === n)) setCandidates(c => [...c, row])
  }

  const save = async () => {
    setSaving(true); setMsg(null)
    try {
      const res = await services.saveRun({ run: name, batch_date: date, rider, vehicle, jobs: stops.map(s => s.name), notes })
      navigate(`/batches/${encodeURIComponent(res.run.name)}`)
    } catch (e) {
      setMsg(e.message)
    } finally { setSaving(false) }
  }

  if (loading) return <div className="flex h-full items-center justify-center"><Spinner size={24} /></div>
  if (error) return <div className="p-6"><ErrorState error={error} /></div>

  const riderOpts = sortRiderOptions(options.riders, { delivery_batch: name || 'new' })
  const ordered = stops.map((s, i) => ({ ...s, stop_sequence: i + 1 }))

  return (
    <div className="flex h-full flex-col">
      <div className="flex shrink-0 flex-wrap items-center gap-3 border-b border-slate-200 bg-white px-4 py-2">
        <Link to={name ? `/batches/${encodeURIComponent(name)}` : '/batches'} className="text-slate-400 hover:text-slate-700"><ArrowLeft size={16} /></Link>
        <h2 className="text-sm font-semibold text-slate-900">{name ? `Edit run ${name}` : 'New delivery run'}</h2>
        <div className="ml-auto flex items-center gap-2">
          {msg && <span className="max-w-md truncate text-xs text-rose-600" title={msg}>{msg}</span>}
          <button onClick={save} disabled={saving || !stops.length}
            className="rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white disabled:opacity-40">
            {saving ? 'Saving…' : 'Save draft'}
          </button>
        </div>
      </div>

      <div className="grid shrink-0 grid-cols-1 gap-3 border-b border-slate-200 bg-slate-50/60 px-4 py-3 sm:grid-cols-4">
        <label className="text-[11px] text-slate-500">Date
          <input type="date" value={date} onChange={e => setDate(e.target.value)}
            className="mt-0.5 block h-8 w-full rounded-md border border-slate-200 bg-white px-2 text-xs" />
        </label>
        <label className="text-[11px] text-slate-500">Rider
          <select value={rider} onChange={e => setRider(e.target.value)} className="mt-0.5 block h-8 w-full rounded-md border border-slate-200 bg-white px-2 text-xs">
            <option value="">Choose a rider…</option>
            {riderOpts.map(({ r, opt }) => (
              <option key={r.rider} value={r.rider} disabled={opt.disabled && r.rider !== rider}>{riderOptionLabel(r, opt)}</option>
            ))}
          </select>
        </label>
        <label className="text-[11px] text-slate-500">Vehicle
          <select value={vehicle} onChange={e => setVehicle(e.target.value)} className="mt-0.5 block h-8 w-full rounded-md border border-slate-200 bg-white px-2 text-xs">
            <option value="">Choose a vehicle…</option>
            {[...options.vehicles].sort((a, b) => b.eligible - a.eligible).map(v => (
              <option key={v.vehicle} value={v.vehicle} disabled={!v.eligible && v.vehicle !== vehicle}>
                {v.license_plate || v.vehicle}{v.vehicle_type ? ` · ${v.vehicle_type}` : ''}
                {v.capacity_kg ? ` · ${fmtNum(v.capacity_kg)} kg` : ' · no capacity set'}
                {v.on_run ? ` — on run ${v.on_run}` : v.status !== 'Available' ? ` — ${v.status.toLowerCase()}` : ''}
                {vehicleExpiryNote(v)}
              </option>
            ))}
          </select>
        </label>
        <label className="text-[11px] text-slate-500">Notes
          <input value={notes} onChange={e => setNotes(e.target.value)} placeholder="Optional"
            className="mt-0.5 block h-8 w-full rounded-md border border-slate-200 bg-white px-2 text-xs" />
        </label>
      </div>

      <div className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[340px_1fr]">
        {/* left: deliveries that can be added */}
        <div className="flex min-h-0 flex-col border-r border-slate-200 bg-slate-50/50 p-3">
          <div className="mb-2 flex items-center justify-between">
            <span className="text-xs font-semibold uppercase tracking-wide text-slate-500">Pending dispatch ({available.length})</span>
            <button onClick={addPicked} disabled={!pickedNames.length}
              className="rounded bg-sky-600 px-2 py-1 text-[11px] font-medium text-white disabled:opacity-40">
              Add {pickedNames.length || ''}
            </button>
          </div>
          {controls}
          <div className="mt-2 min-h-0 flex-1 space-y-1.5 overflow-y-auto">
            {filtered.length === 0 && <EmptyState title="Nothing to add" hint="Pending dispatch deliveries not in a run appear here." />}
            {filtered.map(j => (
              <CandidateRow key={j.name} j={j} checked={picked[j.name]} onToggle={() => setPicked(p => ({ ...p, [j.name]: !p[j.name] }))} />
            ))}
          </div>
        </div>

        {/* right: the run */}
        <div className="min-h-0 space-y-3 overflow-y-auto p-4">
          <RunSummary summary={summary} />
          <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
            <div>
              <div className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500">Stops in order ({stops.length})</div>
              {!stops.length && <EmptyState title="No stops yet" hint="Tick deliveries on the left and press Add." />}
              <ol className="space-y-1.5">
                {ordered.map((s, i) => (
                  <li key={s.name} draggable
                    onDragStart={() => { dragFrom.current = i }}
                    onDragOver={e => e.preventDefault()}
                    onDrop={() => { if (dragFrom.current !== null) move(dragFrom.current, i); dragFrom.current = null }}
                    className="flex items-center gap-2 rounded-md border border-slate-200 bg-white px-2 py-1.5 text-xs">
                    <GripVertical size={13} className="shrink-0 cursor-grab text-slate-300" />
                    <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-slate-900 text-[10px] font-bold text-white">{i + 1}</span>
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1.5">
                        <span className="font-mono text-[11px] font-semibold">{s.name}</span>
                        {s.no_address && <NoAddressBadge />}
                        {!isValidLatLng(s.latitude, s.longitude) && <span className="text-[10px] text-slate-400">not on map</span>}
                      </div>
                      <div className="truncate text-[11px] text-slate-600">{s.customer_name || s.customer}{s.city ? ` · ${s.city}` : ''}</div>
                      {s.cod_expected ? <div className="text-[10px] text-slate-400">Collect {fmtMoney(s.cod_expected)}</div> : null}
                    </div>
                    <button onClick={() => move(i, i - 1)} disabled={i === 0} title="Move up" className="rounded p-0.5 text-slate-500 hover:bg-slate-100 disabled:opacity-30"><ArrowUp size={13} /></button>
                    <button onClick={() => move(i, i + 1)} disabled={i === stops.length - 1} title="Move down" className="rounded p-0.5 text-slate-500 hover:bg-slate-100 disabled:opacity-30"><ArrowDown size={13} /></button>
                    <button onClick={() => remove(s.name)} title="Remove from run" className="rounded p-0.5 text-rose-500 hover:bg-rose-50"><X size={13} /></button>
                  </li>
                ))}
              </ol>
            </div>
            <RunMap stops={ordered} height="h-72" />
          </div>
        </div>
      </div>
    </div>
  )
}
