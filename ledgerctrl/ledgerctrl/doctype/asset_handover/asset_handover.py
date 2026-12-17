# Copyright (c) 2026, simon muturi
# License: mit

import frappe
from frappe import _
from frappe.model.document import Document


class AssetHandover(Document):
	"""Append-only: rows are written by ledgerctrl.assets and never edited."""

	def validate(self):
		if not self.is_new():
			frappe.throw(_("Asset handover history can't be changed"))

	def on_trash(self):
		frappe.throw(_("Asset handover history can't be deleted"))
