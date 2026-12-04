import frappe


def after_install():
    """Create custom fields and roles required by ledgerctrl."""
    create_vehicle_type_field()
    create_delivery_note_otp_fields()
    create_roles()


def create_delivery_note_otp_fields():
    """Legacy OTP fields on Delivery Note. No longer used: delivery codes
    live on the Delivery Job (Delivery OTP). Kept, hidden and read-only,
    until they're removed (BACKLOG)."""
    fields = [
        ("custom_otp_code", "OTP Code (unused)", "Data", "transporter"),
        ("custom_user_otp", "Customer OTP (unused)", "Data", "custom_otp_code"),
        ("custom_otp_verified", "OTP Verified (unused)", "Check", "custom_user_otp"),
    ]
    for fieldname, label, fieldtype, insert_after in fields:
        if frappe.db.exists("Custom Field", {"dt": "Delivery Note", "fieldname": fieldname}):
            continue
        frappe.get_doc(
            {
                "doctype": "Custom Field",
                "dt": "Delivery Note",
                "fieldname": fieldname,
                "label": label,
                "fieldtype": fieldtype,
                "insert_after": insert_after,
                "hidden": 1,
                "read_only": 1,
            }
        ).insert(ignore_permissions=True)
    hide_delivery_note_otp_fields()


def hide_delivery_note_otp_fields():
    """Hide the legacy Delivery Note OTP fields and make them read-only."""
    for name in frappe.get_all(
        "Custom Field",
        filters={"dt": "Delivery Note",
                 "fieldname": ["in", ["custom_otp_code", "custom_user_otp", "custom_otp_verified"]]},
        pluck="name",
    ):
        frappe.db.set_value("Custom Field", name, {"hidden": 1, "read_only": 1}, update_modified=False)
    frappe.clear_cache(doctype="Delivery Note")


def create_vehicle_type_field():
    """Add a vehicle_type select to ERPNext Vehicle (v15 lacks it)."""
    if frappe.db.exists("Custom Field", {"dt": "Vehicle", "fieldname": "vehicle_type"}):
        return
    frappe.get_doc(
        {
            "doctype": "Custom Field",
            "dt": "Vehicle",
            "fieldname": "vehicle_type",
            "label": "Vehicle Type",
            "fieldtype": "Select",
            "options": "Motorcycle\nPickup\nVan\nTruck\nOther",
            "insert_after": "model",
        }
    ).insert(ignore_permissions=True)


def create_roles():
    roles = [
        "Delivery Manager",
        "Delivery Dispatcher",
        "Delivery Supervisor",
        "Delivery Rider",
        "Fleet Manager",
        "Fleet Supervisor",
        "Delivery Analyst",
    ]
    for role in roles:
        if not frappe.db.exists("Role", role):
            frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert(
                ignore_permissions=True
            )
