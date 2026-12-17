"""Delivery Runs in the Command Center (DocType: Delivery Batch).

Build a Draft run (rider, vehicle, stops in order), dispatch it, add or
remove stops afterwards, cancel it. The rules live on DeliveryBatch and in
ledgerctrl.runs; these endpoints only check the caller and shape the data.
Reads: Command Center roles. Changes: dispatchers, supervisors and managers.

dispatch_run and add_jobs_to_run return {needs_confirmation: true, warnings}
and change nothing when there are warnings (no address, unknown weight, no
capacity set); call again with confirm=1 to go ahead.
"""

import json

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, nowdate

from ledgerctrl.ledgerctrl import lifecycle as lc
from ledgerctrl.ledgerctrl import runs
from ledgerctrl.ledgerctrl import fleet
from ledgerctrl.ledgerctrl import assets
from ledgerctrl.ledgerctrl.api import command_center_api as cc
from ledgerctrl.ledgerctrl import companies, roles
from ledgerctrl.ledgerctrl.api.decorators import capability_required, jwt_required



def _staff():
    """The caller's actor role; dispatchers, supervisors and managers only."""
    cc._manager_guard()
    role = lc.staff_actor_role()
    if not role:
        frappe.local.response.http_status_code = 403
        frappe.throw(_("Only dispatchers and delivery managers can change runs"), frappe.PermissionError)
    return role


def _names(value):
    """A list of names from a JSON list, a Python list or a comma-separated string."""
    if not value:
        return []
    if isinstance(value, str):
        value = value.strip()
        value = json.loads(value) if value.startswith("[") else value.split(",")
    return [str(v).strip() for v in value if str(v).strip()]


def _run_doc(run):
    if not run or not frappe.db.exists("Delivery Batch", run):
        frappe.throw(_("Delivery Run {0} not found").format(run), frappe.DoesNotExistError)
    companies.check_record("Delivery Batch", run)
    return frappe.get_doc("Delivery Batch", run)


def _vehicle_info(vehicle):
    if not vehicle:
        return None
    meta = frappe.get_meta("Vehicle")
    fields = ["name", "license_plate"] + [f for f in ("vehicle_type", "custom_capacity_kg", "custom_vehicle_status")
                                          if meta.has_field(f)]
    v = frappe.db.get_value("Vehicle", vehicle, fields, as_dict=True)
    if not v:
        return None
    return {"vehicle": v.name, "license_plate": v.license_plate, "vehicle_type": v.get("vehicle_type"),
            "capacity_kg": flt(v.get("custom_capacity_kg")) or None,
            "status": v.get("custom_vehicle_status") or runs.VEHICLE_AVAILABLE}


def _actions(doc, can_manage):
    if not can_manage:
        return []
    return {
        lc.RUN_DRAFT: ["edit", "dispatch", "cancel", "remove_stop"],
        lc.RUN_ASSIGNED: ["add_stops", "remove_stop", "cancel"],
        lc.RUN_IN_PROGRESS: ["add_stops", "remove_stop"],
    }.get(doc.batch_status, [])


def run_payload(run):
    doc = frappe.get_doc("Delivery Batch", run) if isinstance(run, str) else run
    stops = runs.stop_rows([r.delivery_job for r in doc.jobs])
    by_status = {}
    for s in stops:
        by_status[s.status] = by_status.get(s.status, 0) + 1
    removable = (lc.ASSIGNED, lc.ACCEPTED) if doc.batch_status in runs.ACTIVE_RUN_STATUSES else (lc.PENDING_DISPATCH,)
    for s in stops:
        s.can_remove = doc.batch_status in runs.OPEN_RUN_STATUSES and s.status in removable and len(stops) > 1
    return {
        "name": doc.name,
        "batch_id": doc.batch_id,
        "batch_date": str(doc.batch_date) if doc.batch_date else None,
        "company": doc.company,
        "status": doc.batch_status,
        "rider": doc.assigned_rider,
        "rider_name": frappe.db.get_value("Rider Profile", doc.assigned_rider, "rider_name") if doc.assigned_rider else None,
        "vehicle": _vehicle_info(doc.assigned_vehicle),
        "dispatch_time": str(doc.dispatch_time) if doc.dispatch_time else None,
        "completion_time": str(doc.completion_time) if doc.completion_time else None,
        "notes": doc.notes,
        "progress": {
            "total": len(stops),
            "delivered": sum(by_status.get(s, 0) for s in lc.DELIVERED_STATUSES),
            "failed": by_status.get(lc.FAILED, 0),
            "returned": by_status.get(lc.RETURNED, 0),
            "cancelled": by_status.get(lc.CANCELLED, 0),
            "by_status": by_status,
        },
        "stops": stops,
        "summary": runs.run_summary([s.name for s in stops], doc.assigned_vehicle),
        "actions": _actions(doc, bool(lc.staff_actor_role())),
        # Read-only: equipment the run's rider and vehicle hold.
        "equipment": {
            "rider": assets.equipment_for(rider=doc.assigned_rider) if doc.assigned_rider else [],
            "vehicle": assets.equipment_for(vehicle=doc.assigned_vehicle) if doc.assigned_vehicle else [],
        },
    }


# --- reads -------------------------------------------------------------------------


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_run(run):
    """Header, stops in order (with status, address, amount to collect and
    no-address flags), summary and the actions allowed for the caller."""
    cc._manager_guard()
    return {"success_key": 1, "run": run_payload(_run_doc(run))}


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def preview_run(jobs=None, vehicle=None):
    """Summary and stops for jobs in the given order, without saving."""
    cc._manager_guard()
    names = _names(jobs)
    for name in names:
        companies.check_record("Delivery Job", name)
    if vehicle:
        companies.check_record("Vehicle", vehicle)
    return {"success_key": 1, "stops": runs.stop_rows(names),
            "summary": runs.run_summary(names, vehicle or None)}


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_run_candidates():
    """Pending Dispatch jobs with no rider and not in any run, with city and
    the no-address flag (search and filters are applied in the page)."""
    cc._manager_guard()
    names = frappe.get_all(
        "Delivery Job",
        filters=companies.add_filter(
            {"status": lc.PENDING_DISPATCH, "rider_profile": ["is", "not set"],
             "driver": ["is", "not set"], "delivery_batch": ["is", "not set"]}, "Delivery Job", companies.scope()),
        pluck="name", order_by="scheduled_date asc, creation asc", limit_page_length=500,
    )
    return {"success_key": 1, "jobs": runs.stop_rows(names)}


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_open_runs(date=None):
    """Draft, Assigned and In Progress runs (optionally for one date), for
    the "Add to run" picker."""
    cc._manager_guard()
    filters = companies.add_filter({"batch_status": ["in", runs.OPEN_RUN_STATUSES]}, "Delivery Batch",
                                   companies.scope())
    if date:
        filters["batch_date"] = getdate(date)
    rows = frappe.get_all("Delivery Batch", filters=filters,
                          fields=["name", "batch_id", "batch_date", "batch_status", "assigned_rider",
                                  "assigned_vehicle", "total_jobs"],
                          order_by="batch_date asc, creation asc", limit_page_length=200)
    names = {r.name: r.rider_name for r in frappe.get_all(
        "Rider Profile", filters={"name": ["in", [r.assigned_rider for r in rows if r.assigned_rider]]},
        fields=["name", "rider_name"])} if rows else {}
    for r in rows:
        r["batch_date"] = str(r.batch_date) if r.batch_date else None
        r["rider_name"] = names.get(r.assigned_rider)
    return {"success_key": 1, "runs": rows}


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_run_options(run=None):
    """Riders (same rows and rules as the Dispatch Board) and vehicles with
    status, capacity and the active run they're on."""
    cc._manager_guard()
    if run:
        companies.check_record("Delivery Batch", run)
    meta = frappe.get_meta("Vehicle")
    fields = ["name", "license_plate", "end_date"] + [
        f for f in ("vehicle_type", "custom_capacity_kg", "custom_vehicle_status", "custom_inspection_expiry")
        if meta.has_field(f)]
    warn = fleet.warning_days()
    vehicles = []
    for v in frappe.get_all("Vehicle", filters=companies.add_filter({}, "Vehicle", companies.scope()),
                            fields=fields, order_by="name asc"):
        status = v.get("custom_vehicle_status") or runs.VEHICLE_AVAILABLE
        on_run = runs.vehicle_active_run(v.name, exclude_run=run)
        expiry = fleet.vehicle_expiries(v, warn=warn)
        expired = any(e["state"] == fleet.EXPIRED for e in expiry.values())
        vehicles.append({
            "vehicle": v.name, "license_plate": v.license_plate, "vehicle_type": v.get("vehicle_type"),
            "capacity_kg": flt(v.get("custom_capacity_kg")) or None, "status": status, "on_run": on_run,
            **expiry,  # insurance, inspection: {state, date, days}
            "eligible": status not in runs.VEHICLE_BLOCKED and not on_run and not expired,
        })
    return {"success_key": 1, "riders": cc._rider_rows(), "vehicles": vehicles}


# --- changes -----------------------------------------------------------------------


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def save_run(run=None, batch_date=None, rider=None, vehicle=None, jobs=None, notes=None, company=None):
    """Create a Draft run, or update one: date, rider, vehicle, notes and
    the stops in order (jobs: the full ordered list). Drafts only."""
    _staff()
    names = _names(jobs)
    if not names:
        frappe.throw(_("Add at least one delivery to the run"))
    if run:
        doc = _run_doc(run)
        frappe.db.sql("SELECT name FROM `tabDelivery Batch` WHERE name = %s FOR UPDATE", doc.name)
        doc.reload()
        if doc.batch_status != lc.RUN_DRAFT:
            frappe.throw(_("Only a Draft run can be edited (this run is {0})").format(doc.batch_status),
                         lc.InvalidTransitionError)
    else:
        doc = frappe.new_doc("Delivery Batch")
        companies.scope(company)  # refuses a company the user can't see
        doc.company = (company or frappe.db.get_value("Delivery Job", names[0], "company")
                       or frappe.defaults.get_user_default("Company"))
        if not companies.can_access(doc.company):
            frappe.throw(_("You don't have access to company {0}").format(doc.company), companies.CompanyAccessError)
        companies.require_active(doc.company, _("no new runs"))
        doc.dispatcher = frappe.session.user
    doc.batch_date = getdate(batch_date) if batch_date else (doc.batch_date or getdate(nowdate()))
    doc.assigned_rider = rider or None
    doc.assigned_vehicle = vehicle or None
    if notes is not None:
        doc.notes = notes
    doc.set("jobs", [{"delivery_job": n} for n in names])
    doc.save(ignore_permissions=True) if run else doc.insert(ignore_permissions=True)
    frappe.db.commit()
    return {"success_key": 1, "ok": True, "run": run_payload(doc.name)}


def _act(run, method, **kwargs):
    actor = _staff()
    doc = _run_doc(run)
    result = getattr(doc, method)(actor_role=actor, **kwargs) or {}
    frappe.db.commit()
    return {"success_key": 1, "ok": True, **result, "run": run_payload(doc.name)}


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def dispatch_run(run, confirm=0):
    """Draft -> Assigned: every stop is assigned to the run's rider and
    vehicle in one transaction (DeliveryBatch.dispatch)."""
    return _act(run, "dispatch", confirm=bool(cint(confirm)))


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def add_jobs_to_run(run, jobs, confirm=0):
    """Add stops at the end. Draft: reserved. Assigned / In Progress:
    assigned straight away after the dispatch checks (DeliveryBatch.add_jobs)."""
    return _act(run, "add_jobs", jobs=_names(jobs), confirm=bool(cint(confirm)))


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def remove_job_from_run(run, delivery_job, reason=None):
    """Take a stop out (DeliveryBatch.remove_job); a dispatched stop goes
    back to Pending Dispatch."""
    return _act(run, "remove_job", job=delivery_job, reason=reason)


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def cancel_run(run, reason=None):
    """Cancel before the run starts (DeliveryBatch.cancel_run)."""
    return _act(run, "cancel_run", reason=reason)
