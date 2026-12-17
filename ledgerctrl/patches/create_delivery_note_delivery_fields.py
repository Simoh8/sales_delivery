import frappe


def execute():
    """Feature F: Delivery Note "Deliver to customer" and delivery fee fields,
    and the Delivery Settings switch (on unless someone turned it off)."""
    from ledgerctrl.install import create_delivery_note_delivery_fields

    create_delivery_note_delivery_fields()
    stored = frappe.db.sql(
        "SELECT value FROM `tabSingles` WHERE doctype = 'Delivery Settings' AND field = 'auto_create_delivery_jobs'")
    if not stored:
        frappe.db.set_single_value("Delivery Settings", "auto_create_delivery_jobs", 1)
