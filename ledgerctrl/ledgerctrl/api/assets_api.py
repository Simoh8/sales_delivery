"""Delivery equipment in the Command Center (Feature H).

Reads: roles.VIEW_COMMAND_CENTER. Register and edit details:
roles.MANAGE_EQUIPMENT. Actions (ledgerctrl.assets.change_asset): Assign,
Return, Transfer, Report damage, Report missing need roles.HAND_OUT_EQUIPMENT;
Send for repair, Repair complete and Retire need roles.MANAGE_EQUIPMENT.
"""

import json

import frappe
from frappe import _
from frappe.utils import cint

from ledgerctrl.ledgerctrl import assets
from ledgerctrl.ledgerctrl.api import command_center_api as cc
from ledgerctrl.ledgerctrl import companies, roles
from ledgerctrl.ledgerctrl.api.decorators import capability_required, jwt_required

DETAIL_FIELDS = {"asset_code", "asset_name", "asset_type", "company", "serial_number", "erpnext_asset", "notes"}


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
    return {k: (v.strip() if isinstance(v, str) else v) or None for k, v in values.items()}


def _require(capability):
    cc._manager_guard()
    roles.require(capability)


def _names(doctype, field, values):
    values = [v for v in set(values) if v]
    if not values:
        return {}
    return dict(frappe.get_all(doctype, filters={"name": ["in", values]}, fields=["name", field], as_list=True))


def asset_payload(name):
    a = frappe.db.get_value("Delivery Asset", name, assets.ASSET_FIELDS, as_dict=True)
    history = frappe.get_all(
        "Asset Handover", filters={"asset": name},
        fields=["name", "action", "timestamp", "handed_over_by", "status", "condition", "from_rider", "to_rider",
                "from_vehicle", "to_vehicle", "reason"],
        order_by="timestamp desc, creation desc",
    )
    riders = _names("Rider Profile", "rider_name",
                    [a.assigned_rider] + [h.from_rider for h in history] + [h.to_rider for h in history])
    for h in history:
        h["timestamp"] = str(h.timestamp)
        h["from_rider_name"], h["to_rider_name"] = riders.get(h.from_rider), riders.get(h.to_rider)
        h["handed_over_by_name"] = frappe.utils.get_fullname(h.handed_over_by) if h.handed_over_by else None
    return dict(a, assigned_rider_name=riders.get(a.assigned_rider), history=history,
                actions=assets.allowed_actions(a),
                can_edit=roles.can(roles.MANAGE_EQUIPMENT))


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_asset(asset):
    """An asset, its holder, the actions the caller may take and its full handover history."""
    cc._manager_guard()
    if not frappe.db.exists("Delivery Asset", asset):
        frappe.throw(_("Delivery Asset {0} not found").format(asset), frappe.DoesNotExistError)
    companies.check_record("Delivery Asset", asset)
    return {"success_key": 1, "asset": asset_payload(asset)}


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def get_asset_options():
    """Choices for the equipment forms and filters."""
    cc._manager_guard()
    cos = companies.scope()
    choices = frappe.get_all("Company", filters=companies.add_filter({}, "Company", cos), pluck="name")
    default = frappe.defaults.get_user_default("Company")
    meta = frappe.get_meta("Delivery Asset")
    opts = lambda f: [o for o in (meta.get_field(f).options or "").split("\n") if o]
    return {
        "success_key": 1,
        "asset_types": opts("asset_type"), "statuses": opts("status"), "conditions": opts("condition"),
        "riders": frappe.get_all("Rider Profile",
                                 filters=companies.add_filter({"employment_status": "Active"}, "Rider Profile", cos),
                                 fields=["name", "rider_name"], order_by="rider_name asc"),
        "vehicles": frappe.get_all("Vehicle", filters=companies.add_filter({}, "Vehicle", cos),
                                   fields=["name", "license_plate", "vehicle_type", "company"], order_by="name asc"),
        "companies": choices,
        "default_company": default if default in choices else (choices[0] if choices else None),
        "can_create": roles.can(roles.MANAGE_EQUIPMENT),
        "can_act": roles.can(roles.HAND_OUT_EQUIPMENT),
    }


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def create_asset(values):
    """Register equipment (roles.MANAGE_EQUIPMENT). It starts
    Available and Good, with a "Register" history row."""
    _require(roles.MANAGE_EQUIPMENT)
    v = _values(values, DETAIL_FIELDS)
    for key, label in (("asset_code", "Asset code"), ("asset_name", "Asset name"), ("asset_type", "Asset type")):
        if not v.get(key):
            frappe.throw(_("{0} is required").format(label))
    if frappe.db.exists("Delivery Asset", v["asset_code"]):
        frappe.throw(_("Asset code {0} is already used").format(v["asset_code"]), frappe.DuplicateEntryError)
    if not v.get("company"):
        allowed = companies.allowed_companies()
        default = frappe.defaults.get_user_default("Company")
        v["company"] = default if (allowed is None or default in allowed) else allowed[0]
    companies.scope(v["company"])  # refuses a company the user can't see
    doc = frappe.get_doc({"doctype": "Delivery Asset", **v}).insert(ignore_permissions=True)
    frappe.db.commit()
    return {"success_key": 1, "ok": True, "asset": asset_payload(doc.name)}


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def update_asset(asset, values):
    """Edit an asset's details (not its status, condition or holder: those
    change through asset_action). roles.MANAGE_EQUIPMENT."""
    _require(roles.MANAGE_EQUIPMENT)
    v = _values(values, DETAIL_FIELDS - {"asset_code"})
    companies.check_record("Delivery Asset", asset)
    if "company" in v:
        if not v["company"]:
            frappe.throw(_("Company is required"))
        companies.scope(v["company"])
    doc = frappe.get_doc("Delivery Asset", asset)
    if "asset_name" in v and not v["asset_name"]:
        frappe.throw(_("Asset name is required"))
    doc.update(v)
    doc.save(ignore_permissions=True)
    frappe.db.commit()
    return {"success_key": 1, "ok": True, "asset": asset_payload(asset)}


@frappe.whitelist()
@jwt_required
@capability_required(roles.VIEW_COMMAND_CENTER)
def asset_action(asset, action, rider=None, vehicle=None, condition=None, reason=None, confirm=0):
    """Assign / Return / Transfer / Report damage / Report missing /
    Send for repair / Repair complete / Retire (assets.change_asset).
    Assigning a Damaged asset returns {needs_confirmation, message} until
    called with confirm=1."""
    _require(roles.HAND_OUT_EQUIPMENT)
    if action in assets.MANAGER_ACTIONS:
        roles.require(roles.MANAGE_EQUIPMENT, _("Only logistics managers can {0}").format(action.lower()))
    if not frappe.db.exists("Delivery Asset", asset):
        frappe.throw(_("Delivery Asset {0} not found").format(asset), frappe.DoesNotExistError)
    companies.check_record("Delivery Asset", asset)
    result = assets.change_asset(asset, action, rider=rider or None, vehicle=vehicle or None,
                                 condition=condition or None, reason=reason, confirm=bool(cint(confirm)))
    if result.get("needs_confirmation"):
        return {"success_key": 1, "ok": True, **result}
    frappe.db.commit()
    return {"success_key": 1, "ok": True, **result, "asset": asset_payload(asset)}
