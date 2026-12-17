"""Dispatcher actions on one delivery (Command Center snapshot buttons),
acknowledging a cancelled Delivery Note, the no-address flag and the
dashboard's vehicle and DN-cancelled counts (Feature I).

Rolled back by IntegrationTestCase.
"""

import inspect
import uuid
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import nowdate

from ledgerctrl.ledgerctrl import lifecycle as lc
from ledgerctrl.ledgerctrl import runs
from ledgerctrl.ledgerctrl.api import command_center_api as cc

cancel_delivery = inspect.unwrap(cc.cancel_delivery)
unassign_delivery = inspect.unwrap(cc.unassign_delivery)
redispatch_delivery = inspect.unwrap(cc.redispatch_delivery)
mark_returned = inspect.unwrap(cc.mark_returned)
acknowledge = inspect.unwrap(cc.acknowledge_dn_cancelled)
metrics = inspect.unwrap(cc.get_dashboard_metrics)
board = inspect.unwrap(cc.get_dispatch_board_data)
snapshot = inspect.unwrap(cc.get_delivery_snapshot)

PATHS = {
    lc.PENDING_DISPATCH: [],
    lc.ASSIGNED: [lc.ASSIGNED],
    lc.ACCEPTED: [lc.ASSIGNED, lc.ACCEPTED],
    lc.OUT_FOR_DELIVERY: [lc.ASSIGNED, lc.ACCEPTED, lc.OUT_FOR_DELIVERY],
    lc.FAILED: [lc.ASSIGNED, lc.ACCEPTED, lc.OUT_FOR_DELIVERY, lc.FAILED],
    lc.DELIVERED: [lc.ASSIGNED, lc.ACCEPTED, lc.OUT_FOR_DELIVERY, lc.ARRIVED, lc.DELIVERED],
}


class TestDispatcherActions(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")
        cls.tag = uuid.uuid4().hex[:6]
        cls.company = (
            frappe.db.get_single_value("Global Defaults", "default_company")
            or frappe.db.get_value("Company", {}, "name")
        )
        frappe.db.set_single_value("Delivery Settings", "allow_multiple_active_deliveries", 1)
        cls.dispatcher = cls._user("disp", "Dispatcher")
        cls.analyst = cls._user("analyst", "Delivery Analyst")
        cls.customer = frappe.get_doc({
            "doctype": "Customer", "customer_name": f"Act Cust {cls.tag}", "customer_type": "Individual",
            "customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
            "territory": frappe.db.get_value("Territory", {"is_group": 0}, "name"),
        }).insert(ignore_permissions=True).name
        user = cls._user("rider", "Driver")
        emp = frappe.get_doc({
            "doctype": "Employee", "first_name": "Act", "last_name": cls.tag, "company": cls.company,
            "status": "Active", "gender": frappe.db.get_value("Gender", {}, "name") or "Male",
            "date_of_birth": "1995-01-01", "date_of_joining": nowdate(), "user_id": user,
        }).insert(ignore_permissions=True).name
        cls.rider = frappe.get_doc({
            "doctype": "Rider Profile", "rider_name": f"Act Rider {cls.tag}", "employee": emp,
            "company": cls.company, "employment_status": "Active",
        }).insert(ignore_permissions=True).name

    def setUp(self):
        frappe.set_user("Administrator")
        self._commit = patch.object(frappe.db, "commit", lambda *a, **k: None)
        self._commit.start()

    def tearDown(self):
        self._commit.stop()
        frappe.set_user("Administrator")
        super().tearDown()

    @classmethod
    def _user(cls, key, role):
        return frappe.get_doc({
            "doctype": "User", "email": f"act-{key}-{cls.tag}@example.com", "first_name": f"Act {key}",
            "send_welcome_email": 0, "roles": [{"role": role}],
        }).insert(ignore_permissions=True).name

    def _job_at(self, status, **kw):
        frappe.set_user("Administrator")
        job = frappe.get_doc({
            "doctype": "Delivery Job", "customer": self.customer, "company": self.company,
            "scheduled_date": nowdate(), "address_display": "1 Test Street", **kw,
        }).insert(ignore_permissions=True)
        for step in PATHS[status]:
            job.transition(step, actor_role=lc.SYSTEM, rider_profile=self.rider if step == lc.ASSIGNED else None,
                           reason="Wrong address" if step == lc.FAILED else None,
                           _via_pod=step in lc.DELIVERED_STATUSES)
        return job.name

    def _status(self, job):
        return frappe.db.get_value("Delivery Job", job, "status")

    def test_cancel_delivery(self):
        frappe.set_user(self.dispatcher)
        for status in (lc.PENDING_DISPATCH, lc.ASSIGNED, lc.ACCEPTED):
            job = self._job_at(status)
            frappe.set_user(self.dispatcher)
            cancel_delivery(job, "Customer called to cancel")
            self.assertEqual(self._status(job), lc.CANCELLED, status)
        job = self._job_at(lc.ASSIGNED)
        frappe.set_user(self.dispatcher)
        with self.assertRaises(frappe.ValidationError):
            cancel_delivery(job, "")  # reason required
        job = self._job_at(lc.OUT_FOR_DELIVERY)
        frappe.set_user(self.dispatcher)
        with self.assertRaises(lc.InvalidTransitionError):
            cancel_delivery(job, "Too late")

    def test_unassign_redispatch_and_mark_returned(self):
        accepted = self._job_at(lc.ACCEPTED)
        frappe.set_user(self.dispatcher)
        unassign_delivery(accepted, "Rider is sick")
        self.assertEqual(self._status(accepted), lc.PENDING_DISPATCH)
        with self.assertRaises(lc.InvalidTransitionError):
            unassign_delivery(accepted)  # already Pending Dispatch

        failed = self._job_at(lc.FAILED)
        frappe.set_user(self.dispatcher)
        redispatch_delivery(failed)
        self.assertEqual(self._status(failed), lc.PENDING_DISPATCH)

        failed = self._job_at(lc.FAILED)
        frappe.set_user(self.dispatcher)
        mark_returned(failed, "Back on the shelf")
        self.assertEqual(self._status(failed), lc.RETURNED)

        assigned = self._job_at(lc.ASSIGNED)
        delivered = self._job_at(lc.DELIVERED)
        frappe.set_user(self.dispatcher)
        with self.assertRaises(lc.InvalidTransitionError):
            redispatch_delivery(assigned)
        with self.assertRaises(lc.InvalidTransitionError):
            mark_returned(delivered)

    def test_actions_need_a_dispatcher_role(self):
        job = self._job_at(lc.FAILED)
        frappe.set_user(self.analyst)
        for action in (lambda: cancel_delivery(job, "x"), lambda: redispatch_delivery(job),
                       lambda: mark_returned(job), lambda: unassign_delivery(job)):
            with self.assertRaises(frappe.PermissionError):
                action()
        self.assertEqual(self._status(job), lc.FAILED)

    def test_acknowledge_dn_cancelled(self):
        job = self._job_at(lc.OUT_FOR_DELIVERY)
        frappe.db.set_value("Delivery Job", job, {"dn_cancelled": 1, "dn_cancelled_at": frappe.utils.now_datetime()})
        before = metrics()["metrics"]["dn_cancelled"]

        frappe.set_user(self.analyst)
        with self.assertRaises(frappe.PermissionError):
            acknowledge(job)

        frappe.set_user(self.dispatcher)
        res = acknowledge(job, "Customer still wants it; invoice re-raised")
        self.assertEqual(res["acknowledged_by"], self.dispatcher)
        row = frappe.db.get_value("Delivery Job", job, ["dn_cancelled", "dn_cancel_acknowledged_by",
                                                       "dn_cancel_acknowledged_at"], as_dict=True)
        self.assertEqual((row.dn_cancelled, row.dn_cancel_acknowledged_by), (1, self.dispatcher))
        self.assertIsNotNone(row.dn_cancel_acknowledged_at)
        self.assertTrue(frappe.db.exists("Delivery Event", {"delivery_job": job, "action": "dn_cancel_acknowledged"}))

        frappe.set_user("Administrator")
        self.assertEqual(metrics()["metrics"]["dn_cancelled"], before - 1)
        self.assertEqual(snapshot(job)["job"]["dn_cancel_acknowledged_by"], self.dispatcher)

        frappe.set_user(self.dispatcher)
        with self.assertRaises(lc.InvalidTransitionError):
            acknowledge(job)  # twice
        with self.assertRaises(lc.InvalidTransitionError):
            acknowledge(self._job_at(lc.ASSIGNED))  # never flagged

    def test_no_address_flag_on_the_board(self):
        with_text = self._job_at(lc.PENDING_DISPATCH)
        without = self._job_at(lc.PENDING_DISPATCH, address_display=None)
        jobs = {j.name: j for j in board()["unassigned_jobs"]}
        self.assertFalse(jobs[with_text]["no_address"])
        self.assertTrue(jobs[without]["no_address"])

    def test_available_vehicles_leave_out_unusable_ones(self):
        before = metrics()["metrics"]["available_vehicles"]

        def vehicle(status):
            return frappe.get_doc({
                "doctype": "Vehicle", "company": frappe.db.get_single_value("Global Defaults", "default_company") or frappe.db.get_value("Company", {}, "name"), "license_plate": "ACT" + uuid.uuid4().hex[:6].upper(), "make": "Test",
                "model": "Van", "last_odometer": 0, "fuel_type": "Petrol", "uom": "Unit",
                "custom_vehicle_status": status,
            }).insert(ignore_permissions=True).name

        vehicle(runs.VEHICLE_AVAILABLE)
        for status in (runs.VEHICLE_ASSIGNED, runs.VEHICLE_MAINTENANCE, runs.VEHICLE_INACTIVE):
            vehicle(status)
        self.assertEqual(metrics()["metrics"]["available_vehicles"], before + 1)
