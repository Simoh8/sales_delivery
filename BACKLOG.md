# Backlog

Known issues we've chosen not to fix yet.

- **`avg_stops_per_trip` reports the wrong value.** `ledgerctrl/ledgerctrl/api/analytics_api.py:454` returns `avg_stops_per_trip`, but the value comes from `AVG(waiting_duration)` over completed Delivery Job Stops (query at lines 432–436). So the Command Center's Analytics "Stops/trip" tile (`frontend/src/pages/Analytics.jsx:139`) shows average waiting minutes, not stops per trip. The query also ignores the report's date range.
- **Rider endpoints should also require the Delivery Rider role (roles/permissions feature).** `rider_api` and `delivery_ops_api` only check that the user has an Active Rider Profile (`_require_rider`). They never check the `Delivery Rider` role.
- **JWT login also creates a Frappe session via `post_login`; review.** `login_api.user_logn` calls `LoginManager.post_login()` even when `use_jwt=1`, so every app login leaves an unused desk session.
- **Dispatcher buttons for the lifecycle (Command Center).** These endpoints have no UI yet:
  - `command_center_api.cancel_delivery`, `redispatch_delivery` (Failed → Pending Dispatch) and `mark_returned`;
  - `unassign_delivery` for Accepted jobs.
- **Create a Sales Return for undelivered quantities** (ERPNext sales process; never modify the original Delivery Note). Partially Delivered jobs record the undelivered quantities, but stock and invoicing still reflect the full Delivery Note.
- **Riders can read Pending Dispatch Delivery Jobs** through the Employee user-permission quirk: jobs with no driver aren't restricted. Fix in roles/permissions (Feature M).
- **Remove the legacy Delivery Note OTP custom fields** (`custom_otp_code`, `custom_user_otp`, `custom_otp_verified`): hidden, read-only and cleared since Feature J part 1. Drop them and the `create_delivery_note_otp_fields` patch together.
- **Automatic delivery pricing** (distance, zone or order value): post-MVP (PRD section 9). Feature F only supports a flat fee entered on the Delivery Note.
- **Address coordinates (map picker / geocoding):** with the GPS / maps feature. Job creation already reads Address `custom_latitude` / `custom_longitude` if they exist; the older `address_map.js` would fill them, but the fields aren't created yet.
- **Keep a job's payment in sync with later Sales Invoices / Payment Entries:** payment status and the amount to collect are set when the job is created.
- **Acknowledge "Delivery Note cancelled" flags:** `dn_cancelled` stays set; add a dispatcher action to resolve it so the dashboard count can go back to 0.
- **Google Maps API key is hard-coded** in `ledgerctrl/hooks.py` `app_include_js` (key begins `AIzaSy`). Restrict or rotate it and load it from site config.
- **Vehicle volume (m³) for Delivery Runs:** only weight is checked against the vehicle's capacity (Feature I). Add a volume capacity and item volumes if bulky goods need it.
- **Route optimisation for Delivery Runs** (post-MVP): stop order is set by hand; the run's distance is the jobs' estimates or a straight line.

## Frozen-area leaks on kept pages (later feature: remove frozen widgets)

These pages are still in the Command Center menu (see `SCOPE.md`) but show widgets, filters or fields from frozen areas: zones, SLAs, costs and revenue, fuel, maintenance, inspections, earnings, and Delivery Job Stops. Paths are relative to `ledgerctrl/frontend/src/`.

- **Command Center:** "In maintenance" KPI (`pages/CommandCenter.jsx:97`); Delivery Zone overlay on the map (`pages/CommandCenter.jsx:65-69`, `:116`).
- **Analytics:**
  - Delivery tab cost KPIs: Avg delivery cost, Delivery revenue, Delivery expenses (`pages/Analytics.jsx:78-80`).
  - Delivery tab SLA: SLA compliance chart (`:116`), "SLA breaches" (`:137`).
  - "Stops/trip" (`:139`, see the bug above).
  - The whole fleet tab: fuel trends, fuel consumption and expenses, maintenance, cost/km, cost/delivery (`:201-214`).
- **Live Map:** draws active Delivery Zones (`pages/LiveMapPage.jsx:35-36`, `:55`).
- **Dispatch Board:** zone filter and zone label on job cards (`pages/Dispatch.jsx:18`, `:32-33`, `:62`, `:99`).
- **Delivery Jobs list:** Zone filter, SLA column, Total column (`pages/pageConfigs.jsx:18`, `:28`, `:30`).
- **Delivery Exceptions list:** Zone column (`pages/pageConfigs.jsx:103`).
- **Delivery snapshot:** SLA badge and Zone (`components/snapshots/DeliverySnapshot.jsx:58`, `:64`); Stops section, built from the frozen Delivery Job Stop (`:210-220`).
- **Rider snapshot:** Earnings tab and its data load (`components/snapshots/RiderSnapshot.jsx:64`, `:132`, `:144`); "no zone" text in the job list (`:212`).
- **Vehicles page:** Fuel column (`pages/Fleet.jsx:70`).
- **Vehicle snapshot:** fuel cost, fuel efficiency, maintenance cost, cost/delivery KPIs (`components/snapshots/VehicleSnapshot.jsx:60-64`); fuel type (`:75`); latest inspection panel (`:115-122`).
- **Reports pages** (`pages/Reports.jsx`):
  - Delivery Reports: Delivery SLA Report (`:11`), Delivery Expense Report (`:14`), Delivery Profitability Report (`:15`), Delivery Zone Performance Report (`:16`).
  - Fleet Reports: Fuel Consumption Report (`:25`), Vehicle Maintenance Report (`:26`), Vehicle Operating Cost Report (`:27`).

**All 15 ledgerctrl reports currently fail**, frozen or not, with "Must specify a Query to run". Each one is a `Query Report` with an empty `query`. Their JS filter definitions also have `fieldname` and `label` swapped.
