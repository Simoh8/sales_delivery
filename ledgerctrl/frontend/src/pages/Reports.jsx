import { FileText, ExternalLink } from 'lucide-react'
import { EmptyState } from '../components/ui'

// The 15 pre-MVP reports were removed (Feature N): they were Query Reports
// with no query and failed with "Must specify a Query to run".
const REPORTS = { delivery: [], rider: [], fleet: [] }

export default function ReportsPage({ kind = 'delivery' }) {
  const items = REPORTS[kind] || []
  const title = { delivery: 'Delivery Reports', rider: 'Rider Reports', fleet: 'Fleet Reports' }[kind]
  return (
    <div className="h-full overflow-y-auto">
      <div className="border-b border-slate-200 bg-white px-4 py-2.5">
        <h2 className="text-sm font-semibold text-slate-900">{title}</h2>
        <p className="text-xs text-slate-400">
          Query Reports execute inside ERPNext Desk. Open Desk to run them with filters and export.
        </p>
      </div>
      <div className="grid max-w-4xl grid-cols-1 gap-2 p-4 sm:grid-cols-2">
        {items.map(([name, desc]) => (
          <div key={name} className="flex items-start gap-3 rounded-lg border border-slate-200 bg-white p-4">
            <div className="rounded-md bg-slate-100 p-2 text-slate-500"><FileText size={15} /></div>
            <div className="min-w-0 flex-1">
              <div className="text-sm font-medium text-slate-800">{name}</div>
              <div className="mt-0.5 text-xs text-slate-500">{desc}</div>
              <a
                href={`/app/query-report/${encodeURIComponent(name.toLowerCase().replace(/ /g, '-'))}`}
                target="_blank" rel="noreferrer"
                className="mt-2 inline-flex items-center gap-1 text-xs font-medium text-sky-600 hover:underline"
              >
                Open in Desk <ExternalLink size={11} />
              </a>
            </div>
          </div>
        ))}
        {items.length === 0 && <EmptyState title="No reports" />}
      </div>
    </div>
  )
}
