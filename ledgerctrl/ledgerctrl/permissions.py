"""Desk record access for ledgerctrl DocTypes (Feature M).

What each role may do per DocType is in the DocType permissions (see
SCOPE.md "Roles and access"). These hooks add the rules DocPerms can't:

- Drivers never see ledgerctrl records in the desk. They use the rider app
  (JWT), whose endpoints check ownership themselves. This also closes the
  ERPNext Employee / Company user-permission quirk that let riders read jobs
  with no driver.
"""

import frappe

from ledgerctrl.ledgerctrl import roles


def _in_rider_api():
    """The request came through a JWT endpoint (the rider app or the Command
    Center): those check access themselves."""
    return bool(getattr(frappe.local, "jwt_user_data", None))


def query_conditions(user=None, doctype=None):
    """permission_query_conditions for DOCTYPES."""
    user = user or frappe.session.user
    if roles.is_driver_only(user) and not _in_rider_api():
        return "1=0"
    return ""


def has_permission(doc, ptype=None, user=None, debug=False):
    """has_permission for DOCTYPES: False denies, True defers to DocPerms."""
    user = user or frappe.session.user
    if roles.is_driver_only(user) and not _in_rider_api():
        return False
    return True
