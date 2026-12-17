"""Feature M: Vehicle desk permissions for the PRD roles (the ledgerctrl
DocTypes get theirs from their JSON on migrate)."""

import frappe


def execute():
    from ledgerctrl.install import create_vehicle_permissions

    create_vehicle_permissions()
    frappe.clear_cache()
