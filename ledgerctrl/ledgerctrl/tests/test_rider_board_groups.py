"""Dispatch Board rider groups (available / assigned / on_delivery / off_duty)
and map defaults. All data is rolled back by IntegrationTestCase.
"""

import inspect
import uuid

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import nowdate

from ledgerctrl.ledgerctrl import lifecycle as lc
from ledgerctrl.ledgerctrl.api import command_center_api as cc
from ledgerctrl.ledgerctrl.doctype.rider_availability import rider_availability as ra

get_available_riders = inspect.unwrap(cc.get_available_riders)
get_summary = inspect.unwrap(cc.get_command_center_summary)
get_live = inspect.unwrap(cc.get_live_rider_locations)
get_map_defaults = inspect.unwrap(cc.get_map_defaults)

TO_STATUS = {
    lc.ASSIGNED: [lc.ASSIGNED],
    lc.ACCEPTED: [lc.ASSIGNED, lc.ACCEPTED],
    lc.OUT_FOR_DELIVERY: [lc.ASSIGNED, lc.ACCEPTED, lc.OUT_FOR_DELIVERY],
    lc.ARRIVED: [lc.ASSIGNED, lc.ACCEPTED, lc.OUT_FOR_DELIVERY, lc.ARRIVED],
    lc.FAILED: [lc.ASSIGNED, lc.ACCEPTED, lc.OUT_FOR_DELIVERY, lc.FAILED],
}


class TestRiderBoardGroups(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")
        cls.tag = uuid.uuid4().hex[:6]
        cls.n = 0
        cls.company = (
            frappe.db.get_single_value("Global Defaults", "default_company")
            or frappe.db.get_value("Company", {}, "name")
        )
        frappe.db.set_single_value("Delivery Settings", "allow_multiple_active_deliveries", 1)
        cls.customer = frappe.get_doc({
            "doctype": "Customer", "customer_name": f"Board Cust {cls.tag}",
            "customer_type": "Individual",
            "customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
            "territory": frappe.db.get_value("Territory", {"is_group": 0}, "name"),
        }).insert(ignore_permissions=True).name

    def setUp(self):
        frappe.set_user("Administrator")

    def _rider(self, availability=ra.AVAILABLE):
        type(self).n += 1
        key = f"g{self.n}"
        user = frappe.get_doc({
            "doctype": "User", "email": f"bg-{key}-{self.tag}@example.com", "first_name": f"BG {key}",
            "send_welcome_email": 0, "roles": [{"role": "Delivery Rider"}],
        }).insert(ignore_permissions=True).name
        emp = frappe.get_doc({
            "doctype": "Employee", "first_name": "BG", "last_name": f"{key}-{self.tag}",
            "company": self.company, "status": "Active",
            "gender": frappe.db.get_value("Gender", {}, "name") or "Male",
            "date_of_birth": "1995-01-01", "date_of_joining": nowdate(), "user_id": user,
        }).insert(ignore_permissions=True).name
        rider = frappe.get_doc({
            "doctype": "Rider Profile", "rider_name": f"BG Rider {key} {self.tag}",
            "employee": emp, "company": self.company, "employment_status": "Active",
        }).insert(ignore_permissions=True).name
        if availability:
            ra.RiderAvailability.set_status(rider, availability)
        return rider

    def _job(self, status, rider):
        job = frappe.get_doc({
            "doctype": "Delivery Job", "customer": self.customer, "company": self.company,
            "scheduled_date": nowdate(),
        }).insert(ignore_permissions=True)
        for step in TO_STATUS[status]:
            job.transition(step, actor_role=lc.SYSTEM,
                           rider_profile=rider if step == lc.ASSIGNED else None,
                           reason="Wrong address" if step == lc.FAILED else None)
        return job

    def _row(self, rider):
        return next(r for r in get_available_riders()["riders"] if r["rider"] == rider)

    def test_each_group(self):
        free = self._rider()
        waiting = self._rider()
        self._job(lc.ASSIGNED, waiting)
        self._job(lc.ACCEPTED, waiting)
        on_break = self._rider(ra.ON_BREAK)
        self._job(lc.ASSIGNED, on_break)
        never_set = self._rider(availability=None)

        self.assertEqual(self._row(free)["board_group"], "available")
        row = self._row(waiting)
        self.assertEqual((row["board_group"], row["assigned_count"], row["holding_jobs"]), ("assigned", 2, []))
        self.assertTrue(row["eligible"], "assignability unchanged")
        row = self._row(on_break)
        self.assertEqual((row["board_group"], row["assigned_count"]), ("off_duty", 1))
        self.assertEqual(self._row(never_set)["board_group"], "off_duty")

    def test_holding_goods_is_on_delivery_including_failed(self):
        for status in (lc.OUT_FOR_DELIVERY, lc.ARRIVED, lc.FAILED):
            rider = self._rider()
            job = self._job(status, rider)
            row = self._row(rider)
            self.assertEqual(row["board_group"], "on_delivery", status)
            self.assertEqual(row["holding_jobs"], [{"name": job.name, "status": status,
                                                   "return_status": None, "returning_qty": None}])
            self.assertEqual(row["active_job_count"], 1, "Failed jobs are counted")
            self.assertFalse(row["availability_mismatch"])

    def test_returned_goes_back_to_available_or_assigned(self):
        rider = self._rider()
        failed = self._job(lc.FAILED, rider)
        self._job(lc.ASSIGNED, rider)
        self.assertEqual(self._row(rider)["board_group"], "on_delivery")
        failed.transition(lc.RETURNED, actor_role=lc.SYSTEM)
        row = self._row(rider)
        self.assertEqual(ra.RiderAvailability.get_current_status(rider)["status"], ra.AVAILABLE)
        self.assertEqual((row["board_group"], row["assigned_count"]), ("assigned", 1))

        alone = self._rider()
        job = self._job(lc.ARRIVED, alone)
        job.transition(lc.DELIVERED, actor_role=lc.SYSTEM, _via_pod=True)
        self.assertEqual(self._row(alone)["board_group"], "available")

    def test_busy_without_goods_is_flagged(self):
        rider = self._rider(ra.BUSY)
        row = self._row(rider)
        self.assertEqual(row["board_group"], "available")
        self.assertTrue(row["availability_mismatch"])

    def test_dashboard_counts_and_live_map_follow_groups(self):
        before = get_summary()["kpis"]
        free = self._rider()
        assigned = self._rider()
        self._job(lc.ASSIGNED, assigned)
        on_road = self._rider()
        self._job(lc.FAILED, on_road)
        off = self._rider(ra.OFFLINE)
        after = get_summary()["kpis"]
        for key in ("available_riders", "assigned_riders", "on_delivery_riders", "off_duty_riders"):
            self.assertEqual(after[key] - before[key], 1, key)

        live = {r["rider"]: r for r in get_live()["riders"]}
        self.assertEqual(live[free]["status"], "Available")
        self.assertEqual(live[assigned]["status"], "Assigned")
        self.assertEqual(live[on_road]["status"], "On Delivery")
        self.assertEqual(live[on_road]["current_job_status"], lc.FAILED)
        self.assertEqual(live[off]["status"], "Offline")

    def test_valid_coordinates(self):
        self.assertTrue(cc._valid_latlng(-1.2921, 36.8219))
        for lat, lng in ((0, 0), (0.0, 0.0), (None, 36.8), (91, 0), (0, 181), ("x", 1)):
            self.assertFalse(cc._valid_latlng(lat, lng), (lat, lng))

    def test_map_defaults(self):
        frappe.db.set_single_value("Delivery Settings", {"store_latitude": 0, "store_longitude": 0})
        res = get_map_defaults()
        self.assertIsNone(res["store"], "0,0 is not a store location")
        self.assertEqual(res["fallback"], {"lat": -1.2921, "lng": 36.8219, "zoom": 12})
        frappe.db.set_single_value("Delivery Settings", {"store_latitude": -1.26, "store_longitude": 36.80})
        self.assertEqual(get_map_defaults()["store"], {"lat": -1.26, "lng": 36.80})
