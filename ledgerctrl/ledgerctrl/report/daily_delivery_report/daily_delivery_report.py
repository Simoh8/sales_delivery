"""Daily delivery report (PRD section 6, report 1).

Per day: jobs created, dispatched (assigned), delivered, partially
delivered, failed, returned and cancelled, the success rate, and the amount
expected vs to collect on the jobs delivered that day.

- Created: the job's creation date. Delivered / Partially Delivered: the
  date the job was completed (completed_at).
- Dispatched, Failed, Returned, Cancelled: Delivery Event status changes on
  that day (a job that fails twice counts twice; one assigned twice counts
  once per day).
- Success rate: (delivered + partially delivered) / (that + failed).
- Expected: the amount to collect (cod_expected) on the jobs dispatched that
  day. To collect on delivered jobs: cod_expected of the jobs delivered that
  day. Both are what the customer was due to pay, not cash received
  (recording cash collected is post-MVP; BACKLOG).
- Rider / vehicle filters use the job's current rider / vehicle.
"""

import frappe
from frappe import _
from frappe.utils import flt

from ledgerctrl.ledgerctrl import lifecycle as lc
from ledgerctrl.ledgerctrl import reports

COUNTS = ("created", "dispatched", "delivered", "partially_delivered", "failed", "returned", "cancelled")
EVENT_COLUMN = {lc.FAILED: "failed", lc.RETURNED: "returned", lc.CANCELLED: "cancelled"}


def execute(filters=None):
    f = reports.prepare(filters)
    currency = _currency(f)
    rows = {d: dict({k: 0 for k in COUNTS}, date=d, expected=0.0, to_collect=0.0, currency=currency)
            for d in reports.day_range(f)}
    start, end = reports.dt_bounds(f)
    params = {"start": start, "end": end, "rider": f.get("rider"), "vehicle": f.get("vehicle"),
              "assigned": lc.ASSIGNED, "change": lc.EVENT_STATUS_CHANGE}
    where = _job_where(f)

    for d, n in frappe.db.sql(f"""SELECT DATE(j.creation), COUNT(*) FROM `tabDelivery Job` j
            WHERE j.creation BETWEEN %(start)s AND %(end)s AND {where} GROUP BY DATE(j.creation)""", params):
        rows[d]["created"] = n

    for d, n, cod in frappe.db.sql(f"""SELECT x.d, COUNT(*), SUM(x.cod) FROM (
            SELECT DISTINCT DATE(e.timestamp) d, j.name, j.cod_expected cod
            FROM `tabDelivery Event` e JOIN `tabDelivery Job` j ON j.name = e.delivery_job
            WHERE e.event_type = %(change)s AND e.new_status = %(assigned)s
              AND e.timestamp BETWEEN %(start)s AND %(end)s AND {where}) x GROUP BY x.d""", params):
        rows[d]["dispatched"], rows[d]["expected"] = n, flt(cod)

    for d, status, n, cod in frappe.db.sql(f"""SELECT DATE(j.completed_at), j.status, COUNT(*), SUM(j.cod_expected)
            FROM `tabDelivery Job` j
            WHERE j.status IN {reports.in_sql(lc.DELIVERED_STATUSES)} AND j.completed_at BETWEEN %(start)s AND %(end)s
              AND {where} GROUP BY DATE(j.completed_at), j.status""", params):
        rows[d]["delivered" if status == lc.DELIVERED else "partially_delivered"] += n
        rows[d]["to_collect"] += flt(cod)

    for d, status, n in frappe.db.sql(f"""SELECT DATE(e.timestamp), e.new_status, COUNT(*)
            FROM `tabDelivery Event` e JOIN `tabDelivery Job` j ON j.name = e.delivery_job
            WHERE e.event_type = %(change)s AND e.new_status IN {reports.in_sql(EVENT_COLUMN)}
              AND e.timestamp BETWEEN %(start)s AND %(end)s AND {where}
            GROUP BY DATE(e.timestamp), e.new_status""", params):
        rows[d][EVENT_COLUMN[status]] += n

    data = list(rows.values())
    for r in data:
        done = r["delivered"] + r["partially_delivered"]
        r["success_rate"] = reports.rate(done, done + r["failed"])
    return _columns(), data, _message(), _chart(data), _summary(data, currency)


def _job_where(f):
    where = [reports.job_company_sql(f)]
    if f.get("rider"):
        where.append("j.rider_profile = %(rider)s")
    if f.get("vehicle"):
        where.append("j.vehicle = %(vehicle)s")
    return " AND ".join(where)


def _currency(f):
    company = f.get("company") or (f.companies[0] if f.companies else None) or \
        frappe.defaults.get_user_default("Company")
    return (frappe.get_cached_value("Company", company, "default_currency") if company else None) or \
        frappe.db.get_default("currency")


def _columns():
    count = lambda key, label: {"fieldname": key, "label": label, "fieldtype": "Int", "width": 110}
    return [
        {"fieldname": "date", "label": _("Date"), "fieldtype": "Date", "width": 110},
        count("created", _("Created")), count("dispatched", _("Dispatched")), count("delivered", _("Delivered")),
        count("partially_delivered", _("Partially Delivered")), count("failed", _("Failed")),
        count("returned", _("Returned")), count("cancelled", _("Cancelled")),
        {"fieldname": "success_rate", "label": _("Success Rate %"), "fieldtype": "Percent", "width": 120},
        {"fieldname": "expected", "label": _("Expected (dispatched jobs)"), "fieldtype": "Currency",
         "options": "currency", "width": 170},
        {"fieldname": "to_collect", "label": _("To collect on delivered jobs"), "fieldtype": "Currency",
         "options": "currency", "width": 190,
         "description": _("The amount the customer was due to pay on the jobs delivered that day: the expected "
                          "amount, not cash received.")},
        {"fieldname": "currency", "label": _("Currency"), "fieldtype": "Link", "options": "Currency", "hidden": 1},
    ]


def _message():
    return _("“To collect on delivered jobs” is the amount the customer was due to pay on delivery for the jobs "
             "delivered that day — the expected amount, not cash received. Recording the cash actually collected "
             "is post-MVP.")


def _chart(data):
    return {
        "data": {
            "labels": [str(r["date"]) for r in data],
            "datasets": [
                {"name": _("Delivered"), "values": [r["delivered"] + r["partially_delivered"] for r in data]},
                {"name": _("Failed"), "values": [r["failed"] for r in data]},
            ],
        },
        "type": "line",
        "colors": ["#16a34a", "#e11d48"],
    }


def _summary(data, currency):
    total = lambda k: sum(r[k] for r in data)
    done = total("delivered") + total("partially_delivered")
    return [
        {"label": _("Created"), "value": total("created"), "datatype": "Int"},
        {"label": _("Delivered"), "value": done, "datatype": "Int", "indicator": "Green"},
        {"label": _("Failed"), "value": total("failed"), "datatype": "Int", "indicator": "Red"},
        {"label": _("Success Rate"), "value": reports.rate(done, done + total("failed")) or 0, "datatype": "Percent"},
        {"label": _("To collect on delivered jobs"), "value": total("to_collect"), "datatype": "Currency",
         "currency": currency},
    ]
