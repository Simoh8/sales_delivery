"""Riders and vehicles (Feature G): PRD fields, licence / insurance /
inspection expiry rules, registering and editing riders and vehicles, and
rider status changes. Rolled back by IntegrationTestCase.
"""

import base64
import inspect
import uuid
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, nowdate

from ledgerctrl.ledgerctrl import fleet
from ledgerctrl.ledgerctrl import lifecycle as lc
from ledgerctrl.ledgerctrl import runs
from ledgerctrl.ledgerctrl.api import command_center_api as cc
from ledgerctrl.ledgerctrl.api import fleet_api, rider_api, runs_api
from ledgerctrl.ledgerctrl.doctype.rider_availability.rider_availability import RiderAvailability

create_rider = inspect.unwrap(fleet_api.create_rider)
update_rider = inspect.unwrap(fleet_api.update_rider)
create_vehicle = inspect.unwrap(fleet_api.create_vehicle)
update_vehicle = inspect.unwrap(fleet_api.update_vehicle)
assign_delivery = inspect.unwrap(cc.assign_delivery)
save_run = inspect.unwrap(runs_api.save_run)
dispatch_run = inspect.unwrap(runs_api.dispatch_run)
run_options = inspect.unwrap(runs_api.get_run_options)
get_my_profile = inspect.unwrap(rider_api.get_my_profile)

# 1x1 PNG
PNG = "data:image/png;base64," + base64.b64encode(bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c63000100000500010d0a2db40000000049454e44ae426082")).decode()


class TestFleetRegistration(IntegrationTestCase):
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
            "allow_multiple_active_deliveries": 1, "require_otp": 0, "expiry_warning_days": 30})
        cls.manager = cls._user("manager", "Logistics Manager")
        cls.dispatcher = cls._user("disp", "Dispatcher")
        cls.analyst = cls._user("analyst", "Delivery Analyst")
        cls.gender = frappe.db.get_value("Gender", {}, "name") or "Male"
        cls.customer = frappe.get_doc({
            "doctype": "Customer", "customer_name": f"Fleet Cust {cls.tag}", "customer_type": "Individual",
            "customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
            "territory": frappe.db.get_value("Territory", {"is_group": 0}, "name"),
        }).insert(ignore_permissions=True).name

    def setUp(self):
        frappe.set_user("Administrator")
        self._commit = patch.object(frappe.db, "commit", lambda *a, **k: None)
        self._commit.start()

    def tearDown(self):
        self._commit.stop()
        frappe.set_user("Administrator")
        super().tearDown()

    @classmethod
    def _user(cls, key, role):
        return frappe.get_doc({
            "doctype": "User", "email": f"fleet-{key}-{cls.tag}@example.com", "first_name": f"Fleet {key}",
            "send_welcome_email": 0, "roles": [{"role": role}],
        }).insert(ignore_permissions=True).name

    def _rider(self, licence_expiry=None):
        key = uuid.uuid4().hex[:5]
        user = self._user(f"r{key}", "Driver")
        emp = frappe.get_doc({
            "doctype": "Employee", "first_name": "Fleet", "last_name": f"{key}-{self.tag}", "company": self.company,
            "status": "Active", "gender": self.gender, "date_of_birth": "1995-01-01",
            "date_of_joining": nowdate(), "user_id": user,
        }).insert(ignore_permissions=True).name
        rider = frappe.get_doc({
            "doctype": "Rider Profile", "rider_name": f"Fleet Rider {key}", "employee": emp,
            "company": self.company, "employment_status": "Active", "licence_expiry": licence_expiry,
        }).insert(ignore_permissions=True).name
        RiderAvailability.set_status(rider, "Available")
        return user, rider

    def _vehicle(self, **kw):
        return frappe.get_doc({
            "doctype": "Vehicle", "company": frappe.db.get_single_value("Global Defaults", "default_company") or frappe.db.get_value("Company", {}, "name"), "license_plate": "FLT" + uuid.uuid4().hex[:6].upper(), "make": "Test",
            "model": "Van", "last_odometer": 0, "custom_capacity_kg": 500, **kw,
        }).insert(ignore_permissions=True).name

    def _job(self):
        frappe.set_user("Administrator")
        return frappe.get_doc({
            "doctype": "Delivery Job", "customer": self.customer, "company": self.company,
            "scheduled_date": nowdate(), "address_display": "1 Fleet Street",
        }).insert(ignore_permissions=True).name

    # --- PRD fields ---------------------------------------------------------

    def test_prd_fields_on_the_forms(self):
        rp = frappe.get_meta("Rider Profile")
        for f in ("rider_name", "mobile_number", "email", "identification_number", "licence_number",
                  "licence_class", "licence_expiry", "employment_status", "default_vehicle", "employee"):
            self.assertTrue(rp.has_field(f), f)
        self.assertEqual(rp.get_field("identification_number").label, "National ID")
        self.assertIn("On Leave", rp.get_field("employment_status").options)
        self.assertTrue(frappe.get_meta("Employee").has_field("image"))  # profile photo

        v = frappe.get_meta("Vehicle")
        for f in ("license_plate", "make", "model", "vehicle_type", "last_odometer", "fuel_type", "end_date",
                  "custom_capacity_kg", "custom_capacity_m3", "custom_inspection_expiry", "custom_vehicle_status"):
            self.assertTrue(v.has_field(f), f)
        self.assertEqual(v.get_field("vehicle_type").options.split("\n"),
                         ["Bicycle", "Motorcycle", "Car", "Van", "Pickup", "Truck", "Lorry", "Other"])
        self.assertFalse(v.get_field("fuel_type").reqd)
        self.assertFalse(v.get_field("uom").reqd)
        self.assertTrue(v.get_field("last_odometer").reqd)

    # --- expiry rules ----------------------------------------------------------

    def test_expired_licence_blocks_assignment_and_dispatch(self):
        _, expired = self._rider(licence_expiry=add_days(nowdate(), -1))
        frappe.set_user(self.dispatcher)
        with self.assertRaises(frappe.ValidationError) as ctx:
            assign_delivery(self._job(), expired)
        self.assertIn("licence expired", str(ctx.exception))

        frappe.set_user(self.dispatcher)
        run = save_run(jobs=[self._job()], rider=expired, vehicle=self._vehicle())["run"]["name"]
        with self.assertRaises(frappe.ValidationError):
            dispatch_run(run, confirm=1)

        # Valid today but expired by the run's date.
        _, short = self._rider(licence_expiry=add_days(nowdate(), 2))
        frappe.set_user(self.dispatcher)
        future = save_run(jobs=[self._job()], rider=short, vehicle=self._vehicle(),
                          batch_date=add_days(nowdate(), 5))["run"]["name"]
        with self.assertRaises(frappe.ValidationError) as ctx:
            dispatch_run(future, confirm=1)
        self.assertIn("before the run date", str(ctx.exception))
        self.assertEqual(assign_delivery(self._job(), short)["status"], lc.ASSIGNED)

        # No licence on file doesn't block.
        _, unknown = self._rider()
        frappe.set_user(self.dispatcher)
        self.assertEqual(assign_delivery(self._job(), unknown)["status"], lc.ASSIGNED)

    def test_expired_insurance_or_inspection_blocks(self):
        _, rider = self._rider()
        for field in ("end_date", "custom_inspection_expiry"):
            vehicle = self._vehicle(**{field: add_days(nowdate(), -3)})
            frappe.set_user(self.dispatcher)
            with self.assertRaises(frappe.ValidationError) as ctx:
                assign_delivery(self._job(), rider, vehicle)
            self.assertIn("expired", str(ctx.exception))
            run = save_run(jobs=[self._job()], rider=rider, vehicle=vehicle)["run"]["name"]
            with self.assertRaises(frappe.ValidationError):
                dispatch_run(run, confirm=1)
            self.assertEqual(frappe.db.get_value("Delivery Batch", run, "batch_status"), lc.RUN_DRAFT)

    def test_expiring_soon_flags(self):
        _, soon = self._rider(licence_expiry=add_days(nowdate(), 10))
        _, later = self._rider(licence_expiry=add_days(nowdate(), 90))
        _, none = self._rider()
        rows = {r["rider"]: r["licence"] for r in cc._rider_rows()}
        self.assertEqual((rows[soon]["state"], rows[soon]["days"]), (fleet.SOON, 10))
        self.assertEqual(rows[later]["state"], fleet.OK)
        self.assertEqual(rows[none]["state"], fleet.MISSING)

        ok = self._vehicle(end_date=add_days(nowdate(), 5))
        bad = self._vehicle(custom_inspection_expiry=add_days(nowdate(), -1))
        vehicles = {v["vehicle"]: v for v in run_options()["vehicles"]}
        self.assertEqual(vehicles[ok]["insurance"]["state"], fleet.SOON)
        self.assertEqual(vehicles[ok]["inspection"]["state"], fleet.MISSING)
        self.assertTrue(vehicles[ok]["eligible"])
        self.assertEqual(vehicles[bad]["inspection"]["state"], fleet.EXPIRED)
        self.assertFalse(vehicles[bad]["eligible"])

        frappe.db.set_single_value("Delivery Settings", "expiry_warning_days", 5)
        self.assertEqual(fleet.expiry_state(add_days(nowdate(), 10))["state"], fleet.OK)
        frappe.db.set_single_value("Delivery Settings", "expiry_warning_days", 30)

    # --- registering riders -------------------------------------------------------

    def _new_rider_values(self, **kw):
        return {"email": f"new-{uuid.uuid4().hex[:6]}@example.com", "first_name": "New", "last_name": "Rider",
                "mobile_number": "+254711000111", "gender": self.gender, "date_of_birth": "1998-05-01",
                "company": self.company, "national_id": "12345678", "licence_number": "DL-1",
                "licence_class": "A", "licence_expiry": add_days(nowdate(), 400), **kw}

    def test_add_rider_creates_user_employee_and_profile(self):
        frappe.set_user(self.manager)
        values = self._new_rider_values(photo=PNG)
        with patch.object(fleet_api, "_outgoing_email", lambda: False), patch.dict(frappe.conf, {"developer_mode": 1}):
            res = create_rider(values)
        email = values["email"]
        self.assertTrue(frappe.db.exists("User", email))
        self.assertIn("Driver", frappe.get_roles(email))
        emp = frappe.db.get_value("Employee", {"user_id": email}, ["name", "cell_number", "image", "gender"], as_dict=True)
        self.assertEqual((emp.cell_number, emp.gender), ("+254711000111", self.gender))
        rider = res["rider"]
        self.assertEqual((rider["employee"], rider["user"], rider["licence_number"], rider["national_id"]),
                         (emp.name, email, "DL-1", "12345678"))
        self.assertEqual(rider["licence"]["state"], fleet.OK)
        # Photo: private, attached to the Rider Profile, linked from the Employee.
        self.assertTrue(emp.image.startswith("/private/files/"))
        self.assertTrue(frappe.db.exists("File", {"file_url": emp.image, "attached_to_doctype": "Rider Profile",
                                                  "attached_to_name": rider["rider"], "is_private": 1}))
        # Developer mode without email: a temporary password that works.
        from frappe.utils.password import check_password

        self.assertTrue(res["temporary_password"])
        self.assertEqual(check_password(email, res["temporary_password"]), email)

        with self.assertRaises(frappe.DuplicateEntryError):
            create_rider(dict(values, photo=None))

    def test_add_rider_is_all_or_nothing(self):
        frappe.set_user(self.manager)
        values = self._new_rider_values(photo=PNG)

        def boom(*a, **k):
            raise frappe.ValidationError("disk full")

        with patch.object(fleet_api, "_save_photo", boom), self.assertRaises(frappe.ValidationError):
            create_rider(values)
        self.assertFalse(frappe.db.exists("User", values["email"]))
        self.assertFalse(frappe.db.exists("Employee", {"user_id": values["email"]}))
        self.assertFalse(frappe.db.exists("Rider Profile", {"email": values["email"]}))
        with self.assertRaises(frappe.ValidationError):
            create_rider(self._new_rider_values(gender=""))  # required
        with self.assertRaises(frappe.ValidationError):
            create_rider(dict(self._new_rider_values(), password="x"))  # not allowed

    def test_status_changes(self):
        user, rider = self._rider()
        assigned, accepted = self._job(), self._job()
        frappe.set_user("Administrator")
        frappe.get_doc("Delivery Job", assigned).transition(lc.ASSIGNED, actor_role=lc.SYSTEM, rider_profile=rider)
        job = frappe.get_doc("Delivery Job", accepted)
        job.transition(lc.ASSIGNED, actor_role=lc.SYSTEM, rider_profile=rider)
        job.transition(lc.ACCEPTED, actor_role=lc.SYSTEM)

        frappe.set_user(self.manager)
        res = update_rider(rider, {"status": "Suspended"})
        self.assertEqual(sorted(res["unassigned_jobs"]), sorted([assigned, accepted]))
        for j in (assigned, accepted):
            self.assertEqual(frappe.db.get_value("Delivery Job", j, ["status", "rider_profile"]),
                             (lc.PENDING_DISPATCH, None))
        self.assertEqual(RiderAvailability.get_current_status(rider)["status"], "Offline")
        self.assertEqual(frappe.db.get_value("User", user, "enabled"), 1)  # Suspended keeps the login
        self.assertIsNone(lc.rider_for_user(user))  # but the rider API refuses them

        update_rider(rider, {"status": "Inactive"})
        self.assertEqual(frappe.db.get_value("User", user, "enabled"), 0)
        update_rider(rider, {"status": "Active"})
        self.assertEqual(frappe.db.get_value("User", user, "enabled"), 1)

        # Holding goods: refused, nothing changes.
        RiderAvailability.set_status(rider, "Available")
        out = self._job()
        frappe.set_user("Administrator")
        job = frappe.get_doc("Delivery Job", out)
        for step in (lc.ASSIGNED, lc.ACCEPTED, lc.OUT_FOR_DELIVERY):
            job.transition(step, actor_role=lc.SYSTEM, rider_profile=rider if step == lc.ASSIGNED else None)
        frappe.set_user(self.manager)
        with self.assertRaises(lc.InvalidTransitionError) as ctx:
            update_rider(rider, {"status": "Suspended"})
        self.assertIn(out, str(ctx.exception))
        self.assertEqual(frappe.db.get_value("Rider Profile", rider, "employment_status"), "Active")

    def test_edit_rider_fields(self):
        _, rider = self._rider()
        frappe.set_user(self.manager)
        res = update_rider(rider, {"licence_expiry": add_days(nowdate(), 3), "mobile_number": "+254722000222",
                                   "national_id": "999", "default_vehicle": self._vehicle()})
        self.assertEqual(res["rider"]["licence"]["state"], fleet.SOON)
        emp = frappe.db.get_value("Rider Profile", rider, "employee")
        self.assertEqual(frappe.db.get_value("Employee", emp, "cell_number"), "+254722000222")
        with self.assertRaises(frappe.ValidationError):
            update_rider(rider, {"email": "x@example.com"})  # not editable here

    # --- vehicles --------------------------------------------------------------------

    def test_vehicle_registration_and_status_rules(self):
        frappe.set_user(self.manager)
        plate = "BK" + uuid.uuid4().hex[:5].upper()
        res = create_vehicle({"license_plate": plate, "make": "Generic", "model": "City", "vehicle_type": "Bicycle",
                              "capacity_kg": 20, "capacity_m3": 0.1, "insurance_expiry": add_days(nowdate(), 200),
                              "inspection_expiry": add_days(nowdate(), 20)})
        v = res["vehicle"]
        self.assertEqual((v["vehicle"], v["vehicle_type"], v["fuel_type"], v["status"]), (plate, "Bicycle", None, "Available"))
        self.assertEqual((v["insurance"]["state"], v["inspection"]["state"]), (fleet.OK, fleet.SOON))
        with self.assertRaises(frappe.DuplicateEntryError):
            create_vehicle({"license_plate": plate, "make": "X", "model": "Y"})

        with self.assertRaises(frappe.ValidationError):
            update_vehicle(plate, {"status": "Assigned"})  # system-set only
        with self.assertRaises(frappe.ValidationError):
            update_vehicle(plate, {"license_plate": "OTHER1"})
        self.assertEqual(update_vehicle(plate, {"status": "Maintenance"})["vehicle"]["status"], "Maintenance")
        update_vehicle(plate, {"status": "Available", "capacity_kg": 25})

        # On an active run: its status can't be changed by hand.
        _, rider = self._rider()
        frappe.set_user(self.dispatcher)
        run = save_run(jobs=[self._job()], rider=rider, vehicle=plate)["run"]["name"]
        dispatch_run(run, confirm=1)
        frappe.set_user(self.manager)
        with self.assertRaises(frappe.ValidationError) as ctx:
            update_vehicle(plate, {"status": "Maintenance"})
        self.assertIn(run, str(ctx.exception))
        self.assertEqual(runs.vehicle_status(plate), runs.VEHICLE_ASSIGNED)

    # --- roles and the rider app --------------------------------------------------------

    def test_only_managers_register_or_edit(self):
        _, rider = self._rider()
        vehicle = self._vehicle()
        for user in (self.dispatcher, self.analyst):
            frappe.set_user(user)
            for call in (lambda: create_rider(self._new_rider_values()),
                         lambda: update_rider(rider, {"national_id": "1"}),
                         lambda: create_vehicle({"license_plate": "NOPE1", "make": "a", "model": "b"}),
                         lambda: update_vehicle(vehicle, {"capacity_kg": 1})):
                with self.assertRaises(frappe.PermissionError):
                    call()
        for role_user in (self.dispatcher,):
            self.assertFalse(frappe.has_permission("Rider Profile", "write", user=role_user))

    def test_rider_profile_shows_licence(self):
        user, rider = self._rider(licence_expiry=add_days(nowdate(), 12))
        frappe.db.set_value("Rider Profile", rider, {"licence_number": "DL-77", "licence_class": "B"})
        self.assertFalse(frappe.has_permission("Rider Profile", "write", user=user))
        frappe.set_user(user)
        data = get_my_profile()["data"]
        self.assertEqual((data["licence_number"], data["licence_class"], data["licence_state"], data["licence_days_left"]),
                         ("DL-77", "B", fleet.SOON, 12))
