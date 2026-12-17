"""Rename ledgerctrl's "Delivery Stop" DocType to "Delivery Job Stop".

ledgerctrl used to ship a standalone DocType called "Delivery Stop", which
replaced ERPNext's child table of the same name (the stops on a Delivery
Trip). This patch renames ours out of the way and restores ERPNext's.

It runs only on sites where "Delivery Stop" belongs to ledgerctrl and
"Delivery Job Stop" doesn't exist yet. On any other site it does nothing.

It runs in pre_model_sync. In post_model_sync, the model sync would already
have created an empty "Delivery Job Stop" from the new JSON, so the guard
would fail and the existing table would never be renamed. frappe.reload_doc
doesn't depend on the model sync, so it works fine here.
"""

import frappe

OLD = "Delivery Stop"
NEW = "Delivery Job Stop"


def execute():
    if frappe.db.get_value("DocType", OLD, "module") != "Ledgerctrl":
        return
    if frappe.db.exists("DocType", NEW):
        return

    customizations_before = _customizations_referencing(OLD)

    # rename_doctype() calls DocType.save() on every DocType with a field
    # pointing at OLD. That includes ERPNext's Delivery Trip, and with
    # developer_mode on, save() would write ERPNext's JSON files to disk.
    # Turn developer_mode off for the rename only.
    developer_mode = frappe.conf.get("developer_mode")
    frappe.conf.developer_mode = 0
    try:
        frappe.rename_doc(
            "DocType", OLD, NEW, force=True, show_alert=False, rebuild_search=False
        )
    finally:
        frappe.conf.developer_mode = developer_mode

    # The rename also pointed Delivery Trip.delivery_stops at NEW.
    # Reload ERPNext's definitions so both DocTypes match its JSON again.
    frappe.reload_doc("stock", "doctype", "delivery_stop", force=True)
    frappe.reload_doc("stock", "doctype", "delivery_trip", force=True)
    frappe.clear_cache()

    _move_trip_rows_back()
    _assert_erpnext_restored()
    _warn_about_customizations(customizations_before)


def _move_trip_rows_back():
    """Move rows that belong to Delivery Trips back to ERPNext's table.

    While the clash was in place, ERPNext saved Delivery Trip stops into
    ledgerctrl's table. The rename carried them into `tabDelivery Job Stop`.
    """
    names = frappe.db.sql_list(
        f"select name from `tab{NEW}` where parenttype = 'Delivery Trip'"
    )
    if not names:
        return

    target_cols = set(frappe.db.get_table_columns(OLD))
    source_cols = set(frappe.db.get_table_columns(NEW))
    common = sorted(target_cols & source_cols)
    if "name" not in common or "parent" not in common:
        _warn(
            f"{len(names)} Delivery Trip stop row(s) were left in `tab{NEW}` because the "
            f"tables share no name/parent columns: {names}"
        )
        return

    cols = ", ".join(f"`{c}`" for c in common)
    frappe.db.sql(
        f"insert into `tab{OLD}` ({cols}) select {cols} from `tab{NEW}` "
        "where parenttype = 'Delivery Trip'"
    )
    frappe.db.sql(f"delete from `tab{NEW}` where parenttype = 'Delivery Trip'")

    dropped = sorted(source_cols - target_cols)
    print(
        f"[ledgerctrl] Moved {len(names)} Delivery Trip stop row(s) back to `tab{OLD}`. "
        f"Columns not copied (ledgerctrl-only): {dropped}"
    )
    missing = sorted(target_cols - source_cols)
    if missing:
        _warn(
            f"ERPNext columns with no source data in the moved rows: {missing}. "
            f"Review these Delivery Trips: {sorted(set(frappe.db.sql_list(f'select parent from `tab{OLD}` where name in %s', (tuple(names),))))}"
        )


def _assert_erpnext_restored():
    module, istable = frappe.db.get_value("DocType", OLD, ["module", "istable"]) or (None, None)
    if module != "Stock" or not istable:
        frappe.throw(
            f"Patch failed: {OLD} should be module 'Stock' with istable=1, got {module!r}, {istable!r}"
        )

    options = frappe.db.get_value(
        "DocField", {"parent": "Delivery Trip", "fieldname": "delivery_stops"}, "options"
    )
    if options != OLD:
        frappe.throw(f"Patch failed: Delivery Trip.delivery_stops options is {options!r}, expected {OLD!r}")

    if frappe.db.get_value("DocType", NEW, "module") != "Ledgerctrl":
        frappe.throw(f"Patch failed: {NEW} is missing or not in module Ledgerctrl")


def _customizations_referencing(doctype):
    return {
        "Custom Field": frappe.get_all(
            "Custom Field", or_filters={"dt": doctype, "options": doctype}, pluck="name"
        ),
        "Property Setter": frappe.get_all(
            "Property Setter", or_filters={"doc_type": doctype, "value": doctype}, pluck="name"
        ),
        "Client Script": frappe.get_all("Client Script", filters={"dt": doctype}, pluck="name"),
        "Server Script": frappe.get_all(
            "Server Script", filters={"reference_doctype": doctype}, pluck="name"
        ),
        "Workspace": sorted(
            set(frappe.get_all("Workspace Link", filters={"link_to": doctype}, pluck="parent"))
            | set(frappe.get_all("Workspace Shortcut", filters={"link_to": doctype}, pluck="parent"))
        ),
    }


def _warn_about_customizations(before):
    """Leave site customizations alone, but say which ones need a human.

    rename_doc repoints Custom Fields, Property Setters and other DocType
    links from OLD to NEW. From the data alone we can't tell whether each
    one was meant for ledgerctrl's stop or ERPNext's, so we only report them.
    """
    found = {k: v for k, v in before.items() if v}
    if found:
        _warn(
            f"These customizations referenced '{OLD}' before the rename. Some may now point at "
            f"'{NEW}'. Check whether each was meant for ERPNext's Delivery Trip stops: {found}"
        )


def _warn(message):
    print(f"[ledgerctrl] WARNING: {message}")
    frappe.log_error(title="Delivery Stop rename patch", message=message)
