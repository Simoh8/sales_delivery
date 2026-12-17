"""Desk record access for ledgerctrl DocTypes (Feature M).

What each role may do per DocType is in the DocType permissions (see
SCOPE.md "Roles and access"). These hooks add the rules DocPerms can't:

- Drivers never see ledgerctrl records in the desk. They use the rider app
  (JWT), whose endpoints check ownership themselves. This also closes the
  ERPNext Employee / Company user-permission quirk that let riders read jobs
  with no driver.
- Company-level access (companies.py): a user with User Permissions on
  Company sees only those companies' records, including DocTypes that take
  their company from a parent (Delivery Event -> Delivery Job, ...).
"""

import frappe

from ledgerctrl.ledgerctrl import companies, roles


def _in_rider_api():
    """The request came through a JWT endpoint (the rider app or the Command
    Center): those check access themselves."""
    return bool(getattr(frappe.local, "jwt_user_data", None))


def query_conditions(user=None, doctype=None):
    """permission_query_conditions for DOCTYPES."""
    user = user or frappe.session.user
    if roles.is_driver_only(user) and not _in_rider_api():
        return "1=0"
    if doctype in companies.COMPANY_FIELD:
        return companies.sql_condition(doctype, f"`tab{doctype}`", companies.allowed_companies(user))
    return ""


def has_permission(doc, ptype=None, user=None, debug=False):
    """has_permission for DOCTYPES: False denies, True defers to DocPerms."""
    user = user or frappe.session.user
    if roles.is_driver_only(user) and not _in_rider_api():
        return False
    if _in_rider_api() and roles.is_driver_only(user):
        return True
    allowed = companies.allowed_companies(user)
    if allowed is None or doc is None or isinstance(doc, str) or doc.doctype not in companies.COMPANY_FIELD:
        return True
    field = companies.COMPANY_FIELD[doc.doctype]
    if "." in field:
        link, parent = companies.PARENT[doc.doctype]
        company = frappe.db.get_value(parent, doc.get(link), "company") if doc.get(link) else None
    else:
        company = doc.get(field)
    # A new record without a company yet is checked again once it has one.
    return not company or company in allowed
