"""Feature M: Delivery Company Settings (PRD module 2): the active switch,
warehouse, delivery contact; who may edit them and the global Delivery
Settings. Rolled back after the class."""

import inspect
import uuid
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import nowdate

from ledgerctrl.ledgerctrl import companies, delivery_jobs, roles
from ledgerctrl.ledgerctrl.api import command_center_api as cc, rider_api, runs_api

company_settings = inspect.unwrap(cc.get_company_settings)
update_company = inspect.unwrap(cc.update_company_settings)
get_settings = inspect.unwrap(cc.get_delivery_settings)
update_settings = inspect.unwrap(cc.update_delivery_settings)
session_context = inspect.unwrap(cc.get_session_context)
save_run = inspect.unwrap(runs_api.save_run)
my_profile = rider_api.rider_endpoint(inspect.unwrap(rider_api.get_my_profile))


class TestCompanySettings(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Endpoints commit; keep everything in the class's rolled-back transaction.
        cls._commit = patch.object(frappe.db, "commit", lambda *a, **k: None)
        cls._commit.start()
        frappe.set_user("Administrator")
        cls.tag = uuid.uuid4().hex[:6]
        cls.company = (frappe.db.get_single_value("Global Defaults", "default_company")
                       or frappe.db.get_value("Company", {}, "name"))
        cls.other = frappe.get_doc({
            "doctype": "Company", "company_name": f"LC Settings B {cls.tag}", "abbr": f"LS{cls.tag[:3].upper()}",
            "default_currency": frappe.db.get_value("Company", cls.company, "default_currency"),
            "country": frappe.db.get_value("Company", cls.company, "country"),
        }).insert(ignore_permissions=True).name
        frappe.db.set_single_value("Delivery Settings", {"auto_create_delivery_jobs": 1, "delivery_charge_item": None,
                                                         "default_delivery_fee": 0})
        group = frappe.db.get_value("Item Group", {"is_group": 0}, "name")
        cls.item = f"CS Item {cls.tag}"
        frappe.get_doc({"doctype": "Item", "item_code": cls.item, "item_name": cls.item, "item_group": group,
                        "stock_uom": "Nos", "is_stock_item": 0}).insert(ignore_permissions=True)
        cls.customer = frappe.get_doc({
            "doctype": "Customer", "customer_name": f"CS Cust {cls.tag}", "customer_type": "Individual",
            "customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
            "territory": frappe.db.get_value("Territory", {"is_group": 0}, "name"),
        }).insert(ignore_permissions=True).name
        cls.manager = cls._user("lm", roles.LOGISTICS_MANAGER)
        cls.restricted = cls._user("rlm", roles.LOGISTICS_MANAGER)
        frappe.get_doc({"doctype": "User Permission", "user": cls.restricted, "allow": "Company",
                        "for_value": cls.company, "apply_to_all_doctypes": 1}).insert(ignore_permissions=True)
        cls.dispatcher = cls._user("dsp", roles.DISPATCHER)
        cls.driver = cls._user("drv", roles.DRIVER)
        emp = frappe.get_doc({
            "doctype": "Employee", "first_name": "CS", "last_name": cls.tag, "company": cls.company,
            "status": "Active", "gender": frappe.db.get_value("Gender", {}, "name") or "Male",
            "date_of_birth": "1995-01-01", "date_of_joining": nowdate(), "user_id": cls.driver,
        }).insert(ignore_permissions=True).name
        cls.rider = frappe.get_doc({
            "doctype": "Rider Profile", "rider_name": f"CS Rider {cls.tag}", "employee": emp,
            "company": cls.company, "employment_status": "Active",
        }).insert(ignore_permissions=True).name

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls._commit.stop()

    @classmethod
    def _user(cls, key, *role_names):
        return frappe.get_doc({
            "doctype": "User", "email": f"cs-{key}-{cls.tag}@example.com", "first_name": f"CS {key}",
            "send_welcome_email": 0, "roles": [{"role": r} for r in role_names],
        }).insert(ignore_permissions=True).name

    def setUp(self):
        frappe.set_user("Administrator")
        frappe.local.response.http_status_code = 200
        # Each test starts with no Delivery Company Settings (= every company active).
        frappe.db.delete("Delivery Company Settings")

    def tearDown(self):
        frappe.set_user("Administrator")
        frappe.local.response.http_status_code = 200
        super().tearDown()

    def _set_active(self, company, active):
        frappe.set_user("Administrator")
        update_company(company, {"active": active})

    def _dn(self):
        frappe.set_user("Administrator")
        dn = frappe.get_doc({
            "doctype": "Delivery Note", "customer": self.customer, "company": self.company,
            "posting_date": nowdate(), "custom_deliver_to_customer": 1,
            "items": [{"item_code": self.item, "qty": 1, "rate": 100}],
        }).insert(ignore_permissions=True)
        dn.submit()
        return dn

    # --- inactive company --------------------------------------------------------------

    def test_no_record_means_active(self):
        self.assertTrue(companies.is_active(self.company))
        row = next(c for c in company_settings()["companies"] if c["company"] == self.company)
        self.assertEqual((row["active"], row["saved"]), (1, False))

    def test_inactive_company_delivery_note_submits_without_a_job(self):
        self._set_active(self.company, 0)
        frappe.clear_messages()
        dn = self._dn()
        self.assertEqual(dn.docstatus, 1, "the Delivery Note still submits")
        self.assertFalse(frappe.get_all("Delivery Job", filters={"delivery_note": dn.name}))
        self.assertTrue(any("switched off" in str(m) for m in frappe.get_message_log()))
        with self.assertRaises(frappe.ValidationError):
            delivery_jobs.create_delivery_job(dn.name)
        with self.assertRaises(companies.InactiveCompanyError):
            frappe.get_doc({"doctype": "Delivery Job", "customer": self.customer, "company": self.company,
                            "scheduled_date": nowdate()}).insert(ignore_permissions=True)

    def test_inactive_company_gets_no_new_runs_and_leaves_filters(self):
        job = frappe.get_doc({"doctype": "Delivery Job", "customer": self.customer, "company": self.company,
                              "scheduled_date": nowdate()}).insert(ignore_permissions=True).name
        self._set_active(self.company, 0)
        frappe.set_user(self.manager)
        with self.assertRaises(companies.InactiveCompanyError):
            save_run(jobs=[job], batch_date=nowdate())
        self.assertNotIn(self.company, [c["name"] for c in session_context()["companies"]])
        self.assertIn(self.other, [c["name"] for c in session_context()["companies"]])
        self._set_active(self.company, 1)
        frappe.set_user(self.manager)
        self.assertIn(self.company, [c["name"] for c in session_context()["companies"]])

    # --- who may edit ----------------------------------------------------------------

    def test_restricted_manager_edits_only_own_company(self):
        frappe.set_user(self.restricted)
        self.assertFalse(get_settings()["can_edit"])
        with self.assertRaises(frappe.PermissionError):
            update_settings({"require_otp": 1})
        self.assertEqual([c["company"] for c in company_settings()["companies"]], [self.company])
        res = update_company(self.company, {"delivery_contact_name": "Dispatch desk", "delivery_phone": "+254700000999"})
        self.assertEqual(res["company"]["delivery_phone"], "+254700000999")
        with self.assertRaises(frappe.PermissionError):
            update_company(self.other, {"delivery_phone": "+254700000111"})

    def test_unrestricted_manager_edits_global_settings(self):
        frappe.set_user(self.manager)
        self.assertTrue(get_settings()["can_edit"])
        self.assertEqual({c["company"] for c in company_settings()["companies"]} >= {self.company, self.other}, True)

    def test_dispatcher_reads_only(self):
        frappe.set_user(self.dispatcher)
        self.assertFalse(company_settings()["can_edit"])
        with self.assertRaises(frappe.PermissionError):
            update_company(self.company, {"active": 0})

    def test_unknown_keys_and_foreign_warehouse_refused(self):
        with self.assertRaises(frappe.ValidationError):
            update_company(self.company, {"company_logo": "x.png"})
        other_wh = frappe.db.get_value("Warehouse", {"company": self.other, "is_group": 0}, "name")
        self.assertTrue(other_wh)
        with self.assertRaises(frappe.ValidationError):
            update_company(self.company, {"default_warehouse": other_wh})

    # --- rider app -------------------------------------------------------------------

    def test_rider_profile_has_the_company_contact(self):
        update_company(self.company, {"delivery_contact_name": "Dispatch desk", "delivery_phone": "+254700000999"})
        frappe.set_user(self.driver)
        data = my_profile()["data"]
        self.assertEqual((data["company"], data["support_contact"], data["support_phone"]),
                         (self.company, "Dispatch desk", "+254700000999"))
