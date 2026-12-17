import { useEffect, useState, useCallback } from 'react'
import { services } from '../lib/services'
import { useFilters, useSyncReporter } from '../context/FiltersContext'
import LiveMap from '../components/map/LiveMap'
import { Badge, Spinner, EmptyState, ErrorState, Select } from '../components/ui'
import { fmtDate, fmtTime, fmtNum, fmtRelative } from '../lib/format'
import {
  jobStatusColor, availabilityColor, availabilityLabel, priorityColor, MANUAL_AVAILABILITY,
} from '../lib/status'
import { withValidLatLng } from '../lib/geo'
import { sortRiderOptions, riderOptionLabel } from '../lib/riders'
import { Bike, Package, CheckCircle2, RefreshCw, AlertTriangle, Layers } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { useConfirmedAction, NoAddressBadge } from '../components/runs'
import { ExpiryBadge } from '../components/fleet'

// Availability is what the rider or a dispatcher set (Busy comes from the
// lifecycle). How long ago the rider was last seen is shown separately and
// never affects who can be assigned.
// Mini-map marker status per board group (off duty uses the availability).
const MAP_STATUS = { available: 'Available', assigned: 'Assigned', on_delivery: 'On Delivery' }

export default function Dispatch() {
  const { refreshTick, refresh } = useFilters()
  const { markSynced, markSyncFailed } = useSyncReporter()
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [selectedJobs, setSelectedJobs] = useState({}) // jobName -> rider
  const [busyJob, setBusyJob] = useState(null)
  const [busyRider, setBusyRider] = useState(null)
  const [toast, setToast] = useState(null)
  const [zoneFilter, setZoneFilter] = useState('')
  const [openRuns, setOpenRuns] = useState([])
  const navigate = useNavigate()
  const confirm = useConfirmedAction()

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const [res, runsRes] = await Promise.all([services.dispatchBoard(), services.openRuns().catch(() => null)])
      setData(res)
      setOpenRuns(runsRes?.runs || [])
      setError(null)
      markSynced()
    } catch (e) {
      setError(e)
      markSyncFailed(e)
    } finally { setLoading(false) }
  }, [markSynced, markSyncFailed])

  useEffect(() => { load() }, [load, refreshTick])

  const showToast = (ok, text) => {
    setToast({ ok, text })
    setTimeout(() => setToast(null), 5000)
  }

  const zones = [...new Set((data?.unassigned_jobs || []).map(j => j.delivery_zone).filter(Boolean))]
  const jobs = (data?.unassigned_jobs || []).filter(j => !zoneFilter || j.delivery_zone === zoneFilter)
  const riders = data?.riders || []
  // Groups come from the server (board_group): holding goods beats everything.
  const byGroup = g => riders.filter(r => r.board_group === g)
  const availableRiders = byGroup('available')
  const assignedRiders = byGroup('assigned')
  const onDeliveryRiders = byGroup('on_delivery')
  const offRiders = byGroup('off_duty')

  const assign = async (jobName, rider) => {
    if (!rider) return
    setBusyJob(jobName)
    try {
      await services.assignDelivery(jobName, rider)
      showToast(true, `Assigned ${jobName} → ${riderName(rider)}`)
      setSelectedJobs(s => { const n = { ...s }; delete n[jobName]; return n })
      await load()
    } catch (e) {
      showToast(false, `${jobName}: ${e.message}`)
    } finally {
      setBusyJob(null)
    }
  }

  // "Add to run": a Draft run reserves the job; a dispatched run assigns it
  // straight away (capacity and availability checked, warnings confirmed).
  const addToRun = async (jobName, run) => {
    if (!run) return
    if (run === '__new__') { navigate(`/batches/new?jobs=${encodeURIComponent(jobName)}`); return }
    setBusyJob(jobName)
    try {
      const res = await confirm.run(c => services.addJobsToRun(run, [jobName], c), { title: `Add ${jobName} to ${run}?`, label: 'Add anyway' })
      if (res) {
        showToast(true, `${jobName} added to run ${run}`)
        await load()
      }
    } catch (e) {
      showToast(false, `${jobName}: ${e.message}`)
    } finally {
      setBusyJob(null)
    }
  }

  const setAvailability = async (r, status) => {
    if (!status || status === r.availability_status) return
    setBusyRider(r.rider)
    try {
      await services.setRiderAvailability(r.rider, status)
      const stillHolds = status !== 'Available' && r.assigned_count > 0
        ? ` Still holds ${r.assigned_count} assigned job(s); unassign them if they won't deliver.` : ''
      showToast(true, `${r.rider_name} is now ${availabilityLabel(status)}.${stillHolds}`)
      await load()
    } catch (e) {
      showToast(false, `${r.rider_name}: ${e.message}`)
    } finally {
      setBusyRider(null)
    }
  }

  const riderName = (id) => riders.find(r => r.rider === id)?.rider_name || id

  return (
    <div className="flex h-full flex-col">
      <div className="flex shrink-0 items-center gap-3 border-b border-slate-200 bg-white px-4 py-2">
        <h2 className="text-sm font-semibold text-slate-900">Dispatch board</h2>
        <span className="text-xs text-slate-400">{jobs.length} unassigned · {availableRiders.length} available · {assignedRiders.length} assigned · {onDeliveryRiders.length} on delivery</span>
        <div className="ml-auto flex items-center gap-2">
          <button onClick={() => navigate('/batches/new')}
            className="flex items-center gap-1.5 rounded-md bg-slate-900 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-slate-700">
            <Layers size={12} /> New run
          </button>
          <Select value={zoneFilter} onChange={setZoneFilter} options={zones} placeholder="All zones" className="w-40" />
          <button
            onClick={refresh}
            disabled={loading}
            className="flex items-center gap-1.5 rounded-md border border-slate-200 px-2.5 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-50 disabled:cursor-wait disabled:opacity-60"
          >
            <RefreshCw size={12} className={loading ? 'animate-spin' : ''} />
            {loading ? 'Refreshing…' : 'Refresh'}
          </button>
        </div>
      </div>

      {error && data && (
        <div className="shrink-0 border-b border-rose-200 bg-rose-50 px-4 py-2 text-xs text-rose-700">
          Refresh failed: {error.message}. Showing the last loaded data.
          <button onClick={refresh} className="ml-2 font-medium underline">Try again</button>
        </div>
      )}

      {confirm.dialog}
      {toast && (
        <div className={`shrink-0 border-b px-4 py-2 text-xs ${toast.ok ? 'border-emerald-200 bg-emerald-50 text-emerald-700' : 'border-rose-200 bg-rose-50 text-rose-700'}`}>
          {toast.text}
        </div>
      )}

      {loading && !data ? (
        <div className="flex flex-1 items-center justify-center"><Spinner size={24} /></div>
      ) : error && !data ? (
        <div className="flex flex-1 items-center justify-center"><ErrorState error={error} onRetry={load} /></div>
      ) : (
        <div className="grid min-h-0 flex-1 grid-cols-1 gap-0 lg:grid-cols-[300px_1fr_320px]">
          {/* left: unassigned jobs */}
          <div className="min-h-0 overflow-y-auto border-r border-slate-200 bg-slate-50/50 p-3">
            <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500">
              <Package size={12} /> Unassigned deliveries
            </div>
            <div className="space-y-2">
              {jobs.length === 0 && <EmptyState title="No unassigned deliveries" hint="All pending deliveries have been assigned." />}
              {jobs.map(j => (
                <div key={j.name} className="rounded-lg border border-slate-200 bg-white p-3 shadow-sm">
                  <div className="flex items-center justify-between">
                    <span className="font-mono text-xs font-semibold text-slate-800">{j.name}</span>
                    <div className="flex gap-1">
                      <Badge className={jobStatusColor(j.status)}>{j.status}</Badge>
                      {j.priority !== 'Normal' && <span className={`text-[10px] font-bold ${priorityColor(j.priority)}`}>{j.priority}</span>}
                    </div>
                  </div>
                  <div className="mt-1 flex items-center gap-1.5 text-xs text-slate-600">{j.customer_name}{j.no_address && <NoAddressBadge />}</div>
                  {j.delivery_note && <div className="text-[10px] text-slate-400">DN <span className="font-mono">{j.delivery_note}</span></div>}
                  <div className="mt-0.5 text-[11px] text-slate-400">
                    {fmtDate(j.scheduled_date)} {fmtTime(j.scheduled_time)}
                    {j.estimated_distance ? ` · ${fmtNum(j.estimated_distance, 1)} km` : ''}
                    {j.delivery_zone ? ` · ${j.delivery_zone}` : ''}
                  </div>
                  <div className="mt-2 flex items-center gap-1.5">
                    <select
                      value={selectedJobs[j.name] || ''}
                      onChange={e => setSelectedJobs(s => ({ ...s, [j.name]: e.target.value }))}
                      className="h-7 min-w-0 flex-1 rounded border border-slate-200 px-1.5 text-[11px]"
                    >
                      <option value="">Assign to…</option>
                      {sortRiderOptions(riders, j).map(({ r, opt }) => (
                        <option key={r.rider} value={r.rider} disabled={opt.disabled}>
                          {riderOptionLabel(r, opt)}
                        </option>
                      ))}
                    </select>
                    <button
                      onClick={() => assign(j.name, selectedJobs[j.name])}
                      disabled={!selectedJobs[j.name] || busyJob === j.name}
                      className="flex h-7 items-center gap-1 rounded bg-slate-900 px-2 text-[11px] font-medium text-white disabled:opacity-40"
                    >
                      {busyJob === j.name ? '…' : <CheckCircle2 size={11} />}
                    </button>
                  </div>
                  <select
                    value=""
                    disabled={busyJob === j.name}
                    onChange={e => addToRun(j.name, e.target.value)}
                    className="mt-1.5 h-7 w-full rounded border border-dashed border-slate-300 px-1.5 text-[11px] text-slate-600"
                  >
                    <option value="">Add to run…</option>
                    {openRuns.map(run => (
                      <option key={run.name} value={run.name}>
                        {run.batch_id || run.name} · {run.batch_status}{run.rider_name ? ` · ${run.rider_name}` : ''} · {run.total_jobs} stop(s)
                      </option>
                    ))}
                    <option value="__new__">＋ New run with this delivery</option>
                  </select>
                </div>
              ))}
            </div>
          </div>

          {/* center: map */}
          <div className="hidden min-h-0 lg:block">
            <LiveMap
              riders={withValidLatLng(riders).map(r => ({
                rider: r.rider, rider_name: r.rider_name,
                status: MAP_STATUS[r.board_group] || (r.availability_status === 'Unavailable' ? 'Offline' : r.availability_status),
                stale: r.stale, last_updated: r.last_seen, latitude: r.latitude, longitude: r.longitude,
                vehicle_type: r.vehicle_type, license_plate: r.license_plate,
              }))}
              vehicles={[]}
              deliveries={withValidLatLng(jobs)}
              zones={[]}
              onRiderClick={() => {}}
              onDeliveryClick={() => {}}
            />
          </div>

          {/* right: riders */}
          <div className="min-h-0 overflow-y-auto border-l border-slate-200 bg-slate-50/50 p-3">
            <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500">
              <Bike size={12} /> Riders
            </div>
            <RiderGroup title={`Available (${availableRiders.length})`} tone="text-emerald-600"
              riders={availableRiders} busyRider={busyRider} onSet={setAvailability} />
            <RiderGroup title={`Assigned (${assignedRiders.length})`} tone="text-teal-600"
              riders={assignedRiders} busyRider={busyRider} onSet={setAvailability} />
            <RiderGroup title={`On delivery (${onDeliveryRiders.length})`} tone="text-blue-600"
              riders={onDeliveryRiders} busyRider={busyRider} onSet={setAvailability} />
            <RiderGroup title={`On break / Off duty (${offRiders.length})`} tone="text-slate-400" dim
              riders={offRiders} busyRider={busyRider} onSet={setAvailability} />
          </div>
        </div>
      )}
    </div>
  )
}

function RiderGroup({ title, tone, riders, dim, busyRider, onSet }) {
  if (!riders.length) return null
  return (
    <div className="mb-4">
      <div className={`mb-2 text-[11px] font-medium ${tone}`}>{title}</div>
      <div className={`space-y-1.5 ${dim ? 'opacity-80' : ''}`}>
        {riders.map(r => <RiderRow key={r.rider} r={r} saving={busyRider === r.rider} onSet={onSet} />)}
      </div>
    </div>
  )
}

function RiderRow({ r, saving, onSet }) {
  const onDelivery = r.board_group === 'on_delivery'
  const assigned = r.board_group === 'assigned'
  const offWithJobs = r.board_group === 'off_duty' && r.assigned_count > 0
  return (
    <div className="rounded-lg border border-slate-200 bg-white px-2.5 py-2">
      <div className="flex items-center gap-2.5">
        <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-slate-800 text-[11px] font-bold text-white">
          {(r.rider_name || '?').slice(0, 1).toUpperCase()}
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex min-w-0 items-center gap-1.5">
            <span className="truncate text-xs font-medium text-slate-800">{r.rider_name}</span>
            {assigned && (
              <Badge className="shrink-0 border-teal-200 bg-teal-50 text-teal-700">
                Assigned · {r.assigned_count}
              </Badge>
            )}
            {onDelivery && (
              <Badge className="shrink-0 border-blue-200 bg-blue-50 text-blue-700">On delivery</Badge>
            )}
          </div>
          <div className="truncate text-[10px] text-slate-400">{r.license_plate || r.vehicle_type || ''}</div>
          {(r.licence?.state === 'expired' || r.licence?.state === 'soon') && <div className="mt-0.5"><ExpiryBadge what="Licence" e={r.licence} /></div>}
        </div>
        {!onDelivery && (
          // Availability, not job state: Assigned/Accepted jobs never block changing it.
          <label className="flex shrink-0 flex-col items-end">
            <span className="text-[9px] font-medium uppercase tracking-wide text-slate-400">Availability</span>
            <select
              aria-label="Availability"
              value={r.availability_status === 'Unavailable' ? '' : (r.availability_status || 'Offline')}
              disabled={saving}
              onChange={e => onSet(r, e.target.value)}
              className={`h-6 rounded border px-1 text-[10px] font-medium disabled:opacity-50 ${availabilityColor(r.availability_status)}`}
            >
              {r.availability_status === 'Unavailable' && <option value="">Unavailable</option>}
              {MANUAL_AVAILABILITY.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          </label>
        )}
      </div>
      <div className="pl-[42px] text-[10px]">
        {onDelivery && (r.holding_jobs || []).map(j => (
          <div key={j.name} className="mt-1 text-blue-700">
            {j.name}: {j.status === 'Partially Delivered'
              ? `returning ${j.returning_qty || 0} undelivered item(s)`
              : `${j.status}${j.status === 'Failed' ? ' · returning goods' : ''}`}
          </div>
        ))}
        {offWithJobs && (
          <div className="mt-1 text-amber-600">
            Still holds {r.assigned_count} assigned job(s); unassign them if they won't deliver.
          </div>
        )}
        {r.availability_mismatch && (
          <div className="mt-1 flex items-center gap-1 text-amber-600" title="The availability record doesn't match the rider's jobs">
            <AlertTriangle size={10} /> Availability is {availabilityLabel(r.availability_status)}
          </div>
        )}
      </div>
      <div className={`mt-1 pl-[42px] text-[10px] ${r.stale ? 'text-orange-600' : 'text-slate-400'}`}>
        {r.last_seen ? `Last seen ${fmtRelative(r.last_seen)}` : 'Never seen'}
      </div>
    </div>
  )
}
