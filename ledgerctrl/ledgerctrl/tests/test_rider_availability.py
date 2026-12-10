"""Rider availability vs location freshness.

Availability is what the rider or a dispatcher set (Busy comes from the
lifecycle). How old the last location is never changes availability or who
can be assigned. All data is rolled back by IntegrationTestCase.
"""

import inspect
import uuid
from datetime import timedelta
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import now_datetime, nowdate

from ledgerctrl.ledgerctrl import lifecycle as lc
from ledgerctrl.ledgerctrl.api import rider_api, command_center_api as cc
from ledgerctrl.ledgerctrl.doctype.rider_availability import rider_availability as ra

# Raw logic plus the rider-app error mapping (no JWT layer).
set_availability = rider_api.rider_endpoint(inspect.unwrap(rider_api.set_availability))
get_availability = rider_api.rider_endpoint(inspect.unwrap(rider_api.get_availability))
update_location = inspect.unwrap(rider_api.update_location)
set_rider_availability = inspect.unwrap(cc.set_rider_availability)
assign_delivery = inspect.unwrap(cc.assign_delivery)
get_available_riders = inspect.unwrap(cc.get_available_riders)

TO_STATUS = {
    lc.OUT_FOR_DELIVERY: [lc.ASSIGNED, lc.ACCEPTED, lc.OUT_FOR_DELIVERY],
    lc.ARRIVED: [lc.ASSIGNED, lc.ACCEPTED, lc.OUT_FOR_DELIVERY, lc.ARRIVED],
    lc.FAILED: [lc.ASSIGNED, lc.ACCEPTED, lc.OUT_FOR_DELIVERY, lc.FAILED],
    lc.ASSIGNED: [lc.ASSIGNED],
}


class TestRiderAvailability(IntegrationTestCase):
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
        cls.dispatcher = cls._make_user("dispatcher", "Delivery Dispatcher")
        cls.analyst = cls._make_user("analyst", "Delivery Analyst")
        cls.customer = frappe.get_doc({
            "doctype": "Customer", "customer_name": f"Avail Cust {cls.tag}",
            "customer_type": "Individual",
            "customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
            "territory": frappe.db.get_value("Territory", {"is_group": 0}, "name"),
        }).insert(ignore_permissions=True).name

    def setUp(self):
        frappe.set_user("Administrator")
        # Endpoints commit; keep everything inside the test transaction.
        self._commit = patch.object(frappe.db, "commit", lambda *a, **k: None)
        self._commit.start()

    def tearDown(self):
        self._commit.stop()
        frappe.set_user("Administrator")
        frappe.local.response.http_status_code = 200
        super().tearDown()

    # --- fixtures ------------------------------------------------------

    @classmethod
    def _make_user(cls, key, role):
        return frappe.get_doc({
            "doctype": "User", "email": f"av-{key}-{cls.tag}@example.com",
            "first_name": f"AV {key}", "send_welcome_email": 0, "roles": [{"role": role}],
        }).insert(ignore_permissions=True).name

    def _rider(self):
        """A fresh rider (user, rider profile) with no availability record."""
        frappe.set_user("Administrator")
        type(self).n += 1
        key = f"r{self.n}"
        user = self._make_user(key, "Delivery Rider")
        emp = frappe.get_doc({
            "doctype": "Employee", "first_name": "AV", "last_name": f"{key}-{self.tag}",
            "company": self.company, "status": "Active",
            "gender": frappe.db.get_value("Gender", {}, "name") or "Male",
            "date_of_birth": "1995-01-01", "date_of_joining": nowdate(), "user_id": user,
        }).insert(ignore_permissions=True).name
        rider = frappe.get_doc({
            "doctype": "Rider Profile", "rider_name": f"AV Rider {key} {self.tag}",
            "employee": emp, "company": self.company, "employment_status": "Active",
        }).insert(ignore_permissions=True).name
        return user, rider

    def _job(self, status=None, rider=None):
        frappe.set_user("Administrator")
        job = frappe.get_doc({
            "doctype": "Delivery Job", "customer": self.customer, "company": self.company,
            "scheduled_date": nowdate(),
        }).insert(ignore_permissions=True)
        for step in TO_STATUS.get(status, []):
            job.transition(step, actor_role=lc.SYSTEM,
                           rider_profile=rider if step == lc.ASSIGNED else None,
                           reason="Wrong address" if step == lc.FAILED else None)
        return job

    def _status(self, rider):
        return ra.RiderAvailability.get_current_status(rider)["status"]

    # --- rider: set_availability ----------------------------------------

    def test_rider_sets_own_availability(self):
        user, rider = self._rider()
        frappe.set_user(user)
        self.assertEqual(get_availability()["data"]["status"], ra.OFFLINE, "no record = off duty")
        for status in (ra.AVAILABLE, ra.ON_BREAK, ra.OFFLINE, ra.AVAILABLE):
            res = set_availability(status)
            self.assertTrue(res["ok"])
            self.assertEqual(res["data"]["status"], status)
            self.assertIsNotNone(res["data"]["last_updated"])
            self.assertEqual(self._status(rider), status)

    def test_busy_and_unavailable_cannot_be_set_by_hand(self):
        user, rider = self._rider()
        frappe.set_user(user)
        for status in (ra.BUSY, ra.UNAVAILABLE, "Asleep", None):
            res = set_availability(status)
            self.assertEqual(frappe.local.response.http_status_code, 422)
            self.assertEqual((res["ok"], res["error"]), (False, "validation_error"))
        self.assertEqual(self._status(rider), ra.OFFLINE)

    def test_no_change_while_holding_goods(self):
        """Out for Delivery, Arrived and Failed block every change, Available included."""
        for status in (lc.OUT_FOR_DELIVERY, lc.ARRIVED, lc.FAILED):
            user, rider = self._rider()
            job = self._job(status, rider)
            self.assertEqual(self._status(rider), ra.BUSY, "lifecycle sets Busy")
            frappe.set_user(user)
            for target in (ra.ON_BREAK, ra.OFFLINE, ra.AVAILABLE):
                res = set_availability(target)
                self.assertEqual(frappe.local.response.http_status_code, 409, (status, target))
                self.assertEqual(res["error"], "on_delivery")
                self.assertEqual(res["jobs"], [{"name": job.name, "status": status, "return_status": None}])
            self.assertEqual(self._status(rider), ra.BUSY)

    def test_assigned_job_does_not_block_and_returned_releases(self):
        user, rider = self._rider()
        self._job(lc.ASSIGNED, rider)
        frappe.set_user(user)
        self.assertTrue(set_availability(ra.ON_BREAK)["ok"], "goods not picked up yet")

        frappe.set_user("Administrator")
        failed = self._job(lc.FAILED, rider)
        frappe.set_user(user)
        self.assertEqual(set_availability(ra.OFFLINE)["error"], "on_delivery")
        failed.transition(lc.RETURNED, actor_role=lc.RIDER)
        self.assertEqual(self._status(rider), ra.AVAILABLE, "Returned releases Busy")
        self.assertTrue(set_availability(ra.OFFLINE)["ok"])

    # --- dispatcher: set_rider_availability -----------------------------

    def test_dispatcher_sets_availability_and_is_recorded(self):
        _, rider = self._rider()
        frappe.set_user(self.dispatcher)
        res = set_rider_availability(rider, ra.AVAILABLE, notes="Called in")
        self.assertEqual(res["rider"]["availability_status"], ra.AVAILABLE)
        self.assertTrue(res["rider"]["eligible"])
        notes = ra.current_availability_map([rider])[rider].notes
        self.assertIn(self.dispatcher, notes)
        self.assertIn("Called in", notes)

        with self.assertRaises(frappe.ValidationError):
            set_rider_availability(rider, ra.BUSY)
        held = self._job(lc.OUT_FOR_DELIVERY, rider)
        frappe.set_user(self.dispatcher)
        with self.assertRaises(ra.OnDeliveryError) as e:
            set_rider_availability(rider, ra.OFFLINE)
        self.assertEqual(e.exception.http_status_code, 409)
        self.assertEqual(e.exception.jobs, [{"name": held.name, "status": lc.OUT_FOR_DELIVERY, "return_status": None}])

    def test_rider_and_analyst_cannot_set_rider_availability(self):
        user, rider = self._rider()
        for who in (user, self.analyst):
            frappe.set_user(who)
            with self.assertRaises(frappe.PermissionError):
                set_rider_availability(rider, ra.AVAILABLE)
        self.assertEqual(self._status(rider), ra.OFFLINE)

    # --- assignment ignores location age --------------------------------

    def test_assign_ignores_staleness(self):
        _, rider = self._rider()
        ra.RiderAvailability.set_status(rider, ra.AVAILABLE, lat=-1.28, lng=36.82)
        rec = ra.current_availability_map([rider])[rider]
        frappe.db.set_value("Rider Availability", rec.name, "last_updated",
                            now_datetime() - timedelta(hours=2), update_modified=False)

        row = next(r for r in get_available_riders()["riders"] if r["rider"] == rider)
        self.assertTrue(row["stale"])
        self.assertTrue(row["eligible"], "staleness never blocks assignment")
        self.assertEqual(row["availability_status"], ra.AVAILABLE)
        avail = ra.current_availability_map([rider])[rider]
        self.assertEqual(cc._rider_live_status(avail, None)[:2], (ra.AVAILABLE, True))

        job = self._job()
        frappe.set_user(self.dispatcher)
        res = assign_delivery(job.name, rider)
        self.assertEqual(res["status"], lc.ASSIGNED)

    def test_assign_refuses_off_duty_on_break_and_no_record(self):
        _, never_set = self._rider()
        _, off = self._rider()
        _, on_break = self._rider()
        ra.RiderAvailability.set_status(off, ra.OFFLINE)
        ra.RiderAvailability.set_status(on_break, ra.ON_BREAK)
        for rider in (never_set, off, on_break):
            job = self._job()
            frappe.set_user(self.dispatcher)
            with self.assertRaises(frappe.ValidationError):
                assign_delivery(job.name, rider)
            self.assertEqual(frappe.db.get_value("Delivery Job", job.name, "status"), lc.PENDING_DISPATCH)

    def test_one_active_rule_flag(self):
        _, rider = self._rider()
        ra.RiderAvailability.set_status(rider, ra.AVAILABLE)
        self._job(lc.ASSIGNED, rider)
        row = lambda: next(r for r in get_available_riders()["riders"] if r["rider"] == rider)
        self.assertTrue(row()["can_take_standalone"], "allowed while multiple jobs are allowed")
        frappe.db.set_single_value("Delivery Settings", "allow_multiple_active_deliveries", 0)
        try:
            self.assertFalse(row()["can_take_standalone"])
            self.assertTrue(row()["eligible"])
            job = self._job()
            frappe.set_user(self.dispatcher)
            with self.assertRaises(frappe.ValidationError):
                assign_delivery(job.name, rider)
        finally:
            frappe.set_user("Administrator")
            frappe.db.set_single_value("Delivery Settings", "allow_multiple_active_deliveries", 1)

    # --- location bookkeeping -------------------------------------------

    def test_set_status_keeps_last_location(self):
        _, rider = self._rider()
        ra.RiderAvailability.set_status(rider, ra.AVAILABLE, lat=-1.28, lng=36.82)
        ra.RiderAvailability.set_status(rider, ra.AVAILABLE)  # same status, no location
        ra.RiderAvailability.set_status(rider, ra.ON_BREAK)  # new record, no location
        cur = ra.RiderAvailability.get_current_status(rider)
        self.assertEqual((cur["status"], cur["latitude"], cur["longitude"]), (ra.ON_BREAK, -1.28, 36.82))

    def test_location_update_without_record_creates_offline_record(self):
        user, rider = self._rider()
        frappe.set_user(user)
        update_location(-1.3, 36.8)
        cur = ra.RiderAvailability.get_current_status(rider)
        self.assertEqual((cur["status"], cur["latitude"], cur["longitude"]), (ra.OFFLINE, -1.3, 36.8))
        self.assertIsNotNone(get_availability()["data"]["last_seen"])

    def test_current_availability_map_uses_open_record(self):
        _, rider = self._rider()
        ra.RiderAvailability.set_status(rider, ra.AVAILABLE)
        ra.RiderAvailability.set_status(rider, ra.ON_BREAK)
        self.assertEqual(ra.current_availability_map([rider])[rider].availability_status, ra.ON_BREAK)
        self.assertEqual(frappe.db.count("Rider Availability",
                                         {"rider": rider, "effective_until": ["is", "not set"]}), 1)
