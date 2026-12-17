"""Shared helpers for the PRD's six Script Reports (Feature N, PRD section 6).

Every report: checks roles.VIEW_REPORTS, limits rows to the user's companies
(companies.scope, Feature M), reads statuses from ledgerctrl.lifecycle only,
and takes from/to dates, company, rider and vehicle filters where relevant.
"""

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, get_datetime, getdate, nowdate

from ledgerctrl.ledgerctrl import companies, roles


def prepare(filters, dates=True, default_days=30):
    """Check access and normalise filters. Returns a frappe._dict with
    from_date / to_date (dates), companies (None = every company), company,
    rider, vehicle."""
    roles.require(roles.VIEW_REPORTS)
    f = frappe._dict(filters or {})
    f.companies = companies.scope(f.get("company") or None)
    if dates:
        f.to_date = getdate(f.get("to_date") or nowdate())
        f.from_date = getdate(f.get("from_date") or add_days(f.to_date, -default_days))
        if f.from_date > f.to_date:
            frappe.throw(_("From date must be on or before To date"))
    if f.get("rider"):
        companies.check_record("Rider Profile", f.rider)
    if f.get("vehicle"):
        companies.check_record("Vehicle", f.vehicle)
    return f


def job_company_sql(f, alias="j"):
    """AND-able company condition for a Delivery Job alias."""
    return companies.sql_condition("Delivery Job", alias, f.companies) or "1=1"


def in_sql(values):
    """A safe SQL IN list ("(NULL)" when empty)."""
    values = list(values)
    if not values:
        return "(NULL)"
    return "(" + ", ".join(frappe.db.escape(v) for v in values) + ")"


def day_range(f):
    """Every date from from_date to to_date."""
    d, out = f.from_date, []
    while d <= f.to_date:
        out.append(d)
        d = add_days(d, 1)
    return out


def dt_bounds(f):
    """(start, end) datetimes covering from_date..to_date."""
    return f"{f.from_date} 00:00:00", f"{f.to_date} 23:59:59.999999"


def minutes(start, end):
    """Minutes between two datetimes (None if either is missing or end < start)."""
    if not start or not end:
        return None
    m = (get_datetime(end) - get_datetime(start)).total_seconds() / 60.0
    return round(m, 1) if m >= 0 else None


def percentile(values, p):
    """Nearest-rank percentile of a list of numbers (None if empty)."""
    values = sorted(v for v in values if v is not None)
    if not values:
        return None
    k = max(1, cint(round(p / 100.0 * len(values) + 0.4999)))
    return values[min(k, len(values)) - 1]


def average(values):
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 1) if values else None


def rate(ok, total):
    return round(flt(ok) * 100.0 / total, 1) if total else None


def rider_names(riders):
    riders = [r for r in set(riders) if r]
    return dict(frappe.get_all("Rider Profile", filters={"name": ["in", riders]}, fields=["name", "rider_name"],
                               as_list=True)) if riders else {}
