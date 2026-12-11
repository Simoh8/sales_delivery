// Column + filter configs for the generic module list pages.
// All field names verified against the LedgerCtrl/ERPNext DocType schemas.

import {
  slaColor, JOB_STATUSES, RUN_STATUSES, DELIVERED_JOB_STATUSES, JOB_STATUS_COLORS, RUN_STATUS_COLORS,
  PENDING_DISPATCH, CANCELLED, ACTIVE_JOB_STATUSES, FAILED_RETURNED_STATUSES,
} from '../lib/status'
import { Link } from 'react-router-dom'
import { Badge } from '../components/ui'
import { useState } from 'react'
import { services } from '../lib/services'
import { useFilters } from '../context/FiltersContext'
import { useAuth } from '../context/AuthContext'
import { fmtDateTime } from '../lib/format'

// "Acknowledge" on a job whose Delivery Note was cancelled mid-delivery
// (Exceptions tab). Dispatchers, supervisors and managers only.
function DnCancelCell({ r }) {
  const { refresh } = useFilters()
  const { hasRole } = useAuth()
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  if (!r.dn_cancelled) return '—'
  if (r.dn_cancel_acknowledged_at) {
    return <span className="text-[11px] text-slate-500">Acknowledged by {r.dn_cancel_acknowledged_by} · {fmtDateTime(r.dn_cancel_acknowledged_at)}</span>
  }
  if (!hasRole('Delivery Dispatcher', 'Delivery Supervisor', 'Delivery Manager')) {
    return <span className="text-[11px] text-rose-600">Not acknowledged</span>
  }
  return (
    <span className="flex items-center gap-1.5">
      <button disabled={busy}
        onClick={async e => {
          e.stopPropagation()
          setBusy(true); setErr(null)
          try { await services.acknowledgeDnCancelled(r.name); refresh() } catch (x) { setErr(x.message) } finally { setBusy(false) }
        }}
        className="rounded bg-rose-600 px-2 py-0.5 text-[11px] font-medium text-white disabled:opacity-50">
        {busy ? '…' : 'Acknowledge'}
      </button>
      {err && <span className="text-[10px] text-rose-600">{err}</span>}
    </span>
  )
}

const dt = (v) => v || '—'

export const PAGE_CONFIGS = {
  deliveries: {
    title: 'Delivery Jobs',
    doctype: 'Delivery Job',
    fields: 'name,customer,customer_name,status,priority,rider_profile,vehicle,scheduled_date,scheduled_delivery_end,delivery_zone,grand_total,number_of_attempts,delay_minutes,company,branch,delivery_note,dn_cancelled,delivery_batch',
    orderBy: 'scheduled_date desc, creation desc',
    // Status groups from the lifecycle (lib/status.js mirrors lifecycle.py).
    tabs: [
      { key: 'pending', label: 'Pending dispatch', filters: { status: PENDING_DISPATCH, delivery_batch: ['is', 'not set'] }, orderBy: 'scheduled_date asc, creation asc' },
      { key: 'draft_run', label: 'In a draft run', filters: { status: PENDING_DISPATCH, delivery_batch: ['is', 'set'] }, orderBy: 'delivery_batch asc, scheduled_date asc' },
      { key: 'dispatched', label: 'Dispatched', filters: { status: ['in', ACTIVE_JOB_STATUSES] }, orderBy: 'dispatched_at desc, creation desc' },
      { key: 'delivered', label: 'Delivered', filters: { status: ['in', DELIVERED_JOB_STATUSES] }, orderBy: 'completed_at desc, creation desc' },
      { key: 'failed', label: 'Failed & returned', filters: { status: ['in', FAILED_RETURNED_STATUSES] }, orderBy: 'modified desc' },
      { key: 'cancelled', label: 'Cancelled', filters: { status: CANCELLED }, orderBy: 'cancelled_at desc, creation desc' },
      { key: 'all', label: 'All', filters: {}, orderBy: 'scheduled_date desc, creation desc' },
    ],
    // No ?tab=: Dispatched if it has any jobs, otherwise All.
    defaultTab: { prefer: 'dispatched', fallback: 'all' },
    filters: [
      { key: 'priority', label: 'Priority', options: ['Low', 'Normal', 'High', 'Urgent'] },
      { key: 'delivery_zone', label: 'Zone', link: 'Delivery Zone', linkField: 'zone_name' },
    ],
    columns: [
      { key: 'name', label: 'Job', render: r => <span className="font-mono text-xs font-medium">{r.name}</span> },
      { key: 'customer_name', label: 'Customer', render: r => r.customer_name || r.customer },
      { key: 'delivery_note', label: 'Delivery Note', render: r => r.delivery_note
        ? <span className="font-mono text-[11px]">{r.delivery_note}</span> : '—' },
      { key: 'status', label: 'Status', render: r => (
        <span className="inline-flex items-center gap-1">
          <StatusBadge v={r.status} kind="job" />
          {r.dn_cancelled ? <span className="rounded border border-rose-200 bg-rose-50 px-1 text-[10px] font-medium text-rose-700">DN cancelled</span> : null}
        </span>
      ) },
      { key: 'priority', label: 'Priority' },
      { key: 'delivery_batch', label: 'Run', render: r => r.delivery_batch
        ? <Link to={`/batches/${encodeURIComponent(r.delivery_batch)}`} onClick={e => e.stopPropagation()}
            className="font-mono text-[11px] text-sky-700 hover:underline">{r.delivery_batch}</Link>
        : '—' },
      { key: 'rider_profile', label: 'Rider', lookup: ['Rider Profile', 'rider_name'] },
      { key: 'vehicle', label: 'Vehicle' },
      { key: 'scheduled_date', label: 'Scheduled', render: r => fmtD(r.scheduled_date) },
      { key: 'number_of_attempts', label: 'Attempts', className: 'text-right' },
      { key: 'grand_total', label: 'Total', render: r => money(r.grand_total), className: 'text-right' },
    ],
    onRow: 'delivery',
  },
  batches: {
    title: 'Delivery Runs',
    doctype: 'Delivery Batch',
    fields: 'name,batch_id,batch_date,assigned_rider,assigned_employee,assigned_vehicle,batch_status,total_jobs,completed_jobs,pending_jobs,failed_jobs,delivery_zone,company,branch,dispatch_time,completion_time',
    orderBy: 'batch_date desc, creation desc',
    filters: [
      { key: 'batch_status', label: 'Status', options: RUN_STATUSES },
      { key: 'assigned_rider', label: 'Rider', link: 'Rider Profile', linkField: 'rider_name' },
    ],
    columns: [
      { key: 'batch_id', label: 'Run', render: r => <span className="font-mono text-xs font-medium">{r.batch_id || r.name}</span> },
      { key: 'batch_date', label: 'Date', render: r => fmtD(r.batch_date) },
      { key: 'assigned_rider', label: 'Rider', lookup: ['Rider Profile', 'rider_name'] },
      { key: 'assigned_vehicle', label: 'Vehicle' },
      { key: 'batch_status', label: 'Status', render: r => <StatusBadge v={r.batch_status} kind="run" /> },
      { key: 'total_jobs', label: 'Jobs', className: 'text-right' },
      { key: 'completed_jobs', label: 'Done', className: 'text-right' },
      { key: 'failed_jobs', label: 'Failed', className: 'text-right' },
      { key: 'dispatch_time', label: 'Dispatched', render: r => fmtDT(r.dispatch_time) },
    ],
    onRow: 'run',
    intro: {
      text: "Runs group several deliveries for one rider's trip. Single deliveries assigned from the Dispatch Board are under",
      link: { to: '/deliveries?tab=dispatched', label: 'Delivery Jobs → Dispatched' },
      after: '.',
    },
    newAction: { label: 'New run', to: '/batches/new', roles: ['Delivery Dispatcher', 'Delivery Supervisor', 'Delivery Manager'] },
  },
  trips: {
    title: 'Delivery Trips',
    doctype: 'Delivery Trip',
    fields: 'name,driver,driver_name,vehicle,employee,status,departure_time,company',
    orderBy: 'departure_time desc, creation desc',
    filters: [
      { key: 'status', label: 'Status', options: ['Draft', 'Scheduled', 'In Transit', 'Completed', 'Cancelled'] },
    ],
    columns: [
      { key: 'name', label: 'Trip', render: r => <span className="font-mono text-xs font-medium">{r.name}</span> },
      { key: 'driver_name', label: 'Driver', render: r => r.driver_name || r.driver },
      { key: 'vehicle', label: 'Vehicle' },
      { key: 'status', label: 'Status', render: r => <StatusBadge v={r.status} /> },
      { key: 'departure_time', label: 'Departure', render: r => fmtDT(r.departure_time) },
    ],
  },
  attempts: {
    title: 'Delivery Attempts',
    doctype: 'Delivery Attempt',
    fields: 'name,delivery_job,attempt_number,attempt_status,failure_reason,attempt_date,arrival_time,completion_time,rider,vehicle,gps_latitude,gps_longitude',
    orderBy: 'attempt_date desc, creation desc',
    filters: [
      { key: 'attempt_status', label: 'Outcome', options: ['Successful', 'Failed', 'Customer Unavailable', 'Rescheduled'] },
    ],
    columns: [
      { key: 'name', label: 'Attempt', render: r => <span className="font-mono text-xs font-medium">{r.name}</span> },
      { key: 'delivery_job', label: 'Job', render: r => <span className="font-mono text-xs">{r.delivery_job}</span> },
      { key: 'attempt_number', label: '#', className: 'text-right' },
      { key: 'attempt_status', label: 'Outcome', render: r => <StatusBadge v={r.attempt_status} kind="attempt" /> },
      { key: 'rider', label: 'Rider' },
      { key: 'vehicle', label: 'Vehicle' },
      { key: 'failure_reason', label: 'Reason', render: r => <span className="text-xs text-slate-500">{r.failure_reason || '—'}</span> },
      { key: 'completion_time', label: 'Completed', render: r => fmtDT(r.completion_time) },
    ],
  },
  exceptions: {
    title: 'Delivery Exceptions',
    doctype: 'Delivery Job',
    fields: 'name,customer_name,status,priority,rider_profile,vehicle,scheduled_date,delay_minutes,number_of_attempts,delivery_zone,sla_status,delivery_note,dn_cancelled,dn_cancelled_at,dn_cancel_acknowledged_by,dn_cancel_acknowledged_at',
    // Tabs (?tab=…): each sets the fixed filters.
    tabs: [
      { key: 'failed', label: 'Failed', filters: { status: 'Failed' } },
      // Unacknowledged only; acknowledged ones keep their history in the next tab.
      { key: 'dn_cancelled', label: 'Delivery Note cancelled', filters: { dn_cancelled: 1, dn_cancel_acknowledged_at: ['is', 'not set'] } },
      { key: 'dn_cancelled_ack', label: 'DN cancelled – acknowledged', filters: { dn_cancelled: 1, dn_cancel_acknowledged_at: ['is', 'set'] } },
    ],
    orderBy: 'modified desc',
    columns: [
      { key: 'name', label: 'Job', render: r => <span className="font-mono text-xs font-medium">{r.name}</span> },
      { key: 'customer_name', label: 'Customer' },
      { key: 'status', label: 'Status', render: r => <StatusBadge v={r.status} kind="job" /> },
      { key: 'delivery_note', label: 'Delivery Note', render: r => r.delivery_note
        ? <span className="font-mono text-[11px]">{r.delivery_note}</span> : '—' },
      { key: 'dn_cancel_acknowledged_at', label: 'DN cancelled', render: r => <DnCancelCell r={r} /> },
      { key: 'priority', label: 'Priority' },
      { key: 'rider_profile', label: 'Rider', lookup: ['Rider Profile', 'rider_name'] },
      { key: 'number_of_attempts', label: 'Attempts', className: 'text-right' },
      { key: 'delay_minutes', label: 'Delay', render: r => r.delay_minutes ? `${r.delay_minutes}m` : '—', className: 'text-right' },
      { key: 'delivery_zone', label: 'Zone' },
    ],
    onRow: 'delivery',
  },
  shifts: {
    title: 'Rider Shifts',
    doctype: 'Rider Shift',
    fields: 'name,rider,shift_date,shift_start,shift_end,actual_clock_in,actual_clock_out,shift_status,total_working_hours,total_deliveries,completed_deliveries,failed_deliveries,total_distance_travelled',
    orderBy: 'shift_date desc, creation desc',
    filters: [
      { key: 'shift_status', label: 'Status', options: ['Scheduled', 'Active', 'Completed', 'Cancelled'] },
      { key: 'rider', label: 'Rider', link: 'Rider Profile', linkField: 'rider_name' },
    ],
    columns: [
      { key: 'name', label: 'Shift', render: r => <span className="font-mono text-xs font-medium">{r.name}</span> },
      { key: 'rider', label: 'Rider' },
      { key: 'shift_date', label: 'Date', render: r => fmtD(r.shift_date) },
      { key: 'actual_clock_in', label: 'Clock in', render: r => fmtDT(r.actual_clock_in) },
      { key: 'actual_clock_out', label: 'Clock out', render: r => fmtDT(r.actual_clock_out) },
      { key: 'shift_status', label: 'Status', render: r => <StatusBadge v={r.shift_status} /> },
      { key: 'total_working_hours', label: 'Hours', render: r => r.total_working_hours != null ? `${fmtNum(r.total_working_hours, 1)}h` : '—', className: 'text-right' },
      { key: 'completed_deliveries', label: 'Done', className: 'text-right' },
      { key: 'total_distance_travelled', label: 'Km', render: r => fmtNum(r.total_distance_travelled, 0), className: 'text-right' },
    ],
    onRow: 'rider',
  },
  earnings: {
    title: 'Rider Earnings',
    doctype: 'Delivery Expense',
    fields: 'name,rider,delivery_job,vehicle,expense_date,expense_type,amount,expense_status,expense_claim,description',
    orderBy: 'expense_date desc, creation desc',
    filters: [
      { key: 'expense_status', label: 'Status', options: ['Draft', 'Submitted', 'Approved', 'Reimbursed', 'Cancelled'] },
      { key: 'expense_type', label: 'Type', options: ['Fuel', 'Parking', 'Toll', 'Loading', 'Maintenance', 'Other'] },
      { key: 'rider', label: 'Rider', link: 'Rider Profile', linkField: 'rider_name' },
    ],
    columns: [
      { key: 'name', label: 'Expense', render: r => <span className="font-mono text-xs font-medium">{r.name}</span> },
      { key: 'rider', label: 'Rider' },
      { key: 'expense_type', label: 'Type' },
      { key: 'amount', label: 'Amount', render: r => money(r.amount), className: 'text-right' },
      { key: 'expense_status', label: 'Status', render: r => <StatusBadge v={r.expense_status} /> },
      { key: 'expense_date', label: 'Date', render: r => fmtD(r.expense_date) },
      { key: 'expense_claim', label: 'Claim', render: r => r.expense_claim || '—' },
    ],
  },
  assignments: {
    title: 'Fleet Assignments',
    doctype: 'Fleet Assignment',
    fields: 'name,rider,employee,vehicle,assignment_start,assignment_end,assignment_status,opening_odometer,closing_odometer,assigned_by',
    orderBy: 'assignment_start desc, creation desc',
    filters: [
      { key: 'assignment_status', label: 'Status', options: ['Active', 'Completed', 'Cancelled'] },
    ],
    columns: [
      { key: 'name', label: 'Assignment', render: r => <span className="font-mono text-xs font-medium">{r.name}</span> },
      { key: 'rider', label: 'Rider' },
      { key: 'employee', label: 'Employee' },
      { key: 'vehicle', label: 'Vehicle' },
      { key: 'assignment_start', label: 'Start', render: r => fmtD(r.assignment_start) },
      { key: 'assignment_end', label: 'End', render: r => fmtD(r.assignment_end) },
      { key: 'assignment_status', label: 'Status', render: r => <StatusBadge v={r.assignment_status} /> },
    ],
    onRow: 'vehicle',
  },
  inspections: {
    title: 'Vehicle Inspections',
    doctype: 'Vehicle Inspection',
    fields: 'name,vehicle,rider,inspection_date,inspection_type,inspection_result,odometer_reading,fuel_level,defects_identified,inspected_by',
    orderBy: 'inspection_date desc, creation desc',
    filters: [
      { key: 'inspection_result', label: 'Result', options: ['Passed', 'Failed', 'Requires Attention'] },
      { key: 'inspection_type', label: 'Type', options: ['Pre-Trip', 'Post-Trip', 'Routine'] },
    ],
    columns: [
      { key: 'name', label: 'Inspection', render: r => <span className="font-mono text-xs font-medium">{r.name}</span> },
      { key: 'vehicle', label: 'Vehicle' },
      { key: 'rider', label: 'Rider' },
      { key: 'inspection_type', label: 'Type' },
      { key: 'inspection_result', label: 'Result', render: r => <StatusBadge v={r.inspection_result} kind="inspection" /> },
      { key: 'odometer_reading', label: 'Odometer', render: r => r.odometer_reading != null ? `${fmtNum(r.odometer_reading)} km` : '—', className: 'text-right' },
      { key: 'inspection_date', label: 'Date', render: r => fmtDT(r.inspection_date) },
    ],
  },
  fuel: {
    title: 'Fuel Management',
    doctype: 'Fuel Log',
    fields: 'name,vehicle,rider,fuel_date,fuel_type,quantity,unit_price,total_cost,odometer_reading,fuel_station,payment_method,consumption_kmpl,flag_reason',
    orderBy: 'fuel_date desc, creation desc',
    filters: [
      { key: 'vehicle', label: 'Vehicle', link: 'Vehicle', linkField: 'license_plate' },
      { key: 'fuel_type', label: 'Fuel', options: ['Petrol', 'Diesel', 'Electric', 'LPG', 'Other'] },
    ],
    columns: [
      { key: 'name', label: 'Log', render: r => <span className="font-mono text-xs font-medium">{r.name}</span> },
      { key: 'vehicle', label: 'Vehicle' },
      { key: 'rider', label: 'Rider' },
      { key: 'fuel_date', label: 'Date', render: r => fmtD(r.fuel_date) },
      { key: 'fuel_type', label: 'Type' },
      { key: 'quantity', label: 'Qty', render: r => `${fmtNum(r.quantity, 1)} L`, className: 'text-right' },
      { key: 'total_cost', label: 'Cost', render: r => money(r.total_cost), className: 'text-right' },
      { key: 'consumption_kmpl', label: 'km/L', render: r => fmtNum(r.consumption_kmpl, 1), className: 'text-right' },
    ],
  },
  maintenance: {
    title: 'Maintenance',
    doctype: 'Vehicle Maintenance Record',
    fields: 'name,vehicle,maintenance_type,maintenance_date,description,total_cost,next_service_date,next_service_odometer,status,service_provider',
    orderBy: 'maintenance_date desc, creation desc',
    filters: [
      { key: 'status', label: 'Status', options: ['Open', 'In Progress', 'Completed', 'Cancelled'] },
      { key: 'maintenance_type', label: 'Type', options: ['Service', 'Repair', 'Inspection', 'Tyre', 'Body Work', 'Other'] },
    ],
    columns: [
      { key: 'name', label: 'Record', render: r => <span className="font-mono text-xs font-medium">{r.name}</span> },
      { key: 'vehicle', label: 'Vehicle' },
      { key: 'maintenance_type', label: 'Type' },
      { key: 'description', label: 'Description', render: r => <span className="text-xs text-slate-500">{r.description || '—'}</span> },
      { key: 'total_cost', label: 'Cost', render: r => money(r.total_cost), className: 'text-right' },
      { key: 'maintenance_date', label: 'Date', render: r => fmtD(r.maintenance_date) },
      { key: 'next_service_date', label: 'Next service', render: r => fmtD(r.next_service_date) },
      { key: 'status', label: 'Status', render: r => <StatusBadge v={r.status} /> },
    ],
  },
  zones: {
    title: 'Delivery Zones',
    doctype: 'Delivery Zone',
    fields: 'name,zone_name,zone_code,company,branch,status,latitude,longitude,radius,default_delivery_charge,default_delivery_sla',
    orderBy: 'zone_name asc',
    filters: [
      { key: 'status', label: 'Status', options: ['Active', 'Inactive'] },
    ],
    columns: [
      { key: 'zone_name', label: 'Zone', render: r => <span className="font-medium">{r.zone_name || r.name}</span> },
      { key: 'zone_code', label: 'Code' },
      { key: 'company', label: 'Company' },
      { key: 'branch', label: 'Branch' },
      { key: 'status', label: 'Status', render: r => <StatusBadge v={r.status} /> },
      { key: 'latitude', label: 'Lat', render: r => fmtNum(r.latitude, 4), className: 'text-right' },
      { key: 'longitude', label: 'Lng', render: r => fmtNum(r.longitude, 4), className: 'text-right' },
      { key: 'radius', label: 'Radius', render: r => r.radius ? `${fmtNum(r.radius, 1)} km` : '—', className: 'text-right' },
      { key: 'default_delivery_charge', label: 'Charge', render: r => money(r.default_delivery_charge), className: 'text-right' },
    ],
  },
  hubs: {
    title: 'Delivery Hubs',
    doctype: 'Delivery Zone',
    fields: 'name,zone_name,zone_code,company,branch,status,latitude,longitude,radius,description',
    orderBy: 'zone_name asc',
    filters: [
      { key: 'status', label: 'Status', options: ['Active', 'Inactive'] },
    ],
    columns: [
      { key: 'zone_name', label: 'Hub / Zone', render: r => <span className="font-medium">{r.zone_name || r.name}</span> },
      { key: 'zone_code', label: 'Code' },
      { key: 'company', label: 'Company' },
      { key: 'status', label: 'Status', render: r => <StatusBadge v={r.status} /> },
      { key: 'latitude', label: 'Lat', render: r => fmtNum(r.latitude, 4), className: 'text-right' },
      { key: 'longitude', label: 'Lng', render: r => fmtNum(r.longitude, 4), className: 'text-right' },
      { key: 'description', label: 'Notes', render: r => <span className="text-xs text-slate-500">{r.description || '—'}</span> },
    ],
  },
  expenses: {
    title: 'Delivery Expenses',
    doctype: 'Delivery Expense',
    fields: 'name,rider,delivery_job,delivery_batch,vehicle,expense_date,expense_type,amount,description,expense_status,expense_claim',
    orderBy: 'expense_date desc, creation desc',
    filters: [
      { key: 'expense_status', label: 'Status', options: ['Draft', 'Submitted', 'Approved', 'Reimbursed', 'Cancelled'] },
      { key: 'expense_type', label: 'Type', options: ['Fuel', 'Parking', 'Toll', 'Loading', 'Maintenance', 'Other'] },
    ],
    columns: [
      { key: 'name', label: 'Expense', render: r => <span className="font-mono text-xs font-medium">{r.name}</span> },
      { key: 'rider', label: 'Rider' },
      { key: 'delivery_job', label: 'Job', render: r => <span className="font-mono text-xs">{r.delivery_job || '—'}</span> },
      { key: 'expense_type', label: 'Type' },
      { key: 'amount', label: 'Amount', render: r => money(r.amount), className: 'text-right' },
      { key: 'expense_status', label: 'Status', render: r => <StatusBadge v={r.expense_status} /> },
      { key: 'expense_date', label: 'Date', render: r => fmtD(r.expense_date) },
    ],
  },
  costs: {
    title: 'Delivery Costs',
    doctype: 'Delivery Job',
    fields: 'name,customer_name,status,scheduled_date,rider_profile,vehicle,customer_delivery_charge,actual_delivery_cost,delivery_revenue,cod_expected,cod_collected,grand_total,payment_status',
    orderBy: 'scheduled_date desc, creation desc',
    filters: [
      { key: 'status', label: 'Status', options: JOB_STATUSES },
    ],
    columns: [
      { key: 'name', label: 'Job', render: r => <span className="font-mono text-xs font-medium">{r.name}</span> },
      { key: 'customer_name', label: 'Customer' },
      { key: 'status', label: 'Status', render: r => <StatusBadge v={r.status} kind="job" /> },
      { key: 'rider_profile', label: 'Rider' },
      { key: 'customer_delivery_charge', label: 'Charge', render: r => money(r.customer_delivery_charge), className: 'text-right' },
      { key: 'actual_delivery_cost', label: 'Cost', render: r => money(r.actual_delivery_cost), className: 'text-right' },
      { key: 'delivery_revenue', label: 'Revenue', render: r => money(r.delivery_revenue), className: 'text-right' },
      { key: 'payment_status', label: 'Payment' },
    ],
    onRow: 'delivery',
  },
  profitability: {
    title: 'Delivery Profitability',
    doctype: 'Delivery Job',
    fields: 'name,customer_name,status,scheduled_date,rider_profile,vehicle,customer_delivery_charge,actual_delivery_cost,delivery_revenue,grand_total,payment_status,delivery_zone',
    orderBy: 'scheduled_date desc, creation desc',
    filters: [
      { key: 'status', label: 'Status', options: [...DELIVERED_JOB_STATUSES, 'Failed', 'Returned', 'Cancelled', 'Pending Dispatch'] },
    ],
    columns: [
      { key: 'name', label: 'Job', render: r => <span className="font-mono text-xs font-medium">{r.name}</span> },
      { key: 'customer_name', label: 'Customer' },
      { key: 'status', label: 'Status', render: r => <StatusBadge v={r.status} kind="job" /> },
      { key: 'delivery_zone', label: 'Zone' },
      { key: 'rider_profile', label: 'Rider' },
      { key: 'customer_delivery_charge', label: 'Charge', render: r => money(r.customer_delivery_charge), className: 'text-right' },
      { key: 'actual_delivery_cost', label: 'Cost', render: r => money(r.actual_delivery_cost), className: 'text-right' },
      { key: 'delivery_revenue', label: 'Margin', render: r => <Margin value={r.delivery_revenue ?? (r.customer_delivery_charge || 0) - (r.actual_delivery_cost || 0)} />, className: 'text-right' },
    ],
    onRow: 'delivery',
  },
  slas: {
    title: 'Delivery SLAs',
    doctype: 'Delivery SLA',
    fields: 'name,sla_name,delivery_type,maximum_delivery_duration,expected_pickup_duration,expected_delivery_duration,grace_period,priority,active',
    orderBy: 'sla_name asc',
    columns: [
      { key: 'name', label: 'SLA', render: r => <span className="font-mono text-xs font-medium">{r.name}</span> },
      { key: 'sla_name', label: 'Name' },
      { key: 'delivery_type', label: 'Type' },
      { key: 'maximum_delivery_duration', label: 'Max duration', render: r => r.maximum_delivery_duration ? `${fmtNum(r.maximum_delivery_duration)}m` : '—', className: 'text-right' },
      { key: 'expected_pickup_duration', label: 'Pickup', render: r => r.expected_pickup_duration ? `${fmtNum(r.expected_pickup_duration)}m` : '—', className: 'text-right' },
      { key: 'expected_delivery_duration', label: 'Delivery', render: r => r.expected_delivery_duration ? `${fmtNum(r.expected_delivery_duration)}m` : '—', className: 'text-right' },
      { key: 'grace_period', label: 'Grace', render: r => r.grace_period ? `${fmtNum(r.grace_period)}m` : '—', className: 'text-right' },
      { key: 'priority', label: 'Priority' },
      { key: 'active', label: 'Active', render: r => r.active ? <Badge className="border-emerald-200 bg-emerald-50 text-emerald-700">Active</Badge> : <Badge className="border-slate-200 bg-slate-50 text-slate-500">Inactive</Badge> },
    ],
  },
  settings: {
    title: 'Delivery Settings',
    doctype: 'Delivery Settings',
    fields: 'require_otp,require_signature,require_photograph,require_recipient_confirmation,allow_multiple_active_deliveries,allow_overlapping_shifts,allow_multiple_active_vehicle_assignments,maintenance_reminder_days,document_expiry_alert_days,sla_breach_alert_hours',
    view: 'settings',
  },
  configuration: {
    title: 'Delivery Configuration',
    doctype: 'Delivery Settings',
    fields: 'require_otp,require_signature,require_photograph,require_recipient_confirmation,allow_multiple_active_deliveries,allow_overlapping_shifts,allow_multiple_active_vehicle_assignments,maintenance_reminder_days,document_expiry_alert_days,sla_breach_alert_hours',
    view: 'settings',
  },
}

function fmtD(v) { return v ? String(v).slice(0, 10) : '—' }
function fmtDT(v) {
  if (!v) return '—'
  const d = new Date(String(v).replace(' ', 'T'))
  return isNaN(d) ? String(v) : d.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}
function fmtNum(v, d = 0) { return v == null ? '—' : Number(v).toLocaleString(undefined, { maximumFractionDigits: d }) }
function money(v) {
  if (v == null || v === '') return '—'
  const n = Number(v)
  return isNaN(n) ? String(v) : n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}
function Margin({ value }) {
  const n = Number(value)
  const cls = isNaN(n) ? 'text-slate-500' : n >= 0 ? 'text-emerald-600 font-medium' : 'text-rose-600 font-medium'
  return <span className={cls}>{money(value)}</span>
}
function StatusBadge({ v, kind }) {
  if (!v) return <span className="text-slate-400">—</span>
  const map = {
    job: JOB_STATUS_COLORS,
    run: RUN_STATUS_COLORS,
    attempt: {
      Successful: 'border-emerald-200 bg-emerald-50 text-emerald-700',
      Failed: 'border-rose-200 bg-rose-50 text-rose-700',
      'Customer Unavailable': 'border-amber-200 bg-amber-50 text-amber-700',
      Rescheduled: 'border-sky-200 bg-sky-50 text-sky-700',
    },
    inspection: {
      Passed: 'border-emerald-200 bg-emerald-50 text-emerald-700',
      Failed: 'border-rose-200 bg-rose-50 text-rose-700',
      'Requires Attention': 'border-amber-200 bg-amber-50 text-amber-700',
    },
  }
  const cls = (kind && map[kind]?.[v]) || 'border-slate-200 bg-slate-50 text-slate-600'
  return <span className={`inline-flex rounded-md border px-1.5 py-0.5 text-[11px] font-medium ${cls}`}>{v}</span>
}
