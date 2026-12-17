import frappe


def after_install():
    """Create custom fields and roles required by ledgerctrl."""
    create_vehicle_type_field()
    create_delivery_note_otp_fields()
    create_delivery_note_delivery_fields()
    create_vehicle_run_fields()
    create_fleet_registration_fields()
    create_roles()
    create_vehicle_permissions()
    create_company_access_fields()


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


DELIVERY_NOTE_DELIVERY_FIELDS = [
    {
        "fieldname": "custom_deliver_to_customer", "label": "Deliver to customer", "fieldtype": "Check",
        "insert_after": "shipping_address", "default": "0", "in_standard_filter": 1,
        "description": "Create a delivery job for this Delivery Note. Leave unticked when the customer "
                       "collects from the store.",
    },
    {
        "fieldname": "custom_charge_delivery_fee", "label": "Charge delivery fee", "fieldtype": "Check",
        "insert_after": "custom_deliver_to_customer", "default": "0",
        "depends_on": "eval:doc.custom_deliver_to_customer",
        "description": "Adds the Delivery Settings delivery charge item to the items.",
    },
    {
        "fieldname": "custom_delivery_fee", "label": "Delivery fee", "fieldtype": "Currency",
        "insert_after": "custom_charge_delivery_fee", "options": "currency",
        "depends_on": "eval:doc.custom_deliver_to_customer && doc.custom_charge_delivery_fee",
    },
]


def create_delivery_note_delivery_fields():
    """Delivery Note fields for Feature F: delivery is opt-in ("Deliver to
    customer"), with an optional delivery fee. Not editable after submit."""
    for spec in DELIVERY_NOTE_DELIVERY_FIELDS:
        props = dict(spec, allow_on_submit=0)
        name = frappe.db.get_value("Custom Field", {"dt": "Delivery Note", "fieldname": spec["fieldname"]})
        if name:
            doc = frappe.get_doc("Custom Field", name)
            doc.update(props)
            doc.save(ignore_permissions=True)
        else:
            frappe.get_doc({"doctype": "Custom Field", "dt": "Delivery Note", **props}).insert(ignore_permissions=True)
    frappe.clear_cache(doctype="Delivery Note")


VEHICLE_TYPES = ["Bicycle", "Motorcycle", "Car", "Van", "Pickup", "Truck", "Lorry", "Other"]


def create_vehicle_type_field():
    """A vehicle_type select on ERPNext Vehicle (it has none). Options follow
    the PRD (Feature G); "Other" stays for existing records."""
    name = frappe.db.get_value("Custom Field", {"dt": "Vehicle", "fieldname": "vehicle_type"})
    options = "\n".join(VEHICLE_TYPES)
    if name:
        frappe.db.set_value("Custom Field", name, "options", options)
        frappe.clear_cache(doctype="Vehicle")
        return
    frappe.get_doc(
        {
            "doctype": "Custom Field",
            "dt": "Vehicle",
            "fieldname": "vehicle_type",
            "label": "Vehicle Type",
            "fieldtype": "Select",
            "options": options,
            "insert_after": "model",
        }
    ).insert(ignore_permissions=True)


VEHICLE_RUN_FIELDS = [
    {
        "fieldname": "custom_capacity_kg", "label": "Capacity (kg)", "fieldtype": "Float",
        "insert_after": "vehicle_type", "non_negative": 1,
        "description": "Most weight the vehicle carries. Dispatching a Delivery Run checks the run's weight against it.",
    },
    {
        "fieldname": "custom_vehicle_status", "label": "Vehicle Status", "fieldtype": "Select",
        "insert_after": "custom_capacity_kg", "options": "Available\nAssigned\nMaintenance\nInactive",
        "default": "Available", "in_list_view": 1, "in_standard_filter": 1,
        "description": "Assigned while the vehicle is on a Delivery Run (set automatically). "
                       "Maintenance and Inactive vehicles can't be assigned.",
    },
]


def create_vehicle_run_fields():
    """Vehicle capacity and status for Delivery Runs (Feature I)."""
    for spec in VEHICLE_RUN_FIELDS:
        name = frappe.db.get_value("Custom Field", {"dt": "Vehicle", "fieldname": spec["fieldname"]})
        if name:
            doc = frappe.get_doc("Custom Field", name)
            doc.update(spec)
            doc.save(ignore_permissions=True)
        else:
            frappe.get_doc({"doctype": "Custom Field", "dt": "Vehicle", **spec}).insert(ignore_permissions=True)
    frappe.clear_cache(doctype="Vehicle")


FLEET_VEHICLE_FIELDS = [
    {
        "fieldname": "custom_capacity_m3", "label": "Capacity (m³)", "fieldtype": "Float",
        "insert_after": "custom_vehicle_status", "non_negative": 1,
        "description": "Stored for reference; runs check weight only for now.",
    },
    {
        "fieldname": "custom_inspection_expiry", "label": "Inspection Expiry", "fieldtype": "Date",
        "insert_after": "end_date",
        "description": "A vehicle with an expired inspection or insurance (End Date) can't be assigned or dispatched.",
    },
]


def create_fleet_registration_fields():
    """Feature G: vehicle volume and inspection expiry, PRD vehicle types,
    and fuel type / fuel UOM optional (bicycles have neither)."""
    from frappe.custom.doctype.property_setter.property_setter import make_property_setter

    create_vehicle_type_field()
    for spec in FLEET_VEHICLE_FIELDS:
        name = frappe.db.get_value("Custom Field", {"dt": "Vehicle", "fieldname": spec["fieldname"]})
        if name:
            doc = frappe.get_doc("Custom Field", name)
            doc.update(spec)
            doc.save(ignore_permissions=True)
        else:
            frappe.get_doc({"doctype": "Custom Field", "dt": "Vehicle", **spec}).insert(ignore_permissions=True)
    for fieldname in ("fuel_type", "uom"):
        make_property_setter("Vehicle", fieldname, "reqd", 0, "Check", validate_fields_for_doctype=False)
    # A blank first option, so an empty fuel type stays empty instead of
    # defaulting to the first one (Petrol).
    std = frappe.get_meta("Vehicle", cached=False).get_field("fuel_type").options or ""
    options = [o for o in std.split("\n") if o]
    make_property_setter("Vehicle", "fuel_type", "options", "\n" + "\n".join(options), "Text",
                         validate_fields_for_doctype=False)
    frappe.clear_cache(doctype="Vehicle")


def create_roles():
    """The PRD's roles (ledgerctrl.ledgerctrl.roles). Driver has no desk access:
    drivers use the rider app only."""
    from ledgerctrl.ledgerctrl import roles

    for role in roles.APP_ROLES:
        desk = 0 if role == roles.DRIVER else 1
        if not frappe.db.exists("Role", role):
            frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": desk}).insert(
                ignore_permissions=True
            )
        elif frappe.db.get_value("Role", role, "desk_access") != desk:
            frappe.db.set_value("Role", role, "desk_access", desk)


def create_vehicle_permissions():
    """Vehicle (ERPNext) desk permissions for the PRD roles, as Custom DocPerms
    (Feature M): Logistics Manager read/write/create, Dispatcher and Analyst
    read. Safe to run again."""
    from frappe.permissions import add_permission, update_permission_property

    from ledgerctrl.ledgerctrl import roles

    rules = {
        roles.LOGISTICS_MANAGER: ("read", "write", "create", "report", "export"),
        roles.DISPATCHER: ("read", "report"),
        roles.ANALYST: ("read", "report", "export"),
    }
    for role, ptypes in rules.items():
        if not frappe.db.exists("Custom DocPerm", {"parent": "Vehicle", "role": role, "permlevel": 0, "if_owner": 0}):
            add_permission("Vehicle", role, 0, "read")
        for ptype in ptypes:
            update_permission_property("Vehicle", role, 0, ptype, 1, validate=False)


def create_company_access_fields():
    """Feature M: every Vehicle belongs to a company (company-level access
    and the same-company checks as riders)."""
    from frappe.custom.doctype.property_setter.property_setter import make_property_setter

    make_property_setter("Vehicle", "company", "reqd", 1, "Check", validate_fields_for_doctype=False)
    frappe.clear_cache(doctype="Vehicle")
