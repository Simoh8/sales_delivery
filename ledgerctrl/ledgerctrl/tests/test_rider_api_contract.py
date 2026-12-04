"""Rider app API contract (docs/rider_api_contract.md): lifecycle metadata,
submit_job_event responses and get_my_deliveries timestamps.

All data is rolled back by IntegrationTestCase after the class runs.
"""

import inspect
import uuid

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import nowdate

from ledgerctrl.ledgerctrl import lifecycle as lc
from ledgerctrl.ledgerctrl.api import rider_api

# Raw logic plus the rider-app error mapping (no JWT layer).
submit = rider_api.rider_endpoint(inspect.unwrap(rider_api.submit_job_event))
get_meta = rider_api.rider_endpoint(inspect.unwrap(rider_api.get_lifecycle_meta))
get_my_deliveries = rider_api.rider_endpoint(inspect.unwrap(rider_api.get_my_deliveries))

EXPECTED_ACTIONS = {
    lc.PENDING_DISPATCH: [],
    lc.ASSIGNED: ["accept", "reject"],
    lc.ACCEPTED: ["start"],
    lc.OUT_FOR_DELIVERY: ["arrive", "fail"],
    lc.ARRIVED: ["fail"],
    lc.DELIVERED: [],
    lc.PARTIALLY_DELIVERED: [],
    lc.FAILED: ["return"],
    lc.RETURNED: [],
    lc.CANCELLED: [],
}


class TestRiderApiContract(IntegrationTestCase):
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
        cls.user_a, cls.rider_a = cls._make_rider("a")
        cls.user_b, cls.rider_b = cls._make_rider("b")
        cls.customer = frappe.get_doc({
            "doctype": "Customer", "customer_name": f"Contract Cust {cls.tag}",
            "customer_type": "Individual",
            "customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
            "territory": frappe.db.get_value("Territory", {"is_group": 0}, "name"),
        }).insert(ignore_permissions=True).name

    def setUp(self):
        frappe.set_user("Administrator")
        frappe.local.response.http_status_code = 200

    def tearDown(self):
        frappe.set_user("Administrator")
        frappe.local.response.http_status_code = 200
        super().tearDown()

    @classmethod
    def _make_rider(cls, key):
        user = frappe.get_doc({
            "doctype": "User", "email": f"rc-{key}-{cls.tag}@example.com",
            "first_name": f"RC {key}", "send_welcome_email": 0,
            "roles": [{"role": "Delivery Rider"}],
        }).insert(ignore_permissions=True).name
        emp = frappe.get_doc({
            "doctype": "Employee", "first_name": "RC", "last_name": f"{key}-{cls.tag}",
            "company": cls.company, "status": "Active",
            "gender": frappe.db.get_value("Gender", {}, "name") or "Male",
            "date_of_birth": "1995-01-01", "date_of_joining": nowdate(), "user_id": user,
        }).insert(ignore_permissions=True).name
        rider = frappe.get_doc({
            "doctype": "Rider Profile", "rider_name": f"RC Rider {key} {cls.tag}",
            "employee": emp, "company": cls.company, "employment_status": "Active",
        }).insert(ignore_permissions=True).name
        return user, rider

    def _assigned_job(self, rider=None):
        frappe.set_user("Administrator")
        job = frappe.get_doc({
            "doctype": "Delivery Job", "customer": self.customer, "company": self.company,
            "scheduled_date": nowdate(),
        }).insert(ignore_permissions=True)
        job.transition(lc.ASSIGNED, actor_role=lc.SYSTEM, rider_profile=rider or self.rider_a)
        return job

    def _eid(self, n):
        return f"rc-{self.tag}-{n}"

    def _assert_error(self, res, http, error):
        self.assertEqual(frappe.local.response.http_status_code, http, res)
        self.assertEqual((res["ok"], res["error"]), (False, error), res)
        self.assertTrue(res["message"])
        frappe.local.response.http_status_code = 200

    # --- get_lifecycle_meta ---------------------------------------------

    def test_lifecycle_meta_matches_transition_table(self):
        frappe.set_user(self.user_a)
        meta = get_meta()["data"]
        self.assertEqual(meta["statuses"], lc.JOB_STATUSES)
        self.assertEqual(meta["allowed_actions"], EXPECTED_ACTIONS)
        # Derived, not hard-coded: every (status, action) agrees with TRANSITIONS.
        for status in lc.JOB_STATUSES:
            for action, target in lc.RIDER_ACTIONS.items():
                allowed = lc.RIDER in lc.TRANSITIONS.get((status, target), ())
                self.assertEqual(action in meta["allowed_actions"][status], allowed, (status, action))
        self.assertEqual(meta["pod_outcomes"], {lc.ARRIVED: [lc.DELIVERED, lc.PARTIALLY_DELIVERED]})
        self.assertEqual(meta["failure_reasons"], lc.FAILURE_REASONS)
        self.assertEqual(meta["actions"], lc.RIDER_ACTIONS)
        self.assertEqual(set(meta["requirements"]), set(lc.RIDER_ACTIONS))

    def test_lifecycle_meta_requires_a_rider(self):
        frappe.set_user("Administrator")
        self._assert_error(get_meta(), 403, "forbidden")

    # --- submit_job_event -----------------------------------------------

    def test_success_and_duplicate(self):
        job = self._assigned_job()
        frappe.set_user(self.user_a)
        first = submit(job.name, "accept", self._eid("dup"), device_time="2026-12-04T10:00:00+03:00")
        self.assertEqual((first["ok"], first["duplicate"], first["job"]["status"]), (True, False, lc.ACCEPTED))
        self.assertTrue(first["event_id"])
        self.assertIsNotNone(first["job"]["timestamps"]["accepted_at"])
        again = submit(job.name, "accept", self._eid("dup"))
        self.assertEqual((again["ok"], again["duplicate"], again["event_id"]),
                         (True, True, first["event_id"]))
        self.assertEqual(frappe.local.response.http_status_code, 200)

    def test_event_id_reused_for_a_different_action(self):
        job = self._assigned_job()
        frappe.set_user(self.user_a)
        submit(job.name, "accept", self._eid("reuse"))
        res = submit(job.name, "start", self._eid("reuse"))
        self._assert_error(res, 409, "event_id_conflict")
        self.assertEqual(res["job"]["status"], lc.ACCEPTED)

    def test_invalid_transition(self):
        job = self._assigned_job()
        frappe.set_user(self.user_a)
        res = submit(job.name, "arrive", self._eid("inv1"))
        self._assert_error(res, 409, "invalid_transition")
        self.assertEqual(res["job"]["status"], lc.ASSIGNED)
        submit(job.name, "accept", self._eid("inv2"))
        # Reject after accepting is not a rider move: 409, not 403.
        res = submit(job.name, "reject", self._eid("inv3"), reason="Too far")
        self._assert_error(res, 409, "invalid_transition")

    def test_not_your_job_and_unknown_job(self):
        job = self._assigned_job(self.rider_b)
        frappe.set_user(self.user_a)
        self._assert_error(submit(job.name, "accept", self._eid("403")), 403, "forbidden")
        self._assert_error(submit(f"DJ-NOPE-{self.tag}", "accept", self._eid("404")), 404, "not_found")
        self.assertEqual(frappe.db.get_value("Delivery Job", job.name, "status"), lc.ASSIGNED)

    def test_validation_errors_are_422(self):
        job = self._assigned_job()
        frappe.set_user(self.user_a)
        res = submit()
        self._assert_error(res, 422, "validation_error")
        self.assertIn("delivery_job, action, client_event_id", res["message"])
        self._assert_error(submit(job.name, "accept"), 422, "validation_error")
        self._assert_error(submit(job.name, "fly", self._eid("v1")), 422, "validation_error")
        self._assert_error(submit(job.name, "reject", self._eid("v2")), 422, "validation_error")

        submit(job.name, "accept", self._eid("v3"))
        submit(job.name, "start", self._eid("v4"))
        self._assert_error(submit(job.name, "fail", self._eid("v5")), 422, "validation_error")
        self._assert_error(submit(job.name, "fail", self._eid("v6"), reason="Rain"), 422, "validation_error")
        res = submit(job.name, "fail", self._eid("v7"), reason="Other")
        self._assert_error(res, 422, "validation_error")
        self.assertIn("Notes", res["message"])
        self.assertEqual(frappe.db.get_value("Delivery Job", job.name, "status"), lc.OUT_FOR_DELIVERY)
        ok = submit(job.name, "fail", self._eid("v8"), reason="Other", notes="Gate locked")
        self.assertEqual(ok["job"]["status"], lc.FAILED)

    # --- get_my_deliveries ----------------------------------------------

    def test_my_deliveries_include_lifecycle_timestamps(self):
        job = self._assigned_job()
        frappe.set_user(self.user_a)
        submit(job.name, "accept", self._eid("ts1"))
        submit(job.name, "start", self._eid("ts2"))
        rows = {r["name"]: r for r in get_my_deliveries()["data"]}
        row = rows[job.name]
        for key in ("assigned_at", "accepted_at", "out_for_delivery_at", "arrived_at",
                    "delivered_at", "failed_at", "returned_at", "cancelled_at"):
            self.assertIn(key, row)
        self.assertIsNotNone(row["assigned_at"])
        self.assertIsNotNone(row["accepted_at"])
        self.assertIsNotNone(row["out_for_delivery_at"])
        self.assertIsNone(row["arrived_at"])
        self.assertEqual(row["allowed_actions"], ["arrive", "fail"])
        self.assertIn("completed_at", row, "kept for the current app")
