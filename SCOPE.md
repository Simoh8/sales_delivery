# LedgerCtrl scope: Retail MVP

Scope source: **"MVP Product Requirements Document: Next Mile Delivery App for ERPNext"**. The PRD is not in this repository, so it is cited by title only.

## Retail model

A store or retail company uses ERPNext to deliver its own customers' orders with its own riders and vehicles. A submitted Delivery Note marked **Deliver to customer** becomes a Delivery Job; otherwise the customer collects from the store. A dispatcher assigns the job to a rider, alone or grouped into a Delivery Run, and the rider delivers it and captures proof of delivery.

The MVP has **no** warehouse or pickup travel tracking, and **no** courier economics: no delivery pricing, costs, margins or rider earnings. The one exception is an optional, flat **delivery fee** entered on the Delivery Note and invoiced by ERPNext (Feature F). Zone and SLA management are frozen too.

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
- **Fields on kept DocTypes:** the cost, revenue and profitability fields stay in the schema, but no MVP screen relies on them. On Delivery Job these are `actual_delivery_cost`, `delivery_revenue`, `delivery_zone` and `sla_status`. (`customer_delivery_charge` is **no longer frozen**: it holds the Delivery Note's delivery fee, labelled "Delivery fee"; Feature F.)
- **Command Center pages:** Delivery Trips, Rider Earnings, Vehicle Inspections, Fuel Management, Maintenance, Delivery Zones, Delivery Hubs, Delivery Expenses, Delivery Costs, Delivery Profitability, Delivery SLAs. (The 15 pre-MVP reports, including the cost, revenue, profitability, fuel, maintenance, zone and SLA ones, were deleted in Feature N: they all failed, being Query Reports with no query.)
- **Known leaks:** frozen widgets that still appear on kept pages are listed in `BACKLOG.md`.

### To build

- **Delivery Asset:** reusable items that go out with deliveries, such as crates or cool boxes.
- **Asset Handover:** recording when assets are issued and returned.
- **Delivery Incident:** reporting incidents during a delivery.
- **Company settings:** per-company delivery settings.

## Delivery lifecycle (implemented in Feature D)

The rules live in `ledgerctrl/ledgerctrl/lifecycle.py`. Every status change goes through `DeliveryJob.transition`, which:
- checks the transition and the actor's role;
- stamps server time (system timezone);
- appends a Delivery Event with the actor, the device time, the location and the `client_event_id`;
- keeps Assignment History, Delivery Attempts, rider availability and the Delivery Run up to date.

No other code sets Delivery Job.status, and a test enforces this.

### Delivery Job

```mermaid
stateDiagram-v2
    [*] --> PendingDispatch
    PendingDispatch --> Assigned : assign (dispatcher)
    PendingDispatch --> Cancelled : cancel (dispatcher)
    Assigned --> Accepted : accept (rider)
    Assigned --> PendingDispatch : reject (rider) / unassign (dispatcher)
    Assigned --> Cancelled : cancel (dispatcher)
    Accepted --> OutForDelivery : start (rider)
    Accepted --> PendingDispatch : unassign (dispatcher)
    Accepted --> Cancelled : cancel (dispatcher)
    OutForDelivery --> Arrived : arrive (rider)
    OutForDelivery --> Failed : fail (rider)
    Arrived --> Delivered : proof of delivery (rider)
    Arrived --> PartiallyDelivered : proof of delivery (rider)
    Arrived --> Failed : fail (rider)
    Failed --> Returned : return (rider or dispatcher)
    Failed --> PendingDispatch : re-attempt (dispatcher)
    Delivered --> [*]
    PartiallyDelivered --> [*]
    Returned --> [*]
    Cancelled --> [*]
```

| From | To | Who | Notes |
|---|---|---|---|
| Pending Dispatch | Assigned | Dispatcher, Manager | Needs a rider; vehicle optional. A standalone job needs a rider with no other active job unless `allow_multiple_active_deliveries` is on; jobs in a run are exempt. |
| Pending Dispatch | Cancelled | Dispatcher, Manager | Reason required. |
| Assigned | Accepted | Assigned rider | |
| Assigned | Pending Dispatch | Assigned rider (reject, reason required) or Dispatcher, Manager (unassign) | Clears rider, driver, employee and vehicle. Assignment History becomes Rejected or Unassigned. |
| Assigned | Cancelled | Dispatcher, Manager | Reason required. |
| Accepted | Out for Delivery | Assigned rider | "Goods loaded, leaving the store". The rider becomes Busy. |
| Accepted | Pending Dispatch | Dispatcher, Manager (unassign) | Same clean-up as above. No unassign once the job is Out for Delivery. |
| Accepted | Cancelled | Dispatcher, Manager | Reason required. |
| Out for Delivery | Arrived | Assigned rider | |
| Out for Delivery / Arrived | Failed | Assigned rider | Reason from: Customer unavailable, Customer rejected delivery, Wrong address, Damaged goods, Other ("Other" needs notes). Records a Delivery Attempt. |
| Arrived | Delivered / Partially Delivered | Assigned rider, **only through `submit_proof_of_delivery`** (its `outcome`) | Records a successful Delivery Attempt. |
| Failed | Returned | Assigned rider, Dispatcher, Manager | Goods back at the store. |
| Failed | Pending Dispatch | Dispatcher, Manager (re-attempt) | The next trip records a new Delivery Attempt. |

- **Terminal statuses:** Delivered, Partially Delivered, Returned and Cancelled.
- **Roles** (see "Roles and access" below):
  - Dispatcher = the `Dispatcher` role. Manager = `Logistics Manager` or `System Manager`, and can do anything a dispatcher can.
  - A `System` actor exists for Administrator only (demo data, patches, test fixtures). It still follows the table and can't reach Delivered without proof of delivery.
- **Timestamps** (server time):

  | Status | Field |
  |---|---|
  | Assigned | `dispatched_at` (label "Assigned At") |
  | Accepted | `accepted_at` |
  | Out for Delivery | `en_route_at` (label "Out for Delivery At") |
  | Arrived | `arrived_at` |
  | Delivered / Partially Delivered | `completed_at` (label "Delivered At") |
  | Failed | `failed_at` |
  | Returned | `returned_at` |
  | Cancelled | `cancelled_at` |

  The rider's device time is stored separately on the Delivery Event (`device_time`).

### Rider app API

The full contract, with every request, response and error body, is [docs/rider_api_contract.md](docs/rider_api_contract.md). Summary:

`rider_api.submit_job_event(delivery_job, action, client_event_id, device_time, lat, lng, reason, notes)`, with action one of accept, reject, start, arrive, fail or return.
- **Idempotent:** re-sending a `client_event_id` returns the original result.
- **Success:** `{ok, job: {name, status, timestamps}, event_id, duplicate}`.
- **Errors (all rider endpoints):** `{ok: false, error, message}` with 403 `forbidden`, 404 `not_found`, 409 `invalid_transition` / `event_id_conflict` / `on_delivery`, 422 `validation_error`.
- **Rules for the app:** `rider_api.get_lifecycle_meta` returns the allowed actions per status (derived from the transition table) and the failure reasons; `get_my_deliveries` includes the lifecycle timestamps and `allowed_actions` per job.
- **Old endpoints:** `update_job_status` and `create_delivery_attempt` are deprecated wrappers over it.

### Rider availability (implemented)

- **Availability** is what the rider or a dispatcher sets: Available, On Break or Offline ("Off duty"). **Busy** is set only by the lifecycle (Out for Delivery) and cleared when the job ends. A rider with no record is Off duty.
- **Location freshness** (minutes since the last ping) is shown separately ("last seen …") and only fades the Live Map marker. It never changes availability or who can be assigned.
- **Assignment:** refused for Off duty, On Break or Unavailable riders; the one-active-standalone-job rule still applies when `allow_multiple_active_deliveries` is off.
- **Changing it:** the rider (`rider_api.set_availability`) or a Delivery Dispatcher, Supervisor, Manager or System Manager (`command_center_api.set_rider_availability`, the selector on the Dispatch Board). While the rider holds a job that is Out for Delivery, Arrived or Failed, every change is refused (409 `on_delivery`).

### Delivery Run (DocType: Delivery Batch) (Feature I)

A dispatcher groups Pending Dispatch deliveries into one run for one rider and one vehicle, in a stop order they set by hand. There is no route optimisation (post-MVP). In the Command Center, the Delivery Runs page and the Dispatch Board have **New run**; each unassigned card has **Add to run**. The rules live on `DeliveryBatch` and in `ledgerctrl/ledgerctrl/runs.py`, and the endpoints are in `api/runs_api.py`.

- **Draft:** the date, rider, vehicle, stops and stop order can be edited. The jobs stay Pending Dispatch but are **reserved**: their `delivery_batch` is set, they leave the unassigned list, and they can't be assigned on their own. The stop order is the order of the rows (`stop_sequence` = 1, 2, …).
- **Dispatch** (Draft → Assigned) is all or nothing. It needs all of the following:
  - a rider who is active and not Off duty or On Break (Busy is allowed);
  - a vehicle that isn't Maintenance or Inactive, isn't on another Assigned or In Progress run, isn't assigned to another rider, and didn't fail its latest inspection;
  - a known weight within capacity;
  - every stop still Pending Dispatch with no rider.

  Then every stop goes to Assigned with the run's rider and vehicle, the run goes to Assigned, and the vehicle goes to Assigned. If anything fails, nothing changes.
- **Warnings** need confirming before dispatch: stops with no address, items with no weight, or a vehicle with no capacity set. They never block.
- **Weight:** qty × the item's unit conversion × Item `weight_per_unit`, converted to kg through UOM Conversion Factor. Items that can't be weighed are listed as "weight unknown". Only the known weight is checked against the vehicle's `custom_capacity_kg`, and going over it blocks dispatch. Volume isn't checked (BACKLOG).
- **Assigned / In Progress:**
  - A dispatcher can add stops. They're assigned straight away, after the same checks as dispatch: capacity uses the open stops plus the new ones, and warnings cover the new stops only. If anything fails, nothing is added.
  - A dispatcher can remove a stop that is still Assigned or Accepted. The run's only stop can't be removed; cancel the run instead.
  - Riders accept stops one by one.
- **Leaving a run:**
  - A job that goes back to Pending Dispatch leaves an Assigned or In Progress run (`DeliveryBatch.release_job`, called from `DeliveryJob.transition`). This covers a rider rejecting it, a dispatcher unassigning, reassigning or removing it, and a dispatcher re-dispatching it after it Failed.
  - A job cancelled while its run is a Draft leaves the Draft.
  - A dispatched run left with no stops is cancelled.
- **In Progress** when the first stop is Out for Delivery. **Completed** when every stop is terminal; Failed isn't terminal until the goods are Returned. Completed frees the vehicle (back to Available).
- **Cancelled:** a Dispatcher or Manager, only before In Progress, with a reason. Its Assigned and Accepted stops go back to Pending Dispatch and leave the run; the vehicle is freed. The run keeps its rows as history.
- **Single assignments** also refuse a vehicle in Maintenance or Inactive, but they never change a vehicle's status.
- **Vehicle fields:** Vehicle `custom_capacity_kg` and `custom_vehicle_status` (Available / Assigned / Maintenance / Inactive). Assigned is set and cleared by runs; Maintenance and Inactive are set by hand.
- **Desk edits:** a dispatched run's status, stops, rider and vehicle change only through these actions. Delivery Riders can read runs but not edit them.
- **Dispatcher actions on one delivery** (delivery snapshot): Cancel delivery (reason; Pending Dispatch, Assigned or Accepted), Unassign (Assigned or Accepted), Reassign, Re-dispatch (Failed → Pending Dispatch), Mark returned (Failed → Returned). They show only when the job's status allows them and the user is a Delivery Dispatcher, Supervisor or Manager; the server checks the same through the lifecycle.
- **No address:** a job with neither an Address nor address text gets a red "No address" badge on the Dispatch Board, in the run editor and on run stops. It's allowed, but dispatching a run with such stops (or adding one to a dispatched run) asks for confirmation.
- **Rider app:** `rider_api.get_my_runs`; `get_my_deliveries` returns `stop_sequence` and lists run stops in order. Draft runs are never shown to riders.
- **Delivery Trip** (ERPNext) stays frozen: runs never create or link one.

### Riders and vehicles (Feature G)

PRD module 3 (Delivery Driver = Rider Profile) and module 4 (Vehicle = ERPNext Vehicle, plus custom fields).

- **Registering and editing:** Delivery Managers and System Managers do this from the Command Center (`api/fleet_api.py`).
  - **Add rider** creates the User (Delivery Rider role), the Employee and the Rider Profile in one transaction. It refuses an email that already has a User or an Employee link.
  - **Login:** a welcome email with a set-password link; or, in developer mode with no outgoing email account, a temporary password shown once.
  - **Profile photo:** `Employee.image`, stored as a private file attached to the Rider Profile.
- **Rider fields:** licence number, class and expiry; National ID is `identification_number`.
- **Vehicle fields:**
  - standard ERPNext fields: registration = `license_plate` (also the record's name), make, model, odometer = `last_odometer`, fuel type, insurance company, policy number, insurance expiry = `end_date`;
  - our custom fields: `vehicle_type` (Bicycle, Motorcycle, Car, Van, Pickup, Truck, Lorry, Other), `custom_capacity_kg`, `custom_capacity_m3` (stored only), `custom_inspection_expiry` and `custom_vehicle_status`;
  - fuel type and fuel unit are optional (bicycles).
- **Expiry:** an expired driving licence, vehicle insurance or inspection blocks single assignment, reassign, run dispatch and adding to a run. For runs, it's checked against the run's date. Expiry within Delivery Settings `expiry_warning_days` (default 30) shows an amber badge; no date on file shows a grey badge and never blocks.
- **Rider status:** only Active riders can be assigned. Leaving Active (Inactive, Suspended, On Leave):
  - is refused while the rider holds goods;
  - unassigns their Assigned and Accepted jobs through the lifecycle (run stops leave their runs);
  - sets them Off duty;
  - Inactive also disables their login (re-enabled when they're Active again). Suspended and On Leave keep the login, but the rider API refuses them.
- **Vehicle status:** Available, Maintenance or Inactive, set by hand. Assigned is set only by Delivery Runs. The status can't be changed by hand while the vehicle is on an Assigned or In Progress run.
- **Permissions:** Rider Profile is read-only for Delivery Riders, Dispatchers and Supervisors.

### Delivery equipment (Feature H)

PRD module 4, company assets. Accounting and depreciation stay in ERPNext; a Delivery Asset can optionally link to an ERPNext Asset.

- **Delivery Asset:** `asset_code` (unique; also the ID), `asset_name`, `asset_type`, `serial_number`, `company`, `condition` (Good / Damaged / Under repair), `status` (Available / Assigned / Lost / Retired), `assigned_rider`, `assigned_vehicle`. An asset is with at most one rider and/or one vehicle.
- **Changes go through `ledgerctrl.assets.change_asset`:** status, condition and holder change only there. Each change writes an append-only **Asset Handover** row (action, from/to rider and vehicle, condition, reason, who, when). Direct edits are refused, and the history can't be edited or deleted. Registering an asset writes a "Register" row.
- **Actions:**
  - Assign: only Available assets. Lost and Retired can't be assigned; Damaged needs a confirmation; Under repair is refused.
  - Return: also for a Lost asset, which records it as found.
  - Transfer.
  - Report damage and Report missing: reason required.
  - Send for repair and Retire: reason required.
  - Repair complete.
- **Roles:**
  - Delivery Managers and System Managers register and edit assets, and are the only ones who can send for repair, mark repaired or retire.
  - Dispatchers and Supervisors assign, return, transfer, and report damage or loss.
  - Analysts read only.
  - Riders read their own equipment through `rider_api.get_my_equipment`.
- **Command Center:** an Equipment page (FLEET). Rider and vehicle snapshots show their current equipment; the run page shows the rider's and vehicle's equipment, read-only.

### Delivery Settings in the Command Center

The Settings page shows only the MVP settings, grouped as follows:
- **Delivery jobs:** create jobs automatically, deliver to customer by default, allow multiple active deliveries.
- **Proof of delivery:** delivery code, photograph, signature.
- **Delivery fee:** charge item, default fee.
- **Store location:** latitude and longitude, set on a map.

Delivery Managers and System Managers can edit them (`command_center_api.update_delivery_settings`). Any other key refuses the whole save. Everyone else sees them read-only.

`DeliverySettings.validate` checks every save, desk included: the charge item must be an enabled non-stock item, the fee must be ≥ 0, and the coordinates must be in range (0, 0 means no store location).

These settings are desk-only:
- **Frozen:** maintenance reminder, document expiry and SLA alert settings.
- **Not used by the MVP screens:** recipient confirmation, overlapping shifts and multiple vehicle assignments.

### GPS (implemented)

`rider_api.update_location` writes a GPS Log only for the caller's own job, and only while it is **Out for Delivery** or **Arrived**:
- another rider's job gets 403;
- any other status gets 409.

Without a job, it only updates the rider's last known location.

### Status conversion

The patch `ledgerctrl.patches.retail_lifecycle_statuses` converts existing data:

| Old Delivery Job status | New |
|---|---|
| Pending | Pending Dispatch |
| Dispatched | Assigned |
| En Route | Out for Delivery |
| In Progress | Arrived |
| Completed | Delivered |
| Accepted, Arrived, Failed, Cancelled | Unchanged |

| Old Delivery Batch status | New |
|---|---|
| Ready | Draft |
| Dispatched | Assigned |
| Draft, In Progress, Completed, Cancelled | Unchanged |

## Roles and access (Feature M)

The PRD's four roles, plus one optional reporting role. Every check goes through `ledgerctrl/ledgerctrl/roles.py`: code asks for a **capability**, never a role name. The Command Center gets the same capabilities from `command_center_api.get_session_context` (and the login responses); desk forms get them in `frappe.boot.ledgerctrl_capabilities`.

| PRD role | Frappe role | Capabilities |
|---|---|---|
| System Administrator | `System Manager` | all except `use_rider_app` |
| Logistics Manager | `Logistics Manager` | `view_command_center`, `dispatch`, `manage_fleet`, `hand_out_equipment`, `manage_equipment`, `edit_settings`, `view_reports` |
| Dispatcher | `Dispatcher` | `view_command_center`, `dispatch`, `hand_out_equipment`, `view_reports` |
| Driver | `Driver` | `use_rider_app` (rider app only; no desk) |
| (optional reporting) | `Delivery Analyst` | `view_command_center`, `view_reports` (read-only) |

- **Old roles (deprecated):** `Delivery Dispatcher`, `Delivery Supervisor`, `Delivery Rider` and `Fleet Supervisor` stay installed but grant nothing. `Delivery Manager` and `Fleet Manager` are ERPNext's own roles: they keep their ERPNext permissions but grant nothing in ledgerctrl. The patch `migrate_to_prd_roles` gave each holder the new role: Delivery Manager and Fleet Manager → Logistics Manager; Delivery Dispatcher, Delivery Supervisor and Fleet Supervisor → Dispatcher; Delivery Rider → Driver. New riders registered in the Command Center get `Driver`.
- Endpoints check roles live (`capability_required`), not from the JWT claims, so a role change applies at once.
- **Command Center:** menu items, pages and buttons show by capability (Analytics, Reports and Rider Performance need `view_reports`; the Dispatch Board and the run editor need `dispatch`). A page the user can't use, or a 403 from the server, shows "You don't have access to this page" instead of an error. The header shows the user's PRD role(s) and company ("All companies" when unrestricted), and the company filter offers only the user's active companies.

**Desk permissions** (R read, W write, C create, D delete; SM System Manager, LM Logistics Manager, DSP Dispatcher, AN Analyst). Writes still go through the code's rules: job status only through `transition()`, asset state only through `change_asset`.

| DocType | SM | LM | DSP | AN | Driver |
|---|---|---|---|---|---|
| Delivery Job | RWCD | RWC | RWC | R | – |
| Delivery Batch (+ Delivery Batch Item) | RWCD | RWCD | RWC | R | – |
| Rider Profile, Rider Shift, Delivery Asset | RWCD | RWC | R | R | – |
| Rider Availability | RWCD | RW | RW | R | – |
| Vehicle (ERPNext; Custom DocPerms) | ERPNext's | RWC | R | R | – |
| Proof of Delivery, Delivery Attempt, Assignment History, GPS Log | R | R | R | R | – |
| Delivery Event, Asset Handover (append-only) | R | R | R | R | – |
| Delivery OTP (append-only) | R | R | – | – | – |
| Delivery Settings | RW | RW | R | R | – |

- **Drivers have no desk access.** The `Driver` role has no DocType permissions and no desk access, `permissions.py` hides every ledgerctrl record from driver-only users, and the `on_login` hook refuses their desk login (and the legacy API-key login). The rider app's JWT login (`user_logn` with `use_jwt`) still works and returns no desk session.

### Company-level data access (PRD acceptance item 12)

- **Who is restricted:** a user with User Permissions on Company sees and acts only on those companies' records. A user without any (System Manager, single-company sites) sees every company; Administrator always does. Riders only ever see their own data through the rider API.
- **One module:** `ledgerctrl/ledgerctrl/companies.py` (`allowed_companies`, `scope`, `check_record`, `add_filter`, `sql_condition`, `check_same_company`).
- **Where it applies:**
  - Desk: `permissions.py` adds the company condition to every ledgerctrl DocType's list query and document check.
  - Command Center: every list (`list_doctype`, filter options), the dashboard and summary numbers, the Dispatch Board, live map, runs, fleet and equipment endpoints, analytics and snapshots.
  - A record of another company answers 404 (as if it didn't exist); asking for another company's numbers is refused (403). The company filter only offers the user's companies (`get_session_context.companies`).
- **Company field:** required on Delivery Job, Delivery Batch, Rider Profile, Delivery Asset and Vehicle (Vehicle through a Property Setter; the `company_access` patch gave records without one the default company). DocTypes without a company field take it from their parent, with no copied column:

  | DocType | Company from |
  |---|---|
  | Delivery Event, Proof of Delivery, Delivery Attempt, Assignment History, GPS Log, Delivery OTP | the Delivery Job |
  | Delivery Batch Item | the Delivery Batch |
  | Asset Handover | the Delivery Asset |
  | Rider Availability, Rider Shift | the Rider Profile |

- **Cross-company refusals:** a rider or vehicle of another company can't take a job (`DeliveryJob._apply_assignment`, so every assign path), be put on a run (`DeliveryBatch.check_companies`; stops must match too), hold an asset (`assets._check_holder`), or be a rider's default vehicle.
- **Global Delivery Settings** apply to every company: System Manager and logistics managers without a Company restriction edit them; a restricted logistics manager edits only their companies' Delivery Company Settings.
- **Not scoped (frozen modules):** fuel, maintenance, expenses and Delivery Job Stops in Analytics, and the frozen DocTypes' Command Center lists (BACKLOG).

### Company settings (PRD module 2)

- **Delivery Company Settings** (one record per company, named after it; Command Center Settings → Companies): `active`, `default_warehouse` (must belong to the company; stored only until returns move stock), `delivery_contact_name`, `delivery_phone`. The logo (`company_logo`) and currency (`default_currency`) are ERPNext's Company fields, shown, not copied.
- **A company with no record is active.**
- **Inactive means:** its Delivery Notes still submit but create no Delivery Job (with a message); manual "Create Delivery Job" and any new Delivery Job are refused; no new runs; it's hidden from company filters and the Add rider / vehicle / asset forms. Jobs and runs already under way finish normally.
- **Rider app:** `get_my_profile` returns the rider's `company`, `support_contact` and `support_phone` (contract section 3).

## Reports (Feature N, PRD section 6)

Six Script Reports (desk report view: filters, chart, Excel export), opened from the Command Center Reports page. Every report needs `view_reports`, shows only the user's companies (Feature M), and reads statuses from `lifecycle` (a test checks no report spells one out). Shared helpers: `ledgerctrl/ledgerctrl/reports.py`.

| Report | One row per | Main columns |
|---|---|---|
| Daily Delivery Report | day | created, dispatched, delivered, partially delivered, failed, returned, cancelled (Delivery Event status changes and job timestamps), success rate, expected vs **"To collect on delivered jobs"** |
| Driver Performance Report | rider | assigned, delivered, partial, failed attempts, rejected, success rate, avg assigned→delivered and arrived→delivered (min), delivery-code overrides, licence state |
| Vehicle Utilisation Report | vehicle | runs, stops, standalone deliveries, days used, weight carried vs capacity (avg load %), distance (actual or est.), status |
| Failed Delivery Report | failed attempt | rider, customer, reason, notes, time, what happened next (goods returned / re-dispatched / then delivered); summary and chart by reason |
| Delivery Turnaround Report | job, or day / rider | Delivery Note → job → assigned → out → arrived → delivered (min); grouped: average and p90 per step, total p50 / p90 |
| Asset Allocation Report | asset | holder (rider / vehicle), condition, status, held since, days held, handovers |

- **"To collect on delivered jobs"** is the amount the customer was due to pay (`cod_expected`) on the jobs delivered that day: the expected amount, not cash received. Capturing the cash actually collected is post-MVP (BACKLOG).
- Filters: date range (not on Asset Allocation), company, rider and vehicle where relevant; Turnaround has Group By; Asset Allocation has type and status.
- **Command Center → Reports** (one menu item, `view_reports`) lists the six with a one-line description; each opens the desk report view in a new tab. `/rider-reports` and `/fleet-reports` redirect there.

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

## Delivery Notes become Delivery Jobs (implemented, Feature F)

- **Opt-in:** a Delivery Job is created on submit **only** when the Delivery Note's **Deliver to customer** box is ticked. Otherwise the customer collects from the store.
  - Delivery Settings > **Deliver to customer by default** ticks the box on new Delivery Notes.
  - **Create delivery jobs automatically** is the global switch.
  - Returns and internal transfers never get a job.
- **One job per Delivery Note**, created as Pending Dispatch:
  - Copied from the Delivery Note: the shipping address (falling back to the customer address) and its text, contact, company, items, totals, instructions and payment.
  - Scheduled date: the linked Sales Order's delivery date when there is one, otherwise the posting date.
  - Coordinates: from Address `custom_latitude` / `custom_longitude` (or `latitude` / `longitude`) only when those fields exist and hold real values.
  - Payment comes from linked submitted Sales Invoices, as the outstanding amount, prorated if an invoice covers several notes. Without an invoice: Unpaid, collect the total.
  - An amended Delivery Note gets its own job.
- **Failures never block the submit:** they are logged ("Delivery Job from Delivery Note") and shown, and the **Create Delivery Job** button fixes it.
  - The button is for dispatchers and managers, on any submitted note without a job, ticked or not.
  - `delivery_jobs.backfill_delivery_jobs` (dry run, `treat_as_delivery`) covers older notes.
- **Cancelling the Delivery Note:**
  - A job that is Pending Dispatch, Assigned or Accepted is cancelled as the System actor (`lc.as_system()`). The reason is "Delivery Note cancelled"; the rider stays on the job for history, and the Assignment History records Unassigned.
  - A later job is left alone, flagged `dn_cancelled`, and gets an Exception event. Dispatchers see it on the Exceptions page ("Delivery Note cancelled" tab), the delivery snapshot and the dashboard.
  - A dispatcher **acknowledges** the flag once they've dealt with it (`command_center_api.acknowledge_dn_cancelled`: the snapshot banner or the Exceptions tab). This records `dn_cancel_acknowledged_by` / `_at` and an Exception event. `dn_cancelled` stays set as history, but the job leaves the dashboard count and the tab, and moves to the "DN cancelled – acknowledged" tab (Feature I).
- **Delivery fee (optional, flat; ERPNext invoices it):**
  - Delivery Settings > **Delivery charge item** (a non-stock service item) and **Default delivery fee**.
  - On the Delivery Note, **Charge delivery fee** + **Delivery fee** keep one item row for that item, before submit only.
  - The job stores the fee in `customer_delivery_charge` ("Delivery fee") and doesn't list it as goods. The amount to collect counts it once, because it's already in the Delivery Note total.

## Rule: Delivery Notes are read-only to delivery execution

Delivery execution **never closes, cancels or changes a submitted Delivery Note**. Delivery state lives on the Delivery Job and its child records.

Our code never writes a Delivery Note, apart from the delivery-fee item row the user asks for **before** submitting (Feature F). The old "Close with OTP" desk button, which closed and saved submitted Delivery Notes, is removed.

**Implemented (Features D and J part 1):**
- Delivery Notes get no delivery code. The submit hook is gone, and the legacy `custom_otp_*` fields are hidden, read-only and cleared.
- `close_delivery_note_with_otp` is retired (409 `deprecated`).
- A test checks that the Delivery Note's status, docstatus and modified are unchanged after delivery.

### Customer delivery code (implemented, Feature J part 1)

- When the rider has **Arrived**, `rider_api.request_delivery_otp` texts the customer a 6-digit code: valid 10 minutes, resend after 60 seconds, at most 5 sends per job.
- The code is stored only as an HMAC (Delivery OTP, one record per send). It is never returned and never written to SMS Log, Error Log, Delivery Event or Proof of Delivery.
- `delivery_ops_api.submit_proof_of_delivery` checks it: 5 wrong tries lock the code. Delivery Settings > **Require customer delivery code** (`require_otp`) decides whether a code is needed.
- A dispatcher can allow one arrival to complete without a code ("Allow without code" in the delivery snapshot, with a reason). The Proof of Delivery records the method (`OTP` / `Dispatcher override` / `Not required`), the dispatcher and the reason.
- In developer mode without SMS, the code goes to the bench console and the Delivery Job form (dispatcher roles), never to a log.
- Full API: [docs/rider_api_contract.md](docs/rider_api_contract.md), sections 9–12.

### Delivery evidence and partial deliveries (implemented, Feature J part 2)

- **Uploads:** `rider_api.upload_pod_file` takes up to 3 photos and a PNG signature per completion.
  - Arrived jobs only, the rider's own job only.
  - JPEG, PNG or WebP up to 5 MB, checked from the image bytes.
  - Stored as private Files on the Delivery Job, re-saved without EXIF. Photos are downscaled to 1600 px on the longest side.
  - Unused uploads are deleted after 7 days (daily job).
- **Requirements:** `submit_proof_of_delivery` enforces Delivery Settings' **Require Delivery Photograph** and **Require Customer Signature** (`photo_required`, `signature_required`).
- **Partially Delivered** records delivered and undelivered quantities for every item, on the Delivery Job Items and on the Proof of Delivery. Full deliveries record delivered = ordered.
- **Holding goods** is defined once (`lifecycle.holds_goods`): Out for Delivery, Arrived, Failed, or Partially Delivered with `return_status = Pending`.
  - The rider stays On delivery (Busy) until the undelivered items are confirmed back, by the rider (`return_items`) or a dispatcher (`mark_items_returned`).
  - Who confirmed it and when are recorded.
- **Delivery Note Connections** show Delivery Job and Proof of Delivery (`override_doctype_dashboards`). The Delivery Note itself is never changed.
- **Staff read access:** Dispatchers, Logistics Managers and Analysts can read Delivery Jobs (read and report only), so they can open delivery photos and see the Connections.
