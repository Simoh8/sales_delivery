"""Delivery Runs (DocType: Delivery Batch): shared checks and the run summary.

- check_rider / check_vehicle: who and what can be assigned. Used by single
  assignments (command_center_api._validate_assignment) and by runs.
- run_summary: stops, items, weight against vehicle capacity, amount to
  collect, distance and the warnings shown before dispatch.

Weight: qty x the item's unit conversion x Item.weight_per_unit, converted to
kg through UOM Conversion Factor. Items that can't be weighed are listed as
"weight unknown"; only the known weight is checked against capacity.
"""

import math

import frappe
from frappe import _
from frappe.utils import flt

from ledgerctrl.ledgerctrl import lifecycle as lc

# Vehicle.custom_vehicle_status
VEHICLE_AVAILABLE = "Available"
VEHICLE_ASSIGNED = "Assigned"
VEHICLE_MAINTENANCE = "Maintenance"
VEHICLE_INACTIVE = "Inactive"
VEHICLE_STATUSES = [VEHICLE_AVAILABLE, VEHICLE_ASSIGNED, VEHICLE_MAINTENANCE, VEHICLE_INACTIVE]
VEHICLE_BLOCKED = (VEHICLE_MAINTENANCE, VEHICLE_INACTIVE)

OPEN_RUN_STATUSES = [lc.RUN_DRAFT, lc.RUN_ASSIGNED, lc.RUN_IN_PROGRESS]
ACTIVE_RUN_STATUSES = [lc.RUN_ASSIGNED, lc.RUN_IN_PROGRESS]

KG = "Kg"

# Job fields used for run stops and candidates.
STOP_FIELDS = [
    "name", "customer", "customer_name", "customer_address", "address_display",
    "status", "priority", "scheduled_date", "scheduled_time", "delivery_note",
    "latitude", "longitude", "cod_expected", "customer_delivery_charge",
    "estimated_distance", "rider_profile", "vehicle", "delivery_batch", "company",
]


class CapacityError(frappe.ValidationError):
    """The run's known weight is over the vehicle's capacity (HTTP 409)."""

    http_status_code = 409


# --- small helpers ------------------------------------------------------------


def no_address(job):
    """True when the job has neither an Address nor address text."""
    return not job.get("customer_address") and not (job.get("address_display") or "").strip()


def valid_latlng(lat, lng):
    try:
        a, b = float(lat), float(lng)
    except (TypeError, ValueError):
        return False
    if not (-90 <= a <= 90 and -180 <= b <= 180):
        return False
    return not (abs(a) < 1e-6 and abs(b) < 1e-6)


def haversine_km(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(h))


def address_cities(address_names):
    names = [a for a in set(address_names) if a]
    if not names:
        return {}
    return dict(frappe.get_all("Address", filters={"name": ["in", names]}, fields=["name", "city"], as_list=True))


def run_jobs(run_name):
    """The run's job names in stop order."""
    return frappe.get_all("Delivery Batch Item", filters={"parent": run_name, "parenttype": "Delivery Batch"},
                          pluck="delivery_job", order_by="idx asc")


def stop_rows(job_names):
    """Job dicts in the given order, with no_address, has_location and city."""
    if not job_names:
        return []
    rows = {j.name: j for j in frappe.get_all("Delivery Job", filters={"name": ["in", list(job_names)]},
                                               fields=STOP_FIELDS)}
    cities = address_cities([r.customer_address for r in rows.values()])
    out = []
    for i, name in enumerate(job_names, start=1):
        j = rows.get(name)
        if not j:
            continue
        j = frappe._dict(j)
        j.stop_sequence = i
        j.no_address = no_address(j)
        j.has_location = valid_latlng(j.latitude, j.longitude)
        j.city = cities.get(j.customer_address) or None
        j.delivery_fee = flt(j.pop("customer_delivery_charge", 0))
        for k in ("scheduled_date", "scheduled_time"):
            j[k] = str(j[k]) if j.get(k) else None
        out.append(j)
    return out


# --- rider and vehicle checks -------------------------------------------------------


def check_rider(rider, on=None):
    """The rider exists, is Active, is available for work (not Off duty,
    On Break or Unavailable; Busy is fine) and their driving licence hasn't
    expired by `on` (default today; a run's date for runs; no licence date
    on file doesn't block). Returns the Rider Profile row."""
    from ledgerctrl.ledgerctrl import fleet

    from ledgerctrl.ledgerctrl.doctype.rider_availability import rider_availability as ra

    if not rider:
        frappe.throw(_("Choose a rider"))
    rp = frappe.db.get_value(
        "Rider Profile", rider,
        ["name", "rider_name", "employment_status", "employee", "default_vehicle", "company", "licence_expiry"],
        as_dict=True,
    )
    if not rp:
        frappe.throw(_("Rider Profile {0} not found").format(rider), frappe.DoesNotExistError)
    if rp.employment_status != "Active":
        frappe.throw(_("Rider {0} is not active").format(rp.rider_name or rider))
    # A rider with no availability record is Offline (off duty).
    avail = ra.availability_of(ra.current_availability_map([rider]).get(rider))
    if avail in ra.NOT_ASSIGNABLE:
        label = "Off duty" if avail == ra.OFFLINE else avail
        frappe.throw(_("{0} is {1} and can't be assigned").format(rp.rider_name or rider, label))
    fleet.check_date(rp.licence_expiry, on, _("{0}'s driving licence").format(rp.rider_name or rider))
    return rp


def vehicle_status(vehicle):
    if not frappe.get_meta("Vehicle").has_field("custom_vehicle_status"):
        return VEHICLE_AVAILABLE
    return frappe.db.get_value("Vehicle", vehicle, "custom_vehicle_status") or VEHICLE_AVAILABLE


def vehicle_capacity(vehicle):
    if not vehicle or not frappe.get_meta("Vehicle").has_field("custom_capacity_kg"):
        return None
    cap = flt(frappe.db.get_value("Vehicle", vehicle, "custom_capacity_kg"))
    return cap if cap > 0 else None


def vehicle_active_run(vehicle, exclude_run=None):
    """An Assigned or In Progress run using the vehicle, other than exclude_run."""
    return frappe.db.get_value(
        "Delivery Batch",
        {"assigned_vehicle": vehicle, "batch_status": ["in", ACTIVE_RUN_STATUSES],
         "name": ["!=", exclude_run or ""]},
        "name",
    )


def check_vehicle(vehicle, rider=None, exclude_run=None, for_run=False, on=None):
    """The vehicle can be used: not in Maintenance or Inactive, insurance
    and inspection not expired by `on` (default today), not assigned to
    another rider (Fleet Assignment), latest inspection not Failed and, for
    a run, not on another active run."""
    from ledgerctrl.ledgerctrl import fleet

    if not frappe.db.exists("Vehicle", vehicle):
        frappe.throw(_("Vehicle {0} not found").format(vehicle), frappe.DoesNotExistError)
    status = vehicle_status(vehicle)
    if status in VEHICLE_BLOCKED:
        frappe.throw(_("Vehicle {0} is {1} and can't be used").format(vehicle, status))
    fleet.check_vehicle_expiry(vehicle, on)
    if for_run:
        other = vehicle_active_run(vehicle, exclude_run)
        if other:
            frappe.throw(_("Vehicle {0} is already on run {1}").format(vehicle, other))
    if rider:
        holder = frappe.db.get_value("Fleet Assignment", {"vehicle": vehicle, "assignment_status": "Active"}, "rider")
        if holder and holder != rider:
            frappe.throw(_("Vehicle is currently assigned to another rider"))
    latest = frappe.get_all("Vehicle Inspection", filters={"vehicle": vehicle},
                            fields=["inspection_result"], order_by="inspection_date desc", limit_page_length=1)
    if latest and latest[0].inspection_result == "Failed":
        frappe.throw(_("Vehicle failed its latest inspection"))


def set_vehicle_status(vehicle, status, only_if=None):
    """Set Vehicle.custom_vehicle_status (only when it is `only_if`, if given)."""
    if not vehicle or not frappe.get_meta("Vehicle").has_field("custom_vehicle_status"):
        return
    if only_if and vehicle_status(vehicle) != only_if:
        return
    frappe.db.set_value("Vehicle", vehicle, "custom_vehicle_status", status, update_modified=False)


# --- weight -------------------------------------------------------------------------


def _kg_per(uom, cache):
    """kg in one `uom` of weight, or None if there's no conversion."""
    if not uom:
        return None
    if uom in cache:
        return cache[uom]
    value = None
    if uom.lower() in ("kg", "kilogram", "kilograms"):
        value = 1.0
    else:
        to_kg = frappe.db.get_value("UOM Conversion Factor", {"from_uom": uom, "to_uom": KG}, "value")
        if flt(to_kg):
            value = flt(to_kg)
        else:
            from_kg = frappe.db.get_value("UOM Conversion Factor", {"from_uom": KG, "to_uom": uom}, "value")
            if flt(from_kg):
                value = 1.0 / flt(from_kg)
    cache[uom] = value
    return value


def job_item_weights(job_names):
    """{job: {"kg": known kg, "unknown": [{item_code, item_name, uom}]}}."""
    out = {j: {"kg": 0.0, "unknown": []} for j in job_names}
    if not job_names:
        return out
    rows = frappe.get_all("Delivery Job Item", filters={"parent": ["in", list(job_names)], "parenttype": "Delivery Job"},
                          fields=["parent", "item_code", "item_name", "qty", "uom"], order_by="idx asc")
    codes = list({r.item_code for r in rows if r.item_code})
    items = {i.name: i for i in frappe.get_all("Item", filters={"name": ["in", codes]},
                                                fields=["name", "stock_uom", "weight_per_unit", "weight_uom"])} if codes else {}
    conv = {}
    if codes:
        for c in frappe.get_all("UOM Conversion Detail", filters={"parent": ["in", codes], "parenttype": "Item"},
                                fields=["parent", "uom", "conversion_factor"]):
            conv[(c.parent, c.uom)] = flt(c.conversion_factor)
    kg_cache = {}
    for r in rows:
        item = items.get(r.item_code)
        kg = None
        if item and flt(item.weight_per_unit) > 0:
            per_kg = _kg_per(item.weight_uom, kg_cache)
            factor = 1.0 if (not r.uom or r.uom == item.stock_uom) else conv.get((r.item_code, r.uom))
            if per_kg and factor:
                kg = flt(r.qty) * factor * flt(item.weight_per_unit) * per_kg
        if kg is None:
            out[r.parent]["unknown"].append({"item_code": r.item_code, "item_name": r.item_name, "uom": r.uom})
        else:
            out[r.parent]["kg"] += kg
    return out


# --- summary --------------------------------------------------------------------


def run_summary(job_names, vehicle=None, warn_jobs=None):
    """Totals and warnings for jobs in stop order.

    warn_jobs: only these jobs raise no-address / unknown-weight warnings
    (adding to a dispatched run warns about the new stops only). The weight
    and capacity check always cover every job given.
    """
    stops = stop_rows(job_names)
    names = [s.name for s in stops]
    warn_set = set(warn_jobs) if warn_jobs is not None else set(names)

    items = frappe.get_all("Delivery Job Item", filters={"parent": ["in", names], "parenttype": "Delivery Job"},
                           fields=["uom", "qty"]) if names else []
    qty_by_uom = {}
    for it in items:
        key = it.uom or "Nos"
        qty_by_uom[key] = qty_by_uom.get(key, 0) + flt(it.qty)

    weights = job_item_weights(names)
    weight_kg = round(sum(w["kg"] for w in weights.values()), 3)
    unknown = [dict(u, delivery_job=j) for j in names for u in weights[j]["unknown"]]
    unknown_warn = [u for u in unknown if u["delivery_job"] in warn_set]

    # Distance: the jobs' own estimates if every job has one, else a
    # straight line from the store through the stops in order.
    distance_km, distance_kind = None, None
    if stops and all(flt(s.estimated_distance) > 0 for s in stops):
        distance_km, distance_kind = round(sum(flt(s.estimated_distance) for s in stops), 1), "estimated"
    else:
        pts = []
        lat, lng = (frappe.db.get_single_value("Delivery Settings", f) for f in ("store_latitude", "store_longitude"))
        if valid_latlng(lat, lng):
            pts.append((float(lat), float(lng)))
        pts += [(float(s.latitude), float(s.longitude)) for s in stops if s.has_location]
        if len(pts) >= 2:
            distance_km = round(sum(haversine_km(pts[i], pts[i + 1]) for i in range(len(pts) - 1)), 1)
            distance_kind = "straight_line"

    capacity = vehicle_capacity(vehicle)
    over = bool(capacity) and weight_kg > capacity

    no_addr = [s.name for s in stops if s.no_address and s.name in warn_set]
    warnings = []
    if no_addr:
        warnings.append({"code": "no_address", "jobs": no_addr,
                         "message": _("{0} stop(s) have no address: {1}").format(len(no_addr), ", ".join(no_addr))})
    if unknown_warn:
        codes = sorted({u["item_code"] for u in unknown_warn})
        warnings.append({"code": "weight_unknown", "items": codes,
                         "message": _("{0} item line(s) have no weight ({1}); the weight is at least {2} kg")
                         .format(len(unknown_warn), ", ".join(codes), weight_kg)})
    if vehicle and not capacity:
        warnings.append({"code": "no_capacity",
                         "message": _("Vehicle {0} has no capacity set, so capacity wasn't checked").format(vehicle)})

    return {
        "stops": len(stops),
        "item_lines": len(items),
        "qty_by_uom": qty_by_uom,
        "weight_kg": weight_kg,
        "weight_unknown_count": len(unknown),
        "weight_unknown_items": unknown,
        "cod_total": round(sum(flt(s.cod_expected) for s in stops), 2),
        "distance_km": distance_km,
        "distance_kind": distance_kind,
        "vehicle": vehicle,
        "capacity_kg": capacity,
        "over_capacity": over,
        "no_address_jobs": [s.name for s in stops if s.no_address],
        "warnings": warnings,
    }


def capacity_message(summary):
    at_least = _("at least ") if summary["weight_unknown_count"] else ""
    return _("The run weighs {0}{1} kg; {2} carries {3} kg. Remove stops or choose a bigger vehicle.").format(
        at_least, summary["weight_kg"], summary["vehicle"], summary["capacity_kg"])


def check_capacity(summary):
    if summary["over_capacity"]:
        frappe.throw(capacity_message(summary), CapacityError)
