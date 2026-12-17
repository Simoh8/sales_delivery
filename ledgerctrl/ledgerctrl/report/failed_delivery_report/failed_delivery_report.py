"""Failed delivery report (PRD section 6, report 4).

One row per failed delivery attempt (Failed, Customer unavailable) in the
date range: rider, customer, reason, notes, time, and what happened next:
the goods were returned, the job was re-dispatched, or neither yet (the
first status change out of Failed after the attempt; "then delivered" when
the job was delivered later). The summary and chart count failures by
reason.
"""

import frappe
from frappe import _
from frappe.utils import get_datetime

from ledgerctrl.ledgerctrl import lifecycle as lc
from ledgerctrl.ledgerctrl import reports


def execute(filters=None):
    f = reports.prepare(filters)
    where = [reports.job_company_sql(f), f"a.attempt_status IN {reports.in_sql(lc.ATTEMPT_FAILED_STATUSES)}",
             "a.attempt_date BETWEEN %(fd)s AND %(td)s"]
    if f.get("rider"):
        where.append("a.rider = %(rider)s")
    if f.get("vehicle"):
        where.append("a.vehicle = %(vehicle)s")
    attempts = frappe.db.sql(f"""SELECT a.name, a.delivery_job, a.attempt_number, a.rider, a.vehicle, a.attempt_date,
                a.arrival_time, a.completion_time, a.creation, a.attempt_status, a.failure_reason, a.notes,
                j.customer, j.customer_name, j.status job_status
            FROM `tabDelivery Attempt` a JOIN `tabDelivery Job` j ON j.name = a.delivery_job
            WHERE {" AND ".join(where)}
            ORDER BY a.attempt_date DESC, a.creation DESC""",
                             {"fd": f.from_date, "td": f.to_date, "rider": f.get("rider"), "vehicle": f.get("vehicle")},
                             as_dict=True)
    jobs = {a.delivery_job for a in attempts}
    after_fail = {}
    for e in frappe.get_all("Delivery Event",
                            filters={"delivery_job": ["in", list(jobs) or [""]], "event_type": lc.EVENT_STATUS_CHANGE,
                                     "old_status": lc.FAILED},
                            fields=["delivery_job", "new_status", "timestamp"], order_by="timestamp asc"):
        after_fail.setdefault(e.delivery_job, []).append(e)
    names = reports.rider_names(a.rider for a in attempts)

    data, by_reason = [], {}
    for a in attempts:
        when = a.completion_time or a.arrival_time or a.creation
        nxt = next((e for e in after_fail.get(a.delivery_job, []) if get_datetime(e.timestamp) >= get_datetime(when)),
                   None)
        outcome = {lc.RETURNED: _("Goods returned"), lc.PENDING_DISPATCH: _("Re-dispatched")}.get(
            nxt.new_status if nxt else None, _("Not returned yet"))
        if a.job_status in lc.DELIVERED_STATUSES:
            outcome = _("{0}, then delivered").format(outcome)
        reason = (a.failure_reason or "").strip() or a.attempt_status
        by_reason[reason] = by_reason.get(reason, 0) + 1
        data.append({
            "attempt": a.name, "time": when, "delivery_job": a.delivery_job, "attempt_number": a.attempt_number,
            "rider": a.rider, "rider_name": names.get(a.rider), "vehicle": a.vehicle,
            "customer": a.customer, "customer_name": a.customer_name, "result": a.attempt_status,
            "reason": reason, "notes": a.notes, "outcome": outcome,
        })
    reasons = sorted(by_reason.items(), key=lambda x: -x[1])
    return _columns(), data, None, _chart(reasons), _summary(len(data), reasons)


def _columns():
    return [
        {"fieldname": "attempt", "label": _("Attempt"), "fieldtype": "Link", "options": "Delivery Attempt", "width": 130},
        {"fieldname": "time", "label": _("Time"), "fieldtype": "Datetime", "width": 150},
        {"fieldname": "delivery_job", "label": _("Delivery Job"), "fieldtype": "Link", "options": "Delivery Job",
         "width": 130},
        {"fieldname": "attempt_number", "label": _("Try"), "fieldtype": "Int", "width": 50},
        {"fieldname": "rider", "label": _("Rider"), "fieldtype": "Link", "options": "Rider Profile", "width": 120},
        {"fieldname": "rider_name", "label": _("Rider Name"), "fieldtype": "Data", "width": 140},
        {"fieldname": "vehicle", "label": _("Vehicle"), "fieldtype": "Link", "options": "Vehicle", "width": 100},
        {"fieldname": "customer_name", "label": _("Customer"), "fieldtype": "Data", "width": 160},
        {"fieldname": "result", "label": _("Result"), "fieldtype": "Data", "width": 140},
        {"fieldname": "reason", "label": _("Reason"), "fieldtype": "Data", "width": 180},
        {"fieldname": "notes", "label": _("Notes"), "fieldtype": "Data", "width": 200},
        {"fieldname": "outcome", "label": _("What Happened Next"), "fieldtype": "Data", "width": 190},
    ]


def _chart(reasons):
    if not reasons:
        return None
    return {
        "data": {"labels": [r for r, _n in reasons], "datasets": [{"name": _("Failures"), "values": [n for _r, n in reasons]}]},
        "type": "bar",
        "colors": ["#e11d48"],
    }


def _summary(total, reasons):
    return [{"label": _("Failed attempts"), "value": total, "datatype": "Int", "indicator": "Red"}] + [
        {"label": reason, "value": n, "datatype": "Int"} for reason, n in reasons[:5]]
