# LedgerCtrl scope: Retail MVP

Scope source: **"MVP Product Requirements Document: Next Mile Delivery App for ERPNext"**. The PRD is not in this repository, so it is cited by title only.

## Retail model

A store or retail company uses ERPNext to deliver its own customers' orders with its own riders and vehicles. A submitted Delivery Note becomes a Delivery Job. A dispatcher assigns the job to a rider, alone or grouped into a Delivery Run, and the rider delivers it and captures proof of delivery.

The MVP has **no** warehouse or pickup travel tracking, and **no** courier economics: no delivery charges, costs, margins or rider earnings. Zone and SLA management are frozen too.

## Modules

### Keep (MVP)

| Area | DocTypes |
|---|---|
| Delivery | Delivery Job, Delivery Job Item, Delivery Batch (shown as **Delivery Run**), Assignment History, Delivery Event, Delivery Attempt, Proof of Delivery, GPS Log |
| Riders and vehicles | Rider Profile, Rider Shift, Rider Availability, Fleet Assignment |
| ERPNext | Delivery Note, Customer, Address, Item, Vehicle, Employee |

### Frozen

These stay installed with their data intact. They have no Command Center menu entry and get no new work in the MVP. Their routes still resolve if opened directly.

- **DocTypes:** Delivery Job Stop, Delivery Zone, Rider Zone, Delivery SLA, Delivery Expense, Fuel Log, Vehicle Maintenance Record, Vehicle Inspection, Rider Document.
- **Fields on kept DocTypes:** the cost, revenue and profitability fields stay in the schema, but no MVP screen relies on them. On Delivery Job these are `customer_delivery_charge`, `actual_delivery_cost`, `delivery_revenue`, `delivery_zone` and `sla_status`.
- **Reports and Command Center pages:** the cost, revenue, profitability, fuel, maintenance, zone and SLA reports, plus these pages: Delivery Trips, Rider Earnings, Vehicle Inspections, Fuel Management, Maintenance, Delivery Zones, Delivery Hubs, Delivery Expenses, Delivery Costs, Delivery Profitability, Delivery SLAs.
- **Known leaks:** frozen widgets that still appear on kept pages are listed in `BACKLOG.md`.

### To build

- **Delivery Asset:** reusable items that go out with deliveries, such as crates or cool boxes.
- **Asset Handover:** recording when assets are issued and returned.
- **Delivery Incident:** reporting incidents during a delivery.
- **Company settings:** per-company delivery settings.

## Target lifecycle (to implement in Feature D)

### Delivery Job

```mermaid
stateDiagram-v2
    [*] --> PendingDispatch
    PendingDispatch --> Assigned
    Assigned --> Accepted
    Assigned --> PendingDispatch : Rejected
    Accepted --> OutForDelivery
    OutForDelivery --> Arrived
    Arrived --> Delivered
    Arrived --> PartiallyDelivered
    Arrived --> Failed
    PartiallyDelivered --> Returned
    Failed --> Returned
    PendingDispatch --> Cancelled
    Assigned --> Cancelled
    Accepted --> Cancelled
    Delivered --> [*]
    Returned --> [*]
    Cancelled --> [*]
```

- **Main path:** Pending Dispatch → Assigned → Accepted → Out for Delivery → Arrived → Delivered | Partially Delivered | Failed → Returned.
- **Rejected:** when the rider rejects an assignment, the job goes back to Pending Dispatch. The rejection is recorded as an event and in Assignment History; it isn't a resting status.
- **Returned:** applies after Partially Delivered or Failed, when the goods come back to the store.
- **Cancelled** is terminal. Only a Dispatcher or Logistics Manager can set it, and only before Out for Delivery (from Pending Dispatch, Assigned or Accepted).
  - The PRD's roles map to `Delivery Dispatcher` and `Delivery Manager`. There is no "Logistics Manager" role yet, so this mapping is *inferred*.

### Delivery Run (DocType: Delivery Batch)

Draft → Assigned → In Progress → Completed.

**Cancelled** is terminal. Only a Dispatcher or Logistics Manager can set it, and only before In Progress (from Draft or Assigned).

### GPS

The rider app records and sends GPS only while a job is **Out for Delivery** or **Arrived**.

### Mapping from current statuses

All rows are **to implement in Feature D**.

| Current Delivery Job status | Target status |
|---|---|
| Pending | Pending Dispatch |
| Dispatched | Assigned |
| Accepted | Accepted |
| En Route | Out for Delivery |
| Arrived | Arrived |
| In Progress | Arrived (merged) |
| Completed | Delivered |
| Failed | Failed |
| Cancelled | Cancelled (Dispatcher or Logistics Manager only, before Out for Delivery) |
| — | Partially Delivered (new) |
| — | Returned (new) |
| — | Rejected (new: transition back to Pending Dispatch, not a stored status) |

| Current Delivery Batch status | Target Delivery Run status |
|---|---|
| Draft | Draft |
| Ready | Draft (merged) |
| Dispatched | Assigned |
| In Progress | In Progress |
| Completed | Completed |
| Cancelled | Cancelled (Dispatcher or Logistics Manager only, before In Progress) |

## PRD terms

| PRD term | LedgerCtrl term |
|---|---|
| Pending Dispatch, Assigned, Accepted, Arrived, Delivered, Partially Delivered, Failed, Returned | Same names (job statuses) |
| In Progress (job level) | Out for Delivery |
| Completed | The Delivery Run is closed (run status Completed) |
| Delivery Run | Delivery Batch (shown as "Delivery Run") |
| Delivery Run Stop | Delivery Job |
| Delivery Driver | Rider Profile |
| Delivery Proof | Proof of Delivery |
| Driver Shift | Rider Shift |

## Rule: Delivery Notes are read-only to delivery execution

Delivery execution **never closes, cancels or changes a submitted Delivery Note**. Delivery state lives on the Delivery Job and its child records.

The existing OTP hooks on Delivery Note (`ledgerctrl/ledgerctrl/api/delivery_note_events.py`) must be reviewed against this rule in Feature D.
