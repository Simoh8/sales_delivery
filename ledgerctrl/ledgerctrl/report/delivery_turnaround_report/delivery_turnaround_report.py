"""Delivery turnaround time (PRD section 6, report 5).

For jobs delivered or partially delivered in the date range (completed_at),
the minutes between each step: Delivery Note posted -> job created ->
assigned -> out for delivery -> arrived -> delivered, and the total from the
Delivery Note (or the job's creation when it has none).

Group By: Job (one row per job), Day (completion date) or Rider: the
average and 90th percentile of each step, and the total's median (p50) and
p90. A step that was skipped or not recorded is left out of its averages.
"""

import frappe
from frappe import _
from frappe.utils import get_datetime

from ledgerctrl.ledgerctrl import lifecycle as lc
from ledgerctrl.ledgerctrl import reports

# (key, label, from field, to field); fields of the query below.
STEPS = [
    ("dn_to_created", "Note → Job", "dn_posted", "creation"),
    ("created_to_assigned", "Job → Assigned", "creation", "dispatched_at"),
    ("assigned_to_out", "Assigned → Out", "dispatched_at", "en_route_at"),
    ("out_to_arrived", "Out → Arrived", "en_route_at", "arrived_at"),
    ("arrived_to_delivered", "Arrived → Delivered", "arrived_at", "completed_at"),
]


def execute(filters=None):
    f = reports.prepare(filters)
    start, end = reports.dt_bounds(f)
    where = [reports.job_company_sql(f), f"j.status IN {reports.in_sql(lc.DELIVERED_STATUSES)}",
             "j.completed_at BETWEEN %(start)s AND %(end)s"]
    if f.get("rider"):
        where.append("j.rider_profile = %(rider)s")
    if f.get("vehicle"):
        where.append("j.vehicle = %(vehicle)s")
    jobs = frappe.db.sql(f"""SELECT j.name, j.customer_name, j.rider_profile, j.status, j.delivery_note,
                TIMESTAMP(dn.posting_date, IFNULL(dn.posting_time, '00:00:00')) dn_posted,
                j.creation, j.dispatched_at, j.en_route_at, j.arrived_at, j.completed_at
            FROM `tabDelivery Job` j LEFT JOIN `tabDelivery Note` dn ON dn.name = j.delivery_note
            WHERE {" AND ".join(where)} ORDER BY j.completed_at ASC""",
                         {"start": start, "end": end, "rider": f.get("rider"), "vehicle": f.get("vehicle")},
                         as_dict=True)
    names = reports.rider_names(j.rider_profile for j in jobs)
    for j in jobs:
        for key, _label, a, b in STEPS:
            j[key] = reports.minutes(j[a], j[b])
        j["total"] = reports.minutes(j.dn_posted or j.creation, j.completed_at)
        j["rider_name"] = names.get(j.rider_profile)

    group = (f.get("group_by") or "Job").lower()
    if group == "job":
        return _job_columns(), [_job_row(j) for j in jobs], None, None, _summary(jobs)
    key = (lambda j: str(get_datetime(j.completed_at).date())) if group == "day" else (lambda j: j.rider_profile or "")
    groups = {}
    for j in jobs:
        groups.setdefault(key(j), []).append(j)
    data = []
    for k in sorted(groups):
        rows = groups[k]
        row = {"group": k, "group_name": names.get(k) if group == "rider" else k, "jobs": len(rows)}
        for step, *_rest in STEPS:
            values = [r[step] for r in rows]
            row[f"{step}_avg"], row[f"{step}_p90"] = reports.average(values), reports.percentile(values, 90)
        totals = [r["total"] for r in rows]
        row.update(total_avg=reports.average(totals), total_p50=reports.percentile(totals, 50),
                   total_p90=reports.percentile(totals, 90))
        data.append(row)
    return _group_columns(group), data, None, _chart(data), _summary(jobs)


def _job_row(j):
    return {"delivery_job": j.name, "customer_name": j.customer_name, "rider": j.rider_profile,
            "rider_name": j.rider_name, "status": j.status, "delivery_note": j.delivery_note,
            "completed_at": j.completed_at, **{s[0]: j[s[0]] for s in STEPS}, "total": j["total"]}


def _mins(key, label, width=120):
    return {"fieldname": key, "label": _(label), "fieldtype": "Float", "precision": 1, "width": width}


def _job_columns():
    return [
        {"fieldname": "delivery_job", "label": _("Delivery Job"), "fieldtype": "Link", "options": "Delivery Job",
         "width": 130},
        {"fieldname": "customer_name", "label": _("Customer"), "fieldtype": "Data", "width": 150},
        {"fieldname": "rider_name", "label": _("Rider"), "fieldtype": "Data", "width": 130},
        {"fieldname": "status", "label": _("Status"), "fieldtype": "Data", "width": 120},
        {"fieldname": "completed_at", "label": _("Delivered At"), "fieldtype": "Datetime", "width": 150},
        *[_mins(k, f"{label} (min)") for k, label, *_r in STEPS],
        _mins("total", "Total (min)"),
        {"fieldname": "delivery_note", "label": _("Delivery Note"), "fieldtype": "Link", "options": "Delivery Note",
         "width": 140},
    ]


def _group_columns(group):
    cols = [
        {"fieldname": "group_name", "label": _("Day") if group == "day" else _("Rider"), "fieldtype": "Data",
         "width": 150},
        {"fieldname": "jobs", "label": _("Jobs"), "fieldtype": "Int", "width": 70},
    ]
    for k, label, *_r in STEPS:
        cols += [_mins(f"{k}_avg", f"{label} avg"), _mins(f"{k}_p90", f"{label} p90")]
    return cols + [_mins("total_avg", "Total avg"), _mins("total_p50", "Total p50"), _mins("total_p90", "Total p90")]


def _chart(data):
    if not data:
        return None
    return {
        "data": {"labels": [d["group_name"] or d["group"] for d in data],
                 "datasets": [{"name": _("Total p50 (min)"), "values": [d["total_p50"] or 0 for d in data]},
                              {"name": _("Total p90 (min)"), "values": [d["total_p90"] or 0 for d in data]}]},
        "type": "bar",
        "colors": ["#0284c7", "#f59e0b"],
    }


def _summary(jobs):
    totals = [j["total"] for j in jobs]
    return [
        {"label": _("Jobs delivered"), "value": len(jobs), "datatype": "Int"},
        {"label": _("Total p50 (min)"), "value": reports.percentile(totals, 50) or 0, "datatype": "Float"},
        {"label": _("Total p90 (min)"), "value": reports.percentile(totals, 90) or 0, "datatype": "Float"},
        {"label": _("Arrived → Delivered avg (min)"),
         "value": reports.average(j["arrived_to_delivered"] for j in jobs) or 0, "datatype": "Float"},
    ]
