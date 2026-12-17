"""Feature M: the PRD's roles, capabilities (ledgerctrl/roles.py) and the
role migration patch. Rolled back after the class."""

import inspect
import os
import re
import uuid

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import nowdate

from ledgerctrl.ledgerctrl import roles
from ledgerctrl.ledgerctrl.api import assets_api, command_center_api as cc, fleet_api
from ledgerctrl.patches.migrate_to_prd_roles import migrate_roles

session_context = inspect.unwrap(cc.get_session_context)
update_settings = inspect.unwrap(cc.update_delivery_settings)
get_settings = inspect.unwrap(cc.get_delivery_settings)
set_availability = inspect.unwrap(cc.set_rider_availability)
create_rider = inspect.unwrap(fleet_api.create_rider)
create_asset = inspect.unwrap(assets_api.create_asset)
dashboard = inspect.unwrap(cc.get_dashboard_metrics)


class TestRoles(IntegrationTestCase):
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
            "doctype": "Employee", "first_name": "Roles", "last_name": cls.tag, "company": cls.company,
            "status": "Active", "gender": frappe.db.get_value("Gender", {}, "name") or "Male",
            "date_of_birth": "1995-01-01", "date_of_joining": nowdate(), "user_id": cls.driver,
        }).insert(ignore_permissions=True).name
        cls.rider = frappe.get_doc({
            "doctype": "Rider Profile", "rider_name": f"Roles Rider {cls.tag}", "employee": emp,
            "company": cls.company, "employment_status": "Active",
        }).insert(ignore_permissions=True).name

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls._commit.stop()

    @classmethod
    def _user(cls, key, *role_names):
        return frappe.get_doc({
            "doctype": "User", "email": f"roles-{key}-{cls.tag}@example.com", "first_name": f"Roles {key}",
            "send_welcome_email": 0, "roles": [{"role": r} for r in role_names],
        }).insert(ignore_permissions=True).name

    def setUp(self):
        frappe.set_user("Administrator")
        frappe.local.response.http_status_code = 200

    def tearDown(self):
        frappe.set_user("Administrator")
        frappe.local.response.http_status_code = 200
        super().tearDown()

    def _refused(self, fn, *args, **kwargs):
        with self.assertRaises(frappe.PermissionError):
            fn(*args, **kwargs)
        self.assertEqual(frappe.local.response.http_status_code, 403)
        frappe.local.response.http_status_code = 200

    # --- capabilities -----------------------------------------------------------

    def test_capabilities_per_role(self):
        expected = {
            self.manager: {roles.VIEW_COMMAND_CENTER, roles.DISPATCH, roles.MANAGE_FLEET, roles.HAND_OUT_EQUIPMENT,
                           roles.MANAGE_EQUIPMENT, roles.EDIT_SETTINGS, roles.VIEW_REPORTS},
            self.dispatcher: {roles.VIEW_COMMAND_CENTER, roles.DISPATCH, roles.HAND_OUT_EQUIPMENT, roles.VIEW_REPORTS},
            self.analyst: {roles.VIEW_COMMAND_CENTER, roles.VIEW_REPORTS},
            self.driver: {roles.USE_RIDER_APP},
        }
        for user, caps in expected.items():
            self.assertEqual(set(roles.capabilities(user)), caps, user)
        self.assertTrue(roles.is_driver_only(self.driver))
        self.assertFalse(roles.is_driver_only(self.dispatcher))
        self.assertTrue(roles.is_manager(self.manager))
        self.assertFalse(roles.is_manager(self.dispatcher))

    def test_session_context(self):
        frappe.set_user(self.dispatcher)
        ctx = session_context()
        self.assertEqual(ctx["role_labels"], ["Dispatcher"])
        self.assertIn(roles.DISPATCH, ctx["capabilities"])
        self.assertNotIn(roles.MANAGE_FLEET, ctx["capabilities"])
        frappe.set_user(self.driver)
        self._refused(session_context)

    # --- endpoints ----------------------------------------------------------------

    def test_dispatcher_dispatches_but_doesnt_manage(self):
        frappe.set_user(self.dispatcher)
        res = set_availability(self.rider, "Available")
        self.assertTrue(res["ok"])
        self.assertFalse(get_settings()["can_edit"])
        self._refused(update_settings, {"require_otp": 1})
        self._refused(create_rider, {"email": f"x-{self.tag}@example.com", "first_name": "X"})
        self._refused(create_asset, {"asset_code": f"R-{self.tag}", "asset_name": "x", "asset_type": "Other"})

    def test_analyst_reads_only(self):
        frappe.set_user(self.analyst)
        self.assertIn("pending_dispatch", dashboard()["metrics"])
        self._refused(set_availability, self.rider, "Available")
        self._refused(update_settings, {"require_otp": 1})

    def test_manager_manages(self):
        frappe.set_user(self.manager)
        self.assertTrue(get_settings()["can_edit"])
        res = create_asset({"asset_code": f"R-{self.tag}", "asset_name": "Roles crate", "asset_type": "Delivery crate"})
        self.assertTrue(res["ok"])
        self.assertTrue(res["asset"]["can_edit"])

    def test_driver_has_no_command_center(self):
        frappe.set_user(self.driver)
        self._refused(dashboard)
        self._refused(get_settings)

    # --- migration patch ------------------------------------------------------------

    def test_role_migration_is_idempotent(self):
        old = {
            "Delivery Manager": roles.LOGISTICS_MANAGER, "Fleet Manager": roles.LOGISTICS_MANAGER,
            "Delivery Dispatcher": roles.DISPATCHER, "Delivery Supervisor": roles.DISPATCHER,
            "Fleet Supervisor": roles.DISPATCHER, "Delivery Rider": roles.DRIVER,
        }
        users = {}
        for i, (old_role, new_role) in enumerate(old.items()):
            if not frappe.db.exists("Role", old_role):
                frappe.get_doc({"doctype": "Role", "role_name": old_role}).insert(ignore_permissions=True)
            users[self._user(f"old{i}", old_role)] = (old_role, new_role)

        first = migrate_roles(verbose=False)
        for user, (old_role, new_role) in users.items():
            got = set(frappe.get_roles(user))
            self.assertIn(new_role, got, user)
            self.assertIn(old_role, got, "old roles are kept")
            self.assertIn(user, first[new_role])
        second = migrate_roles(verbose=False)
        self.assertFalse({u for us in second.values() for u in us} & set(users), "a second run changes nothing")
        self.assertEqual(frappe.db.get_value("Role", roles.DRIVER, "desk_access"), 0)

    def test_old_roles_grant_nothing(self):
        user = self._user("legacy", "Delivery Dispatcher")
        self.assertEqual(roles.capabilities(user), [])
        frappe.set_user(user)
        self._refused(dashboard)

    # --- no role names outside roles.py --------------------------------------------------

    def test_role_names_only_in_roles_module(self):
        # Multi-word role names anywhere; "Driver" / "Dispatcher" are also an
        # actor name (lifecycle.DISPATCHER) and UI labels, so only where they
        # are used as a role.
        names = (set(roles.ROLE_LABELS) | set(roles.ROLE_MIGRATION)) - {roles.SYSTEM_MANAGER}
        multi = [n for n in names if " " in n]
        single = [n for n in names if " " not in n]
        alt = lambda ns: "|".join(re.escape(n) for n in ns)
        pattern = re.compile(r"""["'](%s)["']|(role["']?\s*[:=,(]\s*|get_roles\(.*|hasRole\(.*)["'](%s)["']"""
                             % (alt(multi), alt(single)))
        app = frappe.get_app_path("ledgerctrl")
        # roles.py defines them; the frozen scheduler tasks (tasks.py) allocate
        # ToDos to role names (BACKLOG).
        skip = {os.path.join(app, "ledgerctrl", "roles.py"), os.path.join(app, "tasks.py")}
        found = []
        for root, dirs, files in os.walk(app):
            dirs[:] = [d for d in dirs if d not in ("tests", "node_modules", "public", "__pycache__", "report")]
            for f in files:
                path = os.path.join(root, f)
                if path in skip or not f.endswith((".py", ".js", ".jsx")):
                    continue
                with open(path, encoding="utf-8") as fh:
                    for n, line in enumerate(fh, 1):
                        if pattern.search(line):
                            found.append(f"{os.path.relpath(path, app)}:{n}")
        self.assertEqual(found, [], "use ledgerctrl.ledgerctrl.roles instead of role names")
