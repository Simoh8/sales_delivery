import { useEffect, useState, useCallback, useRef } from 'react'
import { useNavigate } from 'react-router-dom'
import { services } from '../lib/services'
import { useFilters, useSyncReporter } from '../context/FiltersContext'
import LiveMap from '../components/map/LiveMap'
import RiderSnapshot from '../components/snapshots/RiderSnapshot'
import DeliverySnapshot from '../components/snapshots/DeliverySnapshot'
import VehicleSnapshot from '../components/snapshots/VehicleSnapshot'
import { KpiCard, Spinner, ErrorState } from '../components/ui'
import { fmtRelative, fmtDateTime } from '../lib/format'

const POLL_MS = 20000

export default function CommandCenter() {
  const { from, to, company, branch, refreshTick } = useFilters()
  const { markSynced, markSyncFailed } = useSyncReporter()
  const [summary, setSummary] = useState(null) // dashboard metrics (get_dashboard_metrics)
  const navigate = useNavigate()
  const [live, setLive] = useState(null)
  const [deliveries, setDeliveries] = useState([])
  const [zones, setZones] = useState([])
  const [error, setError] = useState(null)
  const [loading, setLoading] = useState(true)
  const [lastSync, setLastSync] = useState(null)
  const [selectedRider, setSelectedRider] = useState(null)
  const [selectedDelivery, setSelectedDelivery] = useState(null)
  const [selectedVehicle, setSelectedVehicle] = useState(null)
  const timer = useRef(null)

  const load = useCallback(async (initial = false) => {
    try {
      const [s, l, d] = await Promise.all([
        services.dashboardMetrics(company),
        services.liveRiders(),
        services.activeDeliveries(),
      ])
      setSummary(s)
      setLive(l)
      setDeliveries(d.deliveries || [])
      setError(null)
      setLastSync(new Date())
      markSynced()
      if (initial) setLoading(false)
    } catch (e) {
      setError(e)
      markSyncFailed(e)
      if (initial) setLoading(false)
    }
  }, [from, to, company, branch, markSynced, markSyncFailed])

  useEffect(() => {
    setLoading(true)
    load(true)
  }, [load, refreshTick])

  // polling for live ops data (summary refreshes less often)
  useEffect(() => {
    const poll = async () => {
      try {
        const [l, d] = await Promise.all([services.liveRiders(), services.activeDeliveries()])
        setLive(l); setDeliveries(d.deliveries || []); setLastSync(new Date())
        markSynced()
      } catch (e) { markSyncFailed(e) /* keep the last data; header shows the failure */ }
    }
    timer.current = setInterval(poll, POLL_MS)
    return () => clearInterval(timer.current)
  }, [markSynced, markSyncFailed])

  useEffect(() => {
    services.listDoctype({
      doctype: 'Delivery Zone',
      filters: { status: 'Active' },
      fields: 'name,zone_name,latitude,longitude,radius',
      limit: 200,
    }).then(r => setZones(r.data || [])).catch(() => {})
  }, [])

  const m = summary?.metrics || {}
  const made = m.deliveries_made || {}
  const pct = v => (v == null ? '—' : `${v}%`)

  const riderByName = (name) => (live?.riders || []).find(r => r.rider === name)

  if (loading && !summary) {
    return <div className="flex h-full items-center justify-center"><Spinner size={24} /></div>
  }
  if (error && !summary) {
    return <div className="flex h-full items-center justify-center"><ErrorState error={error} onRetry={() => load(true)} /></div>
  }

  return (
    <div className="flex h-full flex-col">
      {/* KPI strip: today's operations (PRD section 6) */}
      <div className="shrink-0 border-b border-slate-200 bg-white px-4 py-2.5">
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-5 xl:grid-cols-9">
          <KpiCard label="Deliveries today" value={m.deliveries_today ?? '—'} hint="scheduled for today" />
          <KpiCard
            label="Pending dispatch" value={m.pending_dispatch ?? '—'}
            hint={m.pending_in_draft_runs ? `needs a rider · in draft runs: ${m.pending_in_draft_runs}` : 'needs a rider'}
            tone={m.pending_dispatch > 0 ? 'warning' : undefined} onClick={() => navigate('/deliveries?tab=pending')}
          />
          <KpiCard label="Active runs" value={m.active_runs ?? '—'} hint="assigned or in progress" />
          <KpiCard label="Delivered today" value={m.delivered_today ?? '—'} hint="newest first in Delivered" onClick={() => navigate('/deliveries?tab=delivered')} />
          <KpiCard label="Failed today" value={m.failed_today ?? '—'} hint="failed attempts (re-dispatched jobs leave the Failed tab)" onClick={() => navigate('/deliveries?tab=failed')} />
          <KpiCard label="Available riders" value={m.available_riders ?? '—'} hint="free now" />
          <KpiCard label="Available vehicles" value={m.available_vehicles ?? '—'} hint="not in use or maintenance" />
          <KpiCard label="Success rate" value={pct(m.success_rate_today)} hint={`7 days: ${pct(m.success_rate_7d)}`} />
          <KpiCard
            label="DN cancelled" value={m.dn_cancelled ?? '—'} hint="after pickup"
            tone={m.dn_cancelled > 0 ? 'warning' : undefined} onClick={() => navigate('/exceptions?tab=dn_cancelled')}
          />
        </div>
        <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-500">
          <span className="font-medium text-slate-700">Deliveries made</span>
          <span>Today <b className="tabular-nums text-slate-900">{made.today ?? '—'}</b></span>
          <span>This week <b className="tabular-nums text-slate-900">{made.week ?? '—'}</b></span>
          <span>This month <b className="tabular-nums text-slate-900">{made.month ?? '—'}</b></span>
        </div>
      </div>

      {/* sync strip */}
      <div className="flex shrink-0 items-center gap-3 border-b border-slate-200 bg-slate-50 px-4 py-1.5 text-[11px] text-slate-500">
        <span className="flex items-center gap-1.5">
          <span className={`h-1.5 w-1.5 rounded-full ${lastSync ? 'bg-emerald-500' : 'bg-slate-300'}`} />
          Live ops · updated {lastSync ? fmtRelative(lastSync) : '—'} · polling every {POLL_MS / 1000}s
        </span>
        {from !== to && <span>Period: {from} → {to}</span>}
        {summary?.generated_at && <span className="ml-auto">Summary generated {fmtDateTime(summary.generated_at)}</span>}
      </div>

      {/* map */}
      <div className="min-h-0 flex-1 p-3">
        <LiveMap
          riders={live?.riders || []}
          vehicles={live?.vehicles || []}
          deliveries={deliveries}
          zones={zones}
          selectedRider={selectedRider}
          selectedDelivery={selectedDelivery}
          onRiderClick={(r) => setSelectedRider(r)}
          onDeliveryClick={(d) => setSelectedDelivery(d)}
          onVehicleClick={(v) => setSelectedVehicle(v)}
        />
      </div>

      {/* snapshot dialogs */}
      <RiderSnapshot
        open={!!selectedRider}
        riderName={selectedRider?.rider}
        liveRider={selectedRider}
        onClose={() => setSelectedRider(null)}
        onExpandMap={() => { /* map already shows rider via selection */ }}
      />
      <DeliverySnapshot
        open={!!selectedDelivery}
        jobName={selectedDelivery?.name}
        onClose={() => setSelectedDelivery(null)}
      />
      <VehicleSnapshot
        open={!!selectedVehicle}
        vehicleName={selectedVehicle?.vehicle}
        onClose={() => setSelectedVehicle(null)}
      />
    </div>
  )
}
