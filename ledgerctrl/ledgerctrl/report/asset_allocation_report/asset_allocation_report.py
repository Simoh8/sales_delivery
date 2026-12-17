"""Asset allocation (PRD section 6, report 6).

Per delivery asset: who holds it now (rider and/or vehicle), its condition
and status, since when and for how many days (from the last Assign or
Transfer, for assigned assets), and how many handover records it has.
Filters: company, asset type, status, rider, vehicle.
"""

import frappe
from frappe import _
from frappe.utils import date_diff, get_datetime, nowdate

from ledgerctrl.ledgerctrl import assets, companies
from ledgerctrl.ledgerctrl import reports


def execute(filters=None):
    f = reports.prepare(filters, dates=False)
    flt = companies.add_filter({}, "Delivery Asset", f.companies)
    for key, field in (("asset_type", "asset_type"), ("status", "status"), ("rider", "assigned_rider"),
                       ("vehicle", "assigned_vehicle")):
        if f.get(key):
            flt[field] = f.get(key)
    rows = frappe.get_all("Delivery Asset", filters=flt, fields=assets.ASSET_FIELDS, order_by="asset_type asc, asset_code asc")
    names = [r.name for r in rows]
    counts = dict(frappe.db.sql(f"""SELECT asset, COUNT(*) FROM `tabAsset Handover`
            WHERE asset IN {reports.in_sql(names)} GROUP BY asset""")) if names else {}
    since = dict(frappe.db.sql(f"""SELECT asset, MAX(timestamp) FROM `tabAsset Handover`
            WHERE asset IN {reports.in_sql(names)} AND action IN {reports.in_sql((assets.ASSIGN, assets.TRANSFER))}
            GROUP BY asset""")) if names else {}
    rider_names = reports.rider_names(r.assigned_rider for r in rows)

    data, by_status = [], {}
    for r in rows:
        held = since.get(r.name) if r.status == assets.ASSIGNED else None
        by_status[r.status] = by_status.get(r.status, 0) + 1
        data.append({
            "asset": r.name, "asset_name": r.asset_name, "asset_type": r.asset_type, "serial_number": r.serial_number,
            "status": r.status, "condition": r.condition, "company": r.company,
            "rider": r.assigned_rider, "rider_name": rider_names.get(r.assigned_rider), "vehicle": r.assigned_vehicle,
            "since": held, "days_held": date_diff(nowdate(), get_datetime(held).date()) if held else None,
            "handovers": counts.get(r.name, 0),
        })
    summary = [{"label": _("Assets"), "value": len(data), "datatype": "Int"}] + [
        {"label": _(status), "value": n, "datatype": "Int"} for status, n in sorted(by_status.items())]
    return _columns(), data, None, None, summary


def _columns():
    return [
        {"fieldname": "asset", "label": _("Asset"), "fieldtype": "Link", "options": "Delivery Asset", "width": 120},
        {"fieldname": "asset_name", "label": _("Name"), "fieldtype": "Data", "width": 160},
        {"fieldname": "asset_type", "label": _("Type"), "fieldtype": "Data", "width": 150},
        {"fieldname": "serial_number", "label": _("Serial No."), "fieldtype": "Data", "width": 110},
        {"fieldname": "status", "label": _("Status"), "fieldtype": "Data", "width": 90},
        {"fieldname": "condition", "label": _("Condition"), "fieldtype": "Data", "width": 100},
        {"fieldname": "rider", "label": _("Rider"), "fieldtype": "Link", "options": "Rider Profile", "width": 120},
        {"fieldname": "rider_name", "label": _("Rider Name"), "fieldtype": "Data", "width": 140},
        {"fieldname": "vehicle", "label": _("Vehicle"), "fieldtype": "Link", "options": "Vehicle", "width": 100},
        {"fieldname": "since", "label": _("Held Since"), "fieldtype": "Datetime", "width": 150},
        {"fieldname": "days_held", "label": _("Days Held"), "fieldtype": "Int", "width": 90},
        {"fieldname": "handovers", "label": _("Handovers"), "fieldtype": "Int", "width": 90},
        {"fieldname": "company", "label": _("Company"), "fieldtype": "Link", "options": "Company", "width": 130},
    ]
