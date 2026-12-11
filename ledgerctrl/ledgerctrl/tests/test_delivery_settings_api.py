"""Editable Delivery Settings (Command Center Settings page):
command_center_api.get_delivery_settings / update_delivery_settings and the
DeliverySettings.validate rules. Rolled back by IntegrationTestCase.
"""

import inspect
import json
import uuid
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from ledgerctrl.ledgerctrl.api import command_center_api as cc

get_settings = inspect.unwrap(cc.get_delivery_settings)
update = inspect.unwrap(cc.update_delivery_settings)


class TestDeliverySettingsApi(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")
        cls.tag = uuid.uuid4().hex[:6]
        group = frappe.db.get_value("Item Group", {"is_group": 0}, "name")

        def item(code, stock):
            frappe.get_doc({"doctype": "Item", "item_code": code, "item_name": code, "item_group": group,
                            "stock_uom": "Nos", "is_stock_item": stock}).insert(ignore_permissions=True)
            return code

        cls.service_item = item(f"Set Delivery {cls.tag}", 0)
        cls.stock_item = item(f"Set Stock {cls.tag}", 1)
        cls.users = {role: cls._user(key, role) for key, role in (
            ("manager", "Delivery Manager"), ("dispatcher", "Delivery Dispatcher"),
            ("analyst", "Delivery Analyst"), ("rider", "Delivery Rider"))}

    @classmethod
    def _user(cls, key, role):
        return frappe.get_doc({
            "doctype": "User", "email": f"set-{key}-{cls.tag}@example.com", "first_name": f"Set {key}",
            "send_welcome_email": 0, "roles": [{"role": role}],
        }).insert(ignore_permissions=True).name

    def setUp(self):
        frappe.set_user("Administrator")
        self._commit = patch.object(frappe.db, "commit", lambda *a, **k: None)
        self._commit.start()
        frappe.db.set_single_value("Delivery Settings", {
            "require_otp": 0, "default_delivery_fee": 100, "delivery_charge_item": None,
            "store_latitude": 0, "store_longitude": 0, "sla_breach_alert_hours": 60,
        })

    def tearDown(self):
        self._commit.stop()
        frappe.set_user("Administrator")
        super().tearDown()

    def _value(self, field):
        return frappe.db.get_single_value("Delivery Settings", field)

    def test_manager_updates_allowed_fields(self):
        frappe.set_user(self.users["Delivery Manager"])
        res = update(json.dumps({
            "require_otp": True, "deliver_to_customer_by_default": "1", "allow_multiple_active_deliveries": 0,
            "delivery_charge_item": self.service_item, "default_delivery_fee": "250",
            "store_latitude": "-1.2864", "store_longitude": 36.8172,
        }))
        v = res["values"]
        self.assertEqual((v["require_otp"], v["deliver_to_customer_by_default"], v["allow_multiple_active_deliveries"]),
                         (1, 1, 0))
        self.assertEqual((v["delivery_charge_item"], v["default_delivery_fee"]), (self.service_item, 250.0))
        self.assertEqual((v["store_latitude"], v["store_longitude"]), (-1.2864, 36.8172))
        self.assertEqual(self._value("default_delivery_fee"), 250)
        self.assertEqual(res["modified_by"], self.users["Delivery Manager"])
        self.assertTrue(res["can_edit"])

        # Clearing the store location stores 0, 0 and reads back as not set.
        v = update({"store_latitude": None, "store_longitude": ""})["values"]
        self.assertEqual((v["store_latitude"], v["store_longitude"]), (None, None))
        self.assertEqual(self._value("store_latitude"), 0)

    def test_other_roles_are_refused(self):
        for role in ("Delivery Dispatcher", "Delivery Analyst", "Delivery Rider"):
            frappe.set_user(self.users[role])
            with self.assertRaises(frappe.PermissionError, msg=role):
                update({"require_otp": 1})
        self.assertEqual(self._value("require_otp"), 0)
        frappe.set_user(self.users["Delivery Dispatcher"])
        self.assertFalse(get_settings()["can_edit"])

    def test_unknown_or_frozen_fields_refuse_the_whole_save(self):
        frappe.set_user(self.users["Delivery Manager"])
        for extra in ({"sla_breach_alert_hours": 5}, {"made_up_field": 1}):
            with self.assertRaises(frappe.ValidationError) as ctx:
                update({"require_otp": 1, **extra})
            self.assertIn(next(iter(extra)), str(ctx.exception))
        self.assertEqual(self._value("require_otp"), 0)
        self.assertEqual(self._value("sla_breach_alert_hours"), 60)

    def test_validation_errors(self):
        frappe.set_user(self.users["Delivery Manager"])
        bad = [
            {"store_latitude": 95, "store_longitude": 36.8},
            {"store_latitude": -1.28, "store_longitude": 200},
            {"store_latitude": -1.28},                       # longitude missing
            {"store_latitude": 0, "store_longitude": 0},
            {"store_latitude": "north", "store_longitude": 36.8},
            {"delivery_charge_item": self.stock_item},
            {"delivery_charge_item": f"No Such Item {self.tag}"},
            {"default_delivery_fee": -5},
            {"require_otp": "maybe"},
        ]
        for values in bad:
            with self.assertRaises(frappe.ValidationError, msg=values):
                update(values)
        self.assertEqual(self._value("default_delivery_fee"), 100)
        self.assertFalse(self._value("delivery_charge_item"))

    def test_desk_saves_are_validated_too(self):
        doc = frappe.get_doc("Delivery Settings")
        doc.store_latitude, doc.store_longitude = 120, 10
        with self.assertRaises(frappe.ValidationError):
            doc.save()
        doc.reload()
        doc.delivery_charge_item = self.stock_item
        with self.assertRaises(frappe.ValidationError):
            doc.save()

    def test_read_payload(self):
        frappe.set_user(self.users["Delivery Analyst"])
        res = get_settings()
        self.assertEqual(set(res["values"]), set(cc.DELIVERY_SETTINGS_FIELDS))
        self.assertNotIn("sla_breach_alert_hours", res["values"])
        self.assertIsNone(res["values"]["store_latitude"])  # 0, 0 = not set
        self.assertIn(self.service_item, [i.name for i in res["charge_item_options"]])
        self.assertNotIn(self.stock_item, [i.name for i in res["charge_item_options"]])
        self.assertFalse(res["can_edit"])
        self.assertTrue(res["modified"])
