import { useEffect, useState, useCallback, useMemo } from 'react'
import { useSearchParams, useNavigate, Link } from 'react-router-dom'
import { useAuth } from '../context/AuthContext'
import { services } from '../lib/services'
import { useFilters } from '../context/FiltersContext'
import { DataTable, Spinner, ErrorState, Select, EmptyState } from '../components/ui'
import { PAGE_CONFIGS } from './pageConfigs'
import RiderSnapshot from '../components/snapshots/RiderSnapshot'
import DeliverySnapshot from '../components/snapshots/DeliverySnapshot'
import VehicleSnapshot from '../components/snapshots/VehicleSnapshot'

const PAGE_SIZE = 25

// {value, label} pairs for a link: the stored value (the record's name) and
// what people read (e.g. the rider's name). Cached per doctype + field.
const pairCache = {}
function loadPairs(doctype, field) {
  const key = `${doctype}|${field}`
  if (!pairCache[key]) {
    pairCache[key] = services.filterOptions(doctype, field)
      .then(r => r.pairs || (r.options || []).map(o => ({ value: o, label: o })))
      .catch(() => { delete pairCache[key]; return [] })
  }
  return pairCache[key]
}

export default function GenericList({ configKey }) {
  const cfg = PAGE_CONFIGS[configKey]
  // cfg.filters may be an array of filter-field descriptors or a plain
  // {field: value} object of fixed filters — normalize to a list for UI use.
  const filterList = Array.isArray(cfg.filters) ? cfg.filters : []
  const { refreshTick, company, branch } = useFilters()
  const [searchParams, setSearchParams] = useSearchParams()
  const urlQ = searchParams.get('q') || ''
  const navigate = useNavigate()
  const { hasRole } = useAuth()

  // Optional tabs (cfg.tabs): the active one comes from ?tab=… . Without it,
  // cfg.defaultTab = {prefer, fallback} opens `prefer` if it has any rows.
  const urlTab = cfg.tabs ? cfg.tabs.find(t => t.key === searchParams.get('tab')) : null
  const [autoTab, setAutoTab] = useState(null)
  useEffect(() => {
    if (!cfg.tabs || urlTab || !cfg.defaultTab) return
    const prefer = cfg.tabs.find(t => t.key === cfg.defaultTab.prefer)
    services.listDoctype({ doctype: cfg.doctype, filters: { ...prefer.filters, ...companyFilters(cfg, company, branch) }, fields: 'name', limit: 1 })
      .then(r => setAutoTab((r.total || 0) > 0 ? cfg.defaultTab.prefer : cfg.defaultTab.fallback))
      .catch(() => setAutoTab(cfg.defaultTab.fallback))
  }, [cfg, urlTab, company, branch])
  const tab = cfg.tabs
    ? (urlTab || (cfg.defaultTab ? cfg.tabs.find(t => t.key === autoTab) : cfg.tabs[0]) || null)
    : null
  const waitingForTab = !!(cfg.tabs && cfg.defaultTab && !urlTab && !autoTab)

  const [rows, setRows] = useState([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [filterVals, setFilterVals] = useState({})
  const [linkOptions, setLinkOptions] = useState({})
  const [lookups, setLookups] = useState({}) // column key -> {value: label}
  const [q, setQ] = useState(urlQ)
  const [snap, setSnap] = useState(null) // {type, id}

  // Link filters show labels but filter by the stored value.
  useEffect(() => {
    filterList.forEach(f => {
      if (f.link && !linkOptions[f.key]) {
        loadPairs(f.link, f.linkField || 'name').then(pairs => setLinkOptions(o => ({ ...o, [f.key]: pairs })))
      }
    })
    ;(cfg.columns || []).forEach(c => {
      if (c.lookup) {
        loadPairs(c.lookup[0], c.lookup[1]).then(pairs =>
          setLookups(l => ({ ...l, [c.key]: Object.fromEntries(pairs.map(p => [p.value, p.label])) })))
      }
    })
  }, [cfg]) // eslint-disable-line

  // Columns with `lookup: [doctype, field]` show the label for the stored value.
  const columns = useMemo(() => (cfg.columns || []).map(c => (c.lookup && !c.render
    ? { ...c, render: r => (r[c.key] ? (lookups[c.key]?.[r[c.key]] || r[c.key]) : '—') }
    : c)), [cfg, lookups])

  const buildFilters = useCallback(() => {
    const f = { ...(cfg.filters && !Array.isArray(cfg.filters) ? cfg.filters : {}), ...(tab ? tab.filters : {}) }
    ;filterList.forEach(fl => {
      if (filterVals[fl.key]) f[fl.key] = filterVals[fl.key]
    })
    Object.assign(f, companyFilters(cfg, company, branch))
    if (q.trim()) {
      const like = `%${q.trim()}%`
      // search name + customer_name via or_filters
      return { filters: f, orFilters: { name: ['like', like], customer_name: ['like', like] } }
    }
    return { filters: f }
  }, [cfg, filterVals, company, branch, q, tab])

  const load = useCallback(async () => {
    if (waitingForTab) return
    setLoading(true)
    try {
      const { filters, orFilters } = buildFilters()
      const res = await services.listDoctype({
        doctype: cfg.doctype,
        filters,
        orFilters,
        fields: cfg.fields,
        orderBy: tab?.orderBy || cfg.orderBy,
        start: page * PAGE_SIZE,
        limit: PAGE_SIZE,
      })
      setRows(res.data || [])
      setTotal(res.total || 0)
      setError(null)
    } catch (e) { setError(e) }
    finally { setLoading(false) }
  }, [cfg, buildFilters, page, tab, waitingForTab])

  useEffect(() => { setPage(0) }, [filterVals, q, company, branch])
  useEffect(() => { load() }, [load, refreshTick])

  const onRow = cfg.onRow
    ? (row) => {
        if (cfg.onRow === 'run') navigate(`/batches/${encodeURIComponent(row.name)}`)
        else if (cfg.onRow === 'delivery') setSnap({ type: 'delivery', id: row.name })
        else if (cfg.onRow === 'rider') setSnap({ type: 'rider', id: row.rider || row.name })
        else if (cfg.onRow === 'vehicle') setSnap({ type: 'vehicle', id: row.vehicle || row.name })
      }
    : undefined

  if (cfg.view === 'settings') {
    return <SettingsView cfg={cfg} refreshTick={refreshTick} />
  }

  return (
    <div className="flex h-full flex-col">
      <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-slate-200 bg-white px-4 py-2.5">
        <h2 className="text-sm font-semibold text-slate-900">{cfg.title}</h2>
        {cfg.tabs && (
          <div className="flex flex-wrap overflow-hidden rounded-md border border-slate-200">
            {cfg.tabs.map(t => (
              <button key={t.key}
                onClick={() => { setPage(0); setSearchParams(p => { const n = new URLSearchParams(p); n.set('tab', t.key); return n }) }}
                className={`px-2.5 py-1 text-xs font-medium ${tab?.key === t.key ? 'bg-slate-900 text-white' : 'text-slate-600 hover:bg-slate-50'}`}>
                {t.label}
              </button>
            ))}
          </div>
        )}
        <span className="text-xs text-slate-400">{total.toLocaleString()} records</span>
        <div className="ml-auto flex flex-wrap items-center gap-2">
          {cfg.doctype === 'Delivery Job' && (
            <input
              value={q}
              onChange={e => setQ(e.target.value)}
              placeholder="Search job / customer…"
              className="h-8 w-52 rounded-md border border-slate-200 px-2.5 text-xs outline-none focus:border-sky-400"
            />
          )}
          {cfg.newAction && hasRole(...cfg.newAction.roles) && (
            <button onClick={() => navigate(cfg.newAction.to)}
              className="h-8 rounded-md bg-slate-900 px-3 text-xs font-medium text-white hover:bg-slate-700">
              {cfg.newAction.label}
            </button>
          )}
          {filterList.map(f => (
            <Select
              key={f.key}
              value={filterVals[f.key] || ''}
              onChange={v => setFilterVals(s => ({ ...s, [f.key]: v }))}
              options={f.link ? (linkOptions[f.key] || []) : f.options}
              placeholder={f.label}
              className="w-36"
            />
          ))}
        </div>
      </div>
      {cfg.intro && (
        <div className="shrink-0 border-b border-slate-100 bg-slate-50 px-4 py-1.5 text-xs text-slate-500">
          {cfg.intro.text}{' '}
          {cfg.intro.link && <Link to={cfg.intro.link.to} className="font-medium text-sky-700 hover:underline">{cfg.intro.link.label}</Link>}
          {cfg.intro.after || ''}
        </div>
      )}
      <div className="flex-1 overflow-y-auto p-4">
        {error ? <ErrorState error={error} onRetry={load} /> : (
          <DataTable
            columns={columns}
            rows={rows}
            loading={loading}
            total={total}
            page={page}
            pageSize={PAGE_SIZE}
            onPage={setPage}
            onRowClick={onRow}
            empty={<EmptyState title={`No ${cfg.title.toLowerCase()} found`} />}
          />
        )}
      </div>

      {snap?.type === 'rider' && (
        <RiderSnapshot open riderName={snap.id} onClose={() => setSnap(null)} />
      )}
      {snap?.type === 'delivery' && (
        <DeliverySnapshot open jobName={snap.id} onClose={() => setSnap(null)} />
      )}
      {snap?.type === 'vehicle' && (
        <VehicleSnapshot open vehicleName={snap.id} onClose={() => setSnap(null)} />
      )}
    </div>
  )
}

// The header's company / branch filters apply to Delivery Jobs only.
function companyFilters(cfg, company, branch) {
  const f = {}
  if (company && cfg.doctype === 'Delivery Job') f.company = company
  if (branch && cfg.doctype === 'Delivery Job') f.branch = branch
  return f
}

const SETTING_LABELS = {
  require_otp: 'Require OTP for delivery',
  require_signature: 'Require customer signature',
  require_photograph: 'Require delivery photograph',
  require_recipient_confirmation: 'Require recipient confirmation',
  allow_multiple_active_deliveries: 'Allow multiple active deliveries per rider',
  allow_overlapping_shifts: 'Allow overlapping shifts',
  allow_multiple_active_vehicle_assignments: 'Allow multiple active vehicle assignments',
  maintenance_reminder_days: 'Maintenance reminder (days before service)',
  document_expiry_alert_days: 'Document expiry alert (days)',
  sla_breach_alert_hours: 'SLA breach alert (hours before breach)',
}

function SettingsView({ cfg }) {
  const { refreshTick } = useFilters()
  const [doc, setDoc] = useState(null)
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    setLoading(true)
    services.listDoctype({ doctype: cfg.doctype, fields: cfg.fields, limit: 1 })
      .then(r => setDoc(r.data?.[0] || {}))
      .catch(() => setDoc({}))
      .finally(() => setLoading(false))
  }, [cfg, refreshTick])

  return (
    <div className="h-full overflow-y-auto">
      <div className="border-b border-slate-200 bg-white px-4 py-2.5">
        <h2 className="text-sm font-semibold text-slate-900">{cfg.title}</h2>
        <p className="text-xs text-slate-400">Operational configuration for the delivery module. Edit values in ERPNext Desk → {cfg.doctype}.</p>
      </div>
      <div className="max-w-3xl p-4">
        {loading ? <Spinner /> : (
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            {cfg.fields.split(',').map(f => {
              const v = doc?.[f]
              const isBool = typeof v === 'boolean' || v === 0 || v === 1
              return (
                <div key={f} className="flex items-center justify-between rounded-lg border border-slate-200 bg-white px-4 py-3">
                  <span className="text-sm text-slate-700">{SETTING_LABELS[f] || f}</span>
                  {isBool ? (
                    <span className={`rounded-md px-2 py-0.5 text-xs font-medium ${v ? 'bg-emerald-50 text-emerald-700' : 'bg-slate-100 text-slate-500'}`}>{v ? 'Enabled' : 'Disabled'}</span>
                  ) : (
                    <span className="text-sm font-medium text-slate-900">{v ?? '—'}</span>
                  )}
                </div>
              )
            })}
          </div>
        )}
      </div>
    </div>
  )
}
