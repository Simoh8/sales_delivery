"""Tests for the rider-facing job list (rider_api).

All data is created here and rolled back by IntegrationTestCase after the
class runs. Nothing depends on ledgerctrl.dev.retail_test_data.
"""

import inspect
import uuid

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import nowdate

from ledgerctrl.ledgerctrl.api import rider_api
from ledgerctrl.ledgerctrl.api.jwt_auth import generate_access_token

# Call endpoint logic directly, without the jwt_required wrapper.
get_my_deliveries = inspect.unwrap(rider_api.get_my_deliveries)
get_my_profile = inspect.unwrap(rider_api.get_my_profile)


class TestRiderApi(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")
        cls.tag = uuid.uuid4().hex[:6]
        cls.company = (
            frappe.db.get_single_value("Global Defaults", "default_company")
            or frappe.db.get_value("Company", {}, "name")
        )
        cls.item = cls._make_item()

        cls.user_a, cls.emp_a, cls.rider_a = cls._make_rider("a")
        cls.user_b, cls.emp_b, cls.rider_b = cls._make_rider("b")
        # Rider C is only used by the phone-fallback test, which adds jobs.
        cls.user_c, cls.emp_c, cls.rider_c = cls._make_rider("c")
        cls.office_user = cls._make_user("office", "Delivery Dispatcher")

        cls.customer = cls._make_customer("Phone Cust")
        cls.address = cls._make_address(cls.customer, phone="+254711000003")
        cls._make_contact(cls.customer, mobile="+254711000001")
        cls.bare_customer = cls._make_customer("Bare Cust")
        cls.bare_address = cls._make_address(cls.bare_customer, phone="+254711000009")

        # One job is moved to Assigned through the lifecycle; the others stay
        # Pending Dispatch with rider fields set, to exercise the OR filter.
        cls.a_dispatched = cls._make_job(rider=cls.rider_a, driver=cls.emp_a, status="Assigned")
        cls.a_both = cls._make_job(rider=cls.rider_a, driver=cls.emp_a)
        cls.a_profile_only = cls._make_job(rider=cls.rider_a)
        cls.a_driver_only = cls._make_job(driver=cls.emp_a)
        cls.b_profile_only = cls._make_job(rider=cls.rider_b)
        cls.unassigned = cls._make_job()

    def tearDown(self):
        frappe.set_user("Administrator")
        frappe.local.request = None
        super().tearDown()

    # --- helpers -------------------------------------------------------

    @classmethod
    def _email(cls, key):
        return f"rider-api-{key}-{cls.tag}@example.com"

    @classmethod
    def _make_user(cls, key, role):
        return frappe.get_doc({
            "doctype": "User",
            "email": cls._email(key),
            "first_name": f"Test {key}",
            "send_welcome_email": 0,
            "roles": [{"role": role}],
        }).insert(ignore_permissions=True).name

    @classmethod
    def _make_rider(cls, key):
        user = cls._make_user(key, "Delivery Rider")
        emp = frappe.get_doc({
            "doctype": "Employee",
            "first_name": "Rider",
            "last_name": f"{key}-{cls.tag}",
            "company": cls.company,
            "status": "Active",
            "gender": frappe.db.get_value("Gender", {}, "name") or "Male",
            "date_of_birth": "1995-01-01",
            "date_of_joining": nowdate(),
            "user_id": user,
        }).insert(ignore_permissions=True).name
        rider = frappe.get_doc({
            "doctype": "Rider Profile",
            "rider_name": f"Rider {key} {cls.tag}",
            "employee": emp,
            "company": cls.company,
            "employment_status": "Active",
        }).insert(ignore_permissions=True).name
        return user, emp, rider

    @classmethod
    def _make_item(cls):
        code = f"Rider API Item {cls.tag}"
        frappe.get_doc({
            "doctype": "Item",
            "item_code": code,
            "item_name": code,
            "item_group": frappe.db.get_value("Item Group", {"is_group": 0}, "name"),
            "stock_uom": "Nos",
            "is_stock_item": 0,
        }).insert(ignore_permissions=True)
        return code

    @classmethod
    def _make_customer(cls, label):
        return frappe.get_doc({
            "doctype": "Customer",
            "customer_name": f"{label} {cls.tag}",
            "customer_type": "Individual",
            "customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
            "territory": frappe.db.get_value("Territory", {"is_group": 0}, "name"),
        }).insert(ignore_permissions=True).name

    @classmethod
    def _make_address(cls, customer, phone=None):
        return frappe.get_doc({
            "doctype": "Address",
            "address_title": customer,
            "address_type": "Shipping",
            "address_line1": f"{cls.tag} Rider Lane",
            "city": "Nairobi",
            "country": frappe.db.get_value("Country", "Kenya") or frappe.db.get_value("Country", {}, "name"),
            "phone": phone,
            "links": [{"link_doctype": "Customer", "link_name": customer}],
        }).insert(ignore_permissions=True).name

    @classmethod
    def _make_contact(cls, customer, mobile):
        contact = frappe.get_doc({
            "doctype": "Contact",
            "first_name": f"Contact {cls.tag}",
            "is_primary_contact": 1,
            "phone_nos": [{"phone": mobile, "is_primary_mobile_no": 1}],
            "links": [{"link_doctype": "Customer", "link_name": customer}],
        }).insert(ignore_permissions=True)
        frappe.db.set_value("Customer", customer, "customer_primary_contact", contact.name)
        return contact.name

    @classmethod
    def _make_job(cls, rider=None, driver=None, status=None, customer=None,
                  address=None, customer_contact=None):
        # Create as Administrator. Created as a rider, User Permission
        # defaults would fill `driver` with that rider's Employee.
        frappe.set_user("Administrator")
        job = frappe.get_doc({
            "doctype": "Delivery Job",
            "customer": customer or cls.customer,
            "customer_address": address or cls.address,
            "customer_contact": customer_contact,
            "company": cls.company,
            "scheduled_date": nowdate(),
            "rider_profile": rider,
            "driver": driver,
            "estimated_distance": 4.2,
            "items": [{"item_code": cls.item, "item_name": cls.item, "qty": 3, "rate": 100, "amount": 300}],
        }).insert(ignore_permissions=True)
        if status == "Assigned":
            job.transition("Assigned", actor_role="System", rider_profile=rider)
        return job.name

    def _jobs_as(self, user, **kwargs):
        frappe.set_user(user)
        return {j.name: j for j in get_my_deliveries(**kwargs)["data"]}

    # --- tests ---------------------------------------------------------

    def test_rider_sees_only_own_jobs(self):
        a = self._jobs_as(self.user_a)
        self.assertEqual(
            set(a),
            {self.a_dispatched, self.a_both, self.a_profile_only, self.a_driver_only},
        )
        b = self._jobs_as(self.user_b)
        self.assertEqual(set(b), {self.b_profile_only})
        self.assertNotIn(self.unassigned, a)
        self.assertNotIn(self.unassigned, b)

    def test_profile_only_and_driver_only_assignments_are_included(self):
        a = self._jobs_as(self.user_a)
        self.assertIn(self.a_profile_only, a)
        self.assertIn(self.a_driver_only, a)

    def test_status_filter(self):
        a = self._jobs_as(self.user_a, status="Assigned")
        self.assertEqual(set(a), {self.a_dispatched})
        self.assertEqual(self._jobs_as(self.user_b, status="Assigned"), {})

    def test_non_rider_is_refused(self):
        frappe.set_user(self.office_user)
        self.assertRaises(frappe.PermissionError, get_my_deliveries)
        self.assertRaises(frappe.PermissionError, get_my_profile)

    def test_rider_profile(self):
        frappe.set_user(self.user_b)
        self.assertEqual(get_my_profile()["data"]["name"], self.rider_b)

    def test_job_details(self):
        job = self._jobs_as(self.user_b)[self.b_profile_only]
        self.assertIn("delivery_note", job)
        self.assertEqual(job.estimated_distance, 4.2)
        self.assertEqual(len(job["items"]), 1)
        self.assertEqual(job["items"][0].item_name, self.item)
        self.assertEqual(job["items"][0].qty, 3)
        self.assertIn(f"{self.tag} Rider Lane", job.address_display)
        self.assertIn("Nairobi", job.address_display)
        self.assertNotIn("<br", job.address_display)
        self.assertNotIn("customer_contact", job)

    def test_customer_phone_fallbacks(self):
        # Customer's primary contact wins over the address phone.
        job = self._jobs_as(self.user_b)[self.b_profile_only]
        self.assertEqual(job.customer_phone, "+254711000001")

        # A phone number typed into customer_contact is returned as-is.
        typed = self._make_job(rider=self.rider_c, customer_contact="0722 000 111")
        # No contact at all: fall back to the address phone.
        bare = self._make_job(rider=self.rider_c, customer=self.bare_customer, address=self.bare_address)
        # Nothing anywhere: empty string.
        empty_address = self._make_address(self.bare_customer)
        nothing = self._make_job(rider=self.rider_c, customer=self.bare_customer, address=empty_address)

        jobs = self._jobs_as(self.user_c)
        self.assertEqual(jobs[typed].customer_phone, "0722 000 111")
        self.assertEqual(jobs[bare].customer_phone, "+254711000009")
        self.assertEqual(jobs[nothing].customer_phone, "")

    def test_bearer_token_through_decorator(self):
        """The real endpoint (with jwt_required) scopes to the token's user."""
        roles = frappe.get_roles(self.user_b)
        token = generate_access_token({"email": self.user_b, "username": self.user_b, "roles": roles})
        frappe.local.request = frappe._dict(headers={"Authorization": f"Bearer {token}"}, args={})
        result = rider_api.get_my_deliveries()
        self.assertEqual(result["success_key"], 1)
        self.assertEqual({j.name for j in result["data"]}, {self.b_profile_only})

    def test_missing_token_is_rejected(self):
        frappe.local.request = frappe._dict(headers={}, args={})
        result = rider_api.get_my_deliveries()
        self.assertEqual(result["success_key"], 0)
        self.assertEqual(frappe.local.response.http_status_code, 401)
