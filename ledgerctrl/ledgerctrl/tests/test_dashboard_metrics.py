"""Command Center dashboard counts (get_dashboard_metrics, PRD section 6).

Counts are compared before/after creating our own data, so existing site
data doesn't matter. Rolled back by IntegrationTestCase.
"""

import inspect
import uuid
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, nowdate

from ledgerctrl.ledgerctrl import lifecycle as lc
from ledgerctrl.ledgerctrl.api import command_center_api as cc
from ledgerctrl.ledgerctrl.doctype.rider_availability import rider_availability as ra

metrics = inspect.unwrap(cc.get_dashboard_metrics)


class TestDashboardMetrics(IntegrationTestCase):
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
        cls.customer = frappe.get_doc({
            "doctype": "Customer", "customer_name": f"Dash Cust {cls.tag}", "customer_type": "Individual",
            "customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
            "territory": frappe.db.get_value("Territory", {"is_group": 0}, "name"),
        }).insert(ignore_permissions=True).name
        cls.rider = cls._rider()

    def setUp(self):
        frappe.set_user("Administrator")
        self._commit = patch.object(frappe.db, "commit", lambda *a, **k: None)
        self._commit.start()

    def tearDown(self):
        self._commit.stop()
        super().tearDown()

    @classmethod
    def _rider(cls):
        key = uuid.uuid4().hex[:5]
        user = frappe.get_doc({
            "doctype": "User", "email": f"dash-{key}-{cls.tag}@example.com", "first_name": "Dash",
            "send_welcome_email": 0, "roles": [{"role": "Delivery Rider"}],
        }).insert(ignore_permissions=True).name
        emp = frappe.get_doc({
            "doctype": "Employee", "first_name": "Dash", "last_name": f"{key}-{cls.tag}",
            "company": cls.company, "status": "Active",
            "gender": frappe.db.get_value("Gender", {}, "name") or "Male",
            "date_of_birth": "1995-01-01", "date_of_joining": nowdate(), "user_id": user,
        }).insert(ignore_permissions=True).name
        return frappe.get_doc({
            "doctype": "Rider Profile", "rider_name": f"Dash Rider {key}", "employee": emp,
            "company": cls.company, "employment_status": "Active",
        }).insert(ignore_permissions=True).name

    def _job(self, path=(), scheduled=None, **kw):
        job = frappe.get_doc({
            "doctype": "Delivery Job", "customer": self.customer, "company": self.company,
            "scheduled_date": scheduled or nowdate(),
        }).insert(ignore_permissions=True)
        for step in path:
            job.transition(step, actor_role=lc.SYSTEM,
                           rider_profile=self.rider if step == lc.ASSIGNED else None,
                           reason="Wrong address" if step == lc.FAILED else ("Test" if step == lc.CANCELLED else None),
                           _via_pod=step in lc.DELIVERED_STATUSES)
        return job

    def test_counts_follow_the_data(self):
        before = metrics()["metrics"]
        to_arrived = [lc.ASSIGNED, lc.ACCEPTED, lc.OUT_FOR_DELIVERY, lc.ARRIVED]
        self._job()                                                      # pending, today
        self._job(scheduled=add_days(nowdate(), 2))                      # pending, not today
        self._job(to_arrived + [lc.DELIVERED])                           # delivered today
        self._job(to_arrived + [lc.FAILED])                              # failed today
        self._job([lc.CANCELLED])                                        # cancelled: not counted today
        flagged = self._job(to_arrived)
        frappe.db.set_value("Delivery Job", flagged.name, "dn_cancelled", 1)
        free = self._rider()
        ra.RiderAvailability.set_status(free, ra.AVAILABLE)
        run_job = self._job(scheduled=add_days(nowdate(), 2))           # pending, not today, in a run
        run = frappe.get_doc({"doctype": "Delivery Batch", "batch_id": f"RUN-{self.tag}",
                              "batch_date": nowdate(), "company": self.company,
                              "jobs": [{"delivery_job": run_job.name}]}).insert(ignore_permissions=True)
        frappe.db.set_value("Delivery Batch", run.name, "batch_status", lc.RUN_ASSIGNED)
        draft_job = self._job(scheduled=add_days(nowdate(), 2))         # pending, not today, in a Draft run
        frappe.get_doc({"doctype": "Delivery Batch", "batch_id": f"DRAFT-{self.tag}", "batch_date": nowdate(),
                        "company": self.company, "jobs": [{"delivery_job": draft_job.name}]}).insert(ignore_permissions=True)

        after = metrics()["metrics"]
        delta = lambda k: after[k] - before[k]
        self.assertEqual(delta("deliveries_today"), 4)   # pending, delivered, failed, flagged
        # Only jobs in no run; the Draft run's job is counted separately.
        self.assertEqual(delta("pending_dispatch"), 2)
        self.assertEqual(delta("pending_in_draft_runs"), 1)
        self.assertEqual(delta("delivered_today"), 1)
        self.assertEqual(delta("failed_today"), 1)
        self.assertEqual(delta("dn_cancelled"), 1)
        self.assertEqual(delta("active_runs"), 1)
        self.assertEqual(delta("available_riders"), 1)
        for period in ("today", "week", "month"):
            self.assertEqual(after["deliveries_made"][period] - before["deliveries_made"][period], 1, period)
        self.assertEqual(delta("attempts_today"), 2)
        today = after["attempts"]["today"]
        self.assertEqual(today["total"], today["successful"] + today["failed"])
        self.assertEqual(after["success_rate_today"], round(today["successful"] * 100 / today["total"], 1))
        self.assertGreaterEqual(after["attempts_7d"], after["attempts_today"])
        self.assertIsInstance(after["available_vehicles"], int)

    def test_company_filter(self):
        self._job()
        other = metrics(company=f"No Such Company {self.tag}")["metrics"]
        for key in ("deliveries_today", "pending_dispatch", "delivered_today", "failed_today",
                    "active_runs", "available_vehicles", "dn_cancelled"):
            self.assertEqual(other[key], 0, key)
        self.assertIsNone(other["success_rate_today"])
        self.assertGreaterEqual(metrics(company=self.company)["metrics"]["pending_dispatch"], 1)
