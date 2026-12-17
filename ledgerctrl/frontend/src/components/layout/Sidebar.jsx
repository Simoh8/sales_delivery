import { NavLink } from 'react-router-dom'
import {
  LayoutDashboard, BarChart3, Package, KanbanSquare, Layers, TriangleAlert,
  Bike, Clock, TrendingUp, Truck, Link2, ClipboardCheck, Wrench,
  Map, FileText, UserCheck, Settings,
  PanelLeftClose, PanelLeftOpen, Boxes,
} from 'lucide-react'
import { useState } from 'react'
import { useAuth } from '../../context/AuthContext'

// Retail MVP navigation (see SCOPE.md). Items with `cap` show only to users
// with that capability (ledgerctrl/roles.py); the rest need Command Center access. Out-of-scope pages are hidden from
// the menu only. Their routes still exist in App.jsx: /trips, /earnings,
// /inspections, /fuel, /maintenance, /zones, /hubs, /expenses, /costs,
// /profitability and /slas. /configuration redirects to /settings.
const NAV = [
  {
    label: 'OVERVIEW',
    items: [
      { to: '/', label: 'Command Center', icon: LayoutDashboard, end: true },
      { to: '/analytics', cap: 'view_reports', label: 'Analytics', icon: BarChart3 },
      { to: '/map', label: 'Live Map', icon: Map },
    ],
  },
  {
    label: 'DELIVERY OPERATIONS',
    items: [
      { to: '/deliveries', label: 'Delivery Jobs', icon: Package },
      { to: '/dispatch', cap: 'dispatch', label: 'Dispatch Board', icon: KanbanSquare },
      { to: '/batches', label: 'Delivery Runs', icon: Layers },
      { to: '/attempts', label: 'Delivery Attempts', icon: ClipboardCheck },
      { to: '/exceptions', label: 'Delivery Exceptions', icon: TriangleAlert },
    ],
  },
  {
    label: 'PEOPLE',
    items: [
      { to: '/riders', label: 'Riders', icon: Bike },
      { to: '/shifts', label: 'Rider Shifts', icon: Clock },
      { to: '/rider-performance', cap: 'view_reports', label: 'Rider Performance', icon: TrendingUp },
    ],
  },
  {
    label: 'FLEET',
    items: [
      { to: '/vehicles', label: 'Vehicles', icon: Truck },
      { to: '/equipment', label: 'Equipment', icon: Wrench },
      { to: '/fleet-assignments', label: 'Fleet Assignments', icon: Link2 },
    ],
  },
  {
    label: 'REPORTS',
    items: [
      { to: '/reports', cap: 'view_reports', label: 'Delivery Reports', icon: FileText },
      { to: '/rider-reports', cap: 'view_reports', label: 'Rider Reports', icon: UserCheck },
      { to: '/fleet-reports', cap: 'view_reports', label: 'Fleet Reports', icon: Boxes },
    ],
  },
  {
    label: 'SETTINGS',
    items: [
      { to: '/settings', label: 'Delivery Settings', icon: Settings },
    ],
  },
]

export default function Sidebar({ collapsed, onToggle }) {
  const [hovered, setHovered] = useState(null)
  const { can } = useAuth()
  const nav = can('view_command_center')
    ? NAV.map(g => ({ ...g, items: g.items.filter(i => !i.cap || can(i.cap)) })).filter(g => g.items.length)
    : []
  return (
    <aside
      className={`flex h-full flex-col border-r border-slate-200 bg-white transition-[width] duration-200 ${collapsed ? 'w-[60px]' : 'w-[228px]'}`}
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
    >
      <div className="flex h-14 items-center gap-2 border-b border-slate-200 px-3">
        <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-slate-900 text-white">
          <Truck size={16} />
        </div>
        {!collapsed && (
          <div className="min-w-0">
            <div className="truncate text-[13px] font-bold tracking-tight text-slate-900">LedgerCtrl</div>
            <div className="truncate text-[10px] font-medium uppercase tracking-wider text-slate-400">Fleet Command</div>
          </div>
        )}
      </div>

      <nav className="flex-1 overflow-y-auto px-2 py-3">
        {nav.map(group => (
          <div key={group.label} className="mb-4">
            {!collapsed && (
              <div className="mb-1 px-2 text-[10px] font-semibold uppercase tracking-widest text-slate-400">
                {group.label}
              </div>
            )}
            {collapsed && <div className="mx-2 mb-1 border-t border-slate-100" />}
            <div className="space-y-0.5">
              {group.items.map(item => (
                <NavLink
                  key={item.to}
                  to={item.to}
                  end={item.end}
                  title={collapsed ? item.label : undefined}
                  className={({ isActive }) =>
                    `group flex items-center gap-2.5 rounded-md px-2 py-1.5 text-[13px] font-medium transition-colors ${
                      isActive
                        ? 'bg-sky-50 text-sky-700'
                        : 'text-slate-600 hover:bg-slate-50 hover:text-slate-900'
                    } ${collapsed ? 'justify-center' : ''}`
                  }
                >
                  <item.icon size={16} className="shrink-0" />
                  {!collapsed && <span className="truncate">{item.label}</span>}
                </NavLink>
              ))}
            </div>
          </div>
        ))}
      </nav>

      <button
        onClick={onToggle}
        className="flex h-10 items-center justify-center border-t border-slate-200 text-slate-400 hover:bg-slate-50 hover:text-slate-600"
        title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
      >
        {collapsed ? <PanelLeftOpen size={16} /> : <PanelLeftClose size={16} />}
      </button>
    </aside>
  )
}
