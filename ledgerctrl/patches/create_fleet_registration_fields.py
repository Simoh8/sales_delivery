import frappe


def execute():
    """Feature G: Vehicle capacity (m³), inspection expiry, PRD vehicle types,
    optional fuel type / fuel UOM; the licence-expiry warning setting."""
    from ledgerctrl.install import create_fleet_registration_fields

    create_fleet_registration_fields()
    stored = frappe.db.sql(
        "SELECT value FROM `tabSingles` WHERE doctype = 'Delivery Settings' AND field = 'expiry_warning_days'")
    if not stored:
        frappe.db.set_single_value("Delivery Settings", "expiry_warning_days", 30)
