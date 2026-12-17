"""Delivery equipment (Feature H): every change to a Delivery Asset's status,
condition or holder goes through change_asset, which writes an Asset Handover
row, so the history is complete (like DeliveryJob.transition for jobs).

An asset is with at most one rider and/or one vehicle. Lost and Retired
assets can't be assigned; a Damaged one only with confirm=True; one Under
repair not at all.
"""

import frappe
from frappe import _
from frappe.utils import now_datetime

# Status
AVAILABLE, ASSIGNED, LOST, RETIRED = "Available", "Assigned", "Lost", "Retired"
# Condition
GOOD, DAMAGED, UNDER_REPAIR = "Good", "Damaged", "Under repair"
# Actions (Asset Handover.action)
REGISTER = "Register"
ASSIGN = "Assign"
RETURN = "Return"
TRANSFER = "Transfer"
REPORT_DAMAGE = "Report damage"
REPORT_MISSING = "Report missing"
SEND_FOR_REPAIR = "Send for repair"
REPAIR_COMPLETE = "Repair complete"
RETIRE = "Retire"
ACTIONS = [ASSIGN, RETURN, TRANSFER, REPORT_DAMAGE, REPORT_MISSING, SEND_FOR_REPAIR, REPAIR_COMPLETE, RETIRE]
# Need a reason (free text).
REASON_REQUIRED = {REPORT_DAMAGE, REPORT_MISSING, SEND_FOR_REPAIR, RETIRE}
# Asset-management decisions: roles.MANAGE_EQUIPMENT (Logistics Manager / System Manager).
MANAGER_ACTIONS = {SEND_FOR_REPAIR, REPAIR_COMPLETE, RETIRE}

ASSET_FIELDS = ["name", "asset_code", "asset_name", "asset_type", "serial_number", "condition", "status",
                "assigned_rider", "assigned_vehicle", "company", "erpnext_asset", "notes"]


def allowed_actions(asset, user=None, everything=False):
    """Actions the asset's state allows for `user` (everything=True: every
    action the state allows, whoever asks)."""
    from ledgerctrl.ledgerctrl import roles

    hand_out = everything or roles.can(roles.HAND_OUT_EQUIPMENT, user)
    manage = everything or roles.can(roles.MANAGE_EQUIPMENT, user)
    if not hand_out:
        return []
    s, c = asset.get("status"), asset.get("condition")
    out = []
    if s == AVAILABLE and c != UNDER_REPAIR:
        out.append(ASSIGN)
    if s in (ASSIGNED, LOST):
        out.append(RETURN)
    if s == ASSIGNED:
        out.append(TRANSFER)
    if s != RETIRED and c == GOOD:
        out.append(REPORT_DAMAGE)
    if s in (AVAILABLE, ASSIGNED):
        out.append(REPORT_MISSING)
    if c == DAMAGED and s not in (LOST, RETIRED):
        out.append(SEND_FOR_REPAIR)
    if c in (DAMAGED, UNDER_REPAIR) and s != RETIRED:
        out.append(REPAIR_COMPLETE)
    if s != RETIRED:
        out.append(RETIRE)
    if not manage:
        out = [a for a in out if a not in MANAGER_ACTIONS]
    return out


def record_handover(doc, action, before, reason=None):
    """Append the history row for a change already applied to `doc`."""
    return frappe.get_doc({
        "doctype": "Asset Handover",
        "asset": doc.name,
        "action": action,
        "timestamp": now_datetime(),
        "handed_over_by": frappe.session.user,
        "status": doc.status,
        "condition": doc.condition,
        "from_rider": before.get("assigned_rider"),
        "to_rider": doc.assigned_rider,
        "from_vehicle": before.get("assigned_vehicle"),
        "to_vehicle": doc.assigned_vehicle,
        "reason": reason,
    }).insert(ignore_permissions=True)


def _check_holder(rider, vehicle, asset=None):
    from ledgerctrl.ledgerctrl import companies

    company = asset.company if asset else None
    if rider:
        companies.check_same_company(_("Rider {0}").format(rider),
                                     frappe.db.get_value("Rider Profile", rider, "company"), company,
                                     _("asset {0}").format(asset.name) if asset else "")
    if vehicle:
        companies.check_same_company(_("Vehicle {0}").format(vehicle),
                                     frappe.db.get_value("Vehicle", vehicle, "company"), company,
                                     _("asset {0}").format(asset.name) if asset else "")
    if rider:
        status = frappe.db.get_value("Rider Profile", rider, "employment_status")
        if status is None:
            frappe.throw(_("Rider Profile {0} not found").format(rider), frappe.DoesNotExistError)
        if status != "Active":
            frappe.throw(_("Rider {0} is {1}; equipment can only go to active riders").format(rider, status))
    if vehicle:
        if not frappe.db.exists("Vehicle", vehicle):
            frappe.throw(_("Vehicle {0} not found").format(vehicle), frappe.DoesNotExistError)
        if (frappe.db.get_value("Vehicle", vehicle, "custom_vehicle_status") or AVAILABLE) == "Inactive":
            frappe.throw(_("Vehicle {0} is Inactive").format(vehicle))


def change_asset(asset, action, *, rider=None, vehicle=None, condition=None, reason=None, confirm=False):
    """Apply one equipment action and record it in Asset Handover.

    Assign: rider and/or vehicle; only Available assets; Damaged needs confirm.
    Return: from Assigned, or from Lost (found); optional condition (Good/Damaged).
    Transfer: an Assigned asset to another rider and/or vehicle (the given
    holders replace the current ones). Report damage / Report missing /
    Send for repair / Repair complete / Retire: see allowed_actions.
    Returns {needs_confirmation, message} without changing anything when a
    Damaged asset is assigned without confirm; else {asset, handover}.
    """
    if action not in ACTIONS:
        frappe.throw(_("Unknown action {0}").format(action))
    reason = (reason or "").strip() or None
    if action in REASON_REQUIRED and not reason:
        frappe.throw(_("A reason is required to {0}").format(action.lower()))
    frappe.db.sql("SELECT name FROM `tabDelivery Asset` WHERE name = %s FOR UPDATE", asset)
    doc = frappe.get_doc("Delivery Asset", asset)
    before = {"assigned_rider": doc.assigned_rider, "assigned_vehicle": doc.assigned_vehicle}
    if action not in allowed_actions(doc, everything=True):
        frappe.throw(
            _("{0} can't be done while the asset is {1} / {2}").format(action, doc.status, doc.condition),
            frappe.ValidationError,
        )

    if action == ASSIGN:
        if not rider and not vehicle:
            frappe.throw(_("Choose a rider or a vehicle to assign the asset to"))
        _check_holder(rider, vehicle, doc)
        if doc.condition == DAMAGED and not confirm:
            return {"needs_confirmation": True,
                    "message": _("{0} is damaged. Assign it anyway?").format(doc.asset_name)}
        doc.status, doc.assigned_rider, doc.assigned_vehicle = ASSIGNED, rider or None, vehicle or None
    elif action == TRANSFER:
        if not rider and not vehicle:
            frappe.throw(_("Choose the rider or vehicle to transfer the asset to"))
        if (rider or None, vehicle or None) == (doc.assigned_rider, doc.assigned_vehicle):
            frappe.throw(_("The asset is already with that rider and vehicle"))
        _check_holder(rider, vehicle, doc)
        doc.assigned_rider, doc.assigned_vehicle = rider or None, vehicle or None
    elif action == RETURN:
        if condition and condition not in (GOOD, DAMAGED):
            frappe.throw(_("Condition on return must be Good or Damaged"))
        doc.status, doc.assigned_rider, doc.assigned_vehicle = AVAILABLE, None, None
        if condition:
            doc.condition = condition
    elif action == REPORT_DAMAGE:
        doc.condition = DAMAGED
    elif action == REPORT_MISSING:
        doc.status, doc.assigned_rider, doc.assigned_vehicle = LOST, None, None
    elif action == SEND_FOR_REPAIR:
        doc.status, doc.condition, doc.assigned_rider, doc.assigned_vehicle = AVAILABLE, UNDER_REPAIR, None, None
    elif action == REPAIR_COMPLETE:
        doc.condition = GOOD
    elif action == RETIRE:
        doc.status, doc.assigned_rider, doc.assigned_vehicle = RETIRED, None, None

    found = action == RETURN and frappe.db.get_value("Delivery Asset", asset, "status") == LOST
    doc.flags.via_handover = True
    doc.save(ignore_permissions=True)
    handover = record_handover(doc, action, before, reason=(f"Found. {reason}" if found and reason else
                                                            "Found" if found else reason))
    return {"asset": doc.name, "handover": handover.name}


# --- who holds what -------------------------------------------------------------------


def _rows(filters):
    return frappe.get_all("Delivery Asset", filters=filters, fields=ASSET_FIELDS, order_by="asset_type asc, asset_name asc")


def equipment_for(rider=None, vehicle=None):
    """Assets currently with a rider or a vehicle."""
    if rider:
        return _rows({"assigned_rider": rider, "status": ASSIGNED})
    if vehicle:
        return _rows({"assigned_vehicle": vehicle, "status": ASSIGNED})
    return []


def rider_app_equipment(rider):
    """For the rider app: assets assigned to the rider, or to their default
    vehicle or the vehicle of one of their Assigned / In Progress runs.
    held_via: "rider" or "vehicle" (with the vehicle)."""
    vehicles = set(frappe.get_all(
        "Delivery Batch", filters={"assigned_rider": rider, "batch_status": ["in", ["Assigned", "In Progress"]],
                                   "assigned_vehicle": ["is", "set"]}, pluck="assigned_vehicle"))
    default = frappe.db.get_value("Rider Profile", rider, "default_vehicle")
    if default:
        vehicles.add(default)
    rows = _rows({"assigned_rider": rider, "status": ASSIGNED})
    seen = {r.name for r in rows}
    for r in rows:
        r["held_via"] = "rider"
    if vehicles:
        for r in _rows({"assigned_vehicle": ["in", list(vehicles)], "status": ASSIGNED}):
            if r.name not in seen:
                r["held_via"] = "vehicle"
                rows.append(r)
    out = []
    for r in rows:
        since = frappe.db.get_value("Asset Handover", {"asset": r.name, "action": ["in", [ASSIGN, TRANSFER]]},
                                    "timestamp", order_by="timestamp desc")
        out.append({
            "asset": r.name, "asset_code": r.asset_code, "asset_name": r.asset_name, "asset_type": r.asset_type,
            "serial_number": r.serial_number or None, "condition": r.condition, "held_via": r.held_via,
            "vehicle": r.assigned_vehicle, "assigned_since": str(since) if since else None,
        })
    return out
