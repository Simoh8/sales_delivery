"""Feature M: the desk permission matrix, drivers without desk access, and
the driver login rules (rider app JWT yes, desk no). Rolled back after the
class."""

import json
import os
import uuid

from unittest.mock import patch

import frappe
from frappe.auth import CookieManager, LoginManager
from frappe.tests import IntegrationTestCase
from frappe.utils import nowdate
from frappe.utils.password import update_password
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from ledgerctrl.ledgerctrl import lifecycle as lc
from ledgerctrl.ledgerctrl import roles
from ledgerctrl.ledgerctrl.api import login_api

PASSWORD = "Desk-Access-Test-1!"


class TestDeskAccess(IntegrationTestCase):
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
        cls.manager = cls._user("lm", roles.LOGISTICS_MANAGER)
        cls.dispatcher = cls._user("dsp", roles.DISPATCHER)
        cls.analyst = cls._user("an", roles.ANALYST)
        cls.driver = cls._user("drv", roles.DRIVER)
        emp = frappe.get_doc({
            "doctype": "Employee", "first_name": "Desk", "last_name": cls.tag, "company": cls.company,
            "status": "Active", "gender": frappe.db.get_value("Gender", {}, "name") or "Male",
            "date_of_birth": "1995-01-01", "date_of_joining": nowdate(), "user_id": cls.driver,
        }).insert(ignore_permissions=True).name
        cls.rider = frappe.get_doc({
            "doctype": "Rider Profile", "rider_name": f"Desk Rider {cls.tag}", "employee": emp,
            "company": cls.company, "employment_status": "Active",
        }).insert(ignore_permissions=True).name
        customer = frappe.get_doc({
            "doctype": "Customer", "customer_name": f"Desk Cust {cls.tag}", "customer_type": "Individual",
            "customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
            "territory": frappe.db.get_value("Territory", {"is_group": 0}, "name"),
        }).insert(ignore_permissions=True).name
        # A Pending Dispatch job (no driver): the old Employee user-permission quirk.
        cls.pending_job = frappe.get_doc({
            "doctype": "Delivery Job", "customer": customer, "company": cls.company, "scheduled_date": nowdate(),
        }).insert(ignore_permissions=True).name
        mine = frappe.get_doc({
            "doctype": "Delivery Job", "customer": customer, "company": cls.company, "scheduled_date": nowdate(),
        }).insert(ignore_permissions=True)
        mine.transition(lc.ASSIGNED, actor_role=lc.SYSTEM, rider_profile=cls.rider)
        cls.own_job = mine.name

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls._commit.stop()

    @classmethod
    def _user(cls, key, *role_names):
        user = frappe.get_doc({
            "doctype": "User", "email": f"desk-{key}-{cls.tag}@example.com", "first_name": f"Desk {key}",
            "send_welcome_email": 0, "roles": [{"role": r} for r in role_names],
        }).insert(ignore_permissions=True).name
        update_password(user, PASSWORD)
        return user

    def setUp(self):
        frappe.set_user("Administrator")
        self._saved = (getattr(frappe.local, "request", None), getattr(frappe.local, "cookie_manager", None),
                       frappe.local.form_dict)

    def tearDown(self):
        frappe.local.request, frappe.local.cookie_manager, frappe.local.form_dict = self._saved
        frappe.flags.ledgerctrl_driver_desk_refused = False
        frappe.local.jwt_user_data = None
        frappe.set_user("Administrator")
        super().tearDown()

    # --- permission matrix ----------------------------------------------------------

    def test_hooks_cover_every_ledgerctrl_doctype(self):
        hooked = set(frappe.get_hooks("has_permission"))
        pqc = set(frappe.get_hooks("permission_query_conditions"))
        app = frappe.get_app_path("ledgerctrl", "ledgerctrl", "doctype")
        missing = []
        for name in os.listdir(app):
            path = os.path.join(app, name, f"{name}.json")
            if not os.path.exists(path):
                continue
            meta = json.load(open(path))
            if meta.get("istable") or meta.get("issingle") or not meta.get("permissions"):
                continue
            if meta["name"] == "Refresh Token":
                continue  # System Manager only; never shown to staff or drivers
            if meta["name"] not in hooked or meta["name"] not in pqc:
                missing.append(meta["name"])
        self.assertEqual(missing, [])

    def test_matrix(self):
        has = lambda dt, ptype, user: bool(frappe.has_permission(dt, ptype, user=user))
        cases = [
            # (doctype, ptype, user, expected)
            ("Delivery Job", "create", self.dispatcher, True),
            ("Delivery Job", "write", self.analyst, False),
            ("Delivery Job", "read", self.analyst, True),
            ("Delivery Batch", "delete", self.dispatcher, False),
            ("Delivery Batch", "delete", self.manager, True),
            ("Rider Profile", "write", self.dispatcher, False),
            ("Rider Profile", "create", self.manager, True),
            ("Rider Availability", "write", self.dispatcher, True),
            ("Delivery Asset", "write", self.dispatcher, False),
            ("Delivery Asset", "create", self.manager, True),
            ("Delivery Settings", "write", self.dispatcher, False),
            ("Delivery Settings", "write", self.manager, True),
            ("Delivery OTP", "read", self.dispatcher, False),
            ("Delivery OTP", "read", self.manager, True),
            ("Vehicle", "write", self.manager, True),
            ("Vehicle", "write", self.dispatcher, False),
            ("Vehicle", "read", self.analyst, True),
            ("Proof of Delivery", "write", self.manager, False),
        ]
        wrong = [c for c in cases if has(c[0], c[1], c[2]) != c[3]]
        self.assertEqual(wrong, [])

    def test_append_only_records_are_read_only_for_everyone(self):
        for dt in ("Delivery Event", "Asset Handover", "Delivery OTP", "GPS Log", "Assignment History"):
            for user in ("Administrator", self.manager, self.dispatcher):
                for ptype in ("write", "create", "delete"):
                    if user == "Administrator":
                        perms = frappe.get_all("DocPerm", filters={"parent": dt, "role": roles.SYSTEM_MANAGER},
                                               fields=[ptype], pluck=ptype)
                        self.assertFalse(any(perms), (dt, ptype))
                    else:
                        self.assertFalse(frappe.has_permission(dt, ptype, user=user), (dt, ptype, user))

    # --- drivers ------------------------------------------------------------------------

    def test_driver_sees_nothing_in_the_desk(self):
        frappe.set_user(self.driver)
        for dt in ("Delivery Job", "Delivery Batch", "Rider Profile", "Rider Availability", "Proof of Delivery",
                   "Delivery Event", "Delivery Attempt", "GPS Log", "Delivery Asset"):
            try:
                rows = frappe.get_list(dt, pluck="name")
            except frappe.PermissionError:
                rows = []
            self.assertEqual(rows, [], dt)
        for job in (self.pending_job, self.own_job):
            self.assertFalse(frappe.has_permission("Delivery Job", "read", doc=job, user=self.driver), job)

    def test_old_rider_role_quirk_closed(self):
        # The pending job has no driver: Employee user permissions used to let riders read it.
        frappe.set_user(self.driver)
        self.assertFalse(frappe.has_permission("Delivery Job", "read", doc=self.pending_job))

    # --- login ----------------------------------------------------------------------------

    def _request(self, path, form=None):
        frappe.local.request = Request(EnvironBuilder(
            path=path, method="POST", environ_base={"REMOTE_ADDR": "127.0.0.1"}).get_environ())
        frappe.local.request_ip = "127.0.0.1"
        frappe.local.cookie_manager = CookieManager()
        frappe.local.form_dict = frappe._dict(form or {})

    def test_driver_rider_app_login_gets_tokens(self):
        self._request("/api/method/ledgerctrl.ledgerctrl.api.login_api.user_logn")
        frappe.local.response = frappe._dict()
        login_api.user_logn(self.driver, PASSWORD, use_jwt=1)
        msg = frappe.local.response["message"]
        self.assertEqual(msg["success_key"], 1, msg)
        self.assertTrue(msg["data"]["access_token"])
        self.assertTrue(msg["data"]["refresh_token"])
        self.assertEqual(msg["data"]["capabilities"], [roles.USE_RIDER_APP])
        self.assertNotIn("sid", frappe.local.response, "drivers get no desk session")

    def test_driver_desk_login_refused(self):
        self._request("/api/method/login", {"cmd": "login", "usr": self.driver, "pwd": PASSWORD})
        with self.assertRaises(frappe.AuthenticationError):
            LoginManager()
        self.assertTrue(frappe.flags.ledgerctrl_driver_desk_refused)

    def test_driver_legacy_api_key_login_refused(self):
        self._request("/api/method/ledgerctrl.ledgerctrl.api.login_api.user_logn")
        frappe.local.response = frappe._dict()
        login_api.user_logn(self.driver, PASSWORD)
        msg = frappe.local.response["message"]
        self.assertEqual(msg["success_key"], 0)
        self.assertIn("rider app", msg["message"])

    def test_staff_desk_login_still_works(self):
        self._request("/api/method/login", {"cmd": "login", "usr": self.dispatcher, "pwd": PASSWORD})
        LoginManager()
        self.assertEqual(frappe.session.user, self.dispatcher)
