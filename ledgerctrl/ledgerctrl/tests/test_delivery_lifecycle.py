"""Retail delivery lifecycle (DeliveryJob.transition and its callers).

All data is created here and rolled back by IntegrationTestCase after the
class runs.
"""

import inspect
import os
import re
import uuid
from datetime import timedelta

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import get_datetime, now_datetime, nowdate

from ledgerctrl.ledgerctrl import lifecycle as lc
from ledgerctrl.ledgerctrl.api import rider_api, delivery_ops_api, delivery_note_events
from ledgerctrl.ledgerctrl.api.jwt_auth import generate_access_token
from ledgerctrl.ledgerctrl.doctype.delivery_batch.delivery_batch import DeliveryBatch

update_location = inspect.unwrap(rider_api.update_location)
submit_proof_of_delivery = inspect.unwrap(delivery_ops_api.submit_proof_of_delivery)
close_dn_with_otp = inspect.unwrap(delivery_note_events.close_delivery_note_with_otp)

# Path from Pending Dispatch to each status, walked by the system actor.
PATHS = {
    lc.PENDING_DISPATCH: [],
    lc.ASSIGNED: [lc.ASSIGNED],
    lc.ACCEPTED: [lc.ASSIGNED, lc.ACCEPTED],
    lc.OUT_FOR_DELIVERY: [lc.ASSIGNED, lc.ACCEPTED, lc.OUT_FOR_DELIVERY],
    lc.ARRIVED: [lc.ASSIGNED, lc.ACCEPTED, lc.OUT_FOR_DELIVERY, lc.ARRIVED],
    lc.DELIVERED: [lc.ASSIGNED, lc.ACCEPTED, lc.OUT_FOR_DELIVERY, lc.ARRIVED, lc.DELIVERED],
    lc.PARTIALLY_DELIVERED: [lc.ASSIGNED, lc.ACCEPTED, lc.OUT_FOR_DELIVERY, lc.ARRIVED, lc.PARTIALLY_DELIVERED],
    lc.FAILED: [lc.ASSIGNED, lc.ACCEPTED, lc.OUT_FOR_DELIVERY, lc.FAILED],
    lc.RETURNED: [lc.ASSIGNED, lc.ACCEPTED, lc.OUT_FOR_DELIVERY, lc.FAILED, lc.RETURNED],
    lc.CANCELLED: [lc.CANCELLED],
}
# Extra arguments each target status needs.
NEEDS = {
    lc.FAILED: {"reason": "Wrong address"},
    lc.CANCELLED: {"reason": "Customer cancelled"},
    lc.DELIVERED: {"_via_pod": True},
    lc.PARTIALLY_DELIVERED: {"_via_pod": True},
}


class TestDeliveryLifecycle(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")
        cls.tag = uuid.uuid4().hex[:6]
        cls.company = (
            frappe.db.get_single_value("Global Defaults", "default_company")
            or frappe.db.get_value("Company", {}, "name")
        )
        # Riders hold several test jobs at once; the one-active-job rule has its own test.
        frappe.db.set_single_value("Delivery Settings", "allow_multiple_active_deliveries", 1)
        # Delivery codes have their own tests (test_delivery_otp).
        frappe.db.set_single_value("Delivery Settings", "require_otp", 0)
        frappe.db.set_single_value("Delivery Settings", {"require_photograph": 0, "require_signature": 0})

        cls.user_a, cls.emp_a, cls.rider_a = cls._make_rider("a")
        cls.user_b, cls.emp_b, cls.rider_b = cls._make_rider("b")
        cls.dispatcher = cls._make_user("dispatcher", "Dispatcher")
        cls.manager = cls._make_user("manager", "Logistics Manager")
        cls.analyst = cls._make_user("analyst", "Delivery Analyst")
        cls.customer = frappe.get_doc({
            "doctype": "Customer",
            "customer_name": f"Lifecycle Cust {cls.tag}",
            "customer_type": "Individual",
            "customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
            "territory": frappe.db.get_value("Territory", {"is_group": 0}, "name"),
        }).insert(ignore_permissions=True).name
        cls.item = f"Lifecycle Item {cls.tag}"
        frappe.get_doc({
            "doctype": "Item", "item_code": cls.item, "item_name": cls.item,
            "item_group": frappe.db.get_value("Item Group", {"is_group": 0}, "name"),
            "stock_uom": "Nos", "is_stock_item": 0,
        }).insert(ignore_permissions=True)

    def setUp(self):
        frappe.set_user("Administrator")

    def tearDown(self):
        frappe.set_user("Administrator")
        frappe.local.request = None
        super().tearDown()

    # --- fixtures ------------------------------------------------------

    @classmethod
    def _make_user(cls, key, role):
        return frappe.get_doc({
            "doctype": "User", "email": f"lc-{key}-{cls.tag}@example.com",
            "first_name": f"LC {key}", "send_welcome_email": 0, "roles": [{"role": role}],
        }).insert(ignore_permissions=True).name

    @classmethod
    def _make_rider(cls, key):
        user = cls._make_user(key, "Driver")
        emp = frappe.get_doc({
            "doctype": "Employee", "first_name": "LC", "last_name": f"{key}-{cls.tag}",
            "company": cls.company, "status": "Active",
            "gender": frappe.db.get_value("Gender", {}, "name") or "Male",
            "date_of_birth": "1995-01-01", "date_of_joining": nowdate(), "user_id": user,
        }).insert(ignore_permissions=True).name
        rider = frappe.get_doc({
            "doctype": "Rider Profile", "rider_name": f"LC Rider {key} {cls.tag}",
            "employee": emp, "company": cls.company, "employment_status": "Active",
        }).insert(ignore_permissions=True).name
        return user, emp, rider

    def _new_job(self, **kw):
        frappe.set_user("Administrator")
        return frappe.get_doc({
            "doctype": "Delivery Job", "customer": self.customer, "company": self.company,
            "scheduled_date": nowdate(),
            "items": [{"item_code": self.item, "item_name": self.item, "qty": 2, "rate": 50, "amount": 100}],
            **kw,
        }).insert(ignore_permissions=True)

    def _job_at(self, status, rider=None):
        """A job walked (by the system actor) to `status`, assigned to rider A."""
        job = self._new_job()
        for step in PATHS[status]:
            job.transition(step, actor_role=lc.SYSTEM,
                           rider_profile=(rider or self.rider_a) if step == lc.ASSIGNED else None,
                           **NEEDS.get(step, {}))
        job.reload()
        self.assertEqual(job.status, status)
        return job

    def _user_for(self, role):
        return {lc.RIDER: self.user_a, lc.DISPATCHER: self.dispatcher,
                lc.MANAGER: self.manager}[role]

    def _events(self, job):
        return frappe.get_all("Delivery Event", filters={"delivery_job": job.name, "event_type": "Status Change"},
                              fields=["old_status", "new_status", "actor_role", "created_by", "client_event_id",
                                      "device_time", "timestamp"],
                              order_by="creation asc")

    # --- transition table ----------------------------------------------

    def test_every_allowed_transition(self):
        for (old, new), roles in lc.TRANSITIONS.items():
            for role in roles:
                with self.subTest(old=old, new=new, role=role):
                    job = self._job_at(old)
                    before = len(self._events(job))
                    kwargs = dict(NEEDS.get(new, {}))
                    if new == lc.ASSIGNED:
                        kwargs["rider_profile"] = self.rider_a
                    if new == lc.PENDING_DISPATCH and role == lc.RIDER:
                        kwargs["reason"] = "Bike broke down"
                    frappe.set_user(self._user_for(role))
                    job.transition(new, actor_role=role, **kwargs)
                    frappe.set_user("Administrator")
                    job.reload()
                    self.assertEqual(job.status, new)
                    events = self._events(job)
                    self.assertEqual(len(events), before + 1)
                    self.assertEqual((events[-1].old_status, events[-1].new_status), (old, new))
                    self.assertEqual(events[-1].actor_role, role)
                    self.assertEqual(events[-1].created_by, self._user_for(role))
                    stamp = lc.TIMESTAMP_FIELDS.get(new)
                    if stamp:
                        # Server time in the system timezone, not UTC.
                        self.assertLess(abs((get_datetime(job.get(stamp)) - now_datetime()).total_seconds()), 120)

    def test_every_other_transition_is_refused(self):
        for old in lc.JOB_STATUSES:
            job = self._job_at(old)
            for new in lc.JOB_STATUSES:
                if new == old or (old, new) in lc.TRANSITIONS:
                    continue
                with self.subTest(old=old, new=new):
                    with self.assertRaises(lc.InvalidTransitionError):
                        job.transition(new, actor_role=lc.SYSTEM, rider_profile=self.rider_a,
                                       **NEEDS.get(new, {}))
            job.reload()
            self.assertEqual(job.status, old)

    def test_delivered_only_through_proof_of_delivery(self):
        job = self._job_at(lc.ARRIVED)
        frappe.set_user(self.user_a)
        for outcome in lc.DELIVERED_STATUSES:
            with self.assertRaises(lc.InvalidTransitionError):
                job.transition(outcome, actor_role=lc.RIDER)
        frappe.set_user("Administrator")
        with self.assertRaises(lc.InvalidTransitionError):
            job.transition(lc.DELIVERED, actor_role=lc.SYSTEM)

    def test_status_cannot_be_set_directly(self):
        job = self._job_at(lc.ASSIGNED)
        job.status = lc.ACCEPTED
        with self.assertRaises(lc.InvalidTransitionError):
            job.save(ignore_permissions=True)
        with self.assertRaises(lc.InvalidTransitionError):
            self._new_job(status=lc.ASSIGNED)

    # --- roles -----------------------------------------------------------

    def test_role_rules(self):
        frappe.set_user(self.user_a)
        with self.assertRaises(frappe.PermissionError):
            self._job_at(lc.PENDING_DISPATCH).transition(
                lc.ASSIGNED, actor_role=lc.RIDER, rider_profile=self.rider_a)
        job = self._job_at(lc.ASSIGNED)
        frappe.set_user(self.user_a)
        with self.assertRaises(frappe.PermissionError):
            job.transition(lc.CANCELLED, actor_role=lc.RIDER, reason="x")

        frappe.set_user(self.dispatcher)
        with self.assertRaises(frappe.PermissionError):
            job.transition(lc.ACCEPTED, actor_role=lc.DISPATCHER)

        # Claiming a role the user doesn't have is refused.
        frappe.set_user(self.analyst)
        with self.assertRaises(frappe.PermissionError):
            job.transition(lc.CANCELLED, actor_role=lc.DISPATCHER, reason="x")
        with self.assertRaises(frappe.PermissionError):
            lc.require_staff_actor_role()
        frappe.set_user(self.user_a)
        with self.assertRaises(frappe.PermissionError):
            job.transition(lc.CANCELLED, actor_role=lc.MANAGER, reason="x")
        with self.assertRaises(frappe.PermissionError):
            job.transition(lc.ACCEPTED, actor_role=lc.SYSTEM)

    def test_other_riders_job_is_refused(self):
        job = self._job_at(lc.ASSIGNED)  # rider A's
        frappe.set_user(self.user_b)
        with self.assertRaises(frappe.PermissionError):
            job.transition(lc.ACCEPTED, actor_role=lc.RIDER)
        with self.assertRaises(frappe.PermissionError):
            rider_api.apply_rider_action(job.name, "accept", client_event_id=f"x-{self.tag}-1")

    # --- assignment ------------------------------------------------------

    def test_reject_clears_assignment_and_records_history(self):
        job = self._job_at(lc.PENDING_DISPATCH)
        frappe.set_user(self.dispatcher)
        job.transition(lc.ASSIGNED, actor_role=lc.DISPATCHER, rider_profile=self.rider_a)
        ah = frappe.get_all("Assignment History", filters={"delivery_job": job.name},
                            fields=["name", "assignment_status", "driver", "assigned_by"])
        self.assertEqual(len(ah), 1)
        self.assertEqual((ah[0].assignment_status, ah[0].driver, ah[0].assigned_by),
                         ("Assigned", self.emp_a, self.dispatcher))

        frappe.set_user(self.user_a)
        with self.assertRaises(frappe.ValidationError):
            rider_api.apply_rider_action(job.name, "reject", client_event_id=f"rej-{self.tag}-0")
        result = rider_api.apply_rider_action(job.name, "reject", client_event_id=f"rej-{self.tag}-1",
                                              reason="Too far")
        self.assertEqual(result["job"]["status"], lc.PENDING_DISPATCH)
        job.reload()
        self.assertEqual((job.rider_profile, job.driver, job.assigned_employee, job.vehicle),
                         (None, None, None, None))
        ah = frappe.get_doc("Assignment History", ah[0].name)
        self.assertEqual(ah.assignment_status, "Rejected")
        self.assertEqual(ah.reason_for_change, "Too far")
        self.assertIsNotNone(ah.rejected_at)

    def test_unassign_from_assigned_and_accepted_only(self):
        for status in (lc.ASSIGNED, lc.ACCEPTED):
            job = self._job_at(status)
            frappe.set_user(self.dispatcher)
            job.transition(lc.PENDING_DISPATCH, actor_role=lc.DISPATCHER, reason="Reshuffle")
            job.reload()
            self.assertEqual((job.status, job.rider_profile, job.driver), (lc.PENDING_DISPATCH, None, None))
            self.assertEqual(
                frappe.db.get_value("Assignment History", {"delivery_job": job.name}, "assignment_status"),
                "Unassigned",
            )
        job = self._job_at(lc.OUT_FOR_DELIVERY)
        frappe.set_user(self.dispatcher)
        with self.assertRaises(lc.InvalidTransitionError):
            job.transition(lc.PENDING_DISPATCH, actor_role=lc.DISPATCHER, reason="Too late")

    def test_one_active_job_rule_for_standalone_jobs(self):
        frappe.db.set_single_value("Delivery Settings", "allow_multiple_active_deliveries", 0)
        try:
            user, emp, rider = self._make_rider(f"solo{uuid.uuid4().hex[:4]}")
            self._job_at(lc.ASSIGNED, rider=rider)
            second = self._job_at(lc.PENDING_DISPATCH)
            frappe.set_user(self.dispatcher)
            with self.assertRaises(frappe.ValidationError):
                second.transition(lc.ASSIGNED, actor_role=lc.DISPATCHER, rider_profile=rider)
        finally:
            frappe.set_user("Administrator")
            frappe.db.set_single_value("Delivery Settings", "allow_multiple_active_deliveries", 1)

    # --- rider events and idempotency -------------------------------------

    def test_client_event_id_is_applied_once(self):
        job = self._job_at(lc.ASSIGNED)
        frappe.set_user(self.user_a)
        eid = f"evt-{self.tag}-accept"
        first = rider_api.apply_rider_action(job.name, "accept", client_event_id=eid,
                                             device_time="2026-12-04T07:00:00Z", lat=-1.29, lng=36.82)
        second = rider_api.apply_rider_action(job.name, "accept", client_event_id=eid)
        self.assertFalse(first["duplicate"])
        self.assertTrue(second["duplicate"])
        self.assertEqual(first["event_id"], second["event_id"])
        self.assertEqual(second["job"]["status"], lc.ACCEPTED)
        events = [e for e in self._events(job) if e.client_event_id == eid]
        self.assertEqual(len(events), 1)
        # Device time is stored separately, converted to the system timezone (Nairobi = UTC+3).
        self.assertEqual(str(events[0].device_time), "2026-12-04 10:00:00")
        # Same id for a different action is a conflict.
        with self.assertRaises(lc.InvalidTransitionError):
            rider_api.apply_rider_action(job.name, "start", client_event_id=eid)

    def test_reject_replay_after_assignment_cleared(self):
        job = self._job_at(lc.ASSIGNED)
        frappe.set_user(self.user_a)
        eid = f"evt-{self.tag}-reject"
        rider_api.apply_rider_action(job.name, "reject", client_event_id=eid, reason="Sick")
        again = rider_api.apply_rider_action(job.name, "reject", client_event_id=eid, reason="Sick")
        self.assertTrue(again["duplicate"])

    def test_submit_job_event_response_shape(self):
        job = self._job_at(lc.ASSIGNED)
        token = generate_access_token({"email": self.user_a, "username": self.user_a,
                                       "roles": frappe.get_roles(self.user_a)})
        frappe.local.request = frappe._dict(headers={"Authorization": f"Bearer {token}"}, args={})
        ok = rider_api.submit_job_event(job.name, "accept", f"evt-{self.tag}-shape-1")
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["job"]["status"], lc.ACCEPTED)
        self.assertIsNotNone(ok["job"]["timestamps"]["accepted_at"])
        self.assertTrue(ok["event_id"])

        bad = rider_api.submit_job_event(job.name, "arrive", f"evt-{self.tag}-shape-2")
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["error"], "invalid_transition")
        self.assertEqual(bad["job"]["status"], lc.ACCEPTED)
        self.assertEqual(frappe.local.response.http_status_code, 409)

    def test_failure_reason_rules(self):
        job = self._job_at(lc.OUT_FOR_DELIVERY)
        frappe.set_user(self.user_a)
        with self.assertRaises(frappe.ValidationError):
            job.transition(lc.FAILED, actor_role=lc.RIDER)
        with self.assertRaises(frappe.ValidationError):
            job.transition(lc.FAILED, actor_role=lc.RIDER, reason="Rain")
        with self.assertRaises(frappe.ValidationError):
            job.transition(lc.FAILED, actor_role=lc.RIDER, reason="Other")
        job.transition(lc.FAILED, actor_role=lc.RIDER, reason="Other", notes="Gate locked")
        job.reload()
        self.assertEqual((job.status, job.failure_reason), (lc.FAILED, "Other"))
        self.assertIsNotNone(job.failed_at)
        attempts = frappe.get_all("Delivery Attempt", filters={"delivery_job": job.name},
                                  fields=["attempt_status", "failure_reason", "rider"])
        self.assertEqual(len(attempts), 1)
        self.assertEqual(attempts[0].failure_reason, "Other: Gate locked")
        self.assertEqual(attempts[0].rider, self.rider_a)
        self.assertEqual(job.number_of_attempts, 1)

    def test_reattempt_records_a_new_attempt(self):
        job = self._job_at(lc.FAILED)
        frappe.set_user(self.dispatcher)
        job.transition(lc.PENDING_DISPATCH, actor_role=lc.DISPATCHER)
        frappe.set_user("Administrator")
        for step in PATHS[lc.FAILED]:
            job.transition(step, actor_role=lc.SYSTEM,
                           rider_profile=self.rider_b if step == lc.ASSIGNED else None,
                           **NEEDS.get(step, {}))
        job.reload()
        self.assertEqual(job.number_of_attempts, 2)

    # --- runs ------------------------------------------------------------

    def _make_run(self, jobs):
        # Dispatch needs an available rider and a vehicle (Feature I).
        from ledgerctrl.ledgerctrl.doctype.rider_availability.rider_availability import RiderAvailability

        RiderAvailability.set_status(self.rider_a, "Available")
        vehicle = frappe.get_doc({
            "doctype": "Vehicle", "company": frappe.db.get_single_value("Global Defaults", "default_company") or frappe.db.get_value("Company", {}, "name"), "license_plate": "LC" + uuid.uuid4().hex[:6].upper(), "make": "Test",
            "model": "Van", "last_odometer": 0, "fuel_type": "Petrol", "uom": "Unit",
        }).insert(ignore_permissions=True).name
        return frappe.get_doc({
            "doctype": "Delivery Batch", "batch_id": f"LC-RUN-{uuid.uuid4().hex[:8]}",
            "batch_date": nowdate(), "company": self.company,
            "assigned_rider": self.rider_a, "assigned_employee": self.emp_a, "assigned_vehicle": vehicle,
            "jobs": [{"delivery_job": j.name, "stop_sequence": i + 1} for i, j in enumerate(jobs)],
        }).insert(ignore_permissions=True)

    def test_run_roll_up(self):
        j1, j2 = self._new_job(), self._new_job()
        run = self._make_run([j1, j2])
        self.assertEqual(run.batch_status, lc.RUN_DRAFT)
        frappe.set_user(self.dispatcher)
        run.dispatch(confirm=True)  # items have no weight: confirm the warning
        run.reload()
        self.assertEqual(run.batch_status, lc.RUN_ASSIGNED)
        self.assertEqual(
            frappe.db.get_value("Assignment History", {"delivery_job": j1.name}, "assigned_via"), "Batch"
        )

        frappe.set_user(self.user_a)
        for job in (j1, j2):
            job.reload()
            job.transition(lc.ACCEPTED, actor_role=lc.RIDER)
        j1.transition(lc.OUT_FOR_DELIVERY, actor_role=lc.RIDER)
        run.reload()
        self.assertEqual(run.batch_status, lc.RUN_IN_PROGRESS)
        frappe.set_user(self.dispatcher)
        with self.assertRaises(lc.InvalidTransitionError):
            run.cancel_run("Too late")

        frappe.set_user(self.user_a)
        j1.transition(lc.ARRIVED, actor_role=lc.RIDER)
        j1.transition(lc.DELIVERED, actor_role=lc.RIDER, _via_pod=True)
        j2.transition(lc.OUT_FOR_DELIVERY, actor_role=lc.RIDER)
        j2.transition(lc.FAILED, actor_role=lc.RIDER, reason="Customer unavailable")
        run.reload()
        self.assertEqual(run.batch_status, lc.RUN_IN_PROGRESS)  # Failed isn't terminal
        j2.transition(lc.RETURNED, actor_role=lc.RIDER)
        run.reload()
        self.assertEqual(run.batch_status, lc.RUN_COMPLETED)
        self.assertEqual((run.completed_jobs, run.failed_jobs), (1, 1))

    def test_run_cancel_unassigns_its_jobs(self):
        j1, j2 = self._new_job(), self._new_job()
        run = self._make_run([j1, j2])
        frappe.set_user(self.dispatcher)
        run.dispatch(confirm=True)  # items have no weight: confirm the warning
        frappe.set_user(self.user_a)
        j1.reload()
        j1.transition(lc.ACCEPTED, actor_role=lc.RIDER)
        frappe.set_user(self.dispatcher)
        run.reload()
        run.cancel_run("Van broke down")
        run.reload()
        self.assertEqual(run.batch_status, lc.RUN_CANCELLED)
        for job in (j1, j2):
            job.reload()
            self.assertEqual((job.status, job.rider_profile, job.delivery_batch),
                             (lc.PENDING_DISPATCH, None, None))

    # --- GPS -------------------------------------------------------------

    def test_gps_only_for_own_job_on_the_road(self):
        own = self._job_at(lc.ASSIGNED)
        other = self._job_at(lc.OUT_FOR_DELIVERY, rider=self.rider_b)
        frappe.set_user(self.user_a)
        with self.assertRaises(frappe.PermissionError) as denied:
            update_location(-1.29, 36.82, delivery_job=other.name)
        self.assertEqual(denied.exception.http_status_code, 403)
        with self.assertRaises(lc.InvalidTransitionError) as conflict:
            update_location(-1.29, 36.82, delivery_job=own.name)
        self.assertEqual(conflict.exception.http_status_code, 409)
        self.assertEqual(frappe.db.count("GPS Log", {"delivery_job": own.name}), 0)

        frappe.set_user("Administrator")
        own.transition(lc.ACCEPTED, actor_role=lc.SYSTEM)
        own.transition(lc.OUT_FOR_DELIVERY, actor_role=lc.SYSTEM)
        frappe.set_user(self.user_a)
        result = update_location(-1.29, 36.82, accuracy=5, delivery_job=own.name)
        self.assertTrue(result["gps_logged"])
        log = frappe.get_all("GPS Log", filters={"delivery_job": own.name},
                             fields=["location_accuracy", "driver"])
        self.assertEqual(len(log), 1)
        self.assertEqual((log[0].location_accuracy, log[0].driver), (5, self.emp_a))

    def test_location_without_job_writes_no_gps_log(self):
        frappe.set_user(self.user_a)
        before = frappe.db.count("GPS Log")
        result = update_location(-1.3, 36.8)
        self.assertFalse(result["gps_logged"])
        self.assertEqual(frappe.db.count("GPS Log"), before)
        # Out for Delivery made rider A Busy (own record); its location was updated.
        avail = frappe.db.get_value(
            "Rider Availability", {"rider": self.rider_a}, ["last_location_latitude"],
            order_by="effective_from desc, creation desc",
        )
        if avail is not None:
            self.assertEqual(avail, -1.3)

    # --- Delivery Note rule ----------------------------------------------

    def test_delivery_never_changes_the_delivery_note(self):
        dn = frappe.get_doc({
            "doctype": "Delivery Note", "customer": self.customer, "company": self.company,
            "posting_date": nowdate(), "items": [{"item_code": self.item, "qty": 1, "rate": 100}],
        })
        dn.insert(ignore_permissions=True)
        dn.submit()
        before = frappe.db.get_value("Delivery Note", dn.name, ["status", "docstatus", "modified"], as_dict=True)
        if frappe.get_meta("Delivery Note").get_field("custom_otp_code"):
            self.assertFalse(frappe.db.get_value("Delivery Note", dn.name, "custom_otp_code"),
                             "Delivery Notes no longer get a delivery code")

        job = self._new_job(delivery_note=dn.name)
        for step in PATHS[lc.ARRIVED]:
            job.transition(step, actor_role=lc.SYSTEM,
                           rider_profile=self.rider_a if step == lc.ASSIGNED else None)

        frappe.set_user(self.user_a)
        retired = close_dn_with_otp(dn.name, "123456")
        self.assertEqual((retired["ok"], retired["error"]), (False, "deprecated"))
        frappe.local.response.http_status_code = 200
        result = submit_proof_of_delivery(job.name, client_event_id=f"pod-{self.tag}",
                                          recipient_name="Receiver")
        self.assertEqual(result["job_status"], lc.DELIVERED)
        frappe.set_user("Administrator")

        after = frappe.db.get_value("Delivery Note", dn.name, ["status", "docstatus", "modified"], as_dict=True)
        self.assertEqual(before, after)
        job.reload()
        self.assertEqual(job.status, lc.DELIVERED)
        self.assertIsNotNone(job.completed_at)
        pod = frappe.get_doc("Proof of Delivery", result["pod"])
        self.assertEqual((pod.verification_method, pod.outcome), ("Not required", lc.DELIVERED))
        self.assertTrue(pod.delivery_attempt)

    def test_partially_delivered_outcome(self):
        job = self._job_at(lc.ARRIVED)
        frappe.set_user(self.user_a)
        result = submit_proof_of_delivery(job.name, client_event_id=f"pd-{self.tag}",
                                          recipient_name="Receiver", outcome=lc.PARTIALLY_DELIVERED,
                                          items=[{"item": job.items[0].name, "delivered_qty": 1}])
        self.assertEqual(result["job_status"], lc.PARTIALLY_DELIVERED)
        other = self._job_at(lc.ARRIVED)
        frappe.set_user(self.user_a)
        with self.assertRaises(frappe.ValidationError):
            submit_proof_of_delivery(other.name, client_event_id=f"pd2-{self.tag}",
                                     recipient_name="Receiver", outcome="Completed")

    # --- patch and source rule -------------------------------------------

    def test_patch_converts_old_statuses(self):
        from ledgerctrl.patches import retail_lifecycle_statuses as patch

        jobs = {old: self._new_job() for old in ["Pending", "Dispatched", "En Route", "In Progress",
                                                 "Completed", "Failed", "Cancelled", "Accepted"]}
        for old, job in jobs.items():
            frappe.db.sql("UPDATE `tabDelivery Job` SET status=%s WHERE name=%s", (old, job.name))
        run = self._make_run([self._new_job()])
        frappe.db.sql("UPDATE `tabDelivery Batch` SET batch_status='Ready' WHERE name=%s", run.name)

        patch.execute()
        patch.execute()  # idempotent

        expected = {"Pending": lc.PENDING_DISPATCH, "Dispatched": lc.ASSIGNED, "En Route": lc.OUT_FOR_DELIVERY,
                    "In Progress": lc.ARRIVED, "Completed": lc.DELIVERED, "Failed": lc.FAILED,
                    "Cancelled": lc.CANCELLED, "Accepted": lc.ACCEPTED}
        for old, job in jobs.items():
            self.assertEqual(frappe.db.get_value("Delivery Job", job.name, "status"), expected[old], old)
        self.assertEqual(frappe.db.get_value("Delivery Batch", run.name, "batch_status"), lc.RUN_DRAFT)

    def test_no_direct_status_writes_outside_the_lifecycle(self):
        """Only DeliveryJob.transition (and the data patch) may write Delivery Job.status."""
        app_root = frappe.get_app_path("ledgerctrl")
        allowed = {
            os.path.join(app_root, "ledgerctrl", "doctype", "delivery_job", "delivery_job.py"),
            os.path.join(app_root, "patches", "retail_lifecycle_statuses.py"),
        }
        patterns = [
            re.compile(r"""set_value\(\s*["']Delivery Job["'][^)]*["']status["']""", re.S),
            re.compile(r"""tabDelivery Job`\s+SET\s+status""", re.I),
            re.compile(r"""["']doctype["']\s*:\s*["']Delivery Job["'][^}]*["']status["']\s*:""", re.S),
        ]
        offenders = []
        for root, _dirs, files in os.walk(app_root):
            if "node_modules" in root or os.sep + "tests" in root:
                continue
            for name in files:
                path = os.path.join(root, name)
                if not name.endswith(".py") or path in allowed:
                    continue
                text = open(path).read()
                offenders += [f"{path}: {p.pattern}" for p in patterns if p.search(text)]
        self.assertEqual(offenders, [])
