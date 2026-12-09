"""command_center_api.reassign_delivery: unassign + assign in one transaction.

All data is rolled back by IntegrationTestCase.
"""

import inspect
import uuid
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import nowdate

from ledgerctrl.ledgerctrl import lifecycle as lc
from ledgerctrl.ledgerctrl.api import command_center_api as cc
from ledgerctrl.ledgerctrl.doctype.rider_availability import rider_availability as ra

reassign = inspect.unwrap(cc.reassign_delivery)


class TestReassignDelivery(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")
        cls.tag = uuid.uuid4().hex[:6]
        cls.company = (
            frappe.db.get_single_value("Global Defaults", "default_company")
            or frappe.db.get_value("Company", {}, "name")
        )
        frappe.db.set_single_value("Delivery Settings", "allow_multiple_active_deliveries", 0)
        cls.user_a, cls.rider_a = cls._make_rider("a")
        cls.user_b, cls.rider_b = cls._make_rider("b")
        cls.dispatcher = cls._make_user("dispatcher", "Delivery Dispatcher")
        cls.analyst = cls._make_user("analyst", "Delivery Analyst")
        cls.customer = frappe.get_doc({
            "doctype": "Customer", "customer_name": f"Reassign Cust {cls.tag}",
            "customer_type": "Individual",
            "customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
            "territory": frappe.db.get_value("Territory", {"is_group": 0}, "name"),
        }).insert(ignore_permissions=True).name

    def setUp(self):
        frappe.set_user("Administrator")
        self._commit = patch.object(frappe.db, "commit", lambda *a, **k: None)
        self._commit.start()
        for rider in (self.rider_a, self.rider_b):
            ra.RiderAvailability.set_status(rider, ra.AVAILABLE)

    def tearDown(self):
        self._commit.stop()
        frappe.set_user("Administrator")
        super().tearDown()

    @classmethod
    def _make_user(cls, key, role):
        return frappe.get_doc({
            "doctype": "User", "email": f"rs-{key}-{cls.tag}@example.com",
            "first_name": f"RS {key}", "send_welcome_email": 0, "roles": [{"role": role}],
        }).insert(ignore_permissions=True).name

    @classmethod
    def _make_rider(cls, key):
        user = cls._make_user(key, "Delivery Rider")
        emp = frappe.get_doc({
            "doctype": "Employee", "first_name": "RS", "last_name": f"{key}-{cls.tag}",
            "company": cls.company, "status": "Active",
            "gender": frappe.db.get_value("Gender", {}, "name") or "Male",
            "date_of_birth": "1995-01-01", "date_of_joining": nowdate(), "user_id": user,
        }).insert(ignore_permissions=True).name
        rider = frappe.get_doc({
            "doctype": "Rider Profile", "rider_name": f"RS Rider {key} {cls.tag}",
            "employee": emp, "company": cls.company, "employment_status": "Active",
        }).insert(ignore_permissions=True).name
        return user, rider

    def _job(self, status=lc.ASSIGNED, rider=None):
        frappe.set_user("Administrator")
        job = frappe.get_doc({
            "doctype": "Delivery Job", "customer": self.customer, "company": self.company,
            "scheduled_date": nowdate(),
        }).insert(ignore_permissions=True)
        path = [lc.ASSIGNED, lc.ACCEPTED, lc.OUT_FOR_DELIVERY]
        for step in path[: path.index(status) + 1]:
            job.transition(step, actor_role=lc.SYSTEM,
                           rider_profile=(rider or self.rider_a) if step == lc.ASSIGNED else None)
        return job

    def _history(self, job):
        return frappe.get_all(
            "Assignment History", filters={"delivery_job": job.name},
            fields=["driver", "assignment_status", "reason_for_change", "assigned_by"],
            order_by="creation asc",
        )

    def _state(self, job):
        return frappe.db.get_value("Delivery Job", job.name, ["status", "rider_profile"], as_dict=True)

    def test_reassign_moves_job_and_records_both_steps(self):
        for start in (lc.ASSIGNED, lc.ACCEPTED):
            job = self._job(start)
            frappe.set_user(self.dispatcher)
            res = reassign(job.name, self.rider_b, reason="Rider A's bike broke down")
            self.assertEqual((res["status"], res["rider"], res["from_rider"]),
                             (lc.ASSIGNED, self.rider_b, self.rider_a))
            self.assertEqual(self._state(job), {"status": lc.ASSIGNED, "rider_profile": self.rider_b})
            history = self._history(job)
            self.assertEqual([h.assignment_status for h in history], ["Unassigned", "Assigned"])
            employee = lambda rider: frappe.db.get_value("Rider Profile", rider, "employee")
            self.assertEqual((history[0].driver, history[1].driver),
                             (employee(self.rider_a), employee(self.rider_b)))
            for h in history:
                self.assertEqual(h.reason_for_change, "Rider A's bike broke down")
            self.assertEqual(history[1].assigned_by, self.dispatcher)
            # Free rider B for the next round.
            frappe.set_user("Administrator")
            frappe.get_doc("Delivery Job", job.name).transition(lc.CANCELLED, actor_role=lc.SYSTEM)

    def _assert_unchanged(self, job, events_before):
        self.assertEqual(self._state(job), {"status": lc.ASSIGNED, "rider_profile": self.rider_a})
        history = self._history(job)
        self.assertEqual([h.assignment_status for h in history], ["Assigned"], "no stray history")
        self.assertEqual(frappe.db.count("Delivery Event", {"delivery_job": job.name}), events_before)

    def test_refused_rider_leaves_job_with_original_rider(self):
        job = self._job()
        events = frappe.db.count("Delivery Event", {"delivery_job": job.name})

        ra.RiderAvailability.set_status(self.rider_b, ra.OFFLINE)
        frappe.set_user(self.dispatcher)
        with self.assertRaises(frappe.ValidationError):
            reassign(job.name, self.rider_b)
        self._assert_unchanged(job, events)

        # Rider B available but already holding a standalone job (one-active rule).
        frappe.set_user("Administrator")
        ra.RiderAvailability.set_status(self.rider_b, ra.AVAILABLE)
        self._job(rider=self.rider_b)
        frappe.set_user(self.dispatcher)
        with self.assertRaises(frappe.ValidationError):
            reassign(job.name, self.rider_b)
        self._assert_unchanged(job, events)

    def test_refused_once_goods_are_picked_up(self):
        job = self._job(lc.OUT_FOR_DELIVERY)
        frappe.set_user(self.dispatcher)
        with self.assertRaises(lc.InvalidTransitionError):
            reassign(job.name, self.rider_b)
        self.assertEqual(self._state(job), {"status": lc.OUT_FOR_DELIVERY, "rider_profile": self.rider_a})

    def test_refused_for_non_dispatchers_and_current_rider(self):
        job = self._job()
        for who in (self.user_a, self.analyst):
            frappe.set_user(who)
            with self.assertRaises(frappe.PermissionError):
                reassign(job.name, self.rider_b)
        frappe.set_user(self.dispatcher)
        with self.assertRaises(frappe.ValidationError):
            reassign(job.name, self.rider_a)
        self.assertEqual(self._state(job), {"status": lc.ASSIGNED, "rider_profile": self.rider_a})
        self.assertEqual(len(self._history(job)), 1)
