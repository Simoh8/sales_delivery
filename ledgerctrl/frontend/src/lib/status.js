// Shared status → color maps and badge helpers.

// Retail delivery lifecycle (SCOPE.md), in lifecycle order.
export const JOB_STATUSES = [
  'Pending Dispatch', 'Assigned', 'Accepted', 'Out for Delivery', 'Arrived',
  'Delivered', 'Partially Delivered', 'Failed', 'Returned', 'Cancelled',
]
// These lists mirror ledgerctrl/ledgerctrl/lifecycle.py; a test
// (test_command_center_lists) fails if they drift apart.
export const PENDING_DISPATCH = 'Pending Dispatch'
export const CANCELLED = 'Cancelled'
// A rider holds the job (lifecycle.ACTIVE_STATUSES).
export const ACTIVE_JOB_STATUSES = ['Assigned', 'Accepted', 'Out for Delivery', 'Arrived']
export const TERMINAL_JOB_STATUSES = ['Delivered', 'Partially Delivered', 'Returned', 'Cancelled']
export const DELIVERED_JOB_STATUSES = ['Delivered', 'Partially Delivered']
// lifecycle.FAILED and lifecycle.RETURNED
export const FAILED_RETURNED_STATUSES = ['Failed', 'Returned']
// Delivery Run (DocType: Delivery Batch)
export const RUN_STATUSES = ['Draft', 'Assigned', 'In Progress', 'Completed', 'Cancelled']

export const JOB_STATUS_COLORS = {
  'Pending Dispatch': 'bg-slate-100 text-slate-700 border-slate-200',
  Assigned: 'bg-sky-50 text-sky-700 border-sky-200',
  Accepted: 'bg-indigo-50 text-indigo-700 border-indigo-200',
  'Out for Delivery': 'bg-blue-50 text-blue-700 border-blue-200',
  Arrived: 'bg-cyan-50 text-cyan-700 border-cyan-200',
  Delivered: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  'Partially Delivered': 'bg-lime-50 text-lime-700 border-lime-200',
  Failed: 'bg-rose-50 text-rose-700 border-rose-200',
  Returned: 'bg-amber-50 text-amber-700 border-amber-200',
  Cancelled: 'bg-slate-100 text-slate-500 border-slate-200',
}

export const RUN_STATUS_COLORS = {
  Draft: 'bg-slate-100 text-slate-700 border-slate-200',
  Assigned: 'bg-sky-50 text-sky-700 border-sky-200',
  'In Progress': 'bg-blue-50 text-blue-700 border-blue-200',
  Completed: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  Cancelled: 'bg-slate-100 text-slate-500 border-slate-200',
}

export const RIDER_STATUS_COLORS = {
  Available: 'bg-emerald-500',
  Assigned: 'bg-teal-600',
  'On Delivery': 'bg-blue-500',
  Busy: 'bg-amber-500',
  'On Break': 'bg-violet-500',
  Offline: 'bg-slate-400',
  Delayed: 'bg-rose-500',
  Unavailable: 'bg-slate-500',
}

export const AVAILABILITY_COLORS = {
  Available: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  Busy: 'bg-amber-50 text-amber-700 border-amber-200',
  'On Break': 'bg-violet-50 text-violet-700 border-violet-200',
  Offline: 'bg-slate-100 text-slate-600 border-slate-200',
  Unavailable: 'bg-slate-100 text-slate-500 border-slate-200',
}

export const PRIORITY_COLORS = {
  Low: 'text-slate-500',
  Normal: 'text-slate-700',
  High: 'text-amber-600',
  Urgent: 'text-rose-600',
}

export const SLA_COLORS = {
  'On Track': 'text-emerald-600',
  'At Risk': 'text-amber-600',
  Breached: 'text-rose-600',
  Met: 'text-emerald-600',
  'No SLA': 'text-slate-400',
}

export function jobStatusColor(s) { return JOB_STATUS_COLORS[s] || 'bg-slate-100 text-slate-600 border-slate-200' }
export function runStatusColor(s) { return RUN_STATUS_COLORS[s] || 'bg-slate-100 text-slate-600 border-slate-200' }
export function riderStatusColor(s) { return RIDER_STATUS_COLORS[s] || 'bg-slate-400' }
// Availability a dispatcher can set (Busy comes only from the lifecycle).
export const MANUAL_AVAILABILITY = [
  { value: 'Available', label: 'Available' },
  { value: 'On Break', label: 'On Break' },
  { value: 'Offline', label: 'Off duty' },
]
// Offline is shown as "Off duty"; a rider with no record is Offline too.
export function availabilityLabel(s) {
  if (!s || s === 'Offline') return 'Off duty'
  return s
}
export function availabilityColor(s) { return AVAILABILITY_COLORS[s] || AVAILABILITY_COLORS.Offline }
export function priorityColor(s) { return PRIORITY_COLORS[s] || 'text-slate-700' }
export function slaColor(s) { return SLA_COLORS[s] || 'text-slate-500' }
