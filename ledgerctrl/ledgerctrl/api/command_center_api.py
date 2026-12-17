"""Fleet Command Center APIs.

Read/aggregation endpoints powering the React Fleet Command Center, plus
dispatch actions (assign / unassign delivery). All endpoints require JWT
authentication and enforce delivery/fleet manager roles where appropriate.
"""

import json
import math

import frappe
from frappe import _
from frappe.utils import nowdate, getdate, add_days, now_datetime, get_datetime

from ledgerctrl.ledgerctrl import companies, roles
from ledgerctrl.ledgerctrl.api.decorators import capability_required, jwt_required
from ledgerctrl.ledgerctrl.api import analytics_api
from ledgerctrl.ledgerctrl import lifecycle as lc
from ledgerctrl.ledgerctrl import runs
from ledgerctrl.ledgerctrl import fleet
from ledgerctrl.ledgerctrl.doctype.rider_availability import rider_availability as ra
from ledgerctrl.ledgerctrl.doctype.delivery_otp import delivery_otp as otp_lib


# Open work on the board: waiting for dispatch or held by a rider.
ACTIVE_JOB_STATUSES = [lc.PENDING_DISPATCH, *lc.ACTIVE_STATUSES]
TERMINAL_JOB_STATUSES = lc.TERMINAL_STATUSES


# Doctypes exposed through the generic list endpoint.
LISTABLE_DOCTYPES = {
    "Delivery Job",
    "Delivery Batch",
    "Delivery Batch Item",
    "Delivery Asset",
    "Asset Handover",
    "Delivery Attempt",
    "Delivery Event",
    "Delivery Job Stop",
    "Proof of Delivery",
    "Assignment History",
    "Delivery Expense",
    "Rider Profile",
    "Rider Shift",
    "Rider Availability",
    "Rider Zone",
    "Rider Document",
    "Fleet Assignment",
    "Vehicle Inspection",
    "Fuel Log",
    "Delivery Zone",
    "Delivery SLA",
    "Delivery Settings",
    "Vehicle",
    "Vehicle Maintenance Record",
    "Delivery Trip",
    "Company",
}


def _manager_guard():
    """Command Center access (roles.VIEW_COMMAND_CENTER), checked inside the
    endpoint as well as by the decorator (tests call the unwrapped functions)."""
    roles.require(roles.VIEW_COMMAND_CENTER)


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_session_context():
    """Who the Command Center user is and what they may do: PRD role labels
    and capabilities (ledgerctrl/roles.py). The UI shows menus and buttons
    from `capabilities`, never from role names."""
    _manager_guard()
    user = frappe.session.user
    return {
        "success_key": 1,
        "user": user,
        "full_name": frappe.utils.get_fullname(user),
        "roles": sorted(roles.roles_of(user) & set(roles.ROLE_LABELS)),
        "role_labels": roles.role_labels(user),
        "capabilities": roles.capabilities(user),
        # Company-level access: the companies this user sees (all of them when
        # unrestricted); the Command Center's company filter offers only these.
        "company_restricted": companies.is_restricted(user),
        "companies": frappe.get_all("Company", filters={"name": ["in", companies.choices(user) or [""]]},
                                    fields=["name", "company_name", "default_currency", "company_logo"],
                                    order_by="name asc"),
    }


def _date_range(frm=None, to=None, default_days=30):
    frm = getdate(frm) if frm else getdate(add_days(nowdate(), -default_days))
    to = getdate(to) if to else getdate(nowdate())
    if frm > to:
        frm, to = to, frm
    return frm, to


def _haversine_km(lat1, lon1, lat2, lon2):
    if None in (lat1, lon1, lat2, lon2):
        return None
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.asin(math.sqrt(a)), 2)


def _latest_availability():
    """{rider: open Rider Availability record}. Missing rider = Offline."""
    return ra.current_availability_map()


def _latest_gps_for_riders():
    """Latest GPS Log per employee (joined through Rider Profile)."""
    rows = frappe.db.sql(
        """
        SELECT g.driver, g.latitude, g.longitude, g.speed, g.location_accuracy,
               g.timestamp, g.delivery_job, g.vehicle
        FROM `tabGPS Log` g
        JOIN (
            SELECT driver, MAX(name) mx FROM `tabGPS Log`
            WHERE driver IS NOT NULL GROUP BY driver
        ) x ON x.driver = g.driver AND x.mx = g.name
        """,
        as_dict=True,
    )
    return {r.driver: r for r in rows}


def _rider_live_status(avail, gps, now=None):
    """(display status, stale, last_seen) for a rider.

    The display status is the rider's availability only. How old the last
    location is (stale / last_seen) is reported separately and must never
    change availability or assignability; it only affects the map marker.
    """
    status = ra.availability_of(avail)
    display = "Offline" if status == ra.UNAVAILABLE else status
    seen = ra.last_seen(avail, gps)
    return display, ra.is_stale(seen, now), seen


def _str_or_none(value):
    return str(value) if value else None


def _valid_latlng(lat, lng):
    """A usable map coordinate: numeric, in range, and not the 0,0 placeholder."""
    try:
        lat, lng = float(lat), float(lng)
    except (TypeError, ValueError):
        return False
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return False
    return not (abs(lat) < 1e-6 and abs(lng) < 1e-6)


# --- Rider board groups ------------------------------------------------------
# Jobs a rider has accepted responsibility for but not left with yet.
WAITING_STATUSES = [lc.ASSIGNED, lc.ACCEPTED]
# Jobs where the rider holds the goods (Failed: until they're Returned).
HOLDING_STATUSES = list(ra.HOLDING_STATUSES)
BOARD_GROUPS = ("available", "assigned", "on_delivery", "off_duty")


def _rider_jobs_map(riders, extra_fields=()):
    """{rider: [job rows]} for Assigned and Accepted jobs and every job where
    the rider holds goods (lc.holds_goods), matched by Rider Profile or
    driver Employee."""
    emp_to_rider = {r.employee: r.name for r in riders if r.get("employee")}
    fields = ["name", "rider_profile", "driver", "status", "return_status", *extra_fields]
    rows = frappe.get_all(
        "Delivery Job",
        filters={"status": ["in", WAITING_STATUSES + HOLDING_STATUSES]},
        fields=fields, order_by="name asc",
    ) + frappe.get_all(
        "Delivery Job",
        filters={"status": lc.PARTIALLY_DELIVERED, "return_status": lc.RETURN_PENDING},
        fields=fields, order_by="name asc",
    )
    returning = _returning_qty([j.name for j in rows if j.status == lc.PARTIALLY_DELIVERED])
    for j in rows:
        j.returning_qty = returning.get(j.name)
    out = {}
    for j in rows:
        key = j.rider_profile or emp_to_rider.get(j.driver)
        if key:
            out.setdefault(key, []).append(j)
    return out


def _returning_qty(job_names):
    """{job: total undelivered quantity} for Partially Delivered jobs."""
    if not job_names:
        return {}
    rows = frappe.get_all(
        "Delivery Job Item",
        filters={"parent": ["in", job_names], "parenttype": "Delivery Job"},
        fields=["parent", "undelivered_qty"],
    )
    out = {}
    for r in rows:
        out[r.parent] = out.get(r.parent, 0) + (r.undelivered_qty or 0)
    return out


def _board_state(avail, jobs):
    """Which Dispatch Board group a rider belongs in.

    on_delivery: holds goods (lc.holds_goods: Out for Delivery, Arrived,
        Failed, or undelivered items still to be returned).
    off_duty: otherwise, availability Off duty / On Break / Unavailable / none.
    assigned: otherwise, has Assigned or Accepted jobs.
    available: none of the above.
    Assignability is unchanged: it still depends on availability only.
    """
    status = ra.availability_of(avail)
    holding = [j for j in jobs if lc.holds_goods(j.status, j.get("return_status"))]
    waiting = [j for j in jobs if j.status in WAITING_STATUSES]
    if holding:
        group = "on_delivery"
    elif status in ra.NOT_ASSIGNABLE:
        group = "off_duty"
    elif waiting:
        group = "assigned"
    else:
        group = "available"
    return {
        "board_group": group,
        "holding_jobs": [{"name": j.name, "status": j.status, "return_status": j.get("return_status") or None,
                          "returning_qty": j.get("returning_qty")} for j in holding],
        "assigned_count": len(waiting),
        # Busy without goods, or goods without Busy: the record is out of step.
        "availability_mismatch": (status == ra.BUSY) != bool(holding),
    }


def _job_counts_by_status(filters=None):
    rows = frappe.get_all(
        "Delivery Job",
        filters=filters or {},
        fields=["status"],
    )
    counts = {}
    for r in rows:
        counts[r.status] = counts.get(r.status, 0) + 1
    return counts


# ---------------------------------------------------------------------------
# Command center summary
# ---------------------------------------------------------------------------

@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_command_center_summary(frm=None, to=None, company=None, branch=None):
    """Operational KPI strip for the Command Center."""
    _manager_guard()
    frm, to = _date_range(frm, to, default_days=1)
    cos = companies.scope(company)

    riders = frappe.get_all(
        "Rider Profile",
        filters=companies.add_filter({"employment_status": "Active"}, "Rider Profile", cos),
        fields=["name", "rider_name", "employee", "default_vehicle", "company"],
    )

    avail_map = _latest_availability()
    jobs_map = _rider_jobs_map(riders)
    avail_counts = {"Available": 0, "Busy": 0, "On Break": 0, "Offline": 0, "Unavailable": 0}
    group_counts = dict.fromkeys(BOARD_GROUPS, 0)
    riders_with_location = 0
    for r in riders:
        a = avail_map.get(r.name)
        st = ra.availability_of(a)
        avail_counts[st if st in avail_counts else "Offline"] += 1
        group_counts[_board_state(a, jobs_map.get(r.name, []))["board_group"]] += 1
        if a and _valid_latlng(a.get("last_location_latitude"), a.get("last_location_longitude")):
            riders_with_location += 1

    job_filters = companies.add_filter({"scheduled_date": ["between", [frm, to]]}, "Delivery Job", cos)
    if branch:
        job_filters["branch"] = branch
    status_counts = _job_counts_by_status(job_filters)

    active_jobs = sum(status_counts.get(s, 0) for s in ACTIVE_JOB_STATUSES)
    completed = sum(status_counts.get(s, 0) for s in lc.DELIVERED_STATUSES)
    failed = status_counts.get("Failed", 0)
    delayed = frappe.db.count(
        "Delivery Job",
        dict(job_filters, **{
            "status": ["in", ACTIVE_JOB_STATUSES + lc.DELIVERED_STATUSES],
            "sla_status": "Breached",
        }),
    ) + frappe.db.count(
        "Delivery Job",
        dict(job_filters, **{
            "status": ["in", ACTIVE_JOB_STATUSES],
            "delay_minutes": [">", 0],
        }),
    )

    vehicles = frappe.get_all("Vehicle", filters=companies.add_filter({}, "Vehicle", cos),
                              fields=["name", "vehicle_type", "license_plate"])
    in_maintenance = frappe.db.count(
        "Vehicle Maintenance Record",
        {"status": ["in", ["Open", "In Progress"]]},
    )
    active_vehicle_names = set(
        frappe.get_all(
            "Delivery Job",
            filters={"status": ["in", ACTIVE_JOB_STATUSES], "vehicle": ["is", "set"]},
            pluck="vehicle",
        )
    )
    active_assignments = set(
        frappe.get_all(
            "Fleet Assignment",
            filters={"assignment_status": "Active"},
            pluck="vehicle",
        )
    )
    vehicles_active = len(
        {v.name for v in vehicles} & (active_vehicle_names | active_assignments)
    )

    # Previous period comparison (same length, immediately before)
    days = (to - frm).days + 1
    p_to = add_days(frm, -1)
    p_from = add_days(p_to, -(days - 1))
    p_filters = companies.add_filter({"scheduled_date": ["between", [p_from, p_to]]}, "Delivery Job", cos)
    if branch:
        p_filters["branch"] = branch
    p_counts = _job_counts_by_status(p_filters)
    p_active = sum(p_counts.get(s, 0) for s in ACTIVE_JOB_STATUSES)
    p_completed = sum(p_counts.get(s, 0) for s in lc.DELIVERED_STATUSES)
    p_failed = p_counts.get("Failed", 0)

    def delta(cur, prev):
        if prev in (None, 0):
            return None if cur in (None, 0) else 100.0
        return round((cur - prev) / prev * 100, 1)

    return {
        "success_key": 1,
        "generated_at": str(now_datetime()),
        "period": {"from": str(frm), "to": str(to)},
        "kpis": {
            "total_riders": len(riders),
            # Board groups (Dispatch Board): what the tiles show.
            "available_riders": group_counts["available"],
            "assigned_riders": group_counts["assigned"],
            "on_delivery_riders": group_counts["on_delivery"],
            "off_duty_riders": group_counts["off_duty"],
            # Raw availability counts, kept for existing callers.
            "busy_riders": avail_counts["Busy"] + avail_counts["Unavailable"],
            "offline_riders": avail_counts["Offline"] + avail_counts["On Break"],
            "active_deliveries": active_jobs,
            "completed_deliveries": completed,
            "delayed_deliveries": delayed,
            "failed_deliveries": failed,
            "active_vehicles": vehicles_active,
            "vehicles_under_maintenance": in_maintenance,
            "riders_with_location": riders_with_location,
        },
        "previous": {
            "active_deliveries": p_active,
            "completed_deliveries": p_completed,
            "failed_deliveries": p_failed,
        },
        "deltas": {
            "active_deliveries": delta(active_jobs, p_active),
            "completed_deliveries": delta(completed, p_completed),
            "failed_deliveries": delta(failed, p_failed),
        },
    }


# ---------------------------------------------------------------------------
# Live map data
# ---------------------------------------------------------------------------

@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_live_rider_locations():
    """All active riders with latest known position + operational status."""
    _manager_guard()
    cos = companies.scope()
    riders = frappe.get_all(
        "Rider Profile",
        filters=companies.add_filter({"employment_status": "Active"}, "Rider Profile", cos),
        fields=["name", "rider_name", "employee", "default_vehicle", "company", "mobile_number"],
    )
    avail_map = _latest_availability()
    gps_by_employee = _latest_gps_for_riders()
    jobs_map = _rider_jobs_map(riders, extra_fields=(
        "vehicle", "delivery_batch", "sla_status", "delay_minutes", "priority",
        "customer_name", "latitude", "longitude"))

    vehicles = {
        v.name: v for v in frappe.get_all(
            "Vehicle", filters=companies.add_filter({}, "Vehicle", cos),
            fields=["name", "license_plate", "vehicle_type"]
        )
    }

    out = []
    for r in riders:
        a = avail_map.get(r.name) or {}
        gps = gps_by_employee.get(r.employee) or {}
        rider_jobs = jobs_map.get(r.name, [])
        state = _board_state(a, rider_jobs)
        # Current job: the one holding goods first, else the first assigned one.
        job = next((j for j in rider_jobs if lc.holds_goods(j.status, j.get("return_status"))), None) or (
            rider_jobs[0] if rider_jobs else None)

        lat = gps.get("latitude") if gps.get("latitude") is not None else a.get("last_location_latitude")
        lng = gps.get("longitude") if gps.get("longitude") is not None else a.get("last_location_longitude")
        # Marker status follows the board group; staleness only fades the
        # marker (stale / last_seen).
        display_status, stale, seen = _rider_live_status(a, gps)
        if state["board_group"] == "on_delivery":
            display_status = "Delayed" if (job.delay_minutes or 0) > 0 or job.sla_status == "Breached" else "On Delivery"
        elif state["board_group"] == "assigned":
            display_status = "Assigned"
        elif state["board_group"] == "available":
            display_status = "Available"

        vehicle_name = (job.vehicle if job else None) or r.default_vehicle
        veh = vehicles.get(vehicle_name) or {}

        out.append({
            "rider": r.name,
            "rider_name": r.rider_name,
            "employee": r.employee,
            "mobile_number": r.mobile_number,
            "availability_status": ra.availability_of(a),
            "status": display_status,
            "stale": stale,
            **state,
            "latitude": lat,
            "longitude": lng,
            "last_updated": _str_or_none(seen),
            "last_seen": _str_or_none(seen),
            "speed": gps.get("speed"),
            "accuracy": gps.get("location_accuracy"),
            "current_job": job.name if job else None,
            "current_job_status": job.status if job else None,
            "delivery_batch": job.delivery_batch if job else None,
            "vehicle": vehicle_name,
            "vehicle_type": veh.get("vehicle_type"),
            "license_plate": veh.get("license_plate"),
        })

    # Vehicle markers: latest GPS per vehicle + current assignment
    veh_gps = frappe.db.sql(
        """
        SELECT g.vehicle, g.latitude, g.longitude, g.speed, g.timestamp, g.delivery_job
        FROM `tabGPS Log` g
        JOIN (
            SELECT vehicle v, MAX(name) mx FROM `tabGPS Log`
            WHERE vehicle IS NOT NULL GROUP BY vehicle
        ) x ON x.v = g.vehicle AND x.mx = g.name
        """,
        as_dict=True,
    )
    veh_assign = {
        a.vehicle: a
        for a in frappe.get_all(
            "Fleet Assignment",
            filters={"assignment_status": "Active"},
            fields=["vehicle", "rider", "employee"],
        )
    }
    rider_by_emp = {r.employee: r for r in riders if r.employee}
    vehicles_out = []
    for g in veh_gps:
        v = vehicles.get(g.vehicle)
        if not v:
            continue
        a = veh_assign.get(g.vehicle)
        rider = None
        if a:
            if a.rider:
                rider = next((r for r in riders if r.name == a.rider), None)
            elif a.employee:
                rider = rider_by_emp.get(a.employee)
        vehicles_out.append({
            "vehicle": g.vehicle,
            "license_plate": v.license_plate,
            "vehicle_type": v.vehicle_type,
            "rider": rider.name if rider else None,
            "rider_name": rider.rider_name if rider else None,
            "latitude": g.latitude,
            "longitude": g.longitude,
            "speed": g.speed,
            "last_updated": str(g.timestamp) if g.timestamp else None,
            "delivery_job": g.delivery_job,
        })

    return {"success_key": 1, "generated_at": str(now_datetime()),
            "riders": out, "vehicles": vehicles_out}


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_active_delivery_locations():
    """Active delivery jobs with destination coords + stop sequence."""
    _manager_guard()
    jobs = frappe.get_all(
        "Delivery Job",
        filters=companies.add_filter({
            "status": ["in", ACTIVE_JOB_STATUSES],
            "latitude": ["is", "set"],
            "longitude": ["is", "set"],
        }, "Delivery Job", companies.scope()),
        fields=[
            "name", "customer", "customer_name", "status", "priority",
            "latitude", "longitude", "scheduled_date", "scheduled_time",
            "scheduled_delivery_end", "rider_profile", "driver", "vehicle",
            "delivery_batch", "delivery_zone", "sla_status", "delay_minutes",
            "number_of_attempts", "estimated_distance", "grand_total",
            "dispatched_at", "accepted_at", "en_route_at", "arrived_at",
        ],
        order_by="scheduled_date asc, creation asc",
        limit_page_length=1000,
    )

    job_names = [j.name for j in jobs]
    stops = []
    if job_names:
        stops = frappe.get_all(
            "Delivery Job Stop",
            filters={"delivery_job": ["in", job_names]},
            fields=["name", "delivery_job", "stop_sequence", "stop_type",
                    "stop_status", "latitude", "longitude", "customer",
                    "expected_arrival", "actual_arrival"],
            order_by="stop_sequence asc",
        )
    stops_by_job = {}
    for s in stops:
        stops_by_job.setdefault(s.delivery_job, []).append(s)

    rider_names = {
        r.name: r.rider_name
        for r in frappe.get_all(
            "Rider Profile", filters={"name": ["in", [j.rider_profile for j in jobs if j.rider_profile]]},
            fields=["name", "rider_name"],
        )
    } if any(j.rider_profile for j in jobs) else {}

    result = []
    for j in jobs:
        result.append({
            "name": j.name,
            "customer": j.customer,
            "customer_name": j.customer_name,
            "status": j.status,
            "priority": j.priority,
            "latitude": j.latitude,
            "longitude": j.longitude,
            "scheduled_date": str(j.scheduled_date) if j.scheduled_date else None,
            "scheduled_time": str(j.scheduled_time) if j.scheduled_time else None,
            "scheduled_delivery_end": str(j.scheduled_delivery_end) if j.scheduled_delivery_end else None,
            "rider": j.rider_profile,
            "rider_name": rider_names.get(j.rider_profile),
            "driver": j.driver,
            "vehicle": j.vehicle,
            "delivery_batch": j.delivery_batch,
            "delivery_zone": j.delivery_zone,
            "sla_status": j.sla_status,
            "delay_minutes": j.delay_minutes,
            "number_of_attempts": j.number_of_attempts,
            "estimated_distance": j.estimated_distance,
            "grand_total": j.grand_total,
            "dispatched_at": str(j.dispatched_at) if j.dispatched_at else None,
            "accepted_at": str(j.accepted_at) if j.accepted_at else None,
            "en_route_at": str(j.en_route_at) if j.en_route_at else None,
            "arrived_at": str(j.arrived_at) if j.arrived_at else None,
            "stops": [
                {
                    "name": s.name, "stop_sequence": s.stop_sequence,
                    "stop_type": s.stop_type, "stop_status": s.stop_status,
                    "latitude": s.latitude, "longitude": s.longitude,
                    "customer": s.customer,
                    "expected_arrival": str(s.expected_arrival) if s.expected_arrival else None,
                    "actual_arrival": str(s.actual_arrival) if s.actual_arrival else None,
                }
                for s in stops_by_job.get(j.name, [])
            ],
        })
    return {"success_key": 1, "deliveries": result}


# ---------------------------------------------------------------------------
# Dashboard metrics (PRD section 6)
# ---------------------------------------------------------------------------

@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_dashboard_metrics(company=None):
    """Today's operational counts for the Command Center dashboard, using the
    lifecycle constants. Optional company filter. Times are server time.

    success_rate = successful attempts / (successful + failed attempts), as a
    percentage, for today and the last 7 days (None when there were none).
    """
    _manager_guard()
    today = getdate(nowdate())
    week_start = add_days(today, -today.weekday())
    month_start = today.replace(day=1)
    cos = companies.scope(company)
    jf = companies.add_filter({}, "Delivery Job", cos)

    def jobs(**filters):
        return frappe.db.count("Delivery Job", dict(jf, **filters))

    def between(start):
        return ["between", [f"{start} 00:00:00", f"{today} 23:59:59.999999"]]

    def delivered_since(start):
        return jobs(status=["in", lc.DELIVERED_STATUSES], completed_at=between(start))

    def attempts_since(start):
        rows = frappe.db.sql(
            """SELECT a.attempt_status, COUNT(*) FROM `tabDelivery Attempt` a
               JOIN `tabDelivery Job` j ON j.name = a.delivery_job
               WHERE a.attempt_date BETWEEN %(start)s AND %(today)s
                 AND {company}
               GROUP BY a.attempt_status""".format(company=companies.sql_condition("Delivery Job", "j", cos) or "1=1"),
            {"start": start, "today": today},
        )
        counts = dict(rows)
        ok = counts.get(lc.ATTEMPT_SUCCESSFUL, 0)
        failed = sum(counts.get(s, 0) for s in lc.ATTEMPT_FAILED_STATUSES)
        total = ok + failed
        return {"successful": ok, "failed": failed, "total": total,
                "rate": round(ok * 100.0 / total, 1) if total else None}

    att_today, att_7d = attempts_since(today), attempts_since(add_days(today, -6))

    riders = frappe.get_all("Rider Profile",
                            filters=companies.add_filter({"employment_status": "Active"}, "Rider Profile", cos),
                            fields=["name", "employee", "company"])
    avail_map = _latest_availability()
    jobs_map = _rider_jobs_map(riders)
    available_riders = sum(
        1 for r in riders if _board_state(avail_map.get(r.name), jobs_map.get(r.name, []))["board_group"] == "available")

    vfilters = companies.add_filter({}, "Vehicle", cos)
    if frappe.get_meta("Vehicle").has_field("custom_vehicle_status"):
        # Assigned (on a run), Maintenance and Inactive vehicles aren't available.
        vfilters["custom_vehicle_status"] = ["not in", [runs.VEHICLE_ASSIGNED, *runs.VEHICLE_BLOCKED]]
    vehicles = set(frappe.get_all("Vehicle", filters=vfilters, pluck="name"))
    in_use = set(frappe.get_all("Delivery Job", filters=dict(jf, status=["in", lc.ACTIVE_STATUSES + [lc.FAILED]],
                                                            vehicle=["is", "set"]), pluck="vehicle"))
    in_maintenance = set(frappe.get_all("Vehicle Maintenance Record", filters={"status": ["in", ["Open", "In Progress"]]},
                                        pluck="vehicle"))

    return {
        "success_key": 1,
        "generated_at": str(now_datetime()),
        "company": company or None,
        "date": str(today),
        "metrics": {
            "deliveries_today": jobs(scheduled_date=today, status=["!=", lc.CANCELLED]),
            # Waiting for dispatch and not in any run (the Delivery Jobs
            # "Pending dispatch" tab); jobs reserved in Draft runs are separate.
            "pending_dispatch": jobs(status=lc.PENDING_DISPATCH, delivery_batch=["is", "not set"]),
            "pending_in_draft_runs": _pending_in_draft_runs(cos),
            "active_runs": frappe.db.count("Delivery Batch", companies.add_filter(
                {"batch_status": ["in", [lc.RUN_ASSIGNED, lc.RUN_IN_PROGRESS]]}, "Delivery Batch", cos)),
            "delivered_today": delivered_since(today),
            "failed_today": att_today["failed"],
            "available_riders": available_riders,
            "available_vehicles": len(vehicles - in_use - in_maintenance),
            "success_rate_today": att_today["rate"],
            "success_rate_7d": att_7d["rate"],
            "attempts_today": att_today["total"],
            "attempts_7d": att_7d["total"],
            "attempts": {"today": att_today, "last_7_days": att_7d},
            "deliveries_made": {
                "today": delivered_since(today),
                "week": delivered_since(week_start),
                "month": delivered_since(month_start),
            },
            # Unacknowledged only (acknowledge_dn_cancelled clears it from the count).
            "dn_cancelled": jobs(dn_cancelled=1, dn_cancel_acknowledged_at=["is", "not set"]),
        },
    }


def _pending_in_draft_runs(cos=None):
    """cos: companies.scope() (None = every company)."""
    return frappe.db.sql(
        """SELECT COUNT(*) FROM `tabDelivery Job` j JOIN `tabDelivery Batch` b ON b.name = j.delivery_batch
           WHERE j.status = %(pending)s AND b.batch_status = %(draft)s
             AND {company}""".format(company=companies.sql_condition("Delivery Job", "j", cos) or "1=1"),
        {"pending": lc.PENDING_DISPATCH, "draft": lc.RUN_DRAFT},
    )[0][0]


# ---------------------------------------------------------------------------
# Delivery Settings (Command Center Settings page)
# ---------------------------------------------------------------------------

# The MVP settings the Command Center shows and edits: field -> kind.
# Frozen or unused ones (maintenance, document expiry and SLA alerts,
# recipient confirmation, shift / vehicle-assignment overlap) are desk-only.
DELIVERY_SETTINGS_FIELDS = {
    "auto_create_delivery_jobs": "check",
    "deliver_to_customer_by_default": "check",
    "allow_multiple_active_deliveries": "check",
    "require_otp": "check",
    "require_photograph": "check",
    "require_signature": "check",
    "delivery_charge_item": "item",
    "default_delivery_fee": "amount",
    "store_latitude": "latitude",
    "store_longitude": "longitude",
    "expiry_warning_days": "days",
}
_TRUE, _FALSE = {"1", "true", "yes", "on"}, {"0", "false", "no", "off", ""}


def _settings_payload():
    doc = frappe.get_doc("Delivery Settings")
    values = {f: doc.get(f) for f in DELIVERY_SETTINGS_FIELDS}
    for f, kind in DELIVERY_SETTINGS_FIELDS.items():
        if kind == "check":
            values[f] = 1 if values[f] else 0
    values["default_delivery_fee"] = float(values["default_delivery_fee"] or 0)
    values["expiry_warning_days"] = fleet.warning_days()
    if not _valid_latlng(doc.store_latitude, doc.store_longitude):
        values["store_latitude"] = values["store_longitude"] = None  # 0, 0 = not set
    values["delivery_charge_item"] = values["delivery_charge_item"] or None
    return {
        "success_key": 1,
        "values": values,
        "charge_item_name": frappe.db.get_value("Item", doc.delivery_charge_item, "item_name")
        if doc.delivery_charge_item else None,
        "charge_item_options": frappe.get_all(
            "Item", filters={"is_stock_item": 0, "disabled": 0}, fields=["name", "item_name"],
            order_by="item_name asc", limit_page_length=500),
        "modified": str(doc.modified) if doc.modified else None,
        "modified_by": doc.modified_by,
        "modified_by_name": frappe.utils.get_fullname(doc.modified_by) if doc.modified_by else None,
        # Global settings affect every company: unrestricted editors only.
        "can_edit": roles.can(roles.EDIT_SETTINGS) and not companies.is_restricted(),
    }


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_delivery_settings():
    """The MVP Delivery Settings, who changed them last, and whether the
    caller may edit them (roles.EDIT_SETTINGS)."""
    _manager_guard()
    return _settings_payload()


def _clean_settings(values, current):
    """Allow-listed, type-checked values; raises with every problem found."""
    unknown = sorted(k for k in values if k not in DELIVERY_SETTINGS_FIELDS)
    if unknown:
        frappe.throw(_("These settings can't be changed here: {0}. Nothing was saved.").format(", ".join(unknown)))
    clean, errors = {}, []
    for field, value in values.items():
        kind = DELIVERY_SETTINGS_FIELDS[field]
        if kind == "check":
            text = str(value).strip().lower() if value is not None else ""
            if isinstance(value, bool) or value in (0, 1) or text in _TRUE | _FALSE:
                clean[field] = 1 if (value is True or value == 1 or text in _TRUE) else 0
            else:
                errors.append(_("{0} must be on or off").format(field))
        elif kind == "amount":
            try:
                amount = float(value or 0)
            except (TypeError, ValueError):
                errors.append(_("The default delivery fee must be a number"))
                continue
            if amount < 0:
                errors.append(_("The default delivery fee can't be negative"))
            clean[field] = amount
        elif kind == "days":
            try:
                days = int(value)
            except (TypeError, ValueError):
                errors.append(_("The expiry warning must be a whole number of days"))
                continue
            if not 0 <= days <= 365:
                errors.append(_("The expiry warning must be between 0 and 365 days"))
            clean[field] = days
        elif kind == "item":
            clean[field] = (str(value).strip() or None) if value is not None else None

    if "store_latitude" in values or "store_longitude" in values:
        def coord(field):
            value = values.get(field, current.get(field))
            if value is None or str(value).strip() == "":
                return None
            try:
                return float(value)
            except (TypeError, ValueError):
                errors.append(_("{0} must be a number").format(field))
                return None

        lat, lng = coord("store_latitude"), coord("store_longitude")
        if (lat is None) != (lng is None):
            errors.append(_("Set both the store latitude and longitude, or leave both empty"))
        elif lat is None:
            clean["store_latitude"] = clean["store_longitude"] = 0  # no store location
        else:
            if not -90 <= lat <= 90:
                errors.append(_("Store latitude must be between -90 and 90"))
            if not -180 <= lng <= 180:
                errors.append(_("Store longitude must be between -180 and 180"))
            if lat == 0 and lng == 0:
                errors.append(_("0, 0 isn't a real store location; leave both empty for no store"))
            clean["store_latitude"], clean["store_longitude"] = lat, lng
    if errors:
        frappe.throw("; ".join(str(e) for e in errors))
    return clean


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def update_delivery_settings(values):
    """Save MVP Delivery Settings (roles.EDIT_SETTINGS only).

    values: {field: value} for the fields in DELIVERY_SETTINGS_FIELDS. Any
    other key refuses the whole save. Saved through the Single doc, so
    DeliverySettings.validate runs (non-stock charge item, fee >= 0, store
    coordinates in range). Returns the saved settings.
    """
    _manager_guard()
    roles.require(roles.EDIT_SETTINGS)
    if companies.is_restricted():
        frappe.local.response.http_status_code = 403
        frappe.throw(_("Delivery Settings apply to every company; only a System Manager or a logistics manager "
                       "with access to all companies can change them. Edit your company's settings instead."),
                     frappe.PermissionError)
    if isinstance(values, str):
        try:
            values = json.loads(values or "{}")
        except ValueError:
            frappe.throw(_("values must be a JSON object"))
    if not isinstance(values, dict):
        frappe.throw(_("values must be a JSON object"))
    current = _settings_payload()["values"]
    clean = _clean_settings(values, current)
    doc = frappe.get_doc("Delivery Settings")
    doc.update(clean)
    doc.save()
    frappe.db.commit()
    return dict(_settings_payload(), ok=True)


# ---------------------------------------------------------------------------
# Map defaults
# ---------------------------------------------------------------------------

# Used when there's nothing valid to show and no store location is set.
NAIROBI = {"lat": -1.2921, "lng": 36.8219, "zoom": 12}


COMPANY_SETTINGS_FIELDS = ("active", "default_warehouse", "delivery_contact_name", "delivery_phone")


def _company_settings_row(company):
    s = companies.settings_of(company)
    c = frappe.db.get_value("Company", company, ["company_name", "company_logo", "default_currency"], as_dict=True)
    return {
        "company": company, "company_name": c.company_name, "company_logo": c.company_logo or None,
        "default_currency": c.default_currency, "active": 1 if s.active else 0,
        "default_warehouse": s.default_warehouse, "delivery_contact_name": s.delivery_contact_name,
        "delivery_phone": s.delivery_phone, "saved": bool(s.name),
        "warehouses": frappe.get_all("Warehouse", filters={"company": company, "is_group": 0}, pluck="name",
                                     order_by="name asc", limit_page_length=200),
    }


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_company_settings():
    """Delivery Company Settings for each company the user can see (logo and
    currency from ERPNext's Company). A company with no record is active."""
    _manager_guard()
    names = frappe.get_all("Company", filters=companies.add_filter({}, "Company", companies.scope()),
                           pluck="name", order_by="name asc")
    return {"success_key": 1, "can_edit": roles.can(roles.EDIT_SETTINGS),
            "companies": [_company_settings_row(c) for c in names]}


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def update_company_settings(company, values):
    """Save one company's delivery settings (roles.EDIT_SETTINGS, and only
    for a company the user can see). values: active, default_warehouse,
    delivery_contact_name, delivery_phone; any other key refuses the save."""
    _manager_guard()
    roles.require(roles.EDIT_SETTINGS)
    if not company or not frappe.db.exists("Company", company):
        frappe.throw(_("Company {0} not found").format(company), frappe.DoesNotExistError)
    companies.scope(company)
    if isinstance(values, str):
        try:
            values = json.loads(values or "{}")
        except ValueError:
            frappe.throw(_("values must be a JSON object"))
    if not isinstance(values, dict):
        frappe.throw(_("values must be a JSON object"))
    unknown = sorted(k for k in values if k not in COMPANY_SETTINGS_FIELDS)
    if unknown:
        frappe.throw(_("These settings can't be changed here: {0}. Nothing was saved.").format(", ".join(unknown)))
    name = frappe.db.get_value("Delivery Company Settings", {"company": company})
    doc = frappe.get_doc("Delivery Company Settings", name) if name else frappe.new_doc("Delivery Company Settings")
    doc.company = company
    for key, value in values.items():
        doc.set(key, (1 if value in (1, True, "1", "true") else 0) if key == "active"
                else ((value or "").strip() or None if isinstance(value, str) else value))
    doc.save(ignore_permissions=True) if name else doc.insert(ignore_permissions=True)
    frappe.db.commit()
    return {"success_key": 1, "ok": True, "company": _company_settings_row(company)}


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_map_defaults():
    """Where maps centre when they have no valid markers: the store
    (Delivery Settings store_latitude / store_longitude), else Nairobi."""
    _manager_guard()
    lat, lng = (frappe.db.get_single_value("Delivery Settings", f)
                for f in ("store_latitude", "store_longitude"))
    store = {"lat": lat, "lng": lng} if _valid_latlng(lat, lng) else None
    return {"success_key": 1, "store": store, "fallback": NAIROBI, "zoom": NAIROBI["zoom"]}


# ---------------------------------------------------------------------------
# Dispatch board
# ---------------------------------------------------------------------------

@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_available_riders():
    """Active riders with their availability and whether they can be assigned.

    eligible: availability allows assignment (Available or Busy). Location
    age never affects it. can_take_standalone: False when the one-active-job
    rule (allow_multiple_active_deliveries off) would refuse a standalone job.
    """
    _manager_guard()
    return {"success_key": 1, "riders": _rider_rows()}


def _rider_rows(only=None):
    filters = companies.add_filter({"employment_status": "Active"}, "Rider Profile", companies.scope())
    if only:
        filters["name"] = only
    riders = frappe.get_all(
        "Rider Profile",
        filters=filters,
        fields=["name", "rider_name", "employee", "default_vehicle", "company", "licence_expiry"],
    )
    avail_map = _latest_availability()
    gps_by_employee = _latest_gps_for_riders()
    warn = fleet.warning_days()
    # Includes Failed: the rider still holds those goods.
    jobs_by_rider = _rider_jobs_map(riders)
    # Mirrors DeliveryJob._apply_assignment's one-active-job rule.
    one_active_holders = {
        j.rider_profile for jobs in jobs_by_rider.values() for j in jobs
        if j.rider_profile and j.status in lc.ACTIVE_STATUSES
    }
    allow_multiple = frappe.db.get_single_value("Delivery Settings", "allow_multiple_active_deliveries")

    vehicles = {
        v.name: v for v in frappe.get_all(
            "Vehicle", filters=companies.add_filter({}, "Vehicle", companies.scope()),
            fields=["name", "license_plate", "vehicle_type"]
        )
    }
    active_assign = {
        a.rider: a.vehicle
        for a in frappe.get_all(
            "Fleet Assignment",
            filters={"assignment_status": "Active"},
            fields=["rider", "vehicle"],
        )
    }

    out = []
    for r in riders:
        a = avail_map.get(r.name) or {}
        st = ra.availability_of(a)
        vehicle = active_assign.get(r.name) or r.default_vehicle
        veh = vehicles.get(vehicle) or {}
        rider_jobs = jobs_by_rider.get(r.name, [])
        jobs = [j.name for j in rider_jobs]
        stale, seen = _rider_live_status(a, gps_by_employee.get(r.employee))[1:]
        out.append({
            "rider": r.name,
            "rider_name": r.rider_name,
            "employee": r.employee,
            "availability_status": st,
            "eligible": st not in ra.NOT_ASSIGNABLE,
            "can_take_standalone": bool(allow_multiple) or r.name not in one_active_holders,
            "has_active_jobs": bool(jobs),
            "active_job_count": len(jobs),
            "active_jobs": jobs[:5],
            **_board_state(a, rider_jobs),
            "vehicle": vehicle,
            "vehicle_type": veh.get("vehicle_type"),
            "license_plate": veh.get("license_plate"),
            "latitude": a.get("last_location_latitude"),
            "longitude": a.get("last_location_longitude"),
            "last_updated": _str_or_none(a.get("last_updated")),
            "last_seen": _str_or_none(seen),
            "stale": stale,
            # {state: expired | soon | ok | missing, date, days}; expired can't be assigned.
            "licence": fleet.expiry_state(r.licence_expiry, warn=warn),
        })
    return out


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_dispatch_board_data():
    """Unassigned jobs + available riders for the dispatch workspace.

    Jobs reserved for a Delivery Run (delivery_batch set) aren't unassigned:
    they're on the run's page until it's dispatched or they're removed."""
    _manager_guard()
    unassigned = frappe.get_all(
        "Delivery Job",
        filters=companies.add_filter({
            "status": lc.PENDING_DISPATCH,
            "rider_profile": ["is", "not set"],
            "driver": ["is", "not set"],
            "delivery_batch": ["is", "not set"],
        }, "Delivery Job", companies.scope()),
        fields=[
            "name", "customer", "customer_name", "status", "priority",
            "latitude", "longitude", "scheduled_date", "scheduled_time",
            "scheduled_delivery_end", "delivery_batch", "delivery_zone",
            "estimated_distance", "grand_total", "company", "branch",
            "number_of_attempts", "delivery_type", "delivery_note", "address_display",
            "customer_address",
        ],
        order_by="priority desc, scheduled_date asc, creation asc",
        limit_page_length=500,
    )
    riders = _rider_rows()

    for j in unassigned:
        j["no_address"] = runs.no_address(j)
        j["scheduled_date"] = str(j.scheduled_date) if j.scheduled_date else None
        j["scheduled_time"] = str(j.scheduled_time) if j.scheduled_time else None
        j["scheduled_delivery_end"] = str(j.scheduled_delivery_end) if j.scheduled_delivery_end else None

    return {
        "success_key": 1,
        "unassigned_jobs": unassigned,
        "riders": riders,
        "generated_at": str(now_datetime()),
    }


# ---------------------------------------------------------------------------
# Rider snapshot
# ---------------------------------------------------------------------------

@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_rider_snapshot(rider):
    """Rich operational profile for a single rider."""
    _manager_guard()
    companies.check_record("Rider Profile", rider)
    if not frappe.db.exists("Rider Profile", rider):
        frappe.throw(_("Rider Profile not found"), frappe.DoesNotExistError)

    profile = frappe.db.get_value(
        "Rider Profile", rider,
        ["name", "rider_name", "employee", "user", "company", "mobile_number",
         "email", "identification_number", "default_vehicle", "joining_date",
         "employment_status", "verification_status"],
        as_dict=True,
    )
    employee_name = frappe.db.get_value("Employee", profile.employee, "employee_name") if profile.employee else None

    avail_map = _latest_availability()
    avail = avail_map.get(rider) or {}
    gps_by_employee = _latest_gps_for_riders()
    gps = gps_by_employee.get(profile.employee) or {}

    lat = gps.get("latitude") if gps.get("latitude") is not None else avail.get("last_location_latitude")
    lng = gps.get("longitude") if gps.get("longitude") is not None else avail.get("last_location_longitude")
    display_status, stale, ts = _rider_live_status(avail, gps)

    # Active jobs
    jobs = frappe.get_all(
        "Delivery Job",
        filters={"rider_profile": rider, "status": ["in", ACTIVE_JOB_STATUSES]},
        fields=["name", "customer", "customer_name", "status", "priority",
                "scheduled_date", "delivery_batch", "delivery_zone", "vehicle",
                "latitude", "longitude", "number_of_attempts", "sla_status",
                "delay_minutes", "grand_total", "dispatched_at", "accepted_at"],
        order_by="scheduled_date asc",
    )
    current_job = jobs[0] if jobs else None
    if current_job and current_job.status in lc.ON_ROAD_STATUSES:
        display_status = "Delayed" if (current_job.delay_minutes or 0) > 0 or current_job.sla_status == "Breached" else "On Delivery"

    # Today's shift
    shift = frappe.db.get_value(
        "Rider Shift",
        {"rider": rider, "shift_date": nowdate()},
        ["name", "shift_start", "shift_end", "actual_clock_in", "actual_clock_out",
         "shift_status", "total_working_hours", "total_deliveries",
         "completed_deliveries", "failed_deliveries", "total_distance_travelled",
         "opening_odometer", "closing_odometer"],
        as_dict=True,
    )

    # Vehicle: active fleet assignment else default
    assignment = frappe.db.get_value(
        "Fleet Assignment",
        {"rider": rider, "assignment_status": "Active"},
        ["name", "vehicle", "assignment_start", "opening_odometer"],
        as_dict=True, order_by="assignment_start desc",
    )
    vehicle_name = (assignment.vehicle if assignment else None) or profile.default_vehicle
    vehicle = None
    if vehicle_name:
        vehicle = frappe.db.get_value(
            "Vehicle", vehicle_name,
            ["name", "license_plate", "vehicle_type", "make", "model",
             "last_odometer", "fuel_type", "location", "employee"],
            as_dict=True,
        )
        if vehicle:
            vehicle["vehicle_type"] = frappe.db.get_value(
                "Vehicle", vehicle_name, "vehicle_type"
            ) or vehicle.get("vehicle_type")

    # Today's delivery stats
    today = nowdate()
    today_jobs = frappe.get_all(
        "Delivery Job",
        filters={"rider_profile": rider, "scheduled_date": today},
        fields=["name", "status"],
    )
    today_stats = {
        "total": len(today_jobs),
        "completed": sum(1 for j in today_jobs if j.status in lc.DELIVERED_STATUSES),
        "failed": sum(1 for j in today_jobs if j.status == "Failed"),
        "pending": sum(1 for j in today_jobs if j.status in ACTIVE_JOB_STATUSES),
    }

    for j in jobs:
        for k in ("scheduled_date", "dispatched_at", "accepted_at"):
            if j.get(k):
                j[k] = str(j[k])

    return {
        "success_key": 1,
        "fleet": fleet.rider_details(rider),
        "rider": {
            "name": profile.name,
            "rider_name": profile.rider_name or employee_name,
            "employee": profile.employee,
            "employee_name": employee_name,
            "user": profile.user,
            "company": profile.company,
            "mobile_number": profile.mobile_number,
            "email": profile.email,
            "identification_number": profile.identification_number,
            "default_vehicle": profile.default_vehicle,
            "joining_date": str(profile.joining_date) if profile.joining_date else None,
            "employment_status": profile.employment_status,
            "verification_status": profile.verification_status,
        },
        "live": {
            "status": display_status,
            "availability_status": ra.availability_of(avail),
            "stale": stale,
            "latitude": lat,
            "longitude": lng,
            "last_updated": _str_or_none(ts),
            "last_seen": _str_or_none(ts),
            "speed": gps.get("speed"),
            "accuracy": gps.get("location_accuracy"),
            "battery_level": None,
        },
        "current_job": current_job,
        "active_jobs": jobs,
        "shift": {k: (str(v) if hasattr(v, "isoformat") else v) for k, v in (shift or {}).items()},
        "vehicle": vehicle,
        "fleet_assignment": {k: (str(v) if hasattr(v, "isoformat") else v) for k, v in (assignment or {}).items()},
        "today": today_stats,
    }


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_rider_performance(rider, frm=None, to=None):
    _manager_guard()
    companies.check_record("Rider Profile", rider)
    frm, to = _date_range(frm, to)
    result = analytics_api.rider_performance(frm=frm, to=to, rider_name=rider)
    result["period"] = {"from": str(frm), "to": str(to)}
    return result


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_rider_earnings(rider, frm=None, to=None):
    """Earnings snapshot. There is no commission engine; we report actual
    recorded amounts: delivery charges on completed jobs and Delivery
    Expense records. `paid` is only populated when an Expense Claim link
    exists on the expense."""
    _manager_guard()
    companies.check_record("Rider Profile", rider)
    frm, to = _date_range(frm, to)

    jobs = frappe.get_all(
        "Delivery Job",
        filters={"rider_profile": rider, "scheduled_date": ["between", [frm, to]]},
        fields=["name", "status", "customer_delivery_charge", "delivery_revenue",
                "actual_delivery_cost", "grand_total"],
    )
    completed = [j for j in jobs if j.status in lc.DELIVERED_STATUSES]
    delivery_charges = sum(float(j.customer_delivery_charge or 0) for j in completed)
    delivery_revenue = sum(
        float(j.delivery_revenue)
        if j.delivery_revenue is not None
        else float(j.customer_delivery_charge or j.grand_total or 0)
        - float(j.actual_delivery_cost or 0)
        for j in completed
    )

    expenses = frappe.get_all(
        "Delivery Expense",
        filters={"rider": rider, "expense_date": ["between", [frm, to]]},
        fields=["name", "expense_type", "amount", "expense_status",
                "expense_claim", "delivery_job", "expense_date"],
    )
    by_type = {}
    by_status = {}
    total_expenses = 0.0
    reimbursed = 0.0
    for e in expenses:
        amt = float(e.amount or 0)
        total_expenses += amt
        by_type[e.expense_type or "Other"] = by_type.get(e.expense_type or "Other", 0) + amt
        by_status[e.expense_status or "Draft"] = by_status.get(e.expense_status or "Draft", 0) + amt
        if e.expense_status in ("Reimbursed",) or e.expense_claim:
            reimbursed += amt

    return {
        "success_key": 1,
        "period": {"from": str(frm), "to": str(to)},
        "rider": rider,
        "summary": {
            "deliveries_completed": len(completed),
            "total_delivery_charges": round(delivery_charges, 2),
            "total_delivery_revenue": round(delivery_revenue, 2),
            "total_expenses": round(total_expenses, 2),
            "expenses_reimbursed": round(reimbursed, 2),
            "net_calculated": round(delivery_revenue - total_expenses, 2),
        },
        "expenses_by_type": [{"type": k, "amount": round(v, 2)} for k, v in by_type.items()],
        "expenses_by_status": [{"status": k, "amount": round(v, 2)} for k, v in by_status.items()],
        "note": _("Amounts are calculated from Delivery Job charges and Delivery Expense records. Commission rules and payroll payments are managed outside this module."),
    }


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_rider_delivery_history(rider, start=0, limit=50, status=None):
    _manager_guard()
    companies.check_record("Rider Profile", rider)
    filters = {"rider_profile": rider}
    if status:
        filters["status"] = status
    jobs = frappe.get_all(
        "Delivery Job",
        filters=filters,
        fields=["name", "customer", "customer_name", "customer_address",
                "status", "priority", "scheduled_date", "scheduled_time",
                "dispatched_at", "accepted_at", "arrived_at",
                "started_delivery_at", "completed_at", "actual_delivery_time",
                "delivery_batch", "delivery_zone", "vehicle", "latitude",
                "longitude", "number_of_attempts", "actual_distance",
                "actual_duration", "delay_minutes", "grand_total",
                "payment_status", "delivery_notes", "special_instructions",
                "sla_status", "creation"],
        order_by="scheduled_date desc, creation desc",
        limit_start=int(start),
        limit_page_length=min(int(limit), 100),
    )
    for j in jobs:
        for k in ("scheduled_date", "scheduled_time", "dispatched_at", "accepted_at",
                  "arrived_at", "started_delivery_at", "completed_at",
                  "actual_delivery_time", "creation"):
            if j.get(k):
                j[k] = str(j[k])
    total = frappe.db.count("Delivery Job", filters)
    return {"success_key": 1, "data": jobs, "total": total}


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_rider_activity_timeline(rider, limit=100):
    """Merged timeline: delivery events, assignments, shift clock events."""
    _manager_guard()
    companies.check_record("Rider Profile", rider)
    jobs = frappe.get_all(
        "Delivery Job",
        filters={"rider_profile": rider},
        pluck="name",
        order_by="creation desc",
        limit_page_length=300,
    )
    employee = frappe.db.get_value("Rider Profile", rider, "employee")

    events = []
    if jobs:
        for e in frappe.get_all(
            "Delivery Event",
            filters={"delivery_job": ["in", jobs]},
            fields=["name", "delivery_job", "event_type", "timestamp",
                    "old_status", "new_status", "notes", "reason",
                    "created_via", "latitude", "longitude"],
            order_by="timestamp desc",
            limit_page_length=int(limit),
        ):
            events.append({
                "type": "delivery_event",
                "at": str(e.timestamp),
                "title": e.event_type,
                "delivery_job": e.delivery_job,
                "detail": e.new_status or e.notes or e.reason,
                "sub": f"{e.old_status or ''} → {e.new_status or ''}".strip(" →"),
            })
        for a in frappe.get_all(
            "Assignment History",
            filters={"delivery_job": ["in", jobs]},
            fields=["name", "delivery_job", "assignment_status", "assigned_at",
                    "accepted_at", "rejected_at", "unassigned_at", "assigned_via",
                    "vehicle", "notes", "reason_for_change"],
            order_by="assigned_at desc",
            limit_page_length=int(limit),
        ):
            events.append({
                "type": "assignment",
                "at": str(a.assigned_at),
                "title": f"Assignment {a.assignment_status or ''}".strip(),
                "delivery_job": a.delivery_job,
                "detail": a.reason_for_change or a.notes,
                "sub": a.assigned_via,
            })

    if employee:
        for a in frappe.get_all(
            "Assignment History",
            filters={"driver": employee},
            fields=["name", "delivery_job", "assignment_status", "assigned_at",
                    "accepted_at", "rejected_at", "unassigned_at", "assigned_via",
                    "vehicle", "notes", "reason_for_change"],
            order_by="assigned_at desc",
            limit_page_length=50,
        ):
            events.append({
                "type": "assignment",
                "at": str(a.assigned_at),
                "title": f"Assignment {a.assignment_status or ''}".strip(),
                "delivery_job": a.delivery_job,
                "detail": a.reason_for_change or a.notes,
                "sub": a.assigned_via,
            })

    for s in frappe.get_all(
        "Rider Shift",
        filters={"rider": rider},
        fields=["name", "shift_date", "shift_status", "actual_clock_in",
                "actual_clock_out", "total_working_hours", "total_deliveries",
                "completed_deliveries", "failed_deliveries"],
        order_by="shift_date desc",
        limit_page_length=30,
    ):
        if s.actual_clock_in:
            events.append({
                "type": "shift", "at": str(s.actual_clock_in),
                "title": "Clocked in", "delivery_job": None,
                "detail": f"Shift {s.name} · {s.shift_date}", "sub": s.shift_status,
            })
        if s.actual_clock_out:
            events.append({
                "type": "shift", "at": str(s.actual_clock_out),
                "title": "Clocked out", "delivery_job": None,
                "detail": f"Shift {s.name} · {s.shift_date}",
                "sub": f"{s.total_working_hours or 0}h · {s.completed_deliveries or 0} completed",
            })

    events.sort(key=lambda e: e["at"] or "", reverse=True)
    return {"success_key": 1, "timeline": events[: int(limit)]}


# ---------------------------------------------------------------------------
# Vehicle snapshot
# ---------------------------------------------------------------------------

@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_vehicle_snapshot(vehicle):
    _manager_guard()
    companies.check_record("Vehicle", vehicle)
    if not frappe.db.exists("Vehicle", vehicle):
        frappe.throw(_("Vehicle not found"), frappe.DoesNotExistError)

    veh = frappe.db.get_value(
        "Vehicle", vehicle,
        ["name", "license_plate", "vehicle_type", "make", "model", "fuel_type",
         "last_odometer", "location", "employee", "acquisition_date",
         "vehicle_value", "chassis_no"],
        as_dict=True,
    )

    assignment = frappe.db.get_value(
        "Fleet Assignment",
        {"vehicle": vehicle, "assignment_status": "Active"},
        ["name", "rider", "employee", "assignment_start", "opening_odometer"],
        as_dict=True, order_by="assignment_start desc",
    )
    rider_name = None
    if assignment and assignment.rider:
        rider_name = frappe.db.get_value("Rider Profile", assignment.rider, "rider_name")
    elif assignment and assignment.employee:
        rider_name = frappe.db.get_value("Employee", assignment.employee, "employee_name")

    active_job = frappe.db.get_value(
        "Delivery Job",
        {"vehicle": vehicle, "status": ["in", ACTIVE_JOB_STATUSES]},
        ["name", "customer_name", "status", "rider_profile"],
        as_dict=True, order_by="creation desc",
    )

    # Latest GPS for vehicle
    gps = frappe.db.get_value(
        "GPS Log",
        {"vehicle": vehicle},
        ["latitude", "longitude", "speed", "timestamp", "delivery_job"],
        as_dict=True, order_by="timestamp desc",
    )

    latest_inspection = frappe.db.get_value(
        "Vehicle Inspection",
        {"vehicle": vehicle},
        ["name", "inspection_date", "inspection_type", "inspection_result",
         "odometer_reading", "defects_identified"],
        as_dict=True, order_by="inspection_date desc",
    )

    next_service = frappe.db.get_value(
        "Vehicle Maintenance Record",
        {"vehicle": vehicle, "next_service_date": ["is", "set"]},
        ["next_service_date", "next_service_odometer"],
        as_dict=True, order_by="next_service_date asc",
    )

    # Stats (last 30 days)
    frm, to = _date_range(None, None, 30)
    fuel = frappe.db.sql(
        """SELECT COALESCE(SUM(quantity),0) qty, COALESCE(SUM(total_cost),0) cost,
                  COALESCE(SUM(consumption_kmpl),0) kmpl
           FROM `tabFuel Log` WHERE vehicle=%s AND fuel_date BETWEEN %s AND %s""",
        (vehicle, frm, to), as_dict=True,
    )[0]
    maint_cost = frappe.db.sql(
        """SELECT COALESCE(SUM(total_cost),0) cost, COUNT(*) n
           FROM `tabVehicle Maintenance Record`
           WHERE vehicle=%s AND maintenance_date BETWEEN %s AND %s AND status != 'Cancelled'""",
        (vehicle, frm, to), as_dict=True,
    )[0]
    deliveries = frappe.db.count(
        "Delivery Job",
        {"vehicle": vehicle, "status": ["in", lc.DELIVERED_STATUSES],
         "scheduled_date": ["between", [frm, to]]},
    )
    distance = frappe.db.sql(
        """SELECT COALESCE(SUM(actual_distance),0) d FROM `tabDelivery Job`
           WHERE vehicle=%s AND scheduled_date BETWEEN %s AND %s""",
        (vehicle, frm, to),
    )[0][0]

    def _s(v):
        return str(v) if v and hasattr(v, "isoformat") else v

    return {
        "success_key": 1,
        "fleet": fleet.vehicle_details(vehicle),
        "vehicle": {k: _s(v) for k, v in (veh or {}).items()},
        "assignment": {k: _s(v) for k, v in (assignment or {}).items()} or None,
        "assigned_rider_name": rider_name,
        "active_job": {k: _s(v) for k, v in (active_job or {}).items()} or None,
        "last_location": {
            "latitude": gps.latitude if gps else None,
            "longitude": gps.longitude if gps else None,
            "speed": gps.speed if gps else None,
            "timestamp": str(gps.timestamp) if gps and gps.timestamp else None,
        } if gps else None,
        "latest_inspection": {k: _s(v) for k, v in (latest_inspection or {}).items()} or None,
        "next_service": {k: _s(v) for k, v in (next_service or {}).items()} or None,
        "stats_30d": {
            "fuel_quantity": float(fuel.qty or 0),
            "fuel_cost": float(fuel.cost or 0),
            "fuel_efficiency_kmpl": round(float(fuel.kmpl or 0), 2),
            "maintenance_cost": float(maint_cost.cost or 0),
            "maintenance_count": maint_cost.n,
            "completed_deliveries": deliveries,
            "distance_km": round(float(distance or 0), 2),
            "period": {"from": str(frm), "to": str(to)},
        },
    }


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_vehicle_performance(vehicle, frm=None, to=None):
    _manager_guard()
    companies.check_record("Vehicle", vehicle)
    frm, to = _date_range(frm, to)
    result = analytics_api.fleet_performance(frm=frm, to=to, vehicle=vehicle)
    by_vehicle = [v for v in result.get("by_vehicle", []) if v["vehicle"] == vehicle]
    return {
        "success_key": 1,
        "vehicle": by_vehicle[0] if by_vehicle else None,
        "fleet": result.get("fleet", {}),
        "period": {"from": str(frm), "to": str(to)},
    }


# ---------------------------------------------------------------------------
# Delivery snapshot + route
# ---------------------------------------------------------------------------

@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_delivery_snapshot(delivery_job):
    _manager_guard()
    companies.check_record("Delivery Job", delivery_job)
    job = frappe.db.get_value(
        "Delivery Job", delivery_job,
        ["name", "customer", "customer_name", "customer_address", "customer_contact",
         "delivery_note", "delivery_trip", "driver", "driver_name", "rider_profile",
         "assigned_employee", "vehicle", "scheduled_date", "scheduled_time",
         "scheduled_delivery_start", "scheduled_delivery_end", "delivery_type",
         "delivery_batch", "delivery_zone", "delivery_sla", "branch", "company",
         "status", "priority", "estimated_distance", "estimated_duration",
         "latitude", "longitude", "location_accuracy", "dispatched_at",
         "accepted_at", "en_route_at", "arrived_at", "started_delivery_at",
         "completed_at", "cancelled_at", "actual_distance", "actual_duration",
         "delay_minutes", "actual_pickup_time", "actual_delivery_time",
         "first_attempt_date", "number_of_attempts", "customer_delivery_charge",
         "actual_delivery_cost", "delivery_revenue", "cod_expected", "cod_collected",
         "sla_status", "proof_of_delivery", "grand_total", "payment_status",
         "return_status", "items_returned_at", "items_returned_by",
         "dn_cancelled", "dn_cancelled_at", "dn_cancel_acknowledged_by", "dn_cancel_acknowledged_at",
         "address_display", "cod_expected", "created_via",
         "delivery_notes", "special_instructions", "created_via", "creation",
         "modified"],
        as_dict=True,
    )
    if not job:
        frappe.throw(_("Delivery Job not found"), frappe.DoesNotExistError)

    rider_name = frappe.db.get_value("Rider Profile", job.rider_profile, "rider_name") if job.rider_profile else None
    vehicle_plate = frappe.db.get_value("Vehicle", job.vehicle, "license_plate") if job.vehicle else None
    zone_name = frappe.db.get_value("Delivery Zone", job.delivery_zone, "zone_name") if job.delivery_zone else None

    items = frappe.get_all(
        "Delivery Job Item",
        filters={"parent": delivery_job},
        fields=["name", "item_code", "item_name", "qty", "uom", "rate", "amount",
                "delivered_qty", "undelivered_qty"],
    )
    attempts = frappe.get_all(
        "Delivery Attempt",
        filters={"delivery_job": delivery_job},
        fields=["name", "attempt_number", "attempt_status", "failure_reason",
                "attempt_date", "arrival_time", "completion_time", "rider",
                "vehicle", "gps_latitude", "gps_longitude", "notes", "attachment"],
        order_by="attempt_number asc",
    )
    pods = frappe.get_all(
        "Proof of Delivery",
        filters={"delivery_job": delivery_job},
        fields=["name", "recipient_name", "recipient_phone", "received_by",
                "delivery_timestamp", "gps_latitude", "gps_longitude",
                "customer_signature", "delivery_photograph", "outcome",
                "verification_method", "override_by", "override_reason",
                "otp_verification_status", "otp_verified_at", "notes"],
        order_by="delivery_timestamp desc",
    )
    for p in pods:
        p["photos"] = frappe.get_all("Proof of Delivery Photo", filters={"parent": p.name},
                                     pluck="file_url", order_by="idx asc")
        p["items"] = frappe.get_all(
            "Proof of Delivery Item", filters={"parent": p.name},
            fields=["job_item", "item_code", "item_name", "uom", "qty", "delivered_qty", "undelivered_qty"],
            order_by="idx asc")
    events = frappe.get_all(
        "Delivery Event",
        filters={"delivery_job": delivery_job},
        fields=["name", "event_type", "timestamp", "old_status", "new_status",
                "notes", "reason", "created_via", "latitude", "longitude"],
        order_by="timestamp asc",
    )
    stops = frappe.get_all(
        "Delivery Job Stop",
        filters={"delivery_job": delivery_job},
        fields=["name", "stop_sequence", "stop_type", "stop_status", "customer",
                "latitude", "longitude", "expected_arrival", "actual_arrival",
                "departure_time", "waiting_duration", "notes"],
        order_by="stop_sequence asc",
    )
    expenses = frappe.get_all(
        "Delivery Expense",
        filters={"delivery_job": delivery_job},
        fields=["name", "expense_type", "amount", "expense_status",
                "expense_date", "description"],
    )

    def _s(doc):
        return {k: (str(v) if v and hasattr(v, "isoformat") else v)
                for k, v in doc.items()} if doc else None

    return {
        "success_key": 1,
        "job": _s(job),
        "rider_name": rider_name,
        "vehicle_plate": vehicle_plate,
        "zone_name": zone_name,
        "items": items,
        "attempts": [_s(a) for a in attempts],
        "proofs_of_delivery": [_s(p) for p in pods],
        "events": [_s(e) for e in events],
        "stops": [_s(s) for s in stops],
        "expenses": [_s(e) for e in expenses],
        "delivery_code": _delivery_code_state(job),
    }


def _delivery_code_state(job):
    """Delivery-code status for the snapshot (never the code itself)."""
    job_doc = frappe._dict(name=job.name, status=job.status, arrived_at=job.arrived_at)
    override = otp_lib.active_override(job_doc)
    last = frappe.get_all(
        "Delivery OTP",
        filters={"delivery_job": job.name, "channel": ["!=", otp_lib.OVERRIDE]},
        fields=["status", "channel", "sent_to", "sent_at", "expires_at", "attempts"],
        order_by="creation desc", limit=1,
    )
    return {
        "require_otp": otp_lib.otp_required(),
        "otp_required": otp_lib.job_otp_required(job_doc),
        "can_override": job.status == lc.ARRIVED and not override,
        "override": {"by": override.override_by, "reason": override.override_reason} if override else None,
        "last_code": {k: (str(v) if v and hasattr(v, "isoformat") else v) for k, v in last[0].items()}
        if last else None,
        "sends": frappe.db.count("Delivery OTP", {"delivery_job": job.name, "channel": ["!=", otp_lib.OVERRIDE]}),
    }


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_delivery_route(delivery_job, limit=500):
    """GPS trail for a delivery job + rider's current position."""
    _manager_guard()
    companies.check_record("Delivery Job", delivery_job)
    points = frappe.get_all(
        "GPS Log",
        filters={"delivery_job": delivery_job},
        fields=["latitude", "longitude", "speed", "location_accuracy", "timestamp",
                "heading", "address"],
        order_by="timestamp asc",
        limit_page_length=min(int(limit), 2000),
    )
    job = frappe.db.get_value(
        "Delivery Job", delivery_job,
        ["name", "status", "rider_profile", "driver", "latitude", "longitude",
         "vehicle"],
        as_dict=True,
    )
    rider_pos = None
    if job and job.status in ACTIVE_JOB_STATUSES:
        avail = _latest_availability()
        a = avail.get(job.rider_profile) or {}
        if a.get("last_location_latitude") is not None:
            rider_pos = {
                "latitude": a.last_location_latitude,
                "longitude": a.last_location_longitude,
                "last_updated": str(a.last_updated),
            }
    for p in points:
        p["timestamp"] = str(p.timestamp)
    return {
        "success_key": 1,
        "delivery_job": delivery_job,
        "job": {k: (str(v) if v and hasattr(v, "isoformat") else v)
                for k, v in (job or {}).items()},
        "points": points,
        "rider_position": rider_pos,
    }


# ---------------------------------------------------------------------------
# Dispatch actions
# ---------------------------------------------------------------------------

def _validate_assignment(delivery_job, rider, vehicle=None):
    """Server-side validation before assigning a delivery to a rider."""
    job = frappe.db.get_value(
        "Delivery Job", delivery_job,
        ["name", "status", "rider_profile", "driver", "vehicle",
         "delivery_batch", "company", "branch"],
        as_dict=True,
    )
    if not job:
        frappe.throw(_("Delivery Job not found"), frappe.DoesNotExistError)
    if job.status != lc.PENDING_DISPATCH:
        frappe.throw(
            _("Only {0} deliveries can be assigned (this one is {1})").format(lc.PENDING_DISPATCH, job.status),
            lc.InvalidTransitionError,
        )
    if job.delivery_batch:
        frappe.throw(
            _("{0} is on run {1}: dispatch the run, or remove it from the run first").format(
                delivery_job, job.delivery_batch),
            lc.InvalidTransitionError,
        )

    # Rider: active and available (Busy is fine); vehicle: not in
    # Maintenance / Inactive, not another rider's, latest inspection passed.
    # The one-active-job rule for standalone jobs is enforced in
    # DeliveryJob.transition.
    rp = runs.check_rider(rider)
    vehicle = vehicle or rp.default_vehicle
    if vehicle:
        runs.check_vehicle(vehicle, rider=rider)
    return job, rp, vehicle


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def assign_delivery(delivery_job, rider, vehicle=None):
    """Assign a Pending Dispatch job to a rider (Pending Dispatch -> Assigned)."""
    _manager_guard()
    companies.check_record("Delivery Job", delivery_job)
    companies.check_record("Rider Profile", rider)
    actor = lc.require_staff_actor_role()
    job, rp, vehicle = _validate_assignment(delivery_job, rider, vehicle)
    doc = frappe.get_doc("Delivery Job", delivery_job)
    result = doc.transition(lc.ASSIGNED, actor_role=actor, rider_profile=rider, vehicle=vehicle)
    frappe.db.commit()
    return {"success_key": 1, "delivery_job": delivery_job, "rider": rider,
            "vehicle": doc.vehicle, "status": doc.status, "event_id": result.event}


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def set_rider_availability(rider, status, notes=None):
    """Set a rider's availability (Available, On Break or Offline).

    Dispatchers, supervisors and managers only. Same rules as the rider app:
    Busy can't be set, and nothing changes while the rider holds a job that
    is Out for Delivery, Arrived or Failed (409). Records who made the change.
    """
    _manager_guard()
    companies.check_record("Rider Profile", rider)
    roles.require(roles.DISPATCH)
    if not frappe.db.exists("Rider Profile", rider):
        frappe.throw(_("Rider Profile {0} not found").format(rider), frappe.DoesNotExistError)
    user = frappe.session.user
    who = f"Set by {frappe.utils.get_fullname(user)} ({user})"
    ra.change_availability(rider, status, notes=f"{who}: {notes}" if notes else who)
    frappe.db.commit()
    rows = _rider_rows(only=rider)
    return {"success_key": 1, "ok": True, "rider": rows[0] if rows else None}


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def allow_completion_without_otp(delivery_job, reason=None):
    """Let the rider complete this Arrived job without the customer's code
    (no phone, SMS down, ...). Dispatchers, supervisors and managers only;
    a reason is required. Applies to the current arrival only and is
    recorded on the Proof of Delivery."""
    _manager_guard()
    companies.check_record("Delivery Job", delivery_job)
    roles.require(roles.DISPATCH)
    if not frappe.db.exists("Delivery Job", delivery_job):
        frappe.throw(_("Delivery Job {0} not found").format(delivery_job), frappe.DoesNotExistError)
    job = frappe.get_doc("Delivery Job", delivery_job)
    rec = otp_lib.grant_override(job, reason)
    frappe.db.commit()
    return {"success_key": 1, "ok": True, "delivery_job": delivery_job,
            "override_by": rec.override_by, "override_reason": rec.override_reason}


def _staff_transition(delivery_job, new_status, reason=None, notes=None):
    _manager_guard()
    companies.check_record("Delivery Job", delivery_job)
    actor = lc.require_staff_actor_role()
    doc = frappe.get_doc("Delivery Job", delivery_job)
    result = doc.transition(new_status, actor_role=actor, reason=reason, notes=notes)
    frappe.db.commit()
    return {"success_key": 1, "ok": True, "delivery_job": delivery_job,
            "job": lc.job_summary(doc), "event_id": result.event}


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def unassign_delivery(delivery_job, reason=None):
    """Take an Assigned or Accepted job back to Pending Dispatch."""
    return _staff_transition(delivery_job, lc.PENDING_DISPATCH, reason=reason or "Unassigned by dispatcher")


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def reassign_delivery(delivery_job, rider, vehicle=None, reason=None):
    """Move an Assigned or Accepted job to another rider in one step.

    Unassign (back to Pending Dispatch) and assign run in a single database
    transaction through DeliveryJob.transition. If the new assignment is
    refused (rider off duty, one-active-job rule, vehicle, ...), everything
    is rolled back: the job stays with its original rider and no Assignment
    History is written. Dispatchers, supervisors and managers only.
    """
    _manager_guard()
    companies.check_record("Delivery Job", delivery_job)
    companies.check_record("Rider Profile", rider)
    roles.require(roles.DISPATCH)
    actor = lc.require_staff_actor_role()
    job = frappe.db.get_value("Delivery Job", delivery_job, ["name", "status", "rider_profile"], as_dict=True)
    if not job:
        frappe.throw(_("Delivery Job {0} not found").format(delivery_job), frappe.DoesNotExistError)
    if job.status not in (lc.ASSIGNED, lc.ACCEPTED):
        frappe.throw(
            _("Only {0} or {1} deliveries can be reassigned (this one is {2})")
            .format(lc.ASSIGNED, lc.ACCEPTED, job.status),
            lc.InvalidTransitionError,
        )
    if not rider:
        frappe.throw(_("Choose a rider to reassign the delivery to"))
    if rider == job.rider_profile:
        frappe.throw(_("The delivery is already assigned to this rider"))

    reason = (reason or "").strip() or "Reassigned by dispatcher"
    savepoint = "reassign_delivery"
    frappe.db.savepoint(savepoint)
    try:
        doc = frappe.get_doc("Delivery Job", delivery_job)
        doc.transition(lc.PENDING_DISPATCH, actor_role=actor, reason=reason)
        vehicle = _validate_assignment(delivery_job, rider, vehicle)[2]
        doc = frappe.get_doc("Delivery Job", delivery_job)
        result = doc.transition(lc.ASSIGNED, actor_role=actor, rider_profile=rider,
                                vehicle=vehicle, reason=reason)
    except Exception:
        frappe.db.rollback(save_point=savepoint)
        raise
    frappe.db.commit()
    return {"success_key": 1, "ok": True, "delivery_job": delivery_job,
            "from_rider": job.rider_profile, "rider": rider, "vehicle": doc.vehicle,
            "status": doc.status, "job": lc.job_summary(doc), "event_id": result.event}


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def mark_items_returned(delivery_job, notes=None):
    """The undelivered items of a Partially Delivered job are back at the
    store. Dispatchers, supervisors and managers only. Releases the rider
    (Busy -> Available) if they hold nothing else."""
    _manager_guard()
    companies.check_record("Delivery Job", delivery_job)
    roles.require(roles.DISPATCH)
    actor = lc.require_staff_actor_role()
    if not frappe.db.exists("Delivery Job", delivery_job):
        frappe.throw(_("Delivery Job {0} not found").format(delivery_job), frappe.DoesNotExistError)
    doc = frappe.get_doc("Delivery Job", delivery_job)
    result = doc.confirm_items_returned(actor_role=actor, notes=notes)
    frappe.db.commit()
    return {"success_key": 1, "ok": True, "delivery_job": delivery_job,
            "job": lc.job_summary(delivery_job), "event_id": result.event}


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def cancel_delivery(delivery_job, reason):
    """Cancel a job before it leaves the store (reason required)."""
    return _staff_transition(delivery_job, lc.CANCELLED, reason=reason)


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def redispatch_delivery(delivery_job, reason=None):
    """Failed -> Pending Dispatch, for another attempt. Only Failed jobs:
    taking back an Assigned or Accepted job is unassign_delivery."""
    _manager_guard()
    companies.check_record("Delivery Job", delivery_job)
    lc.require_staff_actor_role()
    status = frappe.db.get_value("Delivery Job", delivery_job, "status")
    if status and status != lc.FAILED:
        frappe.throw(_("Only {0} deliveries can be re-dispatched (this one is {1})").format(lc.FAILED, status),
                     lc.InvalidTransitionError)
    return _staff_transition(delivery_job, lc.PENDING_DISPATCH, reason=reason or "Re-attempt")


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def mark_returned(delivery_job, notes=None):
    """Failed -> Returned: the goods are back at the store."""
    return _staff_transition(delivery_job, lc.RETURNED, notes=notes)


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def acknowledge_dn_cancelled(delivery_job, notes=None):
    """A dispatcher has seen that the job's Delivery Note was cancelled while
    the delivery was under way (and decided what to do). Records who and
    when; dn_cancelled stays set as history, but the job leaves the
    dashboard count and the Exceptions tab. Dispatchers, supervisors and
    managers only."""
    _manager_guard()
    companies.check_record("Delivery Job", delivery_job)
    actor = lc.require_staff_actor_role()
    job = frappe.db.get_value("Delivery Job", delivery_job,
                              ["name", "status", "dn_cancelled", "dn_cancel_acknowledged_at", "delivery_note"],
                              as_dict=True)
    if not job:
        frappe.throw(_("Delivery Job {0} not found").format(delivery_job), frappe.DoesNotExistError)
    if not job.dn_cancelled:
        frappe.throw(_("{0}'s Delivery Note wasn't cancelled").format(delivery_job), lc.InvalidTransitionError)
    if job.dn_cancel_acknowledged_at:
        frappe.throw(_("Already acknowledged"), lc.InvalidTransitionError)
    now = now_datetime()
    user = frappe.session.user
    frappe.db.set_value("Delivery Job", delivery_job,
                        {"dn_cancel_acknowledged_by": user, "dn_cancel_acknowledged_at": now})
    frappe.get_doc({
        "doctype": "Delivery Event", "delivery_job": delivery_job, "event_type": "Exception",
        "timestamp": now, "created_by": user, "created_via": "Manual", "actor_role": actor,
        "action": "dn_cancel_acknowledged", "old_status": job.status, "new_status": job.status,
        "notes": f"Delivery Note {job.delivery_note} cancellation acknowledged" + (f": {notes}" if notes else ""),
    }).insert(ignore_permissions=True)
    frappe.db.commit()
    return {"success_key": 1, "ok": True, "delivery_job": delivery_job,
            "acknowledged_by": user, "acknowledged_at": str(now)}


# ---------------------------------------------------------------------------
# Analytics wrappers (delegate to analytics_api for consistent calculations)
# ---------------------------------------------------------------------------

@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_delivery_analytics(frm=None, to=None, **filters):
    _manager_guard()
    frm, to = _date_range(frm, to, 30)
    kpis = analytics_api.executive_kpis(frm=frm, to=to, **filters)
    trends = analytics_api.delivery_trends(frm=frm, to=to, group_by="day", **filters)
    status = analytics_api.status_distribution(frm=frm, to=to, **filters)
    sla = analytics_api.sla_compliance(frm=frm, to=to, **filters)
    eff = analytics_api.operational_efficiency(frm=frm, to=to, **filters)
    return {
        "success_key": 1,
        "period": {"from": str(frm), "to": str(to)},
        "kpis": kpis.get("kpis", {}),
        "formulas": kpis.get("formulas", {}),
        "trends": trends.get("data", []),
        "status_distribution": status.get("data", []),
        "sla_compliance": sla.get("data", []),
        "efficiency": eff.get("efficiency", {}),
    }


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_rider_analytics(frm=None, to=None, **filters):
    _manager_guard()
    frm, to = _date_range(frm, to, 30)
    return analytics_api.rider_performance(frm=frm, to=to, **filters)


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_fleet_analytics(frm=None, to=None, **filters):
    _manager_guard()
    frm, to = _date_range(frm, to, 30)
    fleet = analytics_api.fleet_performance(frm=frm, to=to, **filters)
    fuel = analytics_api.fuel_trends(frm=frm, to=to, **filters)
    fleet["fuel_trends"] = fuel.get("data", [])
    fleet["period"] = {"from": str(frm), "to": str(to)}
    return fleet


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_geographic_analytics(frm=None, to=None, **filters):
    _manager_guard()
    frm, to = _date_range(frm, to, 30)
    geo = analytics_api.geographic_analytics(frm=frm, to=to, **filters)
    geo["period"] = {"from": str(frm), "to": str(to)}
    return geo


# ---------------------------------------------------------------------------
# Generic list + meta endpoints for module pages
# ---------------------------------------------------------------------------

def _sanitize_filters(raw):
    """Validate a JSON filter dict against DocType meta fields."""
    if not raw:
        return {}
    if isinstance(raw, str):
        raw = json.loads(raw)
    return raw or {}


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_doctype_fields(doctype):
    """Return field metadata for allowlisted doctypes (for dynamic tables)."""
    _manager_guard()
    if doctype not in LISTABLE_DOCTYPES:
        frappe.throw(_("Doctype not allowed"), frappe.PermissionError)
    meta = frappe.get_meta(doctype)
    fields = []
    for f in meta.fields:
        if f.fieldtype in ("Section Break", "Column Break", "Tab Break", "HTML", "Button"):
            continue
        if f.fieldtype == "Table":
            continue
        fields.append({
            "fieldname": f.fieldname,
            "label": f.label or f.fieldname,
            "fieldtype": f.fieldtype,
            "options": f.options,
        })
    return {"success_key": 1, "doctype": doctype, "fields": fields}


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def list_doctype(doctype, filters=None, fields=None, or_filters=None,
                 order_by=None, limit_start=0, limit_page_length=50):
    """Generic paginated list for allowlisted DocTypes.

    `filters` is a JSON object: {field: value} or {field: [op, value]}.
    `fields` is a comma-separated list (validated against meta).
    """
    _manager_guard()
    if doctype not in LISTABLE_DOCTYPES:
        frappe.throw(_("Doctype not allowed"), frappe.PermissionError)

    meta = frappe.get_meta(doctype)
    valid = {f.fieldname for f in meta.fields} | {"name", "creation", "modified"}

    def clean_field_list(fl):
        if not fl:
            return None
        names = [x.strip() for x in fl.split(",") if x.strip()]
        bad = [x for x in names if x not in valid]
        if bad:
            frappe.throw(_("Invalid fields: {0}").format(", ".join(bad)))
        return names

    field_list = clean_field_list(fields) or [
        "name", "creation", "modified"
    ]

    f = _sanitize_filters(filters)
    clean_filters = {}
    for k, v in f.items():
        if k not in valid:
            frappe.throw(_("Invalid filter field: {0}").format(k))
        clean_filters[k] = v
    # Company-level access: only the user's companies (asking for another is refused).
    if doctype in companies.COMPANY_FIELD:
        asked = clean_filters.get(companies.COMPANY_FIELD[doctype])
        cos = companies.scope(asked if isinstance(asked, str) else None)
        clean_filters = companies.add_filter(clean_filters, doctype, cos)

    orf = None
    if or_filters:
        try:
            orf = json.loads(or_filters) if isinstance(or_filters, str) else or_filters
        except Exception:
            orf = None
        if isinstance(orf, dict):
            orf = [
                [k] + (v if isinstance(v, list) else [v])
                for k, v in orf.items() if k in valid
            ] or None

    if meta.issingle:
        doc = frappe.get_doc(doctype)
        data = doc.as_dict()
        keep = set(field_list) | {"name", "creation", "modified"}
        row = {k: v for k, v in data.items() if k in keep}
        for k, v in list(row.items()):
            if v is not None and hasattr(v, "isoformat"):
                row[k] = str(v)
        return {
            "success_key": 1,
            "doctype": doctype,
            "data": [row],
            "total": 1,
            "start": 0,
            "page_length": 1,
        }

    start = max(int(limit_start or 0), 0)
    page = min(max(int(limit_page_length or 50), 1), 500)

    rows = frappe.get_all(
        doctype,
        filters=clean_filters or None,
        or_filters=orf,
        fields=field_list,
        order_by=order_by or "creation desc",
        limit_start=start,
        limit_page_length=page,
    )
    total = frappe.db.count(doctype, filters=clean_filters or None)

    # stringify dates for JSON safety
    for r in rows:
        for k, v in list(r.items()):
            if v is not None and hasattr(v, "isoformat"):
                r[k] = str(v)
    return {
        "success_key": 1,
        "doctype": doctype,
        "data": rows,
        "total": total,
        "start": start,
        "page_length": page,
    }


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_filter_options(doctype, field, value_field="name"):
    """Values for a filter dropdown.

    options: the distinct values of `field` (kept for older callers).
    pairs: [{value, label}], where value is `value_field` (default: the
    record's name, which is what Link fields store) and label is `field`.
    A dropdown shows the label and filters by the value; list columns use
    the same pairs to show names instead of IDs.
    """
    _manager_guard()
    if doctype not in LISTABLE_DOCTYPES:
        frappe.throw(_("Doctype not allowed"), frappe.PermissionError)
    meta = frappe.get_meta(doctype)
    df = meta.get_field(field)
    if not df or df.fieldtype not in ("Link", "Select", "Data"):
        frappe.throw(_("Field not filterable"))
    if df.fieldtype == "Select":
        opts = [o for o in (df.options or "").split("\n") if o]
        return {"success_key": 1, "options": opts, "pairs": [{"value": o, "label": o} for o in opts]}
    if value_field != "name" and not meta.get_field(value_field):
        frappe.throw(_("Field not filterable"))
    filters = {field: ["is", "set"]}
    if doctype in companies.COMPANY_FIELD:
        filters = companies.add_filter(filters, doctype, companies.scope())
    rows = frappe.get_all(doctype, filters=filters, fields=[f"{value_field} as value", f"{field} as label"],
                          order_by=f"{field} asc", limit_page_length=500)
    pairs = [{"value": r.value, "label": r.label} for r in rows]
    return {"success_key": 1, "options": sorted({r.label for r in rows}), "pairs": pairs}
