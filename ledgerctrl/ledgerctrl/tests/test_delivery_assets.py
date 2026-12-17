"""Delivery equipment (Feature H): Delivery Asset actions through
assets.change_asset, the append-only Asset Handover history, the rules, the
roles, and the rider app's equipment. Rolled back by IntegrationTestCase.
"""

import inspect
import uuid
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import nowdate

from ledgerctrl.ledgerctrl import assets
from ledgerctrl.ledgerctrl import lifecycle as lc
from ledgerctrl.ledgerctrl.api import assets_api, command_center_api as cc, rider_api, runs_api
from ledgerctrl.ledgerctrl.doctype.rider_availability.rider_availability import RiderAvailability

create_asset = inspect.unwrap(assets_api.create_asset)
update_asset = inspect.unwrap(assets_api.update_asset)
act = inspect.unwrap(assets_api.asset_action)
get_asset = inspect.unwrap(assets_api.get_asset)
get_my_equipment = inspect.unwrap(rider_api.get_my_equipment)
get_my_profile = inspect.unwrap(rider_api.get_my_profile)
save_run = inspect.unwrap(runs_api.save_run)
dispatch_run = inspect.unwrap(runs_api.dispatch_run)
get_run = inspect.unwrap(runs_api.get_run)
rider_snapshot = inspect.unwrap(cc.get_rider_snapshot)
vehicle_snapshot = inspect.unwrap(cc.get_vehicle_snapshot)


class TestDeliveryAssets(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")
        cls.tag = uuid.uuid4().hex[:6]
        cls.company = (
            frappe.db.get_single_value("Global Defaults", "default_company")
            or frappe.db.get_value("Company", {}, "name")
        )
        frappe.db.set_single_value("Delivery Settings", {"allow_multiple_active_deliveries": 1, "require_otp": 0})
        cls.manager = cls._user("manager", "Logistics Manager")
        cls.dispatcher = cls._user("disp", "Dispatcher")
        cls.analyst = cls._user("analyst", "Delivery Analyst")
        cls.user_a, cls.rider_a = cls._rider("a")
        cls.user_b, cls.rider_b = cls._rider("b")
        cls.van = cls._vehicle()
        cls.bike = cls._vehicle()
        cls.customer = frappe.get_doc({
            "doctype": "Customer", "customer_name": f"Asset Cust {cls.tag}", "customer_type": "Individual",
            "customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
            "territory": frappe.db.get_value("Territory", {"is_group": 0}, "name"),
        }).insert(ignore_permissions=True).name

    @classmethod
    def _user(cls, key, role):
        return frappe.get_doc({
            "doctype": "User", "email": f"asset-{key}-{cls.tag}@example.com", "first_name": f"Asset {key}",
            "send_welcome_email": 0, "roles": [{"role": role}],
        }).insert(ignore_permissions=True).name

    @classmethod
    def _rider(cls, key):
        user = cls._user(f"rider-{key}", "Driver")
        emp = frappe.get_doc({
            "doctype": "Employee", "first_name": "Asset", "last_name": f"{key}-{cls.tag}", "company": cls.company,
            "status": "Active", "gender": frappe.db.get_value("Gender", {}, "name") or "Male",
            "date_of_birth": "1995-01-01", "date_of_joining": nowdate(), "user_id": user,
        }).insert(ignore_permissions=True).name
        rider = frappe.get_doc({
            "doctype": "Rider Profile", "rider_name": f"Asset Rider {key} {cls.tag}", "employee": emp,
            "company": cls.company, "employment_status": "Active",
        }).insert(ignore_permissions=True).name
        return user, rider

    @classmethod
    def _vehicle(cls):
        return frappe.get_doc({
            "doctype": "Vehicle", "company": frappe.db.get_single_value("Global Defaults", "default_company") or frappe.db.get_value("Company", {}, "name"), "license_plate": "AST" + uuid.uuid4().hex[:6].upper(), "make": "Test",
            "model": "Van", "last_odometer": 0, "custom_capacity_kg": 500,
        }).insert(ignore_permissions=True).name

    def setUp(self):
        frappe.set_user("Administrator")
        self._commit = patch.object(frappe.db, "commit", lambda *a, **k: None)
        self._commit.start()

    def tearDown(self):
        self._commit.stop()
        frappe.set_user("Administrator")
        super().tearDown()

    def _asset(self, asset_type="Hand trolley"):
        frappe.set_user(self.manager)
        code = f"EQ-{uuid.uuid4().hex[:6].upper()}"
        res = create_asset({"asset_code": code, "asset_name": f"{asset_type} {code}", "asset_type": asset_type,
                            "serial_number": "SN-1"})
        return res["asset"]["name"]

    def _state(self, asset):
        return frappe.db.get_value("Delivery Asset", asset, ["status", "condition", "assigned_rider", "assigned_vehicle"])

    def _history(self, asset):
        return frappe.get_all("Asset Handover", filters={"asset": asset}, pluck="action", order_by="timestamp asc, creation asc")

    def test_full_lifecycle_and_history(self):
        a = self._asset()
        self.assertEqual(self._state(a), ("Available", "Good", None, None))
        frappe.set_user(self.dispatcher)
        act(a, "Assign", rider=self.rider_a)
        self.assertEqual(self._state(a), ("Assigned", "Good", self.rider_a, None))
        act(a, "Transfer", rider=self.rider_b, vehicle=self.van, reason="Shift change")
        self.assertEqual(self._state(a), ("Assigned", "Good", self.rider_b, self.van))
        act(a, "Report damage", reason="Wheel broken")
        self.assertEqual(self._state(a), ("Assigned", "Damaged", self.rider_b, self.van))
        act(a, "Return", condition="Damaged")
        self.assertEqual(self._state(a), ("Available", "Damaged", None, None))
        frappe.set_user(self.manager)
        act(a, "Send for repair", reason="Workshop")
        self.assertEqual(self._state(a), ("Available", "Under repair", None, None))
        act(a, "Repair complete")
        self.assertEqual(self._state(a), ("Available", "Good", None, None))
        frappe.set_user(self.dispatcher)
        act(a, "Assign", vehicle=self.bike)
        act(a, "Report missing", reason="Not on the bike after the run")
        self.assertEqual(self._state(a), ("Lost", "Good", None, None))
        act(a, "Return")  # found
        frappe.set_user(self.manager)
        act(a, "Retire", reason="Worn out")
        self.assertEqual(self._state(a), ("Retired", "Good", None, None))

        self.assertEqual(self._history(a), ["Register", "Assign", "Transfer", "Report damage", "Return",
                                            "Send for repair", "Repair complete", "Assign", "Report missing",
                                            "Return", "Retire"])
        hist = get_asset(a)["asset"]["history"]  # newest first
        transfer = next(h for h in hist if h["action"] == "Transfer")
        self.assertEqual((transfer["from_rider"], transfer["to_rider"], transfer["from_vehicle"], transfer["to_vehicle"]),
                         (self.rider_a, self.rider_b, None, self.van))
        self.assertEqual(transfer["handed_over_by"], self.dispatcher)
        found = next(h for h in hist if h["action"] == "Return" and h["reason"])
        self.assertEqual(found["reason"], "Found")
        self.assertEqual(get_asset(a)["asset"]["actions"], [])  # retired: nothing left

    def test_rules(self):
        a = self._asset()
        frappe.set_user(self.dispatcher)
        act(a, "Report missing", reason="Gone")
        with self.assertRaises(frappe.ValidationError):
            act(a, "Assign", rider=self.rider_a)  # Lost
        act(a, "Return")
        frappe.set_user(self.manager)
        act(a, "Retire", reason="Old")
        frappe.set_user(self.dispatcher)
        with self.assertRaises(frappe.ValidationError):
            act(a, "Assign", rider=self.rider_a)  # Retired

        b = self._asset()
        frappe.set_user(self.dispatcher)
        act(b, "Report damage", reason="Cracked")
        res = act(b, "Assign", rider=self.rider_a)
        self.assertTrue(res["needs_confirmation"])
        self.assertEqual(self._state(b)[0], "Available")
        act(b, "Assign", rider=self.rider_a, confirm=1)
        self.assertEqual(self._state(b)[:3], ("Assigned", "Damaged", self.rider_a))
        with self.assertRaises(frappe.ValidationError):
            act(b, "Assign", rider=self.rider_b)  # already assigned: use Transfer
        with self.assertRaises(frappe.ValidationError):
            act(b, "Report missing")  # reason required

        c = self._asset()
        frappe.set_user(self.manager)
        act(c, "Report damage", reason="x")
        act(c, "Send for repair", reason="Workshop")
        frappe.set_user(self.dispatcher)
        with self.assertRaises(frappe.ValidationError):
            act(c, "Assign", rider=self.rider_a)  # under repair
        with self.assertRaises(frappe.ValidationError):
            act(c, "Assign")  # no holder

    def test_direct_edits_and_history_changes_are_refused(self):
        a = self._asset()
        frappe.set_user("Administrator")
        doc = frappe.get_doc("Delivery Asset", a)
        doc.status = "Assigned"
        doc.assigned_rider = self.rider_a
        with self.assertRaises(frappe.ValidationError):
            doc.save()
        row = frappe.get_doc("Asset Handover", {"asset": a})
        row.reason = "edited"
        with self.assertRaises(frappe.ValidationError):
            row.save()
        with self.assertRaises(frappe.ValidationError):
            row.delete()
        frappe.set_user(self.manager)
        update_asset(a, {"asset_name": "Renamed", "serial_number": "SN-2"})
        self.assertEqual(frappe.db.get_value("Delivery Asset", a, "asset_name"), "Renamed")
        with self.assertRaises(frappe.ValidationError):
            update_asset(a, {"status": "Retired"})
        with self.assertRaises(frappe.DuplicateEntryError):
            create_asset({"asset_code": a, "asset_name": "Dup", "asset_type": "Other"})

    def test_roles(self):
        a = self._asset()
        for user in (self.dispatcher, self.analyst):
            frappe.set_user(user)
            with self.assertRaises(frappe.PermissionError):
                create_asset({"asset_code": f"X-{uuid.uuid4().hex[:4]}", "asset_name": "x", "asset_type": "Other"})
        frappe.set_user(self.analyst)
        with self.assertRaises(frappe.PermissionError):
            act(a, "Assign", rider=self.rider_a)
        self.assertEqual(get_asset(a)["asset"]["actions"], [])  # read-only
        frappe.set_user(self.dispatcher)
        act(a, "Report damage", reason="Dent")
        for action in ("Send for repair", "Repair complete", "Retire"):
            with self.assertRaises(frappe.PermissionError, msg=action):
                act(a, action, reason="x")
        self.assertNotIn("Retire", get_asset(a)["asset"]["actions"])
        frappe.set_user(self.manager)
        self.assertIn("Retire", get_asset(a)["asset"]["actions"])
        self.assertFalse(frappe.has_permission("Delivery Asset", "read", user=self.user_a))

    def test_equipment_on_snapshots_runs_and_rider_app(self):
        own, on_van, on_bike = self._asset("Delivery scanner"), self._asset("Hand trolley"), self._asset("Cooler box / insulated bag")
        frappe.set_user(self.dispatcher)
        act(own, "Assign", rider=self.rider_a)
        act(on_van, "Assign", vehicle=self.van)
        act(on_bike, "Assign", vehicle=self.bike)
        frappe.db.set_value("Rider Profile", self.rider_a, "default_vehicle", self.bike)

        frappe.set_user(self.dispatcher)
        self.assertEqual([e.name for e in rider_snapshot(self.rider_a)["fleet"]["equipment"]], [own])
        self.assertEqual([e.name for e in vehicle_snapshot(self.van)["fleet"]["equipment"]], [on_van])

        # Before the run: own + the default vehicle's.
        frappe.set_user(self.user_a)
        mine = {e["asset"]: e for e in get_my_equipment()["data"]}
        self.assertEqual(set(mine), {own, on_bike})
        self.assertEqual((mine[own]["held_via"], mine[on_bike]["held_via"], mine[on_bike]["vehicle"]),
                         ("rider", "vehicle", self.bike))
        self.assertTrue(mine[own]["assigned_since"])

        # On a dispatched run with the van: the van's equipment too.
        frappe.set_user("Administrator")
        RiderAvailability.set_status(self.rider_a, "Available")
        job = frappe.get_doc({"doctype": "Delivery Job", "customer": self.customer, "company": self.company,
                              "scheduled_date": nowdate(), "address_display": "1 Asset St"}).insert(ignore_permissions=True)
        frappe.set_user(self.dispatcher)
        run = save_run(jobs=[job.name], rider=self.rider_a, vehicle=self.van)["run"]["name"]
        dispatch_run(run, confirm=1)
        equipment = get_run(run)["run"]["equipment"]
        self.assertEqual(([e.name for e in equipment["rider"]], [e.name for e in equipment["vehicle"]]), ([own], [on_van]))
        frappe.set_user(self.user_a)
        self.assertEqual({e["asset"] for e in get_my_equipment()["data"]}, {own, on_bike, on_van})
        self.assertEqual({e["asset"] for e in get_my_profile()["data"]["assigned_equipment"]}, {own, on_bike, on_van})

        frappe.set_user(self.user_b)
        self.assertEqual(get_my_equipment()["data"], [])
