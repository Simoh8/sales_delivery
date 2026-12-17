import { FileText, ExternalLink } from 'lucide-react'

// The PRD's six reports (Feature N, PRD section 6). They are Script Reports
// that run in the desk report view (filters, chart, Excel export), so each
// opens there in a new tab. Rows are limited to the companies the user can see.
const REPORTS = [
  ['Daily Delivery Report', 'Per day: created, dispatched, delivered, failed, returned and cancelled jobs, the success rate, and the amount to collect on delivered jobs.'],
  ['Driver Performance Report', 'Per rider: jobs assigned, delivered, failed and rejected, success rate, delivery times, delivery-code overrides and licence status.'],
  ['Vehicle Utilisation Report', 'Per vehicle: runs, stops, days used, weight carried against capacity, distance and status.'],
  ['Failed Delivery Report', 'Every failed attempt with rider, customer, reason and what happened next, plus a summary by reason.'],
  ['Delivery Turnaround Report', 'Minutes from Delivery Note to delivery, step by step; averages and percentiles by day or rider.'],
  ['Asset Allocation Report', 'Each piece of equipment: who holds it, its condition and status, and for how long.'],
]

const deskUrl = name => `/app/query-report/${encodeURIComponent(name)}`

export default function ReportsPage() {
  return (
    <div className="h-full overflow-y-auto">
      <div className="border-b border-slate-200 bg-white px-4 py-2.5">
        <h2 className="text-sm font-semibold text-slate-900">Reports</h2>
        <p className="text-xs text-slate-400">
          Each report opens in the desk in a new tab, with filters, a chart and Excel export.
        </p>
      </div>
      <div className="grid max-w-4xl grid-cols-1 gap-2 p-4 sm:grid-cols-2">
        {REPORTS.map(([name, desc]) => (
          <a key={name} href={deskUrl(name)} target="_blank" rel="noreferrer"
            className="group flex items-start gap-3 rounded-lg border border-slate-200 bg-white p-4 hover:border-sky-300 hover:bg-sky-50/40">
            <div className="rounded-md bg-slate-100 p-2 text-slate-500"><FileText size={15} /></div>
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-1 text-sm font-medium text-slate-800">
                {name} <ExternalLink size={11} className="text-slate-400 group-hover:text-sky-600" />
              </div>
              <div className="mt-0.5 text-xs text-slate-500">{desc}</div>
            </div>
          </a>
        ))}
      </div>
    </div>
  )
}
