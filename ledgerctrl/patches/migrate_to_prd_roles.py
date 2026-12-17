"""Feature M: give every holder of a pre-PRD role the matching PRD role.

Delivery Manager, Fleet Manager             -> Logistics Manager
Delivery Dispatcher, Delivery Supervisor,
Fleet Supervisor                            -> Dispatcher
Delivery Rider                              -> Driver

Old roles are not removed from anyone (ERPNext still uses Delivery Manager
and Fleet Manager); they just grant nothing in ledgerctrl any more. Driver-
only users lose their desk sessions: they sign in through the rider app.
Safe to run again: users who already have the new role are skipped.
"""

import frappe

from ledgerctrl.install import create_roles
from ledgerctrl.ledgerctrl import roles


def migrate_roles(verbose=True):
    """Returns {new_role: [users given it]}."""
    create_roles()
    added = {}
    for old, new in roles.ROLE_MIGRATION.items():
        holders = frappe.get_all("Has Role", filters={"role": old, "parenttype": "User"}, pluck="parent")
        for user in sorted(set(holders)):
            if user in ("Guest",) or new in frappe.get_roles(user):
                continue
            frappe.get_doc("User", user).add_roles(new)
            added.setdefault(new, []).append(user)
            if verbose:
                print(f"  {user}: {old} -> {new}")
    for user in sorted({u for users in added.values() for u in users}):
        if roles.is_driver_only(user):
            frappe.sessions.clear_sessions(user=user, keep_current=False, force=True)
    return added


def execute():
    added = migrate_roles()
    if not added:
        print("  PRD roles: nobody to migrate")
