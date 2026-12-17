"""Per-company delivery settings (PRD module 2, Feature M): active switch,
default warehouse, delivery contact and phone. Logo and currency come from
ERPNext's Company. A company with no record counts as active."""

import frappe
from frappe import _
from frappe.model.document import Document


class DeliveryCompanySettings(Document):
    def validate(self):
        if self.default_warehouse:
            wh_company = frappe.db.get_value("Warehouse", self.default_warehouse, "company")
            if wh_company and wh_company != self.company:
                frappe.throw(_("Warehouse {0} belongs to {1}, not {2}").format(
                    self.default_warehouse, wh_company, self.company))
        self.delivery_phone = (self.delivery_phone or "").strip() or None
        self.delivery_contact_name = (self.delivery_contact_name or "").strip() or None
