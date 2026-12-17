"""Command Center list pages: the status lists in frontend lib/status.js match
lifecycle.py, link filters filter by value and show labels, the Delivery
Runs list shows runs in every status, and the Delivery Jobs tab filters.

Rolled back by IntegrationTestCase.
"""

import inspect
import json
import os
import re
import uuid
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import nowdate

from ledgerctrl.ledgerctrl import lifecycle as lc
from ledgerctrl.ledgerctrl.api import command_center_api as cc
from ledgerctrl.ledgerctrl.api import runs_api
from ledgerctrl.ledgerctrl.doctype.rider_availability.rider_availability import RiderAvailability

list_doctype = inspect.unwrap(cc.list_doctype)
filter_options = inspect.unwrap(cc.get_filter_options)
save_run = inspect.unwrap(runs_api.save_run)

RUN_FIELDS = "name,batch_id,batch_date,assigned_rider,batch_status,total_jobs,delivery_zone,company"


def js_constants(path):
    """{NAME: value} for `export const NAME = [...]` / `= '...'` in a JS file."""
    src = open(path).read()
    out = {}
    for name, body in re.findall(r"export const (\w+) = \[([^\]]*)\]", src):
        out[name] = re.findall(r"'([^']*)'", body)
    for name, value in re.findall(r"export const (\w+) = '([^']*)'", src):
        out[name] = value
    return out


class TestCommandCenterLists(IntegrationTestCase):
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
        cls.customer = frappe.get_doc({
            "doctype": "Customer", "customer_name": f"List Cust {cls.tag}", "customer_type": "Individual",
            "customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
            "territory": frappe.db.get_value("Territory", {"is_group": 0}, "name"),
        }).insert(ignore_permissions=True).name
        user = frappe.get_doc({
            "doctype": "User", "email": f"list-rider-{cls.tag}@example.com", "first_name": "List",
            "send_welcome_email": 0, "roles": [{"role": "Driver"}],
        }).insert(ignore_permissions=True).name
        emp = frappe.get_doc({
            "doctype": "Employee", "first_name": "List", "last_name": cls.tag, "company": cls.company,
            "status": "Active", "gender": frappe.db.get_value("Gender", {}, "name") or "Male",
            "date_of_birth": "1995-01-01", "date_of_joining": nowdate(), "user_id": user,
        }).insert(ignore_permissions=True).name
        cls.rider_name = f"List Rider {cls.tag}"
        cls.rider = frappe.get_doc({
            "doctype": "Rider Profile", "rider_name": cls.rider_name, "employee": emp,
            "company": cls.company, "employment_status": "Active",
        }).insert(ignore_permissions=True).name

    def setUp(self):
        frappe.set_user("Administrator")
        self._commit = patch.object(frappe.db, "commit", lambda *a, **k: None)
        self._commit.start()
        RiderAvailability.set_status(self.rider, "Available")

    def tearDown(self):
        self._commit.stop()
        super().tearDown()

    def _job(self, *steps):
        job = frappe.get_doc({
            "doctype": "Delivery Job", "customer": self.customer, "company": self.company,
            "scheduled_date": nowdate(), "address_display": "1 List Street",
        }).insert(ignore_permissions=True)
        for step in steps:
            job.transition(step, actor_role=lc.SYSTEM, rider_profile=self.rider if step == lc.ASSIGNED else None,
                           reason="Wrong address" if step == lc.FAILED else ("Test" if step == lc.CANCELLED else None),
                           _via_pod=step in lc.DELIVERED_STATUSES)
        return job.name

    def _vehicle(self):
        return frappe.get_doc({
            "doctype": "Vehicle", "company": frappe.db.get_single_value("Global Defaults", "default_company") or frappe.db.get_value("Company", {}, "name"), "license_plate": "LST" + uuid.uuid4().hex[:6].upper(), "make": "Test",
            "model": "Van", "last_odometer": 0, "fuel_type": "Petrol", "uom": "Unit",
        }).insert(ignore_permissions=True).name

    def test_status_js_matches_lifecycle(self):
        path = os.path.join(frappe.get_app_path("ledgerctrl"), "frontend", "src", "lib", "status.js")
        js = js_constants(os.path.normpath(path))
        self.assertEqual(js["JOB_STATUSES"], lc.JOB_STATUSES)
        self.assertEqual(js["ACTIVE_JOB_STATUSES"], lc.ACTIVE_STATUSES)
        self.assertEqual(js["TERMINAL_JOB_STATUSES"], lc.TERMINAL_STATUSES)
        self.assertEqual(js["DELIVERED_JOB_STATUSES"], lc.DELIVERED_STATUSES)
        self.assertEqual(js["FAILED_RETURNED_STATUSES"], [lc.FAILED, lc.RETURNED])
        self.assertEqual(js["PENDING_DISPATCH"], lc.PENDING_DISPATCH)
        self.assertEqual(js["CANCELLED"], lc.CANCELLED)
        self.assertEqual(js["RUN_STATUSES"], [lc.RUN_DRAFT, lc.RUN_ASSIGNED, lc.RUN_IN_PROGRESS,
                                              lc.RUN_COMPLETED, lc.RUN_CANCELLED])

    def test_link_filter_pairs_give_value_and_label(self):
        res = filter_options("Rider Profile", "rider_name")
        self.assertIn({"value": self.rider, "label": self.rider_name}, res["pairs"])
        self.assertIn(self.rider_name, res["options"])
        select = filter_options("Delivery Batch", "batch_status")
        self.assertIn({"value": lc.RUN_DRAFT, "label": lc.RUN_DRAFT}, select["pairs"])

    def test_runs_list_shows_every_status_and_filters_by_rider(self):
        vehicle = self._vehicle()
        draft = save_run(jobs=[self._job()], rider=self.rider, vehicle=vehicle)["run"]["name"]
        active = save_run(jobs=[self._job()], rider=self.rider, vehicle=vehicle)["run"]["name"]
        frappe.get_doc("Delivery Batch", active).dispatch(actor_role=lc.SYSTEM, confirm=True)
        cancelled = save_run(jobs=[self._job()], rider=self.rider, vehicle=vehicle)["run"]["name"]
        frappe.get_doc("Delivery Batch", cancelled).cancel_run("test", actor_role=lc.SYSTEM)
        done = save_run(jobs=[self._job()], rider=self.rider, vehicle=self._vehicle())["run"]["name"]
        frappe.get_doc("Delivery Batch", done).dispatch(actor_role=lc.SYSTEM, confirm=True)
        job = frappe.get_doc("Delivery Job", frappe.db.get_value("Delivery Batch Item", {"parent": done}, "delivery_job"))
        for step in (lc.ACCEPTED, lc.OUT_FOR_DELIVERY, lc.ARRIVED, lc.DELIVERED):
            job.transition(step, actor_role=lc.SYSTEM, _via_pod=step == lc.DELIVERED)

        res = list_doctype("Delivery Batch", filters=json.dumps({"assigned_rider": self.rider}),
                           fields=RUN_FIELDS, order_by="batch_date desc, creation desc")
        statuses = {r["name"]: r["batch_status"] for r in res["data"]}
        # (Other tests in this class may add runs for the same rider.)
        expected = {draft: lc.RUN_DRAFT, active: lc.RUN_ASSIGNED, cancelled: lc.RUN_CANCELLED, done: lc.RUN_COMPLETED}
        self.assertEqual({k: statuses.get(k) for k in expected}, expected)
        self.assertEqual(res["total"], len(statuses))

    def test_delivery_job_tabs(self):
        free = self._job()
        reserved = self._job()
        save_run(jobs=[reserved], rider=self.rider, vehicle=self._vehicle())
        assigned = self._job(lc.ASSIGNED)
        out = self._job(lc.ASSIGNED, lc.ACCEPTED, lc.OUT_FOR_DELIVERY)
        delivered = self._job(lc.ASSIGNED, lc.ACCEPTED, lc.OUT_FOR_DELIVERY, lc.ARRIVED, lc.DELIVERED)
        failed = self._job(lc.ASSIGNED, lc.ACCEPTED, lc.OUT_FOR_DELIVERY, lc.FAILED)
        returned = self._job(lc.ASSIGNED, lc.ACCEPTED, lc.OUT_FOR_DELIVERY, lc.FAILED, lc.RETURNED)
        cancelled = self._job(lc.CANCELLED)
        mine = {free, reserved, assigned, out, delivered, failed, returned, cancelled}

        # Same filters as pageConfigs.jsx deliveries.tabs.
        tabs = {
            "pending": ({"status": lc.PENDING_DISPATCH, "delivery_batch": ["is", "not set"]}, {free}),
            "draft_run": ({"status": lc.PENDING_DISPATCH, "delivery_batch": ["is", "set"]}, {reserved}),
            "dispatched": ({"status": ["in", lc.ACTIVE_STATUSES]}, {assigned, out}),
            "delivered": ({"status": ["in", lc.DELIVERED_STATUSES]}, {delivered}),
            "failed": ({"status": ["in", [lc.FAILED, lc.RETURNED]]}, {failed, returned}),
            "cancelled": ({"status": lc.CANCELLED}, {cancelled}),
            "all": ({}, mine),
        }
        for key, (filters, expected) in tabs.items():
            filters = dict(filters, customer=self.customer)
            rows = list_doctype("Delivery Job", filters=json.dumps(filters), fields="name,delivery_batch",
                                limit_page_length=500)["data"]
            self.assertEqual({r["name"] for r in rows}, expected, key)
