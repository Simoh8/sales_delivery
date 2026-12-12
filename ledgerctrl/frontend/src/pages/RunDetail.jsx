// One Delivery Run: header and progress, summary, stops in order with each
// job's status, the stop map, and the actions the run's state allows.
import { useEffect, useState, useCallback, useMemo } from 'react'
import { useParams, useNavigate, Link } from 'react-router-dom'
import { services } from '../lib/services'
import { useFilters } from '../context/FiltersContext'
import { Badge, Spinner, ErrorState, EmptyState, Modal } from '../components/ui'
import { fmtDate, fmtDateTime, fmtMoney, fmtNum } from '../lib/format'
import { jobStatusColor, runStatusColor } from '../lib/status'
import RunMap from '../components/map/RunMap'
import DeliverySnapshot from '../components/snapshots/DeliverySnapshot'
import { RunSummary, NoAddressBadge, useConfirmedAction, useCandidateFilters, CandidateRow } from '../components/runs'
import { ArrowLeft, Layers, Truck, User } from 'lucide-react'
import { EquipmentList } from './Equipment'

export default function RunDetail() {
  const { name } = useParams()
  const navigate = useNavigate()
  const { refreshTick } = useFilters()
  const [run, setRun] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [msg, setMsg] = useState(null)
  const [busy, setBusy] = useState(false)
  const [snap, setSnap] = useState(null)
  const [dialog, setDialog] = useState(null) // 'cancel' | 'add' | {remove: job}
  const confirm = useConfirmedAction()

  const load = useCallback(() => {
    setLoading(true)
    return services.getRun(name)
      .then(r => { setRun(r.run); setError(null) })
      .catch(setError)
      .finally(() => setLoading(false))
  }, [name])
  useEffect(() => { load() }, [load, refreshTick])

  const done = (text, res) => {
    if (res?.run) setRun(res.run)
    setMsg({ ok: true, text })
  }
  const fail = e => setMsg({ ok: false, text: e.message })

  const dispatch = async () => {
    setBusy(true); setMsg(null)
    try {
      const res = await confirm.run(c => services.dispatchRun(name, c), { title: `Dispatch ${name}?`, label: 'Dispatch anyway' })
      if (res) done(`Dispatched: ${res.run.progress.total} stop(s) assigned to ${res.run.rider_name}.`, res)
    } catch (e) { fail(e) } finally { setBusy(false) }
  }

  if (loading && !run) return <div className="flex h-full items-center justify-center"><Spinner size={24} /></div>
  if (error && !run) return <div className="p-6"><ErrorState error={error} onRetry={load} /></div>
  if (!run) return null

  const can = a => (run.actions || []).includes(a)
  const p = run.progress || {}
  const v = run.vehicle

  return (
    <div className="flex h-full flex-col">
      <div className="shrink-0 border-b border-slate-200 bg-white px-4 py-3">
        <div className="flex flex-wrap items-center gap-2">
          <Link to="/batches" className="text-slate-400 hover:text-slate-700"><ArrowLeft size={16} /></Link>
          <Layers size={16} className="text-slate-500" />
          <h2 className="font-mono text-sm font-bold text-slate-900">{run.batch_id || run.name}</h2>
          <Badge className={runStatusColor(run.status)}>{run.status}</Badge>
          <span className="text-xs text-slate-500">{fmtDate(run.batch_date)}</span>
          <div className="ml-auto flex flex-wrap gap-1.5">
            {can('edit') && <button onClick={() => navigate(`/batches/${encodeURIComponent(name)}/edit`)} className="rounded-md border border-slate-200 px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50">Edit</button>}
            {can('add_stops') && <button onClick={() => setDialog('add')} className="rounded-md border border-slate-200 px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50">Add stops</button>}
            {can('cancel') && <button onClick={() => setDialog('cancel')} className="rounded-md border border-rose-200 px-2.5 py-1.5 text-xs font-medium text-rose-700 hover:bg-rose-50">Cancel run</button>}
            {can('dispatch') && (
              <button onClick={dispatch} disabled={busy} className="rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white disabled:opacity-40">
                {busy ? 'Dispatching…' : 'Dispatch'}
              </button>
            )}
          </div>
        </div>
        <div className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-xs text-slate-600">
          <span className="flex items-center gap-1"><User size={12} className="text-slate-400" />{run.rider_name || <span className="text-amber-700">No rider yet</span>}</span>
          <span className="flex items-center gap-1"><Truck size={12} className="text-slate-400" />
            {v ? <>{v.license_plate || v.vehicle}{v.vehicle_type ? ` · ${v.vehicle_type}` : ''}{v.capacity_kg ? ` · ${fmtNum(v.capacity_kg)} kg` : ' · no capacity set'}{v.status !== 'Available' && v.status !== 'Assigned' ? ` · ${v.status}` : ''}</>
              : <span className="text-amber-700">No vehicle yet</span>}
          </span>
          <span className="font-medium text-slate-800">
            {p.delivered} of {p.total} delivered{p.failed ? ` · ${p.failed} failed` : ''}{p.returned ? ` · ${p.returned} returned` : ''}{p.cancelled ? ` · ${p.cancelled} cancelled` : ''}
          </span>
          {run.dispatch_time && <span>Dispatched {fmtDateTime(run.dispatch_time)}</span>}
          {run.completion_time && <span>Completed {fmtDateTime(run.completion_time)}</span>}
        </div>
        {msg && (
          <div className={`mt-2 rounded-md px-3 py-1.5 text-xs ${msg.ok ? 'bg-emerald-50 text-emerald-700' : 'bg-rose-50 text-rose-700'}`}>{msg.text}</div>
        )}
      </div>

      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-4">
        <RunSummary summary={run.summary} />
        {(run.equipment?.rider?.length > 0 || run.equipment?.vehicle?.length > 0) && (
          <div className="grid grid-cols-1 gap-3 rounded-lg border border-slate-200 bg-white p-3 sm:grid-cols-2">
            <div>
              <div className="mb-1 text-[10px] font-medium uppercase tracking-wide text-slate-400">Equipment with {run.rider_name || 'the rider'}</div>
              <EquipmentList items={run.equipment.rider} empty="None" />
            </div>
            <div>
              <div className="mb-1 text-[10px] font-medium uppercase tracking-wide text-slate-400">Equipment on {run.vehicle?.license_plate || 'the vehicle'}</div>
              <EquipmentList items={run.equipment.vehicle} empty="None" />
            </div>
          </div>
        )}
        <div className="grid grid-cols-1 gap-3 xl:grid-cols-[1fr_420px]">
          <div>
            <div className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500">Stops in order</div>
            {!run.stops.length && <EmptyState title="No stops" />}
            <ol className="space-y-1.5">
              {run.stops.map(s => (
                <li key={s.name} className="flex items-start gap-2 rounded-md border border-slate-200 bg-white px-3 py-2 text-xs hover:border-sky-300">
                  <span className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-slate-900 text-[10px] font-bold text-white">{s.stop_sequence}</span>
                  <button onClick={() => setSnap(s.name)} className="min-w-0 flex-1 text-left">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="font-mono text-[11px] font-semibold text-slate-800">{s.name}</span>
                      <Badge className={jobStatusColor(s.status)}>{s.status}</Badge>
                      {s.no_address && <NoAddressBadge />}
                      {s.delivery_note && <span className="text-[10px] text-slate-400">DN <span className="font-mono">{s.delivery_note}</span></span>}
                    </div>
                    <div className="mt-0.5 text-slate-700">{s.customer_name || s.customer}</div>
                    <div className="text-[11px] text-slate-500">{s.address_display || (s.no_address ? '' : s.customer_address)}</div>
                    {s.cod_expected ? <div className="text-[11px] font-medium text-slate-700">Collect {fmtMoney(s.cod_expected)}</div> : null}
                  </button>
                  {can('remove_stop') && s.can_remove && (
                    <button onClick={() => setDialog({ remove: s.name })} className="shrink-0 rounded border border-slate-200 px-2 py-1 text-[11px] text-slate-600 hover:bg-slate-50">Remove</button>
                  )}
                </li>
              ))}
            </ol>
          </div>
          <RunMap stops={run.stops} height="h-80" />
        </div>
        {run.notes && <div className="whitespace-pre-line rounded-md bg-slate-50 px-3 py-2 text-[11px] text-slate-500">{run.notes}</div>}
      </div>

      {dialog === 'cancel' && (
        <ReasonDialog title={`Cancel ${name}`} label="Cancel run" danger required
          hint="Assigned and accepted stops go back to Pending Dispatch and leave the run; the vehicle is freed."
          onClose={() => setDialog(null)}
          onSubmit={async reason => { const res = await services.cancelRun(name, reason); done('Run cancelled.', res); setDialog(null) }} />
      )}
      {dialog?.remove && (
        <ReasonDialog title={`Remove ${dialog.remove} from the run`} label="Remove"
          hint={run.status === 'Draft' ? 'The delivery goes back to the unassigned list.' : 'The delivery is unassigned (back to Pending Dispatch) and leaves the run.'}
          onClose={() => setDialog(null)}
          onSubmit={async reason => { const res = await services.removeJobFromRun(name, dialog.remove, reason); done(`${dialog.remove} removed.`, res); setDialog(null) }} />
      )}
      {dialog === 'add' && (
        <AddStopsDialog run={run} confirm={confirm} onClose={() => setDialog(null)}
          onDone={(res) => { done(`Added ${res.added.length} stop(s).`, res); setDialog(null) }} />
      )}
      {confirm.dialog}
      {snap && <DeliverySnapshot open jobName={snap} onClose={() => { setSnap(null); load() }} />}
    </div>
  )
}

function ReasonDialog({ title, label, hint, required, danger, onClose, onSubmit }) {
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  return (
    <Modal open onClose={onClose} title={title} width="max-w-md">
      <div className="space-y-3 p-5">
        {hint && <p className="text-xs text-slate-600">{hint}</p>}
        <textarea value={reason} onChange={e => setReason(e.target.value)} rows={3}
          placeholder={required ? 'Reason (required)' : 'Reason (optional)'}
          className="w-full rounded-md border border-slate-200 px-2 py-1.5 text-sm" />
        {err && <div className="rounded-md bg-rose-50 px-3 py-2 text-xs text-rose-700">{err}</div>}
        <div className="flex justify-end gap-2">
          <button onClick={onClose} className="rounded-md border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-600">Back</button>
          <button disabled={busy || (required && !reason.trim())}
            onClick={async () => { setBusy(true); setErr(null); try { await onSubmit(reason.trim()) } catch (e) { setErr(e.message) } finally { setBusy(false) } }}
            className={`rounded-md px-3 py-1.5 text-xs font-medium text-white disabled:opacity-40 ${danger ? 'bg-rose-600' : 'bg-slate-900'}`}>
            {busy ? 'Working…' : label}
          </button>
        </div>
      </div>
    </Modal>
  )
}

// Add Pending Dispatch jobs to a dispatched run: they're assigned straight
// away after the dispatch checks (capacity, rider, vehicle, warnings).
function AddStopsDialog({ run, confirm, onClose, onDone }) {
  const [jobs, setJobs] = useState(null)
  const [picked, setPicked] = useState({})
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  useEffect(() => { services.runCandidates().then(r => setJobs(r.jobs || [])).catch(e => setErr(e.message)) }, [])
  const { filtered, controls } = useCandidateFilters(jobs || [])
  const names = useMemo(() => Object.keys(picked).filter(k => picked[k]), [picked])
  const add = async () => {
    setBusy(true); setErr(null)
    try {
      const res = await confirm.run(c => services.addJobsToRun(run.name, names, c), { title: 'Add these stops?', label: 'Add anyway' })
      if (res) onDone(res)
    } catch (e) { setErr(e.message) } finally { setBusy(false) }
  }
  return (
    <Modal open onClose={onClose} title={`Add stops to ${run.name}`} width="max-w-lg">
      <div className="space-y-2 p-4">
        {run.status !== 'Draft' && <p className="text-xs text-slate-600">They're assigned to {run.rider_name} straight away, after the capacity and availability checks.</p>}
        {controls}
        <div className="max-h-80 space-y-1.5 overflow-y-auto">
          {jobs === null ? <Spinner /> : filtered.length === 0 ? <EmptyState title="Nothing to add" /> :
            filtered.map(j => <CandidateRow key={j.name} j={j} checked={picked[j.name]} onToggle={() => setPicked(p => ({ ...p, [j.name]: !p[j.name] }))} />)}
        </div>
        {err && <div className="rounded-md bg-rose-50 px-3 py-2 text-xs text-rose-700">{err}</div>}
        <div className="flex justify-end gap-2">
          <button onClick={onClose} className="rounded-md border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-600">Back</button>
          <button onClick={add} disabled={busy || !names.length} className="rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white disabled:opacity-40">
            {busy ? 'Adding…' : `Add ${names.length || ''}`}
          </button>
        </div>
      </div>
    </Modal>
  )
}
