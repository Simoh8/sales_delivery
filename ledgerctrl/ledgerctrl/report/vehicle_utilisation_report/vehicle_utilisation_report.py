"""Vehicle utilisation (PRD section 6, report 3).

Per vehicle, in the date range:
- Runs: dispatched Delivery Runs (Assigned, In Progress, Completed) by run
  date; Stops: their stops. Standalone: deliveries completed with the
  vehicle outside a run.
- Days used: distinct days with a run or a standalone delivery.
- Weight carried (kg): item weights of the run stops and standalone jobs
  (items without a weight count as 0; same rule as the run capacity check).
- Avg load %: each run's weight against the vehicle's capacity, averaged
  (blank without a capacity).
- Distance (km): the runs' actual distance, else their estimate ("est.").
"""

import frappe
from frappe import _
from frappe.utils import flt, getdate

from ledgerctrl.ledgerctrl import companies, runs
from ledgerctrl.ledgerctrl import lifecycle as lc
from ledgerctrl.ledgerctrl import reports

DISPATCHED_RUNS = (lc.RUN_ASSIGNED, lc.RUN_IN_PROGRESS, lc.RUN_COMPLETED)


def execute(filters=None):
    f = reports.prepare(filters)
    vfilters = companies.add_filter({}, "Vehicle", f.companies)
    if f.get("vehicle"):
        vfilters["name"] = f.vehicle
    meta = frappe.get_meta("Vehicle")
    fields = ["name", "license_plate", "vehicle_type"] + [
        x for x in ("custom_capacity_kg", "custom_vehicle_status") if meta.has_field(x)]
    vehicles = frappe.get_all("Vehicle", filters=vfilters, fields=fields, order_by="name asc")
    if not vehicles:
        return _columns(), [], None, None, []
    names = [v.name for v in vehicles]
    start, end = reports.dt_bounds(f)

    run_rows = frappe.get_all(
        "Delivery Batch",
        filters={"assigned_vehicle": ["in", names], "batch_status": ["in", list(DISPATCHED_RUNS)],
                 "batch_date": ["between", [f.from_date, f.to_date]]},
        fields=["name", "assigned_vehicle", "batch_date", "actual_distance", "total_estimated_distance"])
    stops = {}
    for row in frappe.get_all("Delivery Batch Item", filters={"parent": ["in", [r.name for r in run_rows] or [""]],
                                                              "parenttype": "Delivery Batch"},
                              fields=["parent", "delivery_job"]):
        stops.setdefault(row.parent, []).append(row.delivery_job)
    standalone = frappe.db.sql(f"""SELECT j.name, j.vehicle, DATE(j.completed_at) d FROM `tabDelivery Job` j
            WHERE j.vehicle IN {reports.in_sql(names)} AND IFNULL(j.delivery_batch, '') = ''
              AND j.status IN {reports.in_sql(lc.DELIVERED_STATUSES)}
              AND j.completed_at BETWEEN %(start)s AND %(end)s""", {"start": start, "end": end}, as_dict=True)
    weights = runs.job_item_weights({j for js in stops.values() for j in js} | {j.name for j in standalone})
    kg = lambda jobs: sum(flt(weights.get(j, {}).get("kg")) for j in jobs)

    data = []
    for v in vehicles:
        capacity = flt(v.get("custom_capacity_kg")) or None
        mine = [r for r in run_rows if r.assigned_vehicle == v.name]
        alone = [j for j in standalone if j.vehicle == v.name]
        loads, distance, estimated = [], 0.0, False
        for r in mine:
            if capacity:
                loads.append(kg(stops.get(r.name, [])) * 100.0 / capacity)
            if flt(r.actual_distance):
                distance += flt(r.actual_distance)
            elif flt(r.total_estimated_distance):
                distance += flt(r.total_estimated_distance)
                estimated = True
        days = {getdate(r.batch_date) for r in mine} | {getdate(j.d) for j in alone}
        weight = kg(j for r in mine for j in stops.get(r.name, [])) + kg(j.name for j in alone)
        data.append({
            "vehicle": v.name, "license_plate": v.license_plate, "vehicle_type": v.vehicle_type,
            "status": v.get("custom_vehicle_status") or runs.VEHICLE_AVAILABLE,
            "runs": len(mine), "stops": sum(len(stops.get(r.name, [])) for r in mine), "standalone": len(alone),
            "days_used": len(days), "weight_kg": round(weight, 2), "capacity_kg": capacity,
            "avg_load_pct": round(sum(loads) / len(loads), 1) if loads else None,
            "distance_km": round(distance, 1) if mine else None,
            "distance_source": (_("est.") if estimated else _("actual")) if distance else None,
        })
    used = [d for d in data if d["runs"] or d["standalone"]]
    return _columns(), data, None, _chart(used), _summary(data)


def _columns():
    return [
        {"fieldname": "vehicle", "label": _("Vehicle"), "fieldtype": "Link", "options": "Vehicle", "width": 120},
        {"fieldname": "license_plate", "label": _("Plate"), "fieldtype": "Data", "width": 100},
        {"fieldname": "vehicle_type", "label": _("Type"), "fieldtype": "Data", "width": 100},
        {"fieldname": "status", "label": _("Status"), "fieldtype": "Data", "width": 100},
        {"fieldname": "runs", "label": _("Runs"), "fieldtype": "Int", "width": 70},
        {"fieldname": "stops", "label": _("Stops"), "fieldtype": "Int", "width": 70},
        {"fieldname": "standalone", "label": _("Standalone"), "fieldtype": "Int", "width": 100},
        {"fieldname": "days_used", "label": _("Days Used"), "fieldtype": "Int", "width": 90},
        {"fieldname": "weight_kg", "label": _("Weight Carried (kg)"), "fieldtype": "Float", "precision": 2, "width": 150},
        {"fieldname": "capacity_kg", "label": _("Capacity (kg)"), "fieldtype": "Float", "precision": 1, "width": 110},
        {"fieldname": "avg_load_pct", "label": _("Avg Load %"), "fieldtype": "Percent", "width": 100},
        {"fieldname": "distance_km", "label": _("Distance (km)"), "fieldtype": "Float", "precision": 1, "width": 110},
        {"fieldname": "distance_source", "label": _("Distance From"), "fieldtype": "Data", "width": 100},
    ]


def _chart(data):
    if not data:
        return None
    return {
        "data": {"labels": [d["license_plate"] or d["vehicle"] for d in data],
                 "datasets": [{"name": _("Days Used"), "values": [d["days_used"] for d in data]}]},
        "type": "bar",
        "colors": ["#0284c7"],
    }


def _summary(data):
    return [
        {"label": _("Vehicles"), "value": len(data), "datatype": "Int"},
        {"label": _("Runs"), "value": sum(d["runs"] for d in data), "datatype": "Int"},
        {"label": _("Stops"), "value": sum(d["stops"] for d in data), "datatype": "Int"},
        {"label": _("Weight carried (kg)"), "value": round(sum(d["weight_kg"] for d in data), 1), "datatype": "Float"},
    ]
