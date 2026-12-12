"""Riders and vehicles (Feature G): licence, insurance and inspection expiry,
and what happens when a rider stops being Active.

Expiry: a date in the past blocks assignment and dispatch (runs.check_rider /
check_vehicle); a date within Delivery Settings.expiry_warning_days shows an
amber badge; no date on file shows a grey badge and never blocks.
"""

import frappe
from frappe import _
from frappe.utils import cint, date_diff, formatdate, getdate, nowdate

from ledgerctrl.ledgerctrl import lifecycle as lc

EXPIRED, SOON, OK, MISSING = "expired", "soon", "ok", "missing"
DEFAULT_WARNING_DAYS = 30

ACTIVE = "Active"
INACTIVE = "Inactive"
RIDER_STATUSES = ["Active", "Inactive", "Suspended", "On Leave"]


def warning_days():
    value = frappe.db.get_single_value("Delivery Settings", "expiry_warning_days")
    return DEFAULT_WARNING_DAYS if value is None else cint(value)


def expiry_state(date, on=None, warn=None):
    """{state, date, days}: days until expiry from today (negative = past).
    Expired means before `on` (default today; a run's date for runs)."""
    if not date:
        return {"state": MISSING, "date": None, "days": None}
    today = getdate(nowdate())
    days = date_diff(getdate(date), today)
    warn = warning_days() if warn is None else warn
    if getdate(date) < getdate(on or today):
        state = EXPIRED
    elif days <= warn:
        state = SOON
    else:
        state = OK
    return {"state": state, "date": str(getdate(date)), "days": days}


def check_date(date, on, what):
    """Throw when `date` is before `on`. what: e.g. "Rider A's driving licence"."""
    if not date or getdate(date) >= getdate(on or nowdate()):
        return
    if getdate(date) < getdate(nowdate()):
        frappe.throw(_("{0} expired on {1}").format(what, formatdate(date)))
    frappe.throw(_("{0} expires on {1}, before the run date {2}").format(what, formatdate(date), formatdate(on)))


def vehicle_expiries(vehicle_row, warn=None):
    warn = warning_days() if warn is None else warn
    return {
        "insurance": expiry_state(vehicle_row.get("end_date"), warn=warn),
        "inspection": expiry_state(vehicle_row.get("custom_inspection_expiry"), warn=warn),
    }


def check_vehicle_expiry(vehicle, on=None):
    meta = frappe.get_meta("Vehicle")
    fields = ["end_date"] + (["custom_inspection_expiry"] if meta.has_field("custom_inspection_expiry") else [])
    row = frappe.db.get_value("Vehicle", vehicle, fields, as_dict=True) or {}
    check_date(row.get("end_date"), on, _("{0}'s insurance").format(vehicle))
    check_date(row.get("custom_inspection_expiry"), on, _("{0}'s inspection").format(vehicle))


# --- rider status -------------------------------------------------------------


def change_rider_status(rider, status, actor_role):
    """Set Rider Profile.employment_status with its side effects.

    Leaving Active (Inactive / Suspended / On Leave):
    - refused while the rider holds goods (lc.holds_goods): they must come back first;
    - their Assigned and Accepted jobs go back to Pending Dispatch through
      the lifecycle (run stops leave their runs; a run left empty cancels);
    - availability becomes Offline.
    Inactive also disables the User's login; going back to Active re-enables it.
    Returns the jobs that were unassigned.
    """
    from ledgerctrl.ledgerctrl.doctype.rider_availability.rider_availability import RiderAvailability

    if status not in RIDER_STATUSES:
        frappe.throw(_("Status must be one of {0}").format(", ".join(RIDER_STATUSES)))
    profile = frappe.db.get_value("Rider Profile", rider, ["name", "rider_name", "employment_status", "user"],
                                  as_dict=True)
    previous = profile.employment_status or ACTIVE
    if status == previous:
        return []
    unassigned = []
    if status != ACTIVE:
        holding = lc.holding_jobs_for(rider)
        if holding:
            frappe.throw(
                _("{0} still has goods for {1}. Finish or return those deliveries before changing the status to {2}.")
                .format(profile.rider_name, ", ".join(f"{j.name} ({j.status})" for j in holding), status),
                lc.InvalidTransitionError,
            )
        for name in frappe.get_all("Delivery Job",
                                   filters={"rider_profile": rider, "status": ["in", [lc.ASSIGNED, lc.ACCEPTED]]},
                                   pluck="name", order_by="creation asc"):
            frappe.get_doc("Delivery Job", name).transition(
                lc.PENDING_DISPATCH, actor_role=actor_role, reason=f"Rider set to {status}")
            unassigned.append(name)
        RiderAvailability.set_status(rider, "Offline", notes=f"Rider set to {status}")
    frappe.db.set_value("Rider Profile", rider, "employment_status", status)
    if profile.user:
        if status == INACTIVE:
            frappe.db.set_value("User", profile.user, "enabled", 0)
        elif status == ACTIVE and previous == INACTIVE:
            frappe.db.set_value("User", profile.user, "enabled", 1)
    return unassigned


# --- details for the Command Center ------------------------------------------------

EDITOR_ROLES = ("Delivery Manager", "System Manager")


def can_manage_fleet(user=None):
    return bool(set(frappe.get_roles(user)) & set(EDITOR_ROLES))


def rider_details(rider):
    """Licence, ID, photo and status of a rider, with the licence state."""
    rp = frappe.db.get_value(
        "Rider Profile", rider,
        ["name", "rider_name", "employee", "user", "company", "mobile_number", "email", "identification_number",
         "licence_number", "licence_class", "licence_expiry", "default_vehicle", "employment_status", "joining_date"],
        as_dict=True,
    )
    emp = frappe.db.get_value("Employee", rp.employee, ["image", "gender", "date_of_birth", "first_name", "last_name"],
                              as_dict=True) if rp.employee else None
    return {
        "rider": rp.name,
        "rider_name": rp.rider_name,
        "employee": rp.employee,
        "user": rp.user,
        "user_enabled": bool(frappe.db.get_value("User", rp.user, "enabled")) if rp.user else None,
        "company": rp.company,
        "mobile_number": rp.mobile_number,
        "email": rp.email or rp.user,
        "national_id": rp.identification_number,
        "licence_number": rp.licence_number,
        "licence_class": rp.licence_class,
        "licence_expiry": str(rp.licence_expiry) if rp.licence_expiry else None,
        "licence": expiry_state(rp.licence_expiry),
        "default_vehicle": rp.default_vehicle,
        "status": rp.employment_status or ACTIVE,
        "joining_date": str(rp.joining_date) if rp.joining_date else None,
        "photo": (emp or {}).get("image"),
        "gender": (emp or {}).get("gender"),
        "date_of_birth": str(emp.date_of_birth) if emp and emp.date_of_birth else None,
        "can_edit": can_manage_fleet(),
        "equipment": _equipment(rider=rider),
    }


VEHICLE_FIELDS = ["name", "license_plate", "make", "model", "vehicle_type", "company", "last_odometer", "fuel_type",
                  "uom", "insurance_company", "policy_no", "start_date", "end_date", "custom_capacity_kg",
                  "custom_capacity_m3", "custom_vehicle_status", "custom_inspection_expiry"]


def vehicle_details(vehicle):
    """The MVP vehicle fields with insurance / inspection states."""
    from ledgerctrl.ledgerctrl import runs

    meta = frappe.get_meta("Vehicle")
    row = frappe.db.get_value("Vehicle", vehicle, [f for f in VEHICLE_FIELDS if f == "name" or meta.has_field(f)],
                              as_dict=True) or frappe._dict()
    out = {k: (str(v) if v and hasattr(v, "isoformat") else (None if v == "" else v)) for k, v in row.items()}
    out["vehicle"] = row.name
    out["status"] = row.get("custom_vehicle_status") or runs.VEHICLE_AVAILABLE
    out["on_run"] = runs.vehicle_active_run(vehicle)
    out.update(vehicle_expiries(row))
    out["can_edit"] = can_manage_fleet()
    out["equipment"] = _equipment(vehicle=vehicle)
    return out


def _equipment(rider=None, vehicle=None):
    from ledgerctrl.ledgerctrl import assets

    return assets.equipment_for(rider=rider, vehicle=vehicle)
