"""Register and edit riders and vehicles from the Command Center (Feature G).

Writes: roles.MANAGE_FLEET (Logistics Manager / System Manager). Reads: Command Center roles.
Every write takes an allow-listed {field: value} object (JSON); any other key
refuses the call. Rules live in ledgerctrl.fleet and ledgerctrl.runs.
"""

import base64
import json
import re
import secrets

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, nowdate, validate_email_address

from ledgerctrl.ledgerctrl import fleet
from ledgerctrl.ledgerctrl import lifecycle as lc
from ledgerctrl.ledgerctrl import runs
from ledgerctrl.ledgerctrl.api import command_center_api as cc
from ledgerctrl.ledgerctrl import companies, roles
from ledgerctrl.ledgerctrl.api.decorators import capability_required, jwt_required

PHOTO_TYPES = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
MAX_PHOTO_BYTES = 5 * 1024 * 1024
SETTABLE_VEHICLE_STATUSES = [runs.VEHICLE_AVAILABLE, runs.VEHICLE_MAINTENANCE, runs.VEHICLE_INACTIVE]


def _require_editor():
    cc._manager_guard()
    roles.require(roles.MANAGE_FLEET)


def _values(values, allowed):
    if isinstance(values, str):
        try:
            values = json.loads(values or "{}")
        except ValueError:
            frappe.throw(_("values must be a JSON object"))
    if not isinstance(values, dict):
        frappe.throw(_("values must be a JSON object"))
    unknown = sorted(k for k in values if k not in allowed)
    if unknown:
        frappe.throw(_("These fields can't be set here: {0}. Nothing was saved.").format(", ".join(unknown)))
    return {k: (v.strip() if isinstance(v, str) else v) for k, v in values.items()}


def _date(value, label):
    if value in (None, ""):
        return None
    try:
        return getdate(value)
    except Exception:
        frappe.throw(_("{0} must be a date (YYYY-MM-DD)").format(label))


def _number(value, label, minimum=0):
    if value in (None, ""):
        return 0
    try:
        n = float(value)
    except (TypeError, ValueError):
        frappe.throw(_("{0} must be a number").format(label))
    if n < minimum:
        frappe.throw(_("{0} can't be negative").format(label))
    return n


def _save_photo(rider, data_url):
    """A data: URL image -> private File attached to the Rider Profile (so
    whoever can read the rider can see it); its URL goes on Employee.image."""
    m = re.match(r"^data:(image/[\w+.-]+);base64,(.+)$", data_url or "", re.S)
    if not m or m.group(1) not in PHOTO_TYPES:
        frappe.throw(_("The photo must be a JPEG, PNG or WebP image"))
    content = base64.b64decode(m.group(2))
    if len(content) > MAX_PHOTO_BYTES:
        frappe.throw(_("The photo is too large (5 MB at most)"))
    f = frappe.get_doc({
        "doctype": "File", "file_name": f"{rider}-photo.{PHOTO_TYPES[m.group(1)]}", "content": content,
        "is_private": 1, "attached_to_doctype": "Rider Profile", "attached_to_name": rider,
    }).insert(ignore_permissions=True)
    return f.file_url


# --- reads ----------------------------------------------------------------------


def _company_choices():
    """Companies the user may register riders and vehicles in."""
    return frappe.get_all("Company", filters=companies.add_filter({}, "Company", companies.scope()),
                          pluck="name", order_by="name asc")


def _default_company():
    choices = _company_choices()
    default = (frappe.defaults.get_user_default("Company")
               or frappe.db.get_single_value("Global Defaults", "default_company"))
    return default if default in choices else (choices[0] if choices else None)


def _check_company(company):
    """A company the user may use (refused otherwise)."""
    if not company:
        frappe.throw(_("Company is required"))
    if not frappe.db.exists("Company", company):
        frappe.throw(_("Company {0} not found").format(company))
    companies.scope(company)


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_fleet_form_options():
    """Choices for the Add/Edit rider and vehicle forms."""
    cc._manager_guard()
    meta = frappe.get_meta("Vehicle")
    options = lambda f: [o for o in (meta.get_field(f).options or "").split("\n") if o] if meta.get_field(f) else []
    return {
        "success_key": 1,
        "can_edit": fleet.can_manage_fleet(),
        "companies": _company_choices(),
        "default_company": _default_company(),
        "genders": frappe.get_all("Gender", pluck="name", order_by="name asc"),
        "rider_statuses": fleet.RIDER_STATUSES,
        "vehicle_types": options("vehicle_type"),
        "fuel_types": options("fuel_type"),
        "uoms": frappe.get_all("UOM", filters={"enabled": 1}, pluck="name", order_by="name asc", limit_page_length=300),
        "vehicle_statuses": SETTABLE_VEHICLE_STATUSES,
        "vehicles": frappe.get_all("Vehicle", filters=companies.add_filter({}, "Vehicle", companies.scope()),
                                   fields=["name", "license_plate", "vehicle_type", "company"], order_by="name asc"),
        "warning_days": fleet.warning_days(),
    }


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_rider_details(rider):
    cc._manager_guard()
    if not frappe.db.exists("Rider Profile", rider):
        frappe.throw(_("Rider Profile {0} not found").format(rider), frappe.DoesNotExistError)
    companies.check_record("Rider Profile", rider)
    return {"success_key": 1, "rider": fleet.rider_details(rider)}


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_vehicle_details(vehicle):
    cc._manager_guard()
    if not frappe.db.exists("Vehicle", vehicle):
        frappe.throw(_("Vehicle {0} not found").format(vehicle), frappe.DoesNotExistError)
    companies.check_record("Vehicle", vehicle)
    return {"success_key": 1, "vehicle": fleet.vehicle_details(vehicle)}


# --- riders ------------------------------------------------------------------------

RIDER_CREATE_FIELDS = {"email", "first_name", "last_name", "mobile_number", "gender", "date_of_birth", "company",
                       "national_id", "licence_number", "licence_class", "licence_expiry", "default_vehicle", "photo"}
RIDER_EDIT_FIELDS = {"rider_name", "mobile_number", "national_id", "licence_number", "licence_class",
                     "licence_expiry", "default_vehicle", "status", "photo"}


def _outgoing_email():
    return bool(frappe.db.exists("Email Account", {"enable_outgoing": 1, "default_outgoing": 1}))


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def create_rider(values):
    """Register a rider: the User (Driver role), the Employee linked
    to it and the Rider Profile, all or nothing.

    Login: a welcome email with a set-password link when an outgoing email
    account exists; otherwise, in developer mode, a temporary password that
    is returned once (never stored); otherwise the welcome email is queued
    and a warning says so. Refuses an email that already has a User or an
    Employee link.
    """
    _require_editor()
    v = _values(values, RIDER_CREATE_FIELDS)
    email = (v.get("email") or "").lower()
    missing = [label for key, label in (("email", "Email"), ("first_name", "First name"), ("gender", "Gender"),
                                        ("date_of_birth", "Date of birth"), ("company", "Company")) if not v.get(key)]
    if missing:
        frappe.throw(_("Required: {0}").format(", ".join(missing)))
    if not validate_email_address(email):
        frappe.throw(_("{0} isn't a valid email address").format(email))
    if frappe.db.exists("User", email):
        frappe.throw(_("A user with the email {0} already exists").format(email), frappe.DuplicateEntryError)
    if frappe.db.exists("Employee", {"user_id": email}):
        frappe.throw(_("An employee is already linked to {0}").format(email), frappe.DuplicateEntryError)
    _check_company(v["company"])
    if v.get("default_vehicle") and not frappe.db.exists("Vehicle", v["default_vehicle"]):
        frappe.throw(_("Vehicle {0} not found").format(v["default_vehicle"]))
    if v.get("default_vehicle"):
        companies.check_same_company(_("Vehicle {0}").format(v["default_vehicle"]),
                                     frappe.db.get_value("Vehicle", v["default_vehicle"], "company"),
                                     v["company"], _("the rider"))
    dob = _date(v["date_of_birth"], "Date of birth")
    licence_expiry = _date(v.get("licence_expiry"), "Licence expiry")
    full_name = " ".join(p for p in (v["first_name"], v.get("last_name")) if p)

    send_email = _outgoing_email() or not frappe.conf.developer_mode
    savepoint = "create_rider"
    frappe.db.savepoint(savepoint)
    try:
        user = frappe.get_doc({
            "doctype": "User", "email": email, "first_name": v["first_name"], "last_name": v.get("last_name"),
            "mobile_no": v.get("mobile_number") or None, "send_welcome_email": 1 if send_email else 0,
            "roles": [{"role": roles.DRIVER}],
        }).insert(ignore_permissions=True)
        temp_password = None
        if not send_email:
            from frappe.utils.password import update_password

            temp_password = secrets.token_urlsafe(9)
            update_password(user.name, temp_password)
        employee = frappe.get_doc({
            "doctype": "Employee", "first_name": v["first_name"], "last_name": v.get("last_name"),
            "gender": v["gender"], "date_of_birth": dob, "date_of_joining": getdate(nowdate()),
            "company": v["company"], "status": "Active", "user_id": user.name,
            "cell_number": v.get("mobile_number") or None,
        }).insert(ignore_permissions=True)
        rider = frappe.get_doc({
            "doctype": "Rider Profile", "rider_name": full_name, "employee": employee.name, "user": user.name,
            "company": v["company"], "mobile_number": v.get("mobile_number") or None, "email": email,
            "identification_number": v.get("national_id") or None, "licence_number": v.get("licence_number") or None,
            "licence_class": v.get("licence_class") or None, "licence_expiry": licence_expiry,
            "default_vehicle": v.get("default_vehicle") or None, "joining_date": getdate(nowdate()),
            "employment_status": fleet.ACTIVE,
        }).insert(ignore_permissions=True)
        if v.get("photo"):
            frappe.db.set_value("Employee", employee.name, "image", _save_photo(rider.name, v["photo"]))
    except Exception:
        frappe.db.rollback(save_point=savepoint)
        raise
    frappe.db.commit()
    return {
        "success_key": 1, "ok": True, "rider": fleet.rider_details(rider.name),
        "user": user.name, "employee": employee.name,
        "email_sent": bool(send_email),
        "temporary_password": temp_password,  # shown once; not stored anywhere readable
        "warning": None if (not send_email or _outgoing_email())
        else _("No outgoing email account is set up, so the welcome email is waiting in the queue."),
    }


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def update_rider(rider, values):
    """Edit a rider. status follows fleet.change_rider_status: leaving Active
    is refused while they hold goods, unassigns their Assigned/Accepted jobs
    and sets them Off duty; Inactive also disables their login."""
    _require_editor()
    if not frappe.db.exists("Rider Profile", rider):
        frappe.throw(_("Rider Profile {0} not found").format(rider), frappe.DoesNotExistError)
    companies.check_record("Rider Profile", rider)
    v = _values(values, RIDER_EDIT_FIELDS)
    if "rider_name" in v and not v["rider_name"]:
        frappe.throw(_("The rider's name can't be empty"))
    if v.get("default_vehicle") and not frappe.db.exists("Vehicle", v["default_vehicle"]):
        frappe.throw(_("Vehicle {0} not found").format(v["default_vehicle"]))
    if v.get("default_vehicle"):
        companies.check_same_company(_("Vehicle {0}").format(v["default_vehicle"]),
                                     frappe.db.get_value("Vehicle", v["default_vehicle"], "company"),
                                     frappe.db.get_value("Rider Profile", rider, "company"), _("rider {0}").format(rider))
    updates = {}
    for key, field in (("rider_name", "rider_name"), ("mobile_number", "mobile_number"),
                       ("national_id", "identification_number"), ("licence_number", "licence_number"),
                       ("licence_class", "licence_class"), ("default_vehicle", "default_vehicle")):
        if key in v:
            updates[field] = v[key] or None
    if "licence_expiry" in v:
        updates["licence_expiry"] = _date(v["licence_expiry"], "Licence expiry")

    savepoint = "update_rider"
    frappe.db.savepoint(savepoint)
    unassigned = []
    try:
        if "status" in v:
            unassigned = fleet.change_rider_status(rider, v["status"], lc.require_staff_actor_role())
        doc = frappe.get_doc("Rider Profile", rider)
        doc.update(updates)
        doc.save(ignore_permissions=True)
        if doc.employee and "mobile_number" in v:
            frappe.db.set_value("Employee", doc.employee, "cell_number", v["mobile_number"] or None)
        if doc.employee and "photo" in v:
            frappe.db.set_value("Employee", doc.employee, "image", _save_photo(rider, v["photo"]) if v["photo"] else None)
    except Exception:
        frappe.db.rollback(save_point=savepoint)
        raise
    frappe.db.commit()
    return {"success_key": 1, "ok": True, "rider": fleet.rider_details(rider), "unassigned_jobs": unassigned}


# --- vehicles ----------------------------------------------------------------------

# API name -> Vehicle field
VEHICLE_API_FIELDS = {
    "license_plate": "license_plate", "make": "make", "model": "model", "vehicle_type": "vehicle_type",
    "company": "company", "last_odometer": "last_odometer", "fuel_type": "fuel_type", "uom": "uom",
    "capacity_kg": "custom_capacity_kg", "capacity_m3": "custom_capacity_m3",
    "insurance_company": "insurance_company", "policy_no": "policy_no", "insurance_expiry": "end_date",
    "inspection_expiry": "custom_inspection_expiry", "status": "custom_vehicle_status",
}


def _vehicle_updates(v, current_status=None, vehicle=None):
    updates = {}
    for key, field in VEHICLE_API_FIELDS.items():
        if key not in v or key in ("license_plate", "status"):
            continue
        value = v[key]
        if key in ("capacity_kg", "capacity_m3"):
            value = _number(value, _("Capacity"))
        elif key == "last_odometer":
            value = cint(_number(value, _("Odometer")))
        elif key in ("insurance_expiry", "inspection_expiry"):
            value = _date(value, _("Insurance expiry") if key == "insurance_expiry" else _("Inspection expiry"))
        else:
            value = value or None
        updates[field] = value
    if "status" in v:
        status = v["status"] or runs.VEHICLE_AVAILABLE
        if status not in SETTABLE_VEHICLE_STATUSES:
            frappe.throw(_("Vehicle status can be {0}; Assigned is set by Delivery Runs").format(
                ", ".join(SETTABLE_VEHICLE_STATUSES)))
        on_run = runs.vehicle_active_run(vehicle) if vehicle else None
        if on_run and status != current_status:
            frappe.throw(_("{0} is on run {1}; its status changes when the run completes or is cancelled").format(
                vehicle, on_run))
        updates["custom_vehicle_status"] = status
    for field in ("make", "model"):
        if field in updates and not updates[field]:
            frappe.throw(_("Make and model are required"))
    if updates.get("vehicle_type") and updates["vehicle_type"] not in (
            frappe.get_meta("Vehicle").get_field("vehicle_type").options or "").split("\n"):
        frappe.throw(_("Unknown vehicle type {0}").format(updates["vehicle_type"]))
    return updates


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def create_vehicle(values):
    """Register a vehicle (ERPNext Vehicle, named by its plate)."""
    _require_editor()
    v = _values(values, VEHICLE_API_FIELDS)
    plate = (v.get("license_plate") or "").upper()
    if not plate:
        frappe.throw(_("The registration (licence plate) is required"))
    if not v.get("make") or not v.get("model"):
        frappe.throw(_("Make and model are required"))
    if frappe.db.exists("Vehicle", plate) or frappe.db.exists("Vehicle", {"license_plate": plate}):
        frappe.throw(_("Vehicle {0} already exists").format(plate), frappe.DuplicateEntryError)
    updates = _vehicle_updates(v)
    updates["company"] = updates.get("company") or _default_company()
    _check_company(updates["company"])
    doc = frappe.get_doc({
        "doctype": "Vehicle", "license_plate": plate, "last_odometer": 0,
        "custom_vehicle_status": runs.VEHICLE_AVAILABLE,
        **{k: val for k, val in updates.items() if val is not None},
    }).insert(ignore_permissions=True)
    frappe.db.commit()
    return {"success_key": 1, "ok": True, "vehicle": fleet.vehicle_details(doc.name)}


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def update_vehicle(vehicle, values):
    """Edit a vehicle. The plate is its name and can't change here; status
    can be Available, Maintenance or Inactive, and doesn't change while the
    vehicle is on an Assigned or In Progress run."""
    _require_editor()
    if not frappe.db.exists("Vehicle", vehicle):
        frappe.throw(_("Vehicle {0} not found").format(vehicle), frappe.DoesNotExistError)
    companies.check_record("Vehicle", vehicle)
    v = _values(values, VEHICLE_API_FIELDS)
    if "company" in v:
        _check_company(v["company"])
    if "license_plate" in v and (v["license_plate"] or "").upper() != (
            frappe.db.get_value("Vehicle", vehicle, "license_plate") or "").upper():
        frappe.throw(_("The registration can't change here (it is the vehicle's ID); rename it in desk"))
    doc = frappe.get_doc("Vehicle", vehicle)
    doc.update(_vehicle_updates(v, current_status=doc.get("custom_vehicle_status") or runs.VEHICLE_AVAILABLE,
                                vehicle=vehicle))
    doc.save(ignore_permissions=True)
    frappe.db.commit()
    return {"success_key": 1, "ok": True, "vehicle": fleet.vehicle_details(vehicle)}
