# Copyright (c) 2026, simon muturi
# License: mit

import frappe
from frappe import _
from frappe.model.document import Document

# Changed only through ledgerctrl.assets.change_asset (which writes the history).
GUARDED_FIELDS = ("status", "condition", "assigned_rider", "assigned_vehicle")


class DeliveryAsset(Document):
	def validate(self):
		if self.flags.via_handover:
			return
		if self.is_new():
			self.status, self.condition = "Available", "Good"
			self.assigned_rider = self.assigned_vehicle = None
			return
		before = self.get_doc_before_save()
		if before and any(before.get(f) != self.get(f) for f in GUARDED_FIELDS):
			frappe.throw(
				_("Use the equipment actions (Assign, Return, Transfer, ...) to change status, condition or holder"),
				frappe.ValidationError,
			)

	def after_insert(self):
		from ledgerctrl.ledgerctrl import assets

		assets.record_handover(self, assets.REGISTER, before={}, reason=_("Registered"))

	def on_trash(self):
		if frappe.db.exists("Asset Handover", {"asset": self.name, "action": ["!=", "Register"]}):
			frappe.throw(_("{0} has a handover history; retire it instead of deleting it").format(self.name))
		frappe.db.delete("Asset Handover", {"asset": self.name})
