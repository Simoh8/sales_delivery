"""Company-level data access (Feature M, PRD acceptance item 12).

A user with User Permissions on Company sees and acts only on those
companies' jobs, runs, riders, vehicles and equipment, in the desk
(permissions.py) and in every Command Center endpoint. A user without any
(System Manager, single-company sites) sees everything; Administrator always
does. Riders only ever see their own data through the rider API.

DocTypes without a company field take it from their parent, through a
linked-field filter (e.g. "delivery_job.company"), so nothing is copied.
"""

import frappe
from frappe import _

# DocType -> the field (or linked field) holding its company.
COMPANY_FIELD = {
    "Delivery Job": "company",
    "Delivery Batch": "company",
    "Rider Profile": "company",
    "Delivery Asset": "company",
    "Vehicle": "company",
    "Delivery Company Settings": "company",
    "Company": "name",
    "Delivery Event": "delivery_job.company",
    "Proof of Delivery": "delivery_job.company",
    "Delivery Attempt": "delivery_job.company",
    "Assignment History": "delivery_job.company",
    "GPS Log": "delivery_job.company",
    "Delivery OTP": "delivery_job.company",
    "Asset Handover": "asset.company",
    "Rider Availability": "rider.company",
    "Rider Shift": "rider.company",
}
# For SQL: DocType -> (link field, parent DocType) when the company is on the parent.
PARENT = {
    dt: (f.split(".")[0], {"delivery_job": "Delivery Job", "asset": "Delivery Asset", "rider": "Rider Profile"}[f.split(".")[0]])
    for dt, f in COMPANY_FIELD.items() if "." in f
}


class CompanyAccessError(frappe.PermissionError):
    pass


class CrossCompanyError(frappe.ValidationError):
    pass


def allowed_companies(user=None):
    """None (every company) or the sorted list of companies the user may see."""
    user = user or frappe.session.user
    if user == "Administrator":
        return None
    rows = frappe.get_all("User Permission", filters={"user": user, "allow": "Company"}, pluck="for_value")
    return sorted(set(rows)) or None


def is_restricted(user=None):
    return allowed_companies(user) is not None


def scope(company=None, user=None):
    """Companies a query should cover: [company] when one is asked for (it must
    be allowed), else the allowed list, or None for "no restriction"."""
    allowed = allowed_companies(user)
    if company:
        if allowed is not None and company not in allowed:
            frappe.local.response.http_status_code = 403
            frappe.throw(_("You don't have access to company {0}").format(company), CompanyAccessError)
        return [company]
    return allowed


def can_access(company, user=None):
    allowed = allowed_companies(user)
    return allowed is None or (company in allowed)


def company_of(doctype, name):
    field = COMPANY_FIELD.get(doctype)
    if not field or not name:
        return None
    if "." in field:
        link, parent = PARENT[doctype]
        return frappe.db.get_value(parent, frappe.db.get_value(doctype, name, link), "company")
    return frappe.db.get_value(doctype, name, field)


def check_record(doctype, name, user=None):
    """404 (not 403, so other companies' records stay invisible) when the
    record belongs to a company the user can't see."""
    if allowed_companies(user) is None:
        return
    if not can_access(company_of(doctype, name), user):
        frappe.local.response.http_status_code = 404
        frappe.throw(_("{0} {1} not found").format(_(doctype), name), frappe.DoesNotExistError)


def add_filter(filters, doctype, companies):
    """Add the company condition to frappe.get_all filters (dict or list).
    Returns the filters (a new list when `filters` was a list)."""
    if companies is None:
        return filters
    field = COMPANY_FIELD[doctype]
    if isinstance(filters, list):
        return [*filters, [field, "in", companies]]
    filters = dict(filters or {})
    if field in filters and not isinstance(filters[field], (list, tuple)):
        if filters[field] not in companies:
            filters[field] = ["in", []]
        return filters
    filters[field] = ["in", companies]
    return filters


def sql_condition(doctype, alias, companies):
    """SQL for `alias` (a row of `doctype`): "" when unrestricted."""
    if companies is None:
        return ""
    if not companies:
        return "1=0"
    values = ", ".join(frappe.db.escape(c) for c in companies)
    field = COMPANY_FIELD[doctype]
    if "." in field:
        link, parent = PARENT[doctype]
        return f"{alias}.`{link}` IN (SELECT p.name FROM `tab{parent}` p WHERE p.company IN ({values}))"
    return f"{alias}.`{field}` IN ({values})"


def check_same_company(what, company, against, against_label):
    """Cross-company refusal: e.g. a company-B rider on a company-A job."""
    if company and against and company != against:
        frappe.throw(
            _("{0} belongs to {1}, but {2} belongs to {3}").format(what, company, against_label, against),
            CrossCompanyError,
        )
