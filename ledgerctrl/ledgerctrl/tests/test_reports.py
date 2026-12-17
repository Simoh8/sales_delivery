"""Feature N: the PRD's six reports on a small known data set (January 2025,
so nothing else on the site falls in the range), their filters, company
isolation, access, and that no report hard-codes a status. The old reports
are gone. Rolled back after the class."""

import os
import re
import uuid
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase


from ledgerctrl.ledgerctrl import assets, roles, runs
from ledgerctrl.ledgerctrl import lifecycle as lc
from ledgerctrl.ledgerctrl.report.asset_allocation_report import asset_allocation_report as asset_report
from ledgerctrl.ledgerctrl.report.daily_delivery_report import daily_delivery_report as daily
from ledgerctrl.ledgerctrl.report.delivery_turnaround_report import delivery_turnaround_report as turnaround
from ledgerctrl.ledgerctrl.report.driver_performance_report import driver_performance_report as drivers
from ledgerctrl.ledgerctrl.report.failed_delivery_report import failed_delivery_report as failed
from ledgerctrl.ledgerctrl.report.vehicle_utilisation_report import vehicle_utilisation_report as vehicles

D1, D2 = "2025-01-10", "2025-01-11"
RANGE = {"from_date": D1, "to_date": D2}
NEW_REPORTS = ["Daily Delivery Report", "Driver Performance Report", "Vehicle Utilisation Report",
               "Failed Delivery Report", "Delivery Turnaround Report", "Asset Allocation Report"]


def rows_by(data, key):
    return {str(r[key]): r for r in data}


class TestReports(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._commit = patch.object(frappe.db, "commit", lambda *a, **k: None)
        cls._commit.start()
        frappe.set_user("Administrator")
        cls.tag = uuid.uuid4().hex[:6]
        cls.company = (frappe.db.get_single_value("Global Defaults", "default_company")
                       or frappe.db.get_value("Company", {}, "name"))
        cls.other = frappe.get_doc({
            "doctype": "Company", "company_name": f"LC Reports B {cls.tag}", "abbr": f"LR{cls.tag[:3].upper()}",
            "default_currency": frappe.db.get_value("Company", cls.company, "default_currency"),
            "country": frappe.db.get_value("Company", cls.company, "country"),
        }).insert(ignore_permissions=True).name
        group = frappe.db.get_value("Item Group", {"is_group": 0}, "name")
        cls.item = f"RP Item {cls.tag}"
        frappe.get_doc({"doctype": "Item", "item_code": cls.item, "item_name": cls.item, "item_group": group,
                        "stock_uom": "Nos", "is_stock_item": 0, "weight_per_unit": 5, "weight_uom": "Kg"}
                       ).insert(ignore_permissions=True)
        cls.customer = frappe.get_doc({
            "doctype": "Customer", "customer_name": f"RP Cust {cls.tag}", "customer_type": "Individual",
            "customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
            "territory": frappe.db.get_value("Territory", {"is_group": 0}, "name"),
        }).insert(ignore_permissions=True).name
        cls.emp_a, cls.rider_a = cls._rider("a", cls.company)
        cls.emp_b, cls.rider_b = cls._rider("b", cls.company)
        cls.vehicle = frappe.get_doc({
            "doctype": "Vehicle", "license_plate": "RP" + uuid.uuid4().hex[:6].upper(), "make": "Test", "model": "Van",
            "last_odometer": 0, "company": cls.company, "custom_capacity_kg": 100,
            "custom_vehicle_status": runs.VEHICLE_AVAILABLE,
        }).insert(ignore_permissions=True).name

        # A1: assigned D1 09:10 to A, out 09:30, arrived 10:30, delivered 11:00 (cod 100)
        cls.a1 = cls._job(cls.company, "09:00", cod=100, rider=cls.rider_a, vehicle=cls.vehicle, status=lc.DELIVERED,
                          dispatched=f"{D1} 09:10", en_route=f"{D1} 09:30", arrived=f"{D1} 10:30",
                          completed=f"{D1} 11:00")
        # A2: assigned D1 09:15 to A, arrived D2 09:00, partially delivered D2 10:00 (cod 50)
        cls.a2 = cls._job(cls.company, "09:00", cod=50, rider=cls.rider_a, vehicle=cls.vehicle,
                          status=lc.PARTIALLY_DELIVERED, dispatched=f"{D1} 09:15", arrived=f"{D2} 09:00",
                          completed=f"{D2} 10:00")
        # A3: assigned D1 09:20 to B, failed D1 12:00 (customer unavailable), returned D1 13:00 (cod 70)
        cls.a3 = cls._job(cls.company, "09:00", cod=70, rider=cls.rider_b, status=lc.RETURNED,
                          dispatched=f"{D1} 09:20")
        # A4: created D2, cancelled D2
        cls.a4 = cls._job(cls.company, "08:00", day=D2, cod=0, status=lc.CANCELLED)
        # B1: other company, created and delivered D1 (cod 999)
        cls.b1 = cls._job(cls.other, "09:00", cod=999, status=lc.DELIVERED, dispatched=f"{D1} 09:05",
                          completed=f"{D1} 10:00")

        for job, at in ((cls.a1, f"{D1} 09:10"), (cls.a2, f"{D1} 09:15"), (cls.a3, f"{D1} 09:20"),
                        (cls.b1, f"{D1} 09:05")):
            cls._event(job, lc.PENDING_DISPATCH, lc.ASSIGNED, at)
        cls._event(cls.a3, lc.OUT_FOR_DELIVERY, lc.FAILED, f"{D1} 12:00")
        cls._event(cls.a3, lc.FAILED, lc.RETURNED, f"{D1} 13:00")
        cls._event(cls.a4, lc.PENDING_DISPATCH, lc.CANCELLED, f"{D2} 08:30")

        cls._assignment(cls.a1, cls.emp_a, f"{D1} 09:10")
        cls._assignment(cls.a2, cls.emp_a, f"{D1} 09:15")
        cls._assignment(cls.a2, cls.emp_a, f"{D1} 08:00", rejected=f"{D2} 08:05")
        cls._assignment(cls.a3, cls.emp_b, f"{D1} 09:20")
        frappe.get_doc({
            "doctype": "Delivery Attempt", "delivery_job": cls.a3, "attempt_number": 1, "rider": cls.rider_b,
            "attempt_date": D1, "arrival_time": f"{D1} 11:50", "completion_time": f"{D1} 12:00",
            "attempt_status": lc.ATTEMPT_CUSTOMER_UNAVAILABLE, "failure_reason": "Customer unavailable",
            "notes": "No answer",
        }).insert(ignore_permissions=True)
        pod = frappe.get_doc({"doctype": "Proof of Delivery", "delivery_job": cls.a1, "delivery_timestamp": f"{D1} 11:00",
                              "override_by": "Administrator", "override_reason": "No phone"})
        pod.flags.ignore_validate = pod.flags.ignore_mandatory = pod.flags.ignore_links = True
        pod.insert(ignore_permissions=True)

        run = frappe.get_doc({"doctype": "Delivery Batch", "batch_date": D1, "company": cls.company,
                              "assigned_rider": cls.rider_a, "assigned_vehicle": cls.vehicle,
                              "total_estimated_distance": 12, "jobs": [{"delivery_job": cls.a1}, {"delivery_job": cls.a2}]})
        run.flags.ignore_validate = run.flags.ignore_links = True
        run.insert(ignore_permissions=True)
        frappe.db.set_value("Delivery Batch", run.name, "batch_status", lc.RUN_COMPLETED, update_modified=False)
        for job in (cls.a1, cls.a2):
            frappe.db.set_value("Delivery Job", job, "delivery_batch", run.name, update_modified=False)
        cls.run_name = run.name

        cls.asset_held = cls._asset("held")
        assets.change_asset(cls.asset_held, assets.ASSIGN, rider=cls.rider_a)
        cls.asset_free = cls._asset("free")

        cls.analyst = cls._user("an", roles.ANALYST)
        cls.restricted = cls._user("ra", roles.ANALYST)
        frappe.get_doc({"doctype": "User Permission", "user": cls.restricted, "allow": "Company",
                        "for_value": cls.company, "apply_to_all_doctypes": 1}).insert(ignore_permissions=True)
        cls.driver = cls._user("drv", roles.DRIVER)

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls._commit.stop()

    # --- fixtures --------------------------------------------------------------------

    @classmethod
    def _user(cls, key, *role_names):
        return frappe.get_doc({
            "doctype": "User", "email": f"rp-{key}-{cls.tag}@example.com", "first_name": f"RP {key}",
            "send_welcome_email": 0, "roles": [{"role": r} for r in role_names],
        }).insert(ignore_permissions=True).name

    @classmethod
    def _rider(cls, key, company):
        emp = frappe.get_doc({
            "doctype": "Employee", "first_name": "RP", "last_name": f"{key}-{cls.tag}", "company": company,
            "status": "Active", "gender": frappe.db.get_value("Gender", {}, "name") or "Male",
            "date_of_birth": "1995-01-01", "date_of_joining": "2024-01-01",
        }).insert(ignore_permissions=True).name
        rider = frappe.get_doc({
            "doctype": "Rider Profile", "rider_name": f"RP Rider {key} {cls.tag}", "employee": emp,
            "company": company, "employment_status": "Active", "licence_expiry": "2030-01-01",
        }).insert(ignore_permissions=True).name
        return emp, rider

    @classmethod
    def _job(cls, company, created, day=D1, cod=0, rider=None, vehicle=None, status=lc.PENDING_DISPATCH,
             dispatched=None, en_route=None, arrived=None, completed=None):
        job = frappe.get_doc({
            "doctype": "Delivery Job", "customer": cls.customer, "company": company, "scheduled_date": day,
            "items": [{"item_code": cls.item, "item_name": cls.item, "qty": 2, "uom": "Nos", "rate": 10, "amount": 20}],
        }).insert(ignore_permissions=True).name
        emp = frappe.db.get_value("Rider Profile", rider, "employee") if rider else None
        frappe.db.set_value("Delivery Job", job, {
            "creation": f"{day} {created}", "status": status, "cod_expected": cod, "rider_profile": rider,
            "driver": emp, "vehicle": vehicle, "dispatched_at": dispatched, "en_route_at": en_route,
            "arrived_at": arrived, "completed_at": completed,
        }, update_modified=False)
        return job

    @classmethod
    def _event(cls, job, old, new, at):
        frappe.get_doc({"doctype": "Delivery Event", "delivery_job": job, "event_type": lc.EVENT_STATUS_CHANGE,
                        "timestamp": at, "old_status": old, "new_status": new, "actor_role": lc.SYSTEM,
                        "created_by": "Administrator"}).insert(ignore_permissions=True)

    @classmethod
    def _assignment(cls, job, employee, at, rejected=None):
        frappe.get_doc({
            "doctype": "Assignment History", "delivery_job": job, "driver": employee, "assigned_at": at,
            "assignment_status": lc.ASSIGNMENT_REJECTED if rejected else "Assigned", "rejected_at": rejected,
        }).insert(ignore_permissions=True)

    @classmethod
    def _asset(cls, key):
        return frappe.get_doc({"doctype": "Delivery Asset", "asset_code": f"RP-{key}-{cls.tag}", "asset_name": key,
                               "asset_type": "Delivery crate", "company": cls.company}).insert(ignore_permissions=True).name

    def setUp(self):
        frappe.set_user("Administrator")
        frappe.local.response.http_status_code = 200

    def tearDown(self):
        frappe.set_user("Administrator")
        frappe.local.response.http_status_code = 200
        super().tearDown()

    # --- 1. daily ----------------------------------------------------------------------

    def test_daily_delivery_report(self):
        _cols, data, message, chart, summary = daily.execute(dict(RANGE, company=self.company))
        d1, d2 = rows_by(data, "date")[D1], rows_by(data, "date")[D2]
        self.assertEqual({k: d1[k] for k in daily.COUNTS},
                         {"created": 3, "dispatched": 3, "delivered": 1, "partially_delivered": 0, "failed": 1,
                          "returned": 1, "cancelled": 0})
        self.assertEqual((d1["success_rate"], d1["expected"], d1["to_collect"]), (50.0, 220.0, 100.0))
        self.assertEqual({k: d2[k] for k in daily.COUNTS},
                         {"created": 1, "dispatched": 0, "delivered": 0, "partially_delivered": 1, "failed": 0,
                          "returned": 0, "cancelled": 1})
        self.assertEqual((d2["success_rate"], d2["to_collect"]), (100.0, 50.0))
        self.assertIn("not cash received", message)
        labels = [c["label"] for c in _cols]
        self.assertIn("To collect on delivered jobs", labels)
        self.assertEqual(chart["data"]["labels"], [D1, D2])

    def test_daily_rider_filter(self):
        data = daily.execute(dict(RANGE, company=self.company, rider=self.rider_b))[1]
        d1 = rows_by(data, "date")[D1]
        self.assertEqual((d1["dispatched"], d1["failed"], d1["delivered"]), (1, 1, 0))

    # --- 2. drivers --------------------------------------------------------------------

    def test_driver_performance(self):
        data = rows_by(drivers.execute(dict(RANGE, company=self.company))[1], "rider")
        a, b = data[self.rider_a], data[self.rider_b]
        self.assertEqual((a["assigned"], a["delivered"], a["partially_delivered"], a["failed"], a["rejected"]),
                         (3, 1, 1, 0, 1))
        self.assertEqual((a["success_rate"], a["avg_assigned_to_delivered"], a["avg_arrived_to_delivered"]),
                         (100.0, 797.5, 45.0))
        self.assertEqual((a["code_overrides"], a["licence"]), (1, "ok"))
        self.assertEqual((b["assigned"], b["failed"], b["success_rate"]), (1, 1, 0.0))

    # --- 3. vehicles -------------------------------------------------------------------

    def test_vehicle_utilisation(self):
        data = vehicles.execute(dict(RANGE, vehicle=self.vehicle))[1]
        self.assertEqual(len(data), 1)
        v = data[0]
        self.assertEqual((v["runs"], v["stops"], v["standalone"], v["days_used"]), (1, 2, 0, 1))
        self.assertEqual((v["weight_kg"], v["capacity_kg"], v["avg_load_pct"]), (20.0, 100.0, 20.0))
        self.assertEqual((v["distance_km"], v["distance_source"]), (12.0, "est."))

    # --- 4. failed -----------------------------------------------------------------------

    def test_failed_delivery_report(self):
        _cols, data, _m, chart, summary = failed.execute(dict(RANGE, company=self.company))
        self.assertEqual(len(data), 1)
        row = data[0]
        self.assertEqual((row["delivery_job"], row["rider"], row["reason"], row["notes"], row["outcome"]),
                         (self.a3, self.rider_b, "Customer unavailable", "No answer", "Goods returned"))
        self.assertEqual(summary[1], {"label": "Customer unavailable", "value": 1, "datatype": "Int"})
        self.assertEqual(failed.execute(dict(RANGE, company=self.company, rider=self.rider_a))[1], [])

    # --- 5. turnaround -------------------------------------------------------------------

    def test_delivery_turnaround(self):
        data = rows_by(turnaround.execute(dict(RANGE, company=self.company))[1], "delivery_job")
        self.assertEqual(set(data), {self.a1, self.a2})
        a1 = data[self.a1]
        self.assertEqual((a1["dn_to_created"], a1["created_to_assigned"], a1["assigned_to_out"], a1["out_to_arrived"],
                          a1["arrived_to_delivered"], a1["total"]), (None, 10.0, 20.0, 60.0, 30.0, 120.0))
        by_rider = turnaround.execute(dict(RANGE, company=self.company, group_by="Rider"))[1]
        self.assertEqual(len(by_rider), 1)
        self.assertEqual((by_rider[0]["group"], by_rider[0]["jobs"], by_rider[0]["arrived_to_delivered_avg"]),
                         (self.rider_a, 2, 45.0))
        by_day = rows_by(turnaround.execute(dict(RANGE, company=self.company, group_by="Day"))[1], "group")
        self.assertEqual((by_day[D1]["jobs"], by_day[D2]["jobs"]), (1, 1))

    # --- 6. assets -----------------------------------------------------------------------

    def test_asset_allocation(self):
        data = rows_by(asset_report.execute({"company": self.company})[1], "asset")
        held, free = data[self.asset_held], data[self.asset_free]
        self.assertEqual((held["status"], held["rider"], held["handovers"], held["days_held"]),
                         (assets.ASSIGNED, self.rider_a, 2, 0))
        self.assertEqual((free["status"], free["handovers"], free["since"]), (assets.AVAILABLE, 1, None))
        only = asset_report.execute({"company": self.company, "status": assets.ASSIGNED, "rider": self.rider_a})[1]
        self.assertEqual([r["asset"] for r in only], [self.asset_held])

    # --- access and companies -----------------------------------------------------------

    def test_company_isolation(self):
        frappe.set_user(self.restricted)
        d1 = rows_by(daily.execute(RANGE)[1], "date")[D1]
        self.assertEqual((d1["created"], d1["to_collect"]), (3, 100.0), "company B's job isn't counted")
        with self.assertRaises(frappe.PermissionError):
            daily.execute(dict(RANGE, company=self.other))
        frappe.set_user(self.analyst)
        b = rows_by(daily.execute(dict(RANGE, company=self.other))[1], "date")[D1]
        self.assertEqual((b["created"], b["delivered"], b["to_collect"]), (1, 1, 999.0))
        both = rows_by(daily.execute(RANGE)[1], "date")[D1]
        self.assertGreaterEqual(both["created"], 4)

    def test_drivers_cant_run_reports(self):
        frappe.set_user(self.driver)
        for module in (daily, drivers, vehicles, failed, turnaround):
            with self.assertRaises(frappe.PermissionError):
                module.execute(dict(RANGE))
        with self.assertRaises(frappe.PermissionError):
            asset_report.execute({})

    def test_report_records(self):
        reports = {r.name: r for r in frappe.get_all("Report", filters={"name": ["in", NEW_REPORTS]},
                                                      fields=["name", "report_type", "is_standard", "disabled"])}
        self.assertEqual(set(reports), set(NEW_REPORTS))
        self.assertTrue(all(r.report_type == "Script Report" and not r.disabled for r in reports.values()))
        report_roles = set(frappe.get_all("Has Role", filters={"parent": "Daily Delivery Report", "parenttype": "Report"},
                                          pluck="role"))
        self.assertEqual(report_roles, set(roles.roles_with(roles.VIEW_REPORTS)))
        ledgerctrl_reports = frappe.get_all("Report", filters={"module": "Ledgerctrl"}, pluck="name")
        self.assertEqual(sorted(ledgerctrl_reports), sorted(NEW_REPORTS), "the 15 old reports are gone")

    def test_no_hard_coded_statuses_in_reports(self):
        statuses = set(lc.JOB_STATUSES) | {lc.RUN_DRAFT, lc.RUN_ASSIGNED, lc.RUN_IN_PROGRESS, lc.RUN_COMPLETED,
                                           lc.RUN_CANCELLED, lc.ATTEMPT_SUCCESSFUL, *lc.ATTEMPT_FAILED_STATUSES,
                                           lc.ASSIGNMENT_REJECTED, assets.AVAILABLE, assets.ASSIGNED, assets.LOST,
                                           assets.RETIRED, assets.DAMAGED}
        pattern = re.compile(r"""(?<!_\()["'](%s)["']""" % "|".join(re.escape(s) for s in statuses))
        root = frappe.get_app_path("ledgerctrl", "ledgerctrl", "report")
        found = []
        for name in os.listdir(root):
            path = os.path.join(root, name, f"{name}.py")
            if os.path.exists(path):
                for n, line in enumerate(open(path, encoding="utf-8"), 1):
                    if pattern.search(line):
                        found.append(f"{name}.py:{n}: {line.strip()}")
        self.assertEqual(found, [])
