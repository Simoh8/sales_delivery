"""Small retail test dataset for trying the rider app (developer sites only).

Creates the following in the site's default company:
  - rider.a@example.com and rider.b@example.com: Users with the Delivery
    Rider role, each with an Employee (user_id set) and an Active Rider Profile
  - office.user@example.com: a Delivery Dispatcher with no Rider Profile
  - Retail Test Customer A / B, each with an Address and a Contact
  - a non-stock Retail Test Item
  - one submitted Delivery Note and one Dispatched Delivery Job per rider.
    Rider A's job is assigned via rider_profile + driver (as the Command
    Center does); rider B's via rider_profile only.

Run it again and it creates nothing new.

    bench --site delivery.localhost execute ledgerctrl.dev.retail_test_data.run \
        --kwargs "{'password': '<password>'}"

It doesn't use demo_data.py, which builds a courier-style dataset.
"""

import frappe
from frappe.utils import add_years, nowdate

RIDERS = [
    {"email": "rider.a@example.com", "first": "Rider", "last": "A", "customer": "Retail Test Customer A",
     "phone": "+254700000001", "via_driver": True},
    {"email": "rider.b@example.com", "first": "Rider", "last": "B", "customer": "Retail Test Customer B",
     "phone": "+254700000002", "via_driver": False},
]
OFFICE_USER = {"email": "office.user@example.com", "first": "Office", "last": "User"}
ITEM_CODE = "Retail Test Item"


def run(password=None):
    if not frappe.conf.get("developer_mode"):
        frappe.throw(
            "retail_test_data only runs on developer sites. Set developer_mode in "
            "site_config.json first: bench --site <site> set-config developer_mode 1"
        )
    if not password:
        frappe.throw("Pass a password for the test users: --kwargs \"{'password': '...'}\"")

    company = (
        frappe.db.get_single_value("Global Defaults", "default_company")
        or frappe.db.get_value("Company", {}, "name")
    )
    if not company:
        frappe.throw("No Company exists on this site.")

    created = []
    item = _ensure_item(created)
    for r in RIDERS:
        user = _ensure_user(r["email"], r["first"], r["last"], "Delivery Rider", password, created)
        employee = _ensure_employee(user, r, company, created)
        rider = _ensure_rider_profile(employee, f"{r['first']} {r['last']}", company, r["phone"], created)
        customer = _ensure_customer(r["customer"], created)
        address = _ensure_address(customer, r["customer"], r["phone"], created)
        _ensure_contact(customer, r["customer"], r["phone"], created)
        _ensure_job(rider, employee, customer, address, company, item, r["via_driver"], created)
    _ensure_user(OFFICE_USER["email"], OFFICE_USER["first"], OFFICE_USER["last"],
                 "Delivery Dispatcher", password, created)

    if created:
        print("Created:")
        for line in created:
            print(f"  - {line}")
    else:
        print("Nothing to do: the retail test data already exists.")
    print(f"Company: {company}")


def _ensure_user(email, first, last, role, password, created):
    if frappe.db.exists("User", email):
        user = frappe.get_doc("User", email)
        if role not in [r.role for r in user.roles]:
            user.add_roles(role)
            created.append(f"Role {role} added to {email}")
        return email
    user = frappe.get_doc({
        "doctype": "User",
        "email": email,
        "first_name": first,
        "last_name": last,
        "send_welcome_email": 0,
        "new_password": password,
        "roles": [{"role": role}],
    }).insert(ignore_permissions=True)
    created.append(f"User {email} ({role})")
    return user.name


def _ensure_employee(user, r, company, created):
    existing = frappe.db.get_value("Employee", {"user_id": user}, "name")
    if existing:
        return existing
    emp = frappe.get_doc({
        "doctype": "Employee",
        "first_name": r["first"],
        "last_name": r["last"],
        "gender": _first("Gender", {}) or "Male",
        "date_of_birth": add_years(nowdate(), -25),
        "date_of_joining": add_years(nowdate(), -1),
        "status": "Active",
        "company": company,
        "user_id": user,
        "cell_number": r["phone"],
    }).insert(ignore_permissions=True)
    created.append(f"Employee {emp.name} for {user}")
    return emp.name


def _ensure_rider_profile(employee, rider_name, company, phone, created):
    existing = frappe.db.get_value("Rider Profile", {"employee": employee}, "name")
    if existing:
        return existing
    rp = frappe.get_doc({
        "doctype": "Rider Profile",
        "rider_name": rider_name,
        "employee": employee,
        "company": company,
        "mobile_number": phone,
        "employment_status": "Active",
    }).insert(ignore_permissions=True)
    created.append(f"Rider Profile {rp.name} ({rider_name})")
    return rp.name


def _ensure_customer(name, created):
    if frappe.db.exists("Customer", name):
        return name
    frappe.get_doc({
        "doctype": "Customer",
        "customer_name": name,
        "customer_type": "Individual",
        "customer_group": _leaf("Customer Group"),
        "territory": _leaf("Territory"),
    }).insert(ignore_permissions=True)
    created.append(f"Customer {name}")
    return name


def _ensure_address(customer, title, phone, created):
    existing = frappe.db.get_value(
        "Dynamic Link",
        {"link_doctype": "Customer", "link_name": customer, "parenttype": "Address"},
        "parent",
    )
    if existing:
        return existing
    addr = frappe.get_doc({
        "doctype": "Address",
        "address_title": title,
        "address_type": "Shipping",
        "address_line1": f"{title} Street 1",
        "city": "Nairobi",
        "country": frappe.db.get_value("Country", "Kenya") or _first("Country", {}),
        "phone": phone,
        "is_shipping_address": 1,
        "links": [{"link_doctype": "Customer", "link_name": customer}],
    }).insert(ignore_permissions=True)
    created.append(f"Address {addr.name}")
    return addr.name


def _ensure_contact(customer, title, phone, created):
    existing = frappe.db.get_value(
        "Dynamic Link",
        {"link_doctype": "Customer", "link_name": customer, "parenttype": "Contact"},
        "parent",
    )
    if existing:
        return existing
    contact = frappe.get_doc({
        "doctype": "Contact",
        "first_name": title,
        "is_primary_contact": 1,
        "phone_nos": [{"phone": phone, "is_primary_mobile_no": 1}],
        "links": [{"link_doctype": "Customer", "link_name": customer}],
    }).insert(ignore_permissions=True)
    created.append(f"Contact {contact.name}")
    return contact.name


def _ensure_item(created):
    if frappe.db.exists("Item", ITEM_CODE):
        return ITEM_CODE
    frappe.get_doc({
        "doctype": "Item",
        "item_code": ITEM_CODE,
        "item_name": ITEM_CODE,
        "item_group": _leaf("Item Group"),
        "stock_uom": "Nos",
        "is_stock_item": 0,
        "standard_rate": 500,
    }).insert(ignore_permissions=True)
    created.append(f"Item {ITEM_CODE} (non-stock)")
    return ITEM_CODE


def _ensure_job(rider, employee, customer, address, company, item, via_driver, created):
    if frappe.db.exists("Delivery Job", {"rider_profile": rider, "customer": customer}):
        return

    dn = frappe.get_doc({
        "doctype": "Delivery Note",
        "customer": customer,
        "company": company,
        "posting_date": nowdate(),
        "shipping_address_name": address,
        "items": [{"item_code": item, "qty": 2, "rate": 500}],
    })
    dn.insert(ignore_permissions=True)
    dn.submit()
    created.append(f"Delivery Note {dn.name} (submitted) for {customer}")

    job = frappe.get_doc({
        "doctype": "Delivery Job",
        "customer": customer,
        "customer_address": address,
        "company": company,
        "delivery_note": dn.name,
        "scheduled_date": nowdate(),
        "status": "Dispatched",
        "rider_profile": rider,
        "driver": employee if via_driver else None,
        "assigned_employee": employee if via_driver else None,
        "estimated_distance": 3.5,
        "items": [
            {"item_code": d.item_code, "item_name": d.item_name, "qty": d.qty,
             "uom": d.uom, "rate": d.rate, "amount": d.amount}
            for d in dn.items
        ],
    }).insert(ignore_permissions=True)
    how = "rider_profile + driver" if via_driver else "rider_profile only"
    created.append(f"Delivery Job {job.name} (Dispatched, {how}) for {customer}")


def _leaf(doctype):
    return _first(doctype, {"is_group": 0}) or frappe.throw(f"No non-group {doctype} found")


def _first(doctype, filters):
    return frappe.db.get_value(doctype, filters, "name", order_by="creation asc")
