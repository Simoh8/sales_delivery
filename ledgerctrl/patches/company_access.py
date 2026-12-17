"""Feature M: company required on Vehicle, Delivery Job and Delivery Asset.
Records without one get the default company (printed)."""

import frappe


def execute():
    from ledgerctrl.install import create_company_access_fields

    default = (frappe.db.get_single_value("Global Defaults", "default_company")
               or frappe.db.get_value("Company", {}, "name"))
    for doctype in ("Vehicle", "Delivery Job", "Delivery Asset"):
        names = frappe.get_all(doctype, filters={"company": ["is", "not set"]}, pluck="name")
        if names and not default:
            frappe.throw(f"No default company to give {len(names)} {doctype} record(s)")
        for name in names:
            frappe.db.set_value(doctype, name, "company", default, update_modified=False)
        print(f"  {doctype}: {len(names)} without a company" + (f" -> {default}: {', '.join(names)}" if names else ""))
    create_company_access_fields()
