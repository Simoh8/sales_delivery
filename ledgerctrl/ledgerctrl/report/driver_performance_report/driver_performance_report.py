"""Driver performance (PRD section 6, report 2).

Per rider, in the date range:
- Assigned: Assignment History rows (assigned_at). Rejected: those the rider
  rejected (rejected_at).
- Delivered / Partially Delivered: their jobs completed in the range.
- Failed: their failed delivery attempts (Failed, Customer unavailable).
- Success rate: (delivered + partial) / (that + failed attempts).
- Avg assigned → delivered and arrived → delivered: minutes, over the jobs
  they delivered.
- Code overrides: deliveries completed without the customer's code after a
  dispatcher allowed it (Proof of Delivery override_by).
- Licence: the licence expiry state (ok / soon / expired / missing).
"""

import frappe
from frappe import _

from ledgerctrl.ledgerctrl import companies, fleet
from ledgerctrl.ledgerctrl import lifecycle as lc
from ledgerctrl.ledgerctrl import reports


def execute(filters=None):
    f = reports.prepare(filters)
    start, end = reports.dt_bounds(f)
    rider_filters = companies.add_filter({}, "Rider Profile", f.companies)
    if f.get("rider"):
        rider_filters["name"] = f.rider
    riders = frappe.get_all("Rider Profile", filters=rider_filters,
                            fields=["name", "rider_name", "employee", "employment_status", "licence_expiry"],
                            order_by="rider_name asc")
    if not riders:
        return _columns(), [], None, None, []
    names = [r.name for r in riders]
    employees = {r.employee: r.name for r in riders if r.employee}
    p = {"start": start, "end": end, "fd": f.from_date, "td": f.to_date}

    assigned, rejected = {}, {}
    for emp, n in frappe.db.sql(f"""SELECT driver, COUNT(*) FROM `tabAssignment History`
            WHERE driver IN {reports.in_sql(employees)} AND assigned_at BETWEEN %(start)s AND %(end)s
            GROUP BY driver""", p):
        assigned[employees[emp]] = n
    for emp, n in frappe.db.sql(f"""SELECT driver, COUNT(*) FROM `tabAssignment History`
            WHERE driver IN {reports.in_sql(employees)} AND assignment_status = %(rejected)s
              AND rejected_at BETWEEN %(start)s AND %(end)s GROUP BY driver""",
                                dict(p, rejected=lc.ASSIGNMENT_REJECTED)):
        rejected[employees[emp]] = n

    jobs = frappe.db.sql(f"""SELECT j.rider_profile, j.status, j.dispatched_at, j.arrived_at, j.completed_at
            FROM `tabDelivery Job` j
            WHERE j.rider_profile IN {reports.in_sql(names)} AND j.status IN {reports.in_sql(lc.DELIVERED_STATUSES)}
              AND j.completed_at BETWEEN %(start)s AND %(end)s""", p, as_dict=True)

    failed = dict(frappe.db.sql(f"""SELECT rider, COUNT(*) FROM `tabDelivery Attempt`
            WHERE rider IN {reports.in_sql(names)} AND attempt_status IN {reports.in_sql(lc.ATTEMPT_FAILED_STATUSES)}
              AND attempt_date BETWEEN %(fd)s AND %(td)s GROUP BY rider""", p))

    overrides = dict(frappe.db.sql(f"""SELECT j.rider_profile, COUNT(*) FROM `tabProof of Delivery` pod
            JOIN `tabDelivery Job` j ON j.name = pod.delivery_job
            WHERE j.rider_profile IN {reports.in_sql(names)} AND IFNULL(pod.override_by, '') != ''
              AND pod.delivery_timestamp BETWEEN %(start)s AND %(end)s GROUP BY j.rider_profile""", p))

    warn = fleet.warning_days()
    data = []
    for r in riders:
        mine = [j for j in jobs if j.rider_profile == r.name]
        delivered = sum(1 for j in mine if j.status == lc.DELIVERED)
        partial = sum(1 for j in mine if j.status == lc.PARTIALLY_DELIVERED)
        fails = failed.get(r.name, 0)
        data.append({
            "rider": r.name, "rider_name": r.rider_name, "status": r.employment_status,
            "assigned": assigned.get(r.name, 0), "delivered": delivered, "partially_delivered": partial,
            "failed": fails, "rejected": rejected.get(r.name, 0),
            "success_rate": reports.rate(delivered + partial, delivered + partial + fails),
            "avg_assigned_to_delivered": reports.average(reports.minutes(j.dispatched_at, j.completed_at) for j in mine),
            "avg_arrived_to_delivered": reports.average(reports.minutes(j.arrived_at, j.completed_at) for j in mine),
            "code_overrides": overrides.get(r.name, 0),
            "licence": fleet.expiry_state(r.licence_expiry, warn=warn)["state"],
        })
    active = [d for d in data if d["assigned"] or d["delivered"] or d["partially_delivered"] or d["failed"]]
    return _columns(), data, None, _chart(active), _summary(data)


def _columns():
    count = lambda key, label: {"fieldname": key, "label": label, "fieldtype": "Int", "width": 100}
    return [
        {"fieldname": "rider", "label": _("Rider"), "fieldtype": "Link", "options": "Rider Profile", "width": 130},
        {"fieldname": "rider_name", "label": _("Name"), "fieldtype": "Data", "width": 160},
        {"fieldname": "status", "label": _("Status"), "fieldtype": "Data", "width": 90},
        count("assigned", _("Assigned")), count("delivered", _("Delivered")),
        count("partially_delivered", _("Partial")), count("failed", _("Failed")), count("rejected", _("Rejected")),
        {"fieldname": "success_rate", "label": _("Success Rate %"), "fieldtype": "Percent", "width": 120},
        {"fieldname": "avg_assigned_to_delivered", "label": _("Avg Assigned → Delivered (min)"),
         "fieldtype": "Float", "precision": 1, "width": 190},
        {"fieldname": "avg_arrived_to_delivered", "label": _("Avg Arrived → Delivered (min)"),
         "fieldtype": "Float", "precision": 1, "width": 180},
        count("code_overrides", _("Code Overrides")),
        {"fieldname": "licence", "label": _("Licence"), "fieldtype": "Data", "width": 90},
    ]


def _chart(data):
    if not data:
        return None
    return {
        "data": {"labels": [d["rider_name"] or d["rider"] for d in data],
                 "datasets": [{"name": _("Success Rate %"), "values": [d["success_rate"] or 0 for d in data]}]},
        "type": "bar",
        "colors": ["#0284c7"],
    }


def _summary(data):
    total = lambda k: sum(d[k] for d in data)
    done = total("delivered") + total("partially_delivered")
    return [
        {"label": _("Riders"), "value": len(data), "datatype": "Int"},
        {"label": _("Delivered"), "value": done, "datatype": "Int", "indicator": "Green"},
        {"label": _("Failed attempts"), "value": total("failed"), "datatype": "Int", "indicator": "Red"},
        {"label": _("Rejected"), "value": total("rejected"), "datatype": "Int"},
        {"label": _("Code overrides"), "value": total("code_overrides"), "datatype": "Int"},
    ]
