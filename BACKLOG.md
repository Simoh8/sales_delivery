# Backlog

Known issues we've chosen not to fix yet.

- **`avg_stops_per_trip` reports the wrong value.** `ledgerctrl/ledgerctrl/api/analytics_api.py:451` returns `avg_stops_per_trip`, but the value comes from `AVG(waiting_duration)` over completed Delivery Job Stops (query at lines 429–433). So the Command Center's Analytics "Stops/trip" tile (`frontend/src/pages/Analytics.jsx:139`) shows average waiting minutes, not stops per trip. The query also ignores the report's date range.
