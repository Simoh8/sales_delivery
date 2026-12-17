"""Delivery Runs (Feature I): build, order, dispatch, add/remove stops,
cancel, roll-up, vehicle capacity and status, and the rider run endpoints.

All data is created here and rolled back by IntegrationTestCase.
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
from ledgerctrl.ledgerctrl.api import rider_api
from ledgerctrl.ledgerctrl.api import runs_api
from ledgerctrl.ledgerctrl.doctype.delivery_job.delivery_job import DeliveryJob
from ledgerctrl.ledgerctrl.doctype.rider_availability.rider_availability import RiderAvailability

save_run = inspect.unwrap(runs_api.save_run)
dispatch_run = inspect.unwrap(runs_api.dispatch_run)
add_jobs_to_run = inspect.unwrap(runs_api.add_jobs_to_run)
remove_job_from_run = inspect.unwrap(runs_api.remove_job_from_run)
cancel_run = inspect.unwrap(runs_api.cancel_run)
get_run = inspect.unwrap(runs_api.get_run)
get_run_candidates = inspect.unwrap(runs_api.get_run_candidates)
dispatch_board = inspect.unwrap(cc.get_dispatch_board_data)
assign_delivery = inspect.unwrap(cc.assign_delivery)
get_my_runs = inspect.unwrap(rider_api.get_my_runs)
get_my_deliveries = inspect.unwrap(rider_api.get_my_deliveries)


class TestDeliveryRuns(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")
        cls.tag = uuid.uuid4().hex[:6]
        cls.company = (
            frappe.db.get_single_value("Global Defaults", "default_company")
            or frappe.db.get_value("Company", {}, "name")
        )
        frappe.db.set_single_value("Delivery Settings", {
            "allow_multiple_active_deliveries": 1, "require_otp": 0,
            "store_latitude": 0, "store_longitude": 0,
        })
        cls.dispatcher = cls._user("disp", "Dispatcher")
        cls.analyst = cls._user("analyst", "Delivery Analyst")
        cls.customer = frappe.get_doc({
            "doctype": "Customer", "customer_name": f"Run Cust {cls.tag}", "customer_type": "Individual",
            "customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
            "territory": frappe.db.get_value("Territory", {"is_group": 0}, "name"),
        }).insert(ignore_permissions=True).name
        group = frappe.db.get_value("Item Group", {"is_group": 0}, "name")

        def item(code, **kw):
            frappe.get_doc({"doctype": "Item", "item_code": code, "item_name": code, "item_group": group,
                            "stock_uom": "Nos", "is_stock_item": 0, **kw}).insert(ignore_permissions=True)
            return code

        cls.heavy = item(f"Run Heavy {cls.tag}", weight_per_unit=10, weight_uom="Kg")      # 10 kg each
        cls.light = item(f"Run Light {cls.tag}", weight_per_unit=500, weight_uom="Gram")   # 0.5 kg each
        cls.unweighed = item(f"Run NoWeight {cls.tag}")
        cls.user_a, cls.rider_a = cls._rider("a")
        cls.user_b, cls.rider_b = cls._rider("b")

    def setUp(self):
        frappe.set_user("Administrator")
        self._commit = patch.object(frappe.db, "commit", lambda *a, **k: None)
        self._commit.start()
        for r in (self.rider_a, self.rider_b):
            RiderAvailability.set_status(r, "Available")

    def tearDown(self):
        self._commit.stop()
        frappe.set_user("Administrator")
        super().tearDown()

    # --- fixtures ------------------------------------------------------

    @classmethod
    def _user(cls, key, role):
        return frappe.get_doc({
            "doctype": "User", "email": f"run-{key}-{cls.tag}@example.com", "first_name": f"Run {key}",
            "send_welcome_email": 0, "roles": [{"role": role}],
        }).insert(ignore_permissions=True).name

    @classmethod
    def _rider(cls, key):
        user = cls._user(key, "Driver")
        emp = frappe.get_doc({
            "doctype": "Employee", "first_name": "Run", "last_name": f"{key}-{cls.tag}",
            "company": cls.company, "status": "Active",
            "gender": frappe.db.get_value("Gender", {}, "name") or "Male",
            "date_of_birth": "1995-01-01", "date_of_joining": nowdate(), "user_id": user,
        }).insert(ignore_permissions=True).name
        rider = frappe.get_doc({
            "doctype": "Rider Profile", "rider_name": f"Run Rider {key} {cls.tag}", "employee": emp,
            "company": cls.company, "employment_status": "Active",
        }).insert(ignore_permissions=True).name
        return user, rider

    def _vehicle(self, capacity=None, status=None):
        v = frappe.get_doc({
            "doctype": "Vehicle", "company": frappe.db.get_single_value("Global Defaults", "default_company") or frappe.db.get_value("Company", {}, "name"), "license_plate": "RUN" + uuid.uuid4().hex[:6].upper(), "make": "Test",
            "model": "Van", "last_odometer": 0, "fuel_type": "Petrol", "uom": "Unit",
            "custom_capacity_kg": capacity or 0, "custom_vehicle_status": status or runs.VEHICLE_AVAILABLE,
        }).insert(ignore_permissions=True)
        return v.name

    def _job(self, items=None, address=True, **kw):
        frappe.set_user("Administrator")
        items = items if items is not None else [(self.heavy, 1)]
        return frappe.get_doc({
            "doctype": "Delivery Job", "customer": self.customer, "company": self.company,
            "scheduled_date": nowdate(),
            "address_display": "1 Test Street, Nairobi" if address else None,
            "items": [{"item_code": c, "item_name": c, "qty": q, "uom": "Nos", "rate": 10, "amount": 10 * q}
                      for c, q in items],
            **kw,
        }).insert(ignore_permissions=True).name

    def _run(self, jobs, rider=None, vehicle=None, capacity=100):
        frappe.set_user(self.dispatcher)
        vehicle = vehicle if vehicle is not None else self._vehicle(capacity=capacity)
        res = save_run(jobs=jobs, rider=rider or self.rider_a, vehicle=vehicle, batch_date=nowdate())
        return res["run"]["name"]

    def _status(self, job):
        return frappe.db.get_value("Delivery Job", job, ["status", "rider_profile", "delivery_batch"], as_dict=True)

    def _stops(self, run):
        return [tuple(r) for r in frappe.get_all(
            "Delivery Batch Item", filters={"parent": run}, fields=["delivery_job", "stop_sequence"],
            order_by="idx asc", as_list=True)]

    def _walk(self, job, *steps):
        frappe.set_user("Administrator")
        doc = frappe.get_doc("Delivery Job", job)
        for step in steps:
            doc.transition(step, actor_role=lc.SYSTEM,
                           reason="Wrong address" if step == lc.FAILED else None,
                           _via_pod=step in lc.DELIVERED_STATUSES)

    # --- Draft ------------------------------------------------------------

    def test_draft_add_remove_reorder(self):
        a, b, c = self._job(), self._job(), self._job()
        run = self._run([a, b, c])
        self.assertEqual(self._stops(run), [(a, 1), (b, 2), (c, 3)])
        for j in (a, b, c):
            self.assertEqual(self._status(j), {"status": lc.PENDING_DISPATCH, "rider_profile": None, "delivery_batch": run})

        res = save_run(run=run, jobs=[c, a], rider=self.rider_a, vehicle=None)
        self.assertEqual([s["name"] for s in res["run"]["stops"]], [c, a])
        self.assertEqual(self._stops(run), [(c, 1), (a, 2)])
        self.assertIsNone(self._status(b).delivery_batch)  # removed: released

        add_jobs_to_run(run, [b])
        self.assertEqual(self._stops(run), [(c, 1), (a, 2), (b, 3)])
        remove_job_from_run(run, a)
        self.assertEqual(self._stops(run), [(c, 1), (b, 2)])
        self.assertIsNone(self._status(a).delivery_batch)

    def test_reserved_jobs_are_not_unassigned(self):
        reserved, free = self._job(), self._job()
        self._run([reserved])
        frappe.set_user("Administrator")
        unassigned = {j.name for j in dispatch_board()["unassigned_jobs"]}
        self.assertIn(free, unassigned)
        self.assertNotIn(reserved, unassigned)
        candidates = {j.name for j in get_run_candidates()["jobs"]}
        self.assertIn(free, candidates)
        self.assertNotIn(reserved, candidates)
        frappe.set_user(self.dispatcher)
        with self.assertRaises(lc.InvalidTransitionError):
            assign_delivery(reserved, self.rider_b)

    def test_job_can_join_a_new_run_after_its_run_is_cancelled(self):
        a, b = self._job(), self._job()
        run = self._run([a, b])
        cancel_run(run, "Plans changed")
        self.assertIsNone(self._status(a).delivery_batch)
        run2 = self._run([a])  # Batch Item rows aren't named after the job any more
        self.assertEqual(self._status(a).delivery_batch, run2)

    def test_draft_refuses_jobs_that_are_assigned_or_in_another_run(self):
        assigned = self._job()
        frappe.set_user("Administrator")
        frappe.get_doc("Delivery Job", assigned).transition(lc.ASSIGNED, actor_role=lc.SYSTEM, rider_profile=self.rider_b)
        with self.assertRaises(lc.InvalidTransitionError):
            self._run([assigned])
        other = self._job()
        self._run([other])
        with self.assertRaises(frappe.ValidationError):
            self._run([other])

    def test_cancelled_job_leaves_a_draft_run(self):
        a, b = self._job(), self._job()
        run = self._run([a, b])
        frappe.set_user("Administrator")
        frappe.get_doc("Delivery Job", b).transition(lc.CANCELLED, actor_role=lc.SYSTEM, reason="DN cancelled")
        self.assertEqual(self._stops(run), [(a, 1)])

    # --- dispatch -----------------------------------------------------------

    def test_dispatch_assigns_every_stop_and_the_vehicle(self):
        a, b = self._job(), self._job()
        run = self._run([a, b], capacity=100)
        res = dispatch_run(run)
        self.assertTrue(res["dispatched"])
        self.assertEqual(res["run"]["status"], lc.RUN_ASSIGNED)
        vehicle = res["run"]["vehicle"]["vehicle"]
        for j in (a, b):
            st = self._status(j)
            self.assertEqual((st.status, st.rider_profile, st.delivery_batch), (lc.ASSIGNED, self.rider_a, run))
            self.assertEqual(frappe.db.get_value("Delivery Job", j, "vehicle"), vehicle)
        self.assertEqual(runs.vehicle_status(vehicle), runs.VEHICLE_ASSIGNED)

    def test_dispatch_is_atomic(self):
        a, b = self._job(), self._job()
        run = self._run([a, b])
        vehicle = frappe.db.get_value("Delivery Batch", run, "assigned_vehicle")
        # One stop no longer valid: nothing changes.
        frappe.db.set_value("Delivery Job", b, "rider_profile", self.rider_b)
        with self.assertRaises(lc.InvalidTransitionError):
            dispatch_run(run)
        frappe.db.set_value("Delivery Job", b, "rider_profile", None)
        self.assertEqual(self._status(a).status, lc.PENDING_DISPATCH)

        # A failure half-way through rolls back the stops already assigned.
        real = DeliveryJob.transition
        calls = []

        def flaky(doc, new_status, **kw):
            calls.append(doc.name)
            if len(calls) == 2:
                raise frappe.ValidationError("boom")
            return real(doc, new_status, **kw)

        with patch.object(DeliveryJob, "transition", flaky), self.assertRaises(frappe.ValidationError):
            dispatch_run(run)
        self.assertEqual(self._status(a), {"status": lc.PENDING_DISPATCH, "rider_profile": None, "delivery_batch": run})
        self.assertFalse(frappe.db.exists("Assignment History", {"delivery_job": a}))
        self.assertEqual(frappe.db.get_value("Delivery Batch", run, "batch_status"), lc.RUN_DRAFT)
        self.assertEqual(runs.vehicle_status(vehicle), runs.VEHICLE_AVAILABLE)

    def test_capacity_blocks_when_over(self):
        a, b = self._job([(self.heavy, 1)]), self._job([(self.heavy, 1)])  # 20 kg
        run = self._run([a, b], capacity=15)
        with self.assertRaises(runs.CapacityError) as ctx:
            dispatch_run(run, confirm=1)
        self.assertIn("20.0 kg", str(ctx.exception))
        self.assertEqual(self._status(a).status, lc.PENDING_DISPATCH)

    def test_weight_in_kg_and_unknown_weight_warns(self):
        a = self._job([(self.light, 4), (self.unweighed, 1)])  # 2 kg + unknown
        run = self._run([a], capacity=100)
        summary = get_run(run)["run"]["summary"]
        self.assertEqual(summary["weight_kg"], 2.0)
        self.assertEqual(summary["weight_unknown_count"], 1)
        self.assertEqual(summary["qty_by_uom"], {"Nos": 5.0})
        res = dispatch_run(run)
        self.assertTrue(res["needs_confirmation"])
        self.assertEqual([w["code"] for w in res["warnings"]], ["weight_unknown"])
        self.assertEqual(frappe.db.get_value("Delivery Batch", run, "batch_status"), lc.RUN_DRAFT)
        self.assertTrue(dispatch_run(run, confirm=1)["dispatched"])

    def test_no_capacity_set_warns(self):
        run = self._run([self._job()], capacity=0)
        res = dispatch_run(run)
        self.assertEqual([w["code"] for w in res["warnings"]], ["no_capacity"])
        self.assertTrue(dispatch_run(run, confirm=1)["dispatched"])

    def test_no_address_needs_confirmation(self):
        a = self._job(address=False)
        run = self._run([a])
        stop = get_run(run)["run"]["stops"][0]
        self.assertTrue(stop["no_address"])
        res = dispatch_run(run)
        self.assertEqual(res["warnings"][0]["code"], "no_address")
        self.assertEqual(res["warnings"][0]["jobs"], [a])
        self.assertTrue(dispatch_run(run, confirm=1)["dispatched"])

    def test_rider_must_be_available(self):
        for status in ("Offline", "On Break"):
            run = self._run([self._job()])
            frappe.set_user("Administrator")
            RiderAvailability.set_status(self.rider_a, status)
            frappe.set_user(self.dispatcher)
            with self.assertRaises(frappe.ValidationError):
                dispatch_run(run, confirm=1)
            self.assertEqual(frappe.db.get_value("Delivery Batch", run, "batch_status"), lc.RUN_DRAFT)
            cancel_run(run, "test")
        frappe.set_user("Administrator")
        RiderAvailability.set_status(self.rider_a, "Busy")
        run = self._run([self._job()])
        self.assertTrue(dispatch_run(run, confirm=1)["dispatched"])

    def test_vehicle_must_be_usable(self):
        run = self._run([self._job()], vehicle=self._vehicle(capacity=100, status=runs.VEHICLE_MAINTENANCE))
        with self.assertRaises(frappe.ValidationError):
            dispatch_run(run, confirm=1)
        run_novehicle = self._run([self._job()], vehicle="")
        with self.assertRaises(frappe.ValidationError):
            dispatch_run(run_novehicle, confirm=1)

        van = self._vehicle(capacity=100)
        first = self._run([self._job()], vehicle=van)
        dispatch_run(first, confirm=1)
        second = self._run([self._job()], rider=self.rider_b, vehicle=van)
        with self.assertRaises(frappe.ValidationError) as ctx:
            dispatch_run(second, confirm=1)
        self.assertIn(first, str(ctx.exception))

    def test_run_jobs_are_exempt_from_the_one_active_job_rule(self):
        frappe.db.set_single_value("Delivery Settings", "allow_multiple_active_deliveries", 0)
        try:
            standalone = self._job()
            frappe.set_user("Administrator")
            frappe.get_doc("Delivery Job", standalone).transition(lc.ASSIGNED, actor_role=lc.SYSTEM,
                                                                  rider_profile=self.rider_a)
            run = self._run([self._job(), self._job()])
            self.assertTrue(dispatch_run(run, confirm=1)["dispatched"])
            # A standalone job is still refused.
            other = self._job()
            frappe.set_user(self.dispatcher)
            with self.assertRaises(frappe.ValidationError):
                assign_delivery(other, self.rider_a)
        finally:
            frappe.db.set_single_value("Delivery Settings", "allow_multiple_active_deliveries", 1)

    # --- dispatched runs ----------------------------------------------------------

    def test_remove_job_from_assigned_and_in_progress_run(self):
        a, b, c = self._job(), self._job(), self._job()
        run = self._run([a, b, c])
        dispatch_run(run, confirm=1)
        remove_job_from_run(run, b, "Customer asked for tomorrow")
        self.assertEqual(self._status(b), {"status": lc.PENDING_DISPATCH, "rider_profile": None, "delivery_batch": None})
        self.assertEqual(self._stops(run), [(a, 1), (c, 2)])

        self._walk(a, lc.ACCEPTED, lc.OUT_FOR_DELIVERY)
        self._walk(c, lc.ACCEPTED)
        self.assertEqual(frappe.db.get_value("Delivery Batch", run, "batch_status"), lc.RUN_IN_PROGRESS)
        frappe.set_user(self.dispatcher)
        with self.assertRaises(lc.InvalidTransitionError):
            remove_job_from_run(run, a)  # already out for delivery
        remove_job_from_run(run, c)
        self.assertEqual(self._stops(run), [(a, 1)])
        with self.assertRaises(frappe.ValidationError):
            remove_job_from_run(run, a)  # the only stop

    def test_job_back_to_pending_leaves_the_run(self):
        a, b = self._job(), self._job()
        run = self._run([a, b])
        dispatch_run(run, confirm=1)
        frappe.set_user(self.user_a)
        frappe.get_doc("Delivery Job", a).transition(lc.PENDING_DISPATCH, actor_role=lc.RIDER, reason="Bike broke")
        self.assertIsNone(self._status(a).delivery_batch)
        self.assertEqual(self._stops(run), [(b, 1)])
        # Re-dispatching a failed stop also takes it out, so the run can complete.
        self._walk(b, lc.ACCEPTED, lc.OUT_FOR_DELIVERY, lc.FAILED)
        frappe.set_user(self.dispatcher)
        inspect.unwrap(cc.redispatch_delivery)(b)
        run_doc = frappe.get_doc("Delivery Batch", run)
        self.assertEqual(run_doc.batch_status, lc.RUN_CANCELLED)  # no stops left
        self.assertIn("no stops left", run_doc.notes)

    def test_add_to_assigned_run_assigns_immediately(self):
        a, new = self._job(), self._job()
        run = self._run([a])
        dispatch_run(run, confirm=1)
        res = add_jobs_to_run(run, [new])
        self.assertEqual(res["added"], [new])
        st = self._status(new)
        self.assertEqual((st.status, st.rider_profile, st.delivery_batch), (lc.ASSIGNED, self.rider_a, run))
        self.assertEqual(self._stops(run), [(a, 1), (new, 2)])

    def test_add_to_assigned_run_over_capacity_is_refused(self):
        a = self._job([(self.heavy, 1)])  # 10 kg
        run = self._run([a], capacity=15)
        dispatch_run(run, confirm=1)
        big = self._job([(self.heavy, 1)])  # +10 kg = 20 kg > 15
        with self.assertRaises(runs.CapacityError):
            add_jobs_to_run(run, [big], confirm=1)
        self.assertEqual(self._status(big), {"status": lc.PENDING_DISPATCH, "rider_profile": None, "delivery_batch": None})
        self.assertEqual(self._stops(run), [(a, 1)])

    def test_add_to_assigned_run_checks_rider_and_warns(self):
        a = self._job()
        run = self._run([a])
        dispatch_run(run, confirm=1)
        no_addr = self._job(address=False)
        res = add_jobs_to_run(run, [no_addr])
        self.assertTrue(res["needs_confirmation"])
        self.assertEqual(self._stops(run), [(a, 1)])
        frappe.set_user("Administrator")
        RiderAvailability.set_status(self.rider_a, "On Break")
        frappe.set_user(self.dispatcher)
        with self.assertRaises(frappe.ValidationError):
            add_jobs_to_run(run, [no_addr], confirm=1)
        self.assertEqual(self._stops(run), [(a, 1)])

    def test_cancel_before_in_progress_unassigns_and_frees_vehicle(self):
        a, b = self._job(), self._job()
        run = self._run([a, b])
        dispatch_run(run, confirm=1)
        vehicle = frappe.db.get_value("Delivery Batch", run, "assigned_vehicle")
        self._walk(a, lc.ACCEPTED)
        frappe.set_user(self.dispatcher)
        cancel_run(run, "Van broke down")
        for j in (a, b):
            self.assertEqual(self._status(j), {"status": lc.PENDING_DISPATCH, "rider_profile": None, "delivery_batch": None})
        self.assertEqual(frappe.db.get_value("Delivery Batch", run, "batch_status"), lc.RUN_CANCELLED)
        self.assertEqual(runs.vehicle_status(vehicle), runs.VEHICLE_AVAILABLE)
        self.assertEqual(len(self._stops(run)), 2)  # history kept

    def test_cancel_refused_once_in_progress(self):
        a = self._job()
        run = self._run([a])
        dispatch_run(run, confirm=1)
        self._walk(a, lc.ACCEPTED, lc.OUT_FOR_DELIVERY)
        frappe.set_user(self.dispatcher)
        with self.assertRaises(lc.InvalidTransitionError):
            cancel_run(run, "Too late")

    def test_completed_run_frees_vehicle(self):
        a, b = self._job(), self._job()
        run = self._run([a, b])
        dispatch_run(run, confirm=1)
        vehicle = frappe.db.get_value("Delivery Batch", run, "assigned_vehicle")
        self._walk(a, lc.ACCEPTED, lc.OUT_FOR_DELIVERY, lc.ARRIVED, lc.DELIVERED)
        self.assertEqual(runs.vehicle_status(vehicle), runs.VEHICLE_ASSIGNED)
        self._walk(b, lc.ACCEPTED, lc.OUT_FOR_DELIVERY, lc.FAILED, lc.RETURNED)
        self.assertEqual(frappe.db.get_value("Delivery Batch", run, "batch_status"), lc.RUN_COMPLETED)
        self.assertEqual(runs.vehicle_status(vehicle), runs.VEHICLE_AVAILABLE)

    def test_dispatched_run_cant_be_edited_directly(self):
        a, b = self._job(), self._job()
        run = self._run([a])
        dispatch_run(run, confirm=1)
        doc = frappe.get_doc("Delivery Batch", run)
        doc.append("jobs", {"delivery_job": b})
        with self.assertRaises(lc.InvalidTransitionError):
            doc.save(ignore_permissions=True)
        with self.assertRaises(lc.InvalidTransitionError):
            save_run(run=run, jobs=[a, b], rider=self.rider_a)

    # --- standalone assignment and permissions -------------------------------------

    def test_standalone_assign_refuses_maintenance_vehicle(self):
        job = self._job()
        frappe.set_user(self.dispatcher)
        for status in (runs.VEHICLE_MAINTENANCE, runs.VEHICLE_INACTIVE):
            with self.assertRaises(frappe.ValidationError):
                assign_delivery(job, self.rider_a, self._vehicle(status=status))
        self.assertEqual(assign_delivery(job, self.rider_a, self._vehicle())["status"], lc.ASSIGNED)

    def test_only_staff_change_runs_and_riders_cant_write(self):
        job = self._job()
        frappe.set_user(self.analyst)
        with self.assertRaises(frappe.PermissionError):
            save_run(jobs=[job], rider=self.rider_a)
        self.assertFalse(frappe.has_permission("Delivery Batch", "write", user=self.user_a))
        self.assertFalse(frappe.has_permission("Delivery Batch", "read", user=self.user_a), "drivers have no desk access")

    # --- rider endpoints -------------------------------------------------------------

    def test_rider_sees_runs_in_stop_order(self):
        user_c, rider_c = self._rider(f"c{uuid.uuid4().hex[:4]}")  # a rider with no other runs
        RiderAvailability.set_status(rider_c, "Available")
        a, b, standalone = self._job(), self._job(), self._job()
        run = self._run([b, a], rider=rider_c)
        draft = self._run([self._job()], rider=rider_c)  # never shown to the rider
        dispatch_run(run, confirm=1)
        frappe.set_user("Administrator")
        frappe.get_doc("Delivery Job", standalone).transition(lc.ASSIGNED, actor_role=lc.SYSTEM,
                                                              rider_profile=rider_c)

        frappe.set_user(user_c)
        data = get_my_runs()["data"]
        self.assertEqual([r["run"] for r in data], [run])
        self.assertNotIn(draft, [r["run"] for r in data])
        stops = data[0]["stops"]
        self.assertEqual([(s["name"], s["stop_sequence"]) for s in stops], [(b, 1), (a, 2)])
        self.assertEqual(stops[0]["allowed_actions"], ["accept", "reject"])
        self.assertEqual((data[0]["total_stops"], data[0]["remaining"]), (2, 2))

        mine = [j for j in get_my_deliveries(limit=100)["data"] if j["name"] in (a, b, standalone)]
        self.assertEqual([j["name"] for j in mine], [b, a, standalone])
        self.assertEqual([j["stop_sequence"] for j in mine], [1, 2, None])
        self.assertEqual(mine[0]["delivery_batch"], run)

    def test_rider_payloads_carry_the_company_currency(self):
        currency = frappe.get_cached_value("Company", self.company, "default_currency")
        self.assertTrue(currency)
        user_c, rider_c = self._rider(f"c{uuid.uuid4().hex[:4]}")
        RiderAvailability.set_status(rider_c, "Available")
        a, standalone = self._job(), self._job()
        run = self._run([a], rider=rider_c)
        dispatch_run(run, confirm=1)
        frappe.set_user("Administrator")
        frappe.get_doc("Delivery Job", standalone).transition(lc.ASSIGNED, actor_role=lc.SYSTEM,
                                                              rider_profile=rider_c)

        frappe.set_user(user_c)
        data = get_my_runs()["data"]
        self.assertEqual(data[0]["currency"], currency)
        self.assertEqual([s["currency"] for s in data[0]["stops"]], [currency])
        jobs = {j["name"]: j for j in get_my_deliveries(limit=100)["data"]}
        self.assertEqual((jobs[a]["currency"], jobs[standalone]["currency"]), (currency, currency))
        self.assertNotIn("company", jobs[a], "company is used for the currency, not returned")
