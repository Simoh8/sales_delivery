"""The PRD's roles and what each may do (Feature M).

Every role check in ledgerctrl goes through this module: code asks for a
capability (can / require), never for a role name. The Command Center gets
the same capabilities from get_session_context, so React doesn't name roles
either.

PRD role             Frappe role
System Administrator System Manager
Logistics Manager    Logistics Manager
Dispatcher           Dispatcher
Driver               Driver            (rider app only; no desk)
(reporting, optional) Delivery Analyst (read-only)

The roles used before Feature M are migrated by
patches/migrate_to_prd_roles.py and no longer grant anything here.
"""

import frappe
from frappe import _

SYSTEM_MANAGER = "System Manager"
LOGISTICS_MANAGER = "Logistics Manager"
DISPATCHER = "Dispatcher"
DRIVER = "Driver"
ANALYST = "Delivery Analyst"

# Roles ledgerctrl creates (System Manager is Frappe's).
APP_ROLES = (LOGISTICS_MANAGER, DISPATCHER, DRIVER, ANALYST)
STAFF_ROLES = (SYSTEM_MANAGER, LOGISTICS_MANAGER, DISPATCHER, ANALYST)

ROLE_LABELS = {
    SYSTEM_MANAGER: "System Administrator",
    LOGISTICS_MANAGER: "Logistics Manager",
    DISPATCHER: "Dispatcher",
    DRIVER: "Driver",
    ANALYST: "Analyst",
}

# Old role -> new role (patches/migrate_to_prd_roles.py). "Delivery Manager"
# and "Fleet Manager" are ERPNext's own roles: they are kept, and keep their
# ERPNext permissions, but grant nothing in ledgerctrl any more.
ROLE_MIGRATION = {
    "Delivery Manager": LOGISTICS_MANAGER,
    "Fleet Manager": LOGISTICS_MANAGER,
    "Delivery Dispatcher": DISPATCHER,
    "Delivery Supervisor": DISPATCHER,
    "Fleet Supervisor": DISPATCHER,
    "Delivery Rider": DRIVER,
}
# Created by ledgerctrl before Feature M; kept (deprecated) so nothing linked breaks.
DEPRECATED_ROLES = ("Delivery Dispatcher", "Delivery Supervisor", "Delivery Rider", "Fleet Supervisor")

# --- capabilities ---------------------------------------------------------------

VIEW_COMMAND_CENTER = "view_command_center"
DISPATCH = "dispatch"                      # assign, runs, cancel, code override, availability
MANAGE_FLEET = "manage_fleet"              # add / edit riders and vehicles, rider status
HAND_OUT_EQUIPMENT = "hand_out_equipment"  # assign / return / transfer / report damage or missing
MANAGE_EQUIPMENT = "manage_equipment"      # register / edit, send for repair, repair complete, retire
EDIT_SETTINGS = "edit_settings"            # Delivery Settings (and Delivery Company Settings)
VIEW_REPORTS = "view_reports"
USE_RIDER_APP = "use_rider_app"

CAPABILITIES = {
    VIEW_COMMAND_CENTER: {SYSTEM_MANAGER, LOGISTICS_MANAGER, DISPATCHER, ANALYST},
    DISPATCH: {SYSTEM_MANAGER, LOGISTICS_MANAGER, DISPATCHER},
    MANAGE_FLEET: {SYSTEM_MANAGER, LOGISTICS_MANAGER},
    HAND_OUT_EQUIPMENT: {SYSTEM_MANAGER, LOGISTICS_MANAGER, DISPATCHER},
    MANAGE_EQUIPMENT: {SYSTEM_MANAGER, LOGISTICS_MANAGER},
    EDIT_SETTINGS: {SYSTEM_MANAGER, LOGISTICS_MANAGER},
    VIEW_REPORTS: {SYSTEM_MANAGER, LOGISTICS_MANAGER, DISPATCHER, ANALYST},
    USE_RIDER_APP: {DRIVER},
}

DENIED = {
    VIEW_COMMAND_CENTER: _("You don't have access to the Command Center."),
    DISPATCH: _("Only dispatchers and logistics managers can do this."),
    MANAGE_FLEET: _("Only logistics managers can register or edit riders and vehicles."),
    HAND_OUT_EQUIPMENT: _("Only dispatchers and logistics managers can hand out equipment."),
    MANAGE_EQUIPMENT: _("Only logistics managers can do this to equipment."),
    EDIT_SETTINGS: _("Only logistics managers can change delivery settings."),
    VIEW_REPORTS: _("You don't have access to reports."),
    USE_RIDER_APP: _("Only drivers can use the rider app."),
}


def roles_of(user=None):
    return set(frappe.get_roles(user or frappe.session.user))


def roles_with(capability):
    """The roles that grant `capability` (for DocPerm and report role lists)."""
    return tuple(sorted(CAPABILITIES[capability]))


def can(capability, user=None):
    return bool(roles_of(user) & CAPABILITIES[capability])


def capabilities(user=None):
    roles = roles_of(user)
    return sorted(c for c, allowed in CAPABILITIES.items() if roles & allowed)


def require(capability, message=None, user=None):
    """Raise PermissionError (HTTP 403) unless the user has `capability`."""
    if not can(capability, user):
        if getattr(frappe.local, "response", None) is not None:
            frappe.local.response.http_status_code = 403
        frappe.throw(message or DENIED[capability], frappe.PermissionError)


def is_staff(user=None):
    return can(VIEW_COMMAND_CENTER, user)


def is_manager(user=None):
    """Logistics Manager or System Manager: the lifecycle's MANAGER actor."""
    return bool(roles_of(user) & {SYSTEM_MANAGER, LOGISTICS_MANAGER})


def is_driver_only(user=None):
    """A Driver with no Command Center role: the rider app is their only way in."""
    user = user or frappe.session.user
    if user in ("Administrator", "Guest"):
        return False
    return DRIVER in roles_of(user) and not is_staff(user)


def role_labels(user=None):
    roles = roles_of(user)
    return [label for role, label in ROLE_LABELS.items() if role in roles]


def extend_bootinfo(bootinfo):
    """extend_bootinfo hook: the desk's ledgerctrl capabilities, so desk forms
    don't test role names (frappe.boot.ledgerctrl_capabilities)."""
    bootinfo.ledgerctrl_capabilities = capabilities()


# --- desk login -------------------------------------------------------------------


def block_driver_desk_login(login_manager):
    """on_login hook: drivers sign in through the rider app (JWT) only.

    login_api.user_logn sets frappe.flags.ledgerctrl_rider_app_login for a
    use_jwt login; anything else (the desk login form, /api/method/login,
    the legacy API-key login) is refused for a driver-only user.
    """
    user = getattr(login_manager, "user", None) or frappe.session.user
    if frappe.flags.get("ledgerctrl_rider_app_login") or not is_driver_only(user):
        return
    frappe.flags.ledgerctrl_driver_desk_refused = True
    frappe.throw(_("Drivers sign in through the Next Mile rider app, not the desk."), frappe.AuthenticationError)
