"""Feature M: company-level data access (PRD acceptance item 12).

Two companies with their own jobs, rider, vehicle, asset and run. A user
restricted to company A (a User Permission on Company) sees and acts only on
A, in the desk and the Command Center; an unrestricted user sees both;
cross-company assignments are refused. Rolled back after the class.
"""

import inspect
import uuid

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import nowdate

from ledgerctrl.ledgerctrl import companies, roles
from ledgerctrl.ledgerctrl import lifecycle as lc
from ledgerctrl.ledgerctrl import runs
from ledgerctrl.ledgerctrl.api import assets_api, command_center_api as cc, runs_api
from ledgerctrl.ledgerctrl.doctype.rider_availability.rider_availability import RiderAvailability

list_doctype = inspect.unwrap(cc.list_doctype)
dashboard = inspect.unwrap(cc.get_dashboard_metrics)
board = inspect.unwrap(cc.get_dispatch_board_data)
delivery_snapshot = inspect.unwrap(cc.get_delivery_snapshot)
rider_snapshot = inspect.unwrap(cc.get_rider_snapshot)
vehicle_snapshot = inspect.unwrap(cc.get_vehicle_snapshot)
assign = inspect.unwrap(cc.assign_delivery)
session_context = inspect.unwrap(cc.get_session_context)
save_run = inspect.unwrap(runs_api.save_run)
asset_action = inspect.unwrap(assets_api.asset_action)
get_asset = inspect.unwrap(assets_api.get_asset)


class TestCompanyAccess(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Endpoints commit; keep everything in the class's rolled-back transaction.
        cls._commit = patch.object(frappe.db, "commit", lambda *a, **k: None)
        cls._commit.start()
        frappe.set_user("Administrator")
        cls.tag = uuid.uuid4().hex[:6]
        cls.company_a = (frappe.db.get_single_value("Global Defaults", "default_company")
                         or frappe.db.get_value("Company", {}, "name"))
        currency = frappe.db.get_value("Company", cls.company_a, "default_currency")
        country = frappe.db.get_value("Company", cls.company_a, "country")
        cls.company_b = frappe.get_doc({
            "doctype": "Company", "company_name": f"LC Test B {cls.tag}", "abbr": f"LB{cls.tag[:3].upper()}",
            "default_currency": currency, "country": country,
        }).insert(ignore_permissions=True).name
        frappe.db.set_single_value("Delivery Settings", "allow_multiple_active_deliveries", 1)

        cls.customer = frappe.get_doc({
            "doctype": "Customer", "customer_name": f"Co Cust {cls.tag}", "customer_type": "Individual",
            "customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
            "territory": frappe.db.get_value("Territory", {"is_group": 0}, "name"),
        }).insert(ignore_permissions=True).name

        cls.rider_a, cls.rider_b = cls._rider("a", cls.company_a), cls._rider("b", cls.company_b)
        cls.vehicle_a, cls.vehicle_b = cls._vehicle(cls.company_a), cls._vehicle(cls.company_b)
        cls.job_a, cls.job_b = cls._job(cls.company_a), cls._job(cls.company_b)
        cls.asset_a = cls._asset(cls.company_a)
        cls.asset_b = cls._asset(cls.company_b)

        cls.restricted = cls._user("ra", roles.LOGISTICS_MANAGER)
        frappe.get_doc({"doctype": "User Permission", "user": cls.restricted, "allow": "Company",
                        "for_value": cls.company_a, "apply_to_all_doctypes": 1}).insert(ignore_permissions=True)
        cls.unrestricted = cls._user("un", roles.LOGISTICS_MANAGER)

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls._commit.stop()

    @classmethod
    def _user(cls, key, *role_names):
        return frappe.get_doc({
            "doctype": "User", "email": f"co-{key}-{cls.tag}@example.com", "first_name": f"Co {key}",
            "send_welcome_email": 0, "roles": [{"role": r} for r in role_names],
        }).insert(ignore_permissions=True).name

    @classmethod
    def _rider(cls, key, company):
        user = cls._user(f"drv{key}", roles.DRIVER)
        emp = frappe.get_doc({
            "doctype": "Employee", "first_name": "Co", "last_name": f"{key}-{cls.tag}", "company": company,
            "status": "Active", "gender": frappe.db.get_value("Gender", {}, "name") or "Male",
            "date_of_birth": "1995-01-01", "date_of_joining": nowdate(), "user_id": user,
        }).insert(ignore_permissions=True).name
        rider = frappe.get_doc({
            "doctype": "Rider Profile", "rider_name": f"Co Rider {key} {cls.tag}", "employee": emp,
            "company": company, "employment_status": "Active",
        }).insert(ignore_permissions=True).name
        RiderAvailability.set_status(rider, "Available")
        return rider

    @classmethod
    def _vehicle(cls, company):
        return frappe.get_doc({
            "doctype": "Vehicle", "license_plate": "CO" + uuid.uuid4().hex[:6].upper(), "make": "Test",
            "model": "Van", "last_odometer": 0, "company": company, "custom_capacity_kg": 0,
            "custom_vehicle_status": runs.VEHICLE_AVAILABLE,
        }).insert(ignore_permissions=True).name

    @classmethod
    def _job(cls, company):
        return frappe.get_doc({
            "doctype": "Delivery Job", "customer": cls.customer, "company": company, "scheduled_date": nowdate(),
            "address_display": "1 Test Street, Nairobi",
        }).insert(ignore_permissions=True).name

    @classmethod
    def _asset(cls, company):
        return frappe.get_doc({
            "doctype": "Delivery Asset", "asset_code": f"CO-{company[:4]}-{uuid.uuid4().hex[:4]}",
            "asset_name": "Crate", "asset_type": "Delivery crate", "company": company,
        }).insert(ignore_permissions=True).name

    def setUp(self):
        frappe.set_user("Administrator")
        frappe.local.response.http_status_code = 200

    def tearDown(self):
        frappe.set_user("Administrator")
        frappe.local.response.http_status_code = 200
        super().tearDown()

    def _names(self, doctype, **kw):
        return {r["name"] for r in list_doctype(doctype, limit_page_length=500, **kw)["data"]}

    # --- seeing -----------------------------------------------------------------

    def test_allowed_companies(self):
        self.assertEqual(companies.allowed_companies(self.restricted), [self.company_a])
        self.assertIsNone(companies.allowed_companies(self.unrestricted))
        frappe.set_user(self.restricted)
        self.assertEqual([c["name"] for c in session_context()["companies"]], [self.company_a])
        self.assertTrue(session_context()["company_restricted"])

    def test_lists_show_only_own_company(self):
        frappe.set_user(self.restricted)
        for doctype, mine, other in (
            ("Delivery Job", self.job_a, self.job_b),
            ("Rider Profile", self.rider_a, self.rider_b),
            ("Vehicle", self.vehicle_a, self.vehicle_b),
            ("Delivery Asset", self.asset_a, self.asset_b),
        ):
            names = self._names(doctype)
            self.assertIn(mine, names, doctype)
            self.assertNotIn(other, names, doctype)
        handovers = {r["asset"] for r in list_doctype("Asset Handover", fields="name,asset",
                                                      limit_page_length=500)["data"]}
        self.assertIn(self.asset_a, handovers)
        self.assertNotIn(self.asset_b, handovers)
        self.assertEqual(self._names("Company"), {self.company_a})

        frappe.set_user(self.unrestricted)
        self.assertTrue({self.job_a, self.job_b} <= self._names("Delivery Job"))

    def test_asking_for_another_company_is_refused(self):
        frappe.set_user(self.restricted)
        with self.assertRaises(frappe.PermissionError):
            dashboard(company=self.company_b)
        with self.assertRaises(frappe.PermissionError):
            list_doctype("Delivery Job", filters={"company": self.company_b})

    def test_snapshots_of_other_company_are_not_found(self):
        frappe.set_user(self.restricted)
        self.assertTrue(delivery_snapshot(self.job_a))
        for fn, name in ((delivery_snapshot, self.job_b), (rider_snapshot, self.rider_b),
                         (vehicle_snapshot, self.vehicle_b), (get_asset, self.asset_b)):
            with self.assertRaises(frappe.DoesNotExistError, msg=name):
                fn(name)

    def test_dispatch_board_and_dashboard_per_company(self):
        frappe.set_user(self.unrestricted)
        both = dashboard()["metrics"]["pending_dispatch"]
        only_b = dashboard(company=self.company_b)["metrics"]["pending_dispatch"]
        frappe.set_user(self.restricted)
        mine = dashboard()["metrics"]["pending_dispatch"]
        self.assertEqual(mine + only_b, both)
        self.assertGreaterEqual(only_b, 1)

        data = board()
        jobs = {j["name"] for j in data["unassigned_jobs"]}
        riders = {r["rider"] for r in data["riders"]}
        self.assertIn(self.job_a, jobs)
        self.assertNotIn(self.job_b, jobs)
        self.assertIn(self.rider_a, riders)
        self.assertNotIn(self.rider_b, riders)

    def test_restricted_user_cant_act_on_other_company(self):
        frappe.set_user(self.restricted)
        with self.assertRaises(frappe.DoesNotExistError):
            assign(self.job_b, self.rider_b)
        self.assertEqual(frappe.db.get_value("Delivery Job", self.job_b, "status"), lc.PENDING_DISPATCH)

    # --- cross-company refusals ---------------------------------------------------

    def test_cross_company_assignment_refused(self):
        frappe.set_user(self.unrestricted)
        with self.assertRaises(companies.CrossCompanyError):
            assign(self.job_a, self.rider_b)
        with self.assertRaises(companies.CrossCompanyError):
            assign(self.job_a, self.rider_a, vehicle=self.vehicle_b)
        self.assertEqual(frappe.db.get_value("Delivery Job", self.job_a, "status"), lc.PENDING_DISPATCH)

    def test_cross_company_run_refused(self):
        frappe.set_user(self.unrestricted)
        with self.assertRaises(companies.CrossCompanyError):
            save_run(jobs=[self.job_a], rider=self.rider_b, vehicle=self.vehicle_a, batch_date=nowdate(),
                     company=self.company_a)
        with self.assertRaises(companies.CrossCompanyError):
            save_run(jobs=[self.job_a], rider=self.rider_a, vehicle=self.vehicle_b, batch_date=nowdate(),
                     company=self.company_a)

    def test_cross_company_equipment_refused(self):
        frappe.set_user(self.unrestricted)
        with self.assertRaises(companies.CrossCompanyError):
            asset_action(self.asset_a, "Assign", rider=self.rider_b)
        with self.assertRaises(companies.CrossCompanyError):
            asset_action(self.asset_a, "Assign", vehicle=self.vehicle_b)

    # --- desk -------------------------------------------------------------------------

    def test_desk_lists_and_documents(self):
        frappe.set_user(self.restricted)
        jobs = set(frappe.get_list("Delivery Job", pluck="name", limit_page_length=0))
        self.assertIn(self.job_a, jobs)
        self.assertNotIn(self.job_b, jobs)
        self.assertFalse(frappe.has_permission("Delivery Job", "read", doc=self.job_b))
        self.assertFalse(frappe.has_permission("Delivery Asset", "read", doc=self.asset_b))
        handovers = set(frappe.get_list("Asset Handover", pluck="asset", limit_page_length=0))
        self.assertNotIn(self.asset_b, handovers)
        frappe.set_user(self.unrestricted)
        self.assertTrue(frappe.has_permission("Delivery Job", "read", doc=self.job_b))
