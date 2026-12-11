import { useEffect, useState } from 'react'
import L from 'leaflet'
import { useRef } from 'react'
import { Modal, Badge, Spinner, EmptyState, SectionTitle, Field } from '../ui'
import { services } from '../../lib/services'
import PrivateImage from '../PrivateImage'
import { validPoints, applyDefaultView } from '../../lib/geo'
import { useAuth } from '../../context/AuthContext'
import {
  fmtDate, fmtDateTime, fmtTime, fmtRelative, fmtMoney, fmtNum, fmtDuration,
} from '../../lib/format'
import { jobStatusColor, slaColor, priorityColor } from '../../lib/status'
import { sortRiderOptions, riderOptionLabel } from '../../lib/riders'
import { Package, MapPin, User, Truck, Route as RouteIcon, Camera, FileCheck } from 'lucide-react'
import { Link } from 'react-router-dom'

export default function DeliverySnapshot({ open, jobName, onClose }) {
  const { hasRole } = useAuth()
  const [snap, setSnap] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)
  const [route, setRoute] = useState(null)
  const [showRoute, setShowRoute] = useState(false)
  const [reassignOpen, setReassignOpen] = useState(false)
  const [overrideOpen, setOverrideOpen] = useState(false)
  const [action, setAction] = useState(null) // key of JOB_ACTIONS
  const [ackBusy, setAckBusy] = useState(false)
  const [ackMsg, setAckMsg] = useState(null)
  const [reloadKey, setReloadKey] = useState(0)

  // Reassign only before the rider leaves with the goods.
  const canReassign = ['Assigned', 'Accepted'].includes(snap?.job?.status)
  // Server also checks: dispatcher, supervisor or manager roles only.
  const canOverride = hasRole('Delivery Manager', 'Delivery Dispatcher', 'Delivery Supervisor', 'System Manager')
  // Dispatcher actions the job's status allows (the server checks the same).
  const actions = canOverride ? Object.keys(JOB_ACTIONS).filter(k => JOB_ACTIONS[k].from.includes(snap?.job?.status)) : []

  useEffect(() => {
    if (!open || !jobName) return
    setLoading(true); setError(null); setSnap(null); setRoute(null); setShowRoute(false)
    services.deliverySnapshot(jobName)
      .then(setSnap)
      .catch(e => setError(e))
      .finally(() => setLoading(false))
  }, [open, jobName])

  // Quiet refresh after an action (keeps the panel on screen).
  useEffect(() => {
    if (!open || !jobName || !reloadKey) return
    services.deliverySnapshot(jobName).then(setSnap).catch(() => {})
  }, [reloadKey, open, jobName])

  const loadRoute = () => {
    if (route) { setShowRoute(s => !s); return }
    services.deliveryRoute(jobName).then(r => { setRoute(r); setShowRoute(true) }).catch(() => {})
  }

  const j = snap?.job
  // Delivered quantities exist once proof of delivery was taken.
  const hasQty = (snap?.items || []).some(it => it.delivered_qty || it.undelivered_qty)
  const returnPending = j?.status === 'Partially Delivered' && j?.return_status === 'Pending'
  const [returning, setReturning] = useState(false)
  const [returnMsg, setReturnMsg] = useState(null)
  const markReturned = async () => {
    setReturning(true); setReturnMsg(null)
    try {
      await services.markItemsReturned(jobName)
      setReloadKey(k => k + 1)
    } catch (e) { setReturnMsg(e.message) } finally { setReturning(false) }
  }

  return (
    <Modal open={open} onClose={onClose} title={null} width="max-w-4xl">
      {loading && !snap ? (
        <div className="flex h-64 items-center justify-center"><Spinner size={22} /></div>
      ) : error ? (
        <div className="p-8 text-center text-sm text-rose-600">{error.message}</div>
      ) : snap && j ? (
        <div className="min-h-0">
          {/* header */}
          <div className="border-b border-slate-200 bg-slate-50/60 px-5 py-4">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <div className="flex items-center gap-2">
                  <Package size={18} className="text-slate-500" />
                  <h2 className="font-mono text-base font-bold text-slate-900">{j.name}</h2>
                  <Badge className={jobStatusColor(j.status)}>{j.status}</Badge>
                  {j.priority && j.priority !== 'Normal' && <span className={`text-xs font-semibold ${priorityColor(j.priority)}`}>{j.priority}</span>}
                  {j.sla_status && <Badge className="border-slate-200 bg-white">SLA: <span className={slaColor(j.sla_status)}>{j.sla_status}</span></Badge>}
                </div>
                <div className="mt-1 text-sm text-slate-600">{j.customer_name || j.customer}</div>
                <div className="mt-0.5 text-xs text-slate-400">
                  {snap.rider_name && <>Rider: {snap.rider_name} · </>}
                  {snap.vehicle_plate && <>Vehicle: {snap.vehicle_plate} · </>}
                  Zone: {snap.zone_name || j.delivery_zone || '—'}
                </div>
              </div>
              <div className="flex flex-wrap justify-end gap-1.5">
                <button onClick={loadRoute} className="flex items-center gap-1 rounded-md border border-slate-200 px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50">
                  <RouteIcon size={12} /> {showRoute ? 'Hide route' : 'View route'}
                </button>
                {canOverride && snap?.delivery_code?.can_override && (
                  <button onClick={() => setOverrideOpen(true)} className="rounded-md border border-amber-300 bg-amber-50 px-2.5 py-1.5 text-xs font-medium text-amber-800 hover:bg-amber-100">
                    Allow without code
                  </button>
                )}
                {canOverride && canReassign && (
                  <button onClick={() => setReassignOpen(true)} className="rounded-md bg-slate-900 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-slate-700">Reassign</button>
                )}
                {actions.map(k => (
                  <button key={k} onClick={() => setAction(k)} className={JOB_ACTIONS[k].button}>{JOB_ACTIONS[k].label}</button>
                ))}
              </div>
            </div>

            {/* timeline strip */}
            <div className="mt-3 flex flex-wrap gap-x-5 gap-y-1 text-[11px] text-slate-500">
              <span>Scheduled: {fmtDate(j.scheduled_date)} {fmtTime(j.scheduled_time)}</span>
              <span>Assigned: {fmtDateTime(j.dispatched_at)}</span>
              <span>Accepted: {fmtDateTime(j.accepted_at)}</span>
              <span>Out for delivery: {fmtDateTime(j.en_route_at)}</span>
              <span>Arrived: {fmtDateTime(j.arrived_at)}</span>
              <span>Delivered: {fmtDateTime(j.completed_at || j.actual_delivery_time)}</span>
              {j.failed_at && <span>Failed: {fmtDateTime(j.failed_at)}</span>}
              {j.returned_at && <span>Returned: {fmtDateTime(j.returned_at)}</span>}
              {j.cancelled_at && <span>Cancelled: {fmtDateTime(j.cancelled_at)}</span>}
              {(j.delay_minutes || 0) > 0 && <span className="font-medium text-rose-600">{j.delay_minutes}m delayed</span>}
            </div>
            <DeliveryCodeLine code={snap.delivery_code} status={j.status} />
            {j.dn_cancelled ? (
              <div className={`mt-2 flex items-center justify-between gap-2 rounded-md border px-3 py-1.5 text-[11px] ${j.dn_cancel_acknowledged_at ? 'border-slate-200 bg-slate-50 text-slate-600' : 'border-rose-200 bg-rose-50 text-rose-700'}`}>
                <span>
                  Delivery Note {j.delivery_note} was cancelled {fmtDateTime(j.dn_cancelled_at)} while this delivery was already under way.
                  {j.dn_cancel_acknowledged_at
                    ? ` Acknowledged by ${j.dn_cancel_acknowledged_by} ${fmtDateTime(j.dn_cancel_acknowledged_at)}.`
                    : ' Decide whether to complete it or bring the goods back.'}
                  {ackMsg && <span className="ml-1 font-medium">{ackMsg}</span>}
                </span>
                {!j.dn_cancel_acknowledged_at && canOverride && (
                  <button disabled={ackBusy}
                    onClick={async () => {
                      setAckBusy(true); setAckMsg(null)
                      try { await services.acknowledgeDnCancelled(jobName); setReloadKey(k => k + 1) } catch (e) { setAckMsg(e.message) } finally { setAckBusy(false) }
                    }}
                    className="shrink-0 rounded-md bg-rose-600 px-2.5 py-1 text-[11px] font-medium text-white disabled:opacity-50">
                    {ackBusy ? 'Saving…' : 'Acknowledge'}
                  </button>
                )}
              </div>
            ) : null}
          </div>

          <div className="max-h-[65vh] overflow-y-auto p-5">
            {showRoute && route && <RouteMap route={route} />}

            <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
              {/* left: details */}
              <div className="space-y-5">
                <div>
                  <SectionTitle>Delivery details</SectionTitle>
                  <div className="grid grid-cols-2 gap-x-4 gap-y-2 rounded-lg border border-slate-200 p-4">
                    <Field label="Customer"><span className="flex items-center gap-1"><User size={11} className="text-slate-400" />{j.customer_name || j.customer}</span></Field>
                    <Field label="Type">{j.delivery_type || '—'}</Field>
                    <Field label="Run">{j.delivery_batch ? <Link to={`/batches/${encodeURIComponent(j.delivery_batch)}`} onClick={onClose} className="font-mono text-xs text-sky-700 hover:underline">{j.delivery_batch}</Link> : '—'}</Field>
                    <Field label="Attempts">{j.number_of_attempts ?? 0}</Field>
                    <Field label="Distance">{j.actual_distance != null ? `${fmtNum(j.actual_distance, 1)} km` : j.estimated_distance != null ? `est. ${fmtNum(j.estimated_distance, 1)} km` : '—'}</Field>
                    <Field label="Duration">{j.actual_duration != null ? fmtDuration(j.actual_duration) : '—'}</Field>
                    <Field label="Delivery fee">{j.customer_delivery_charge ? fmtMoney(j.customer_delivery_charge) : '—'}</Field>
                    <Field label="Payment">{j.payment_status || '—'}</Field>
                  </div>
                </div>

                <div>
                  <SectionTitle>Addresses</SectionTitle>
                  <div className="space-y-2">
                    <div className="flex gap-2 rounded-lg border border-slate-200 p-3 text-sm">
                      <MapPin size={15} className="mt-0.5 shrink-0 text-sky-500" />
                      <div>
                        <div className="text-[11px] font-medium uppercase text-slate-400">Destination</div>
                        <div className="text-slate-700">{j.customer_address || '—'}</div>
                        {j.special_instructions && <div className="mt-1 text-xs text-amber-700">⚠ {j.special_instructions}</div>}
                      </div>
                    </div>
                  </div>
                </div>

                <div>
                  <SectionTitle>Items ({snap.items?.length || 0})</SectionTitle>
                  {(snap.items || []).length === 0 ? <EmptyState title="No items" /> : (
                    <div className="overflow-hidden rounded-lg border border-slate-200">
                      <table className="w-full text-xs">
                        <thead><tr className="bg-slate-50 text-left text-[10px] uppercase text-slate-500">
                          <th className="px-3 py-1.5">Item</th><th className="px-3 py-1.5">Qty</th>
                          {hasQty && <><th className="px-3 py-1.5">Delivered</th><th className="px-3 py-1.5">Not delivered</th></>}
                          <th className="px-3 py-1.5">Rate</th><th className="px-3 py-1.5">Amount</th>
                        </tr></thead>
                        <tbody>
                          {snap.items.map((it, i) => (
                            <tr key={i} className="border-t border-slate-100">
                              <td className="px-3 py-1.5">{it.item_name || it.item_code}</td>
                              <td className="px-3 py-1.5">{it.qty} {it.uom}</td>
                              {hasQty && <>
                                <td className="px-3 py-1.5 text-emerald-700">{it.delivered_qty ?? '—'}</td>
                                <td className={`px-3 py-1.5 ${it.undelivered_qty > 0 ? 'font-medium text-amber-700' : 'text-slate-400'}`}>{it.undelivered_qty ?? '—'}</td>
                              </>}
                              <td className="px-3 py-1.5">{fmtMoney(it.rate)}</td>
                              <td className="px-3 py-1.5">{fmtMoney(it.amount)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              </div>

              {/* right: timeline + attempts + POD */}
              <div className="space-y-5">
                <div>
                  <SectionTitle>Event timeline</SectionTitle>
                  <div className="relative ml-2 space-y-2.5 border-l border-slate-200 pl-5">
                    {(snap.events || []).length === 0 && <EmptyState title="No events" />}
                    {(snap.events || []).map(e => (
                      <div key={e.name} className="timeline-dot relative">
                        <div className="text-xs font-medium text-slate-800">{e.event_type}</div>
                        <div className="text-[11px] text-slate-500">
                          {e.old_status && e.new_status ? `${e.old_status} → ` : ''}{e.new_status || e.reason || e.notes || ''}
                        </div>
                        <div className="text-[10px] text-slate-400">{fmtDateTime(e.timestamp)}</div>
                      </div>
                    ))}
                  </div>
                </div>

                {(snap.attempts || []).length > 0 && (
                  <div>
                    <SectionTitle>Attempts</SectionTitle>
                    <div className="space-y-1.5">
                      {snap.attempts.map(a => (
                        <div key={a.name} className="flex items-center justify-between rounded-lg border border-slate-200 px-3 py-2 text-xs">
                          <div>
                            <span className="font-medium">#{a.attempt_number}</span>
                            <span className="ml-2 text-slate-500">{fmtDateTime(a.completion_time || a.arrival_time)}</span>
                            {a.failure_reason && <div className="text-rose-600">{a.failure_reason}</div>}
                          </div>
                          <Badge className={a.attempt_status === 'Successful' ? 'border-emerald-200 bg-emerald-50 text-emerald-700' : 'border-rose-200 bg-rose-50 text-rose-700'}>{a.attempt_status}</Badge>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {(j.return_status || (snap.proofs_of_delivery || []).length > 0) && j.status === 'Partially Delivered' && (
                  <div className={`rounded-lg border p-3 text-xs ${returnPending ? 'border-amber-200 bg-amber-50 text-amber-800' : 'border-emerald-200 bg-emerald-50 text-emerald-800'}`}>
                    {returnPending ? (
                      <div className="flex items-center justify-between gap-2">
                        <span>Undelivered items are still with the rider (return pending).</span>
                        {canOverride && (
                          <button onClick={markReturned} disabled={returning}
                            className="shrink-0 rounded-md bg-amber-600 px-2.5 py-1 text-[11px] font-medium text-white disabled:opacity-50">
                            {returning ? 'Saving…' : 'Mark items returned'}
                          </button>
                        )}
                      </div>
                    ) : (
                      <span>Undelivered items returned {fmtDateTime(j.items_returned_at)}{j.items_returned_by ? ` · confirmed by ${j.items_returned_by}` : ''}</span>
                    )}
                    {returnMsg && <div className="mt-1 text-rose-700">{returnMsg}</div>}
                  </div>
                )}

                {(snap.proofs_of_delivery || []).length > 0 && (
                  <div>
                    <SectionTitle right={<FileCheck size={13} className="text-emerald-500" />}>Proof of delivery</SectionTitle>
                    {snap.proofs_of_delivery.map(p => (
                      <div key={p.name} className="mb-2 rounded-lg border border-slate-200 p-3 text-xs">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-medium">{p.name}</span>
                          <div className="flex gap-1">
                            {p.outcome && <Badge className={jobStatusColor(p.outcome)}>{p.outcome}</Badge>}
                            <Badge className={p.verification_method === 'OTP' ? 'border-emerald-200 bg-emerald-50 text-emerald-700'
                              : p.verification_method === 'Dispatcher override' ? 'border-amber-200 bg-amber-50 text-amber-700'
                              : 'border-slate-200 bg-slate-50 text-slate-600'}>
                              {p.verification_method === 'OTP' ? 'Code verified' : p.verification_method || 'Not verified'}
                            </Badge>
                          </div>
                        </div>
                        <div className="mt-1 text-slate-600">
                          Received by <span className="font-medium">{p.recipient_name || p.received_by || '—'}</span>
                          {p.recipient_phone ? ` (${p.recipient_phone})` : ''} · {fmtDateTime(p.delivery_timestamp)}
                        </div>
                        {p.verification_method === 'Dispatcher override' && (
                          <div className="mt-1 text-amber-700">Allowed without a code by {p.override_by}: {p.override_reason}</div>
                        )}
                        {p.notes && <div className="mt-1 text-slate-500">Notes: {p.notes}</div>}
                        {((p.photos || []).length > 0 || p.customer_signature) && (
                          <div className="mt-2 flex flex-wrap items-end gap-2">
                            {(p.photos || []).map((url, i) => (
                              <PrivateImage key={url} url={url} alt={`Photo ${i + 1}`} title={`${p.name} · photo ${i + 1}`}
                                className="h-20 w-20 rounded border border-slate-200 object-cover" />
                            ))}
                            {p.customer_signature && (
                              <div>
                                <div className="mb-0.5 text-[10px] uppercase text-slate-400">Signature</div>
                                <PrivateImage url={p.customer_signature} alt="Signature" title={`${p.name} · signature`}
                                  className="h-20 rounded border border-slate-200 bg-white object-contain" />
                              </div>
                            )}
                          </div>
                        )}
                        {(p.items || []).some(it => it.undelivered_qty > 0) && (
                          <table className="mt-2 w-full text-[11px]">
                            <thead><tr className="text-left text-[10px] uppercase text-slate-400">
                              <th className="py-1">Item</th><th className="py-1">Ordered</th><th className="py-1">Delivered</th><th className="py-1">Not delivered</th>
                            </tr></thead>
                            <tbody>
                              {p.items.map(it => (
                                <tr key={it.job_item} className="border-t border-slate-100">
                                  <td className="py-1">{it.item_name || it.item_code}</td>
                                  <td className="py-1">{it.qty} {it.uom}</td>
                                  <td className="py-1 text-emerald-700">{it.delivered_qty}</td>
                                  <td className={`py-1 ${it.undelivered_qty > 0 ? 'font-medium text-amber-700' : 'text-slate-400'}`}>{it.undelivered_qty}</td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        )}
                      </div>
                    ))}
                  </div>
                )}

                {(snap.stops || []).length > 0 && (
                  <div>
                    <SectionTitle>Stops</SectionTitle>
                    <div className="space-y-1.5">
                      {snap.stops.map(s => (
                        <div key={s.name} className="flex items-center justify-between rounded-lg border border-slate-200 px-3 py-2 text-xs">
                          <div>
                            <span className="font-medium">#{s.stop_sequence}</span> {s.stop_type}
                            <span className="ml-2 text-slate-500">{s.customer}</span>
                          </div>
                          <Badge className={s.stop_status === 'Completed' ? 'border-emerald-200 bg-emerald-50 text-emerald-700' : 'border-slate-200 bg-slate-50 text-slate-600'}>{s.stop_status}</Badge>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            </div>
          </div>
        </div>
      ) : null}

      {reassignOpen && jobName && (
        <ReassignDialog job={snap?.job} onClose={() => setReassignOpen(false)}
          onDone={() => { setReassignOpen(false); setReloadKey(k => k + 1) }} />
      )}
      {action && (
        <JobActionDialog kind={action} job={j} onClose={() => setAction(null)}
          onDone={() => { setAction(null); setReloadKey(k => k + 1) }} />
      )}
      {overrideOpen && (
        <OverrideDialog jobName={jobName} onClose={() => setOverrideOpen(false)}
          onDone={() => { setOverrideOpen(false); setReloadKey(k => k + 1) }} />
      )}
    </Modal>
  )
}

function RouteMap({ route }) {
  const ref = useRef(null)
  const mapRef = useRef(null)
  useEffect(() => {
    if (!ref.current || mapRef.current) return
    const pts = validPoints((route.points || []).map(p => [p.latitude, p.longitude]))
    const map = L.map(ref.current, { zoomControl: true, attributionControl: false })
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 19 }).addTo(map)
    mapRef.current = map
    if (pts.length > 1) {
      L.polyline(pts, { color: '#0ea5e9', weight: 4, opacity: 0.8 }).addTo(map)
      pts.forEach((p, i) => {
        if (i === 0 || i === pts.length - 1) {
          L.circleMarker(p, { radius: 6, color: '#fff', weight: 2, fillColor: i === 0 ? '#10b981' : '#f43f5e', fillOpacity: 1 }).addTo(map)
        }
      })
    }
    applyDefaultView(map, pts, { pad: 0.2 })
    setTimeout(() => map.invalidateSize(), 50)
    return () => { map.remove(); mapRef.current = null }
  }, [route])
  return (
    <div className="mb-4">
      <div ref={ref} className="h-56 w-full rounded-lg border border-slate-200" />
      <div className="mt-1 text-[11px] text-slate-400">
        Actual GPS trail · {route.points?.length || 0} points{route.rider_position ? ' · rider live position available' : ''}
      </div>
    </div>
  )
}

// Dispatcher lifecycle actions (command_center_api). `from`: statuses the
// lifecycle allows them from (lifecycle.TRANSITIONS).
const JOB_ACTIONS = {
  unassign: {
    label: 'Unassign', from: ['Assigned', 'Accepted'], required: false,
    hint: 'The delivery goes back to Pending Dispatch and the rider is released. If it is on a run, it leaves the run.',
    call: (job, reason) => services.unassignDelivery(job, reason),
    button: 'rounded-md border border-slate-200 px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50',
  },
  cancel: {
    label: 'Cancel delivery', from: ['Pending Dispatch', 'Assigned', 'Accepted'], required: true,
    hint: "The delivery won't be made. Possible only before the rider leaves with the goods.",
    call: (job, reason) => services.cancelDelivery(job, reason),
    button: 'rounded-md border border-rose-200 px-2.5 py-1.5 text-xs font-medium text-rose-700 hover:bg-rose-50',
  },
  redispatch: {
    label: 'Re-dispatch', from: ['Failed'], required: false,
    hint: 'Back to Pending Dispatch for another attempt; assign it again from the Dispatch Board. If it is on a run, it leaves the run.',
    call: (job, reason) => services.redispatchDelivery(job, reason),
    button: 'rounded-md border border-sky-200 px-2.5 py-1.5 text-xs font-medium text-sky-700 hover:bg-sky-50',
  },
  returned: {
    label: 'Mark returned', from: ['Failed'], required: false,
    hint: 'The goods are back at the store. This ends the delivery (Returned).',
    call: (job, notes) => services.markReturned(job, notes),
    button: 'rounded-md border border-amber-200 px-2.5 py-1.5 text-xs font-medium text-amber-800 hover:bg-amber-50',
  },
}

function JobActionDialog({ kind, job, onClose, onDone }) {
  const a = JOB_ACTIONS[kind]
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)
  const submit = async () => {
    setBusy(true); setMsg(null)
    try { await a.call(job.name, reason.trim() || undefined); onDone() } catch (e) { setMsg(e.message) } finally { setBusy(false) }
  }
  return (
    <Modal open onClose={onClose} title={`${a.label}: ${job.name}`} width="max-w-md">
      <div className="space-y-3 p-5">
        <p className="text-xs text-slate-600">{a.hint}</p>
        <textarea value={reason} onChange={e => setReason(e.target.value)} rows={3}
          placeholder={kind === 'returned' ? 'Notes (optional)' : a.required ? 'Reason (required)' : 'Reason (optional)'}
          className="w-full rounded-md border border-slate-200 px-2 py-1.5 text-sm" />
        {msg && <div className="rounded-md bg-rose-50 px-3 py-2 text-xs text-rose-700">{msg}</div>}
        <div className="flex justify-end gap-2">
          <button onClick={onClose} className="rounded-md border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-600">Back</button>
          <button onClick={submit} disabled={busy || (a.required && !reason.trim())}
            className="rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white disabled:opacity-40">
            {busy ? 'Saving…' : a.label}
          </button>
        </div>
      </div>
    </Modal>
  )
}

function ReassignDialog({ job, onClose, onDone }) {
  const jobName = job?.name
  const [riders, setRiders] = useState(null)
  const [selected, setSelected] = useState('')
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)

  useEffect(() => {
    services.availableRiders().then(r => setRiders(r.riders || [])).catch(() => setRiders([]))
  }, [])

  // One server call: unassign + assign in a single transaction. If the new
  // rider is refused, the job stays with its current rider.
  const doReassign = async () => {
    setBusy(true); setMsg(null)
    try {
      await services.reassignDelivery(jobName, selected, reason.trim() || undefined)
      const name = (riders || []).find(r => r.rider === selected)?.rider_name || selected
      setMsg({ ok: true, text: `Reassigned to ${name}` })
      setTimeout(onDone, 800)
    } catch (e) {
      setMsg({ ok: false, text: `${e.message} The delivery stays with its current rider.` })
    } finally { setBusy(false) }
  }

  const options = sortRiderOptions(riders, { delivery_batch: job?.delivery_batch, rider_profile: job?.rider_profile })

  return (
    <Modal open onClose={onClose} title={`Reassign ${jobName}`} width="max-w-md">
      <div className="space-y-3 p-5">
        <select value={selected} onChange={e => setSelected(e.target.value)} className="h-9 w-full rounded-md border border-slate-200 px-2 text-sm">
          <option value="">Select rider…</option>
          {options.map(({ r, opt }) => (
            <option key={r.rider} value={r.rider} disabled={opt.disabled}>
              {riderOptionLabel(r, opt, r.license_plate ? ` · ${r.license_plate}` : '')}
            </option>
          ))}
        </select>
        <input
          value={reason} onChange={e => setReason(e.target.value)}
          placeholder="Reason (optional)"
          className="h-9 w-full rounded-md border border-slate-200 px-2 text-sm"
        />
        {msg && <div className={`rounded-md px-3 py-2 text-xs ${msg.ok ? 'bg-emerald-50 text-emerald-700' : 'bg-rose-50 text-rose-700'}`}>{msg.text}</div>}
        <div className="flex justify-end gap-2">
          <button onClick={onClose} className="rounded-md border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-600">Cancel</button>
          <button onClick={doReassign} disabled={!selected || busy} className="rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white disabled:opacity-40">
            {busy ? 'Reassigning…' : 'Reassign'}
          </button>
        </div>
      </div>
    </Modal>
  )
}

// Delivery-code status (never the code itself).
function DeliveryCodeLine({ code, status }) {
  if (!code || (status !== 'Arrived' && !code.last_code && !code.override)) return null
  const last = code.last_code
  return (
    <div className="mt-2 rounded-md bg-slate-50 px-3 py-1.5 text-[11px] text-slate-600">
      <span className="font-medium text-slate-700">Delivery code: </span>
      {code.override ? (
        <span className="text-amber-700">completion without a code allowed by {code.override.by}: {code.override.reason}</span>
      ) : last ? (
        <span>
          sent to {last.sent_to} {fmtDateTime(last.sent_at)} · {last.status}
          {last.attempts > 0 && ` · ${last.attempts} wrong attempt(s)`}
          {` · ${code.sends} of 5 sends`}
        </span>
      ) : (
        <span>{code.otp_required ? 'not sent yet (required)' : 'not required'}</span>
      )}
    </div>
  )
}

function OverrideDialog({ jobName, onClose, onDone }) {
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)
  const submit = async () => {
    setBusy(true); setMsg(null)
    try {
      await services.allowWithoutCode(jobName, reason.trim())
      onDone()
    } catch (e) {
      setMsg(e.message)
    } finally { setBusy(false) }
  }
  return (
    <Modal open onClose={onClose} title={`Allow ${jobName} without a code`} width="max-w-md">
      <div className="space-y-3 p-5">
        <p className="text-xs text-slate-600">
          The rider can complete this delivery without the customer's code, for this arrival only.
          Your name and the reason are recorded on the proof of delivery.
        </p>
        <textarea
          value={reason} onChange={e => setReason(e.target.value)} rows={3}
          placeholder="Reason (e.g. customer has no phone, SMS not arriving)"
          className="w-full rounded-md border border-slate-200 px-2 py-1.5 text-sm"
        />
        {msg && <div className="rounded-md bg-rose-50 px-3 py-2 text-xs text-rose-700">{msg}</div>}
        <div className="flex justify-end gap-2">
          <button onClick={onClose} className="rounded-md border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-600">Cancel</button>
          <button onClick={submit} disabled={!reason.trim() || busy} className="rounded-md bg-amber-600 px-3 py-1.5 text-xs font-medium text-white disabled:opacity-40">
            {busy ? 'Saving…' : 'Allow without code'}
          </button>
        </div>
      </div>
    </Modal>
  )
}
