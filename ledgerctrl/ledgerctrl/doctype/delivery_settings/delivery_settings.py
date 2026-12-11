# Copyright (c) 2026, simon muturi
# License: mit

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt


class DeliverySettings(Document):
	"""Checked on every save (desk or command_center_api.update_delivery_settings)."""

	def validate(self):
		self.validate_delivery_fee()
		self.validate_store_location()

	def validate_delivery_fee(self):
		if flt(self.default_delivery_fee) < 0:
			frappe.throw(_("The default delivery fee can't be negative"))
		if not self.delivery_charge_item:
			return
		item = frappe.db.get_value("Item", self.delivery_charge_item, ["is_stock_item", "disabled"], as_dict=True)
		if not item:
			frappe.throw(_("Delivery charge item {0} not found").format(self.delivery_charge_item))
		if item.is_stock_item:
			frappe.throw(
				_("The delivery charge item must be a non-stock item ({0} is a stock item)").format(
					self.delivery_charge_item
				)
			)
		if item.disabled:
			frappe.throw(_("Delivery charge item {0} is disabled").format(self.delivery_charge_item))

	def validate_store_location(self):
		# 0, 0 means "no store location" (the columns can't be empty).
		lat, lng = flt(self.store_latitude), flt(self.store_longitude)
		if lat == 0 and lng == 0:
			return
		if not -90 <= lat <= 90:
			frappe.throw(_("Store latitude must be between -90 and 90"))
		if not -180 <= lng <= 180:
			frappe.throw(_("Store longitude must be between -180 and 180"))
