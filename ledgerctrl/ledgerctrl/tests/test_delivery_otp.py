"""Customer delivery confirmation codes (Feature J, part 1).

request_delivery_otp, submit_proof_of_delivery with a code, dispatcher
override, and that the code is never stored or returned in clear.
All data is rolled back by IntegrationTestCase.
"""

import inspect
import json
import uuid
from datetime import timedelta
from unittest.mock import patch

import frappe
import requests
from frappe.tests import IntegrationTestCase
from frappe.utils import now_datetime, nowdate

from ledgerctrl.ledgerctrl import lifecycle as lc
from ledgerctrl.ledgerctrl.api import command_center_api as cc
from ledgerctrl.ledgerctrl.api import delivery_ops_api, rider_api
from ledgerctrl.ledgerctrl.doctype.delivery_otp import delivery_otp as otp_lib

# Raw logic plus the rider-app error mapping (no JWT layer).
request_otp = rider_api.rider_endpoint(inspect.unwrap(rider_api.request_delivery_otp))
submit_pod = rider_api.rider_endpoint(inspect.unwrap(delivery_ops_api.submit_proof_of_delivery))
get_meta = rider_api.rider_endpoint(inspect.unwrap(rider_api.get_lifecycle_meta))
get_my_deliveries = rider_api.rider_endpoint(inspect.unwrap(rider_api.get_my_deliveries))
allow_without_code = inspect.unwrap(cc.allow_completion_without_otp)

CODE = 480913  # what secrets.randbelow returns in these tests
CODE_STR = "480913"
PHONE = "+254700000123"


class TestDeliveryOtp(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")
        cls.tag = uuid.uuid4().hex[:6]
        cls.company = (
            frappe.db.get_single_value("Global Defaults", "default_company")
            or frappe.db.get_value("Company", {}, "name")
        )
        frappe.db.set_single_value("Delivery Settings", "allow_multiple_active_deliveries", 1)
        frappe.db.set_single_value("Delivery Settings", "require_otp", 0)
        frappe.db.set_single_value("Delivery Settings", {"require_photograph": 0, "require_signature": 0})
        frappe.db.set_single_value("SMS Settings", "sms_gateway_url", "")
        cls.user_a, cls.rider_a = cls._make_rider("a")
        cls.user_b, cls.rider_b = cls._make_rider("b")
        cls.dispatcher = cls._make_user("dispatcher", "Delivery Dispatcher")
        cls.analyst = cls._make_user("analyst", "Delivery Analyst")
        cls.customer = frappe.get_doc({
            "doctype": "Customer", "customer_name": f"OTP Cust {cls.tag}",
            "customer_type": "Individual",
            "customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
            "territory": frappe.db.get_value("Territory", {"is_group": 0}, "name"),
        }).insert(ignore_permissions=True).name
        cls.item = f"OTP Item {cls.tag}"
        frappe.get_doc({
            "doctype": "Item", "item_code": cls.item, "item_name": cls.item,
            "item_group": frappe.db.get_value("Item Group", {"is_group": 0}, "name"),
            "stock_uom": "Nos", "is_stock_item": 0,
        }).insert(ignore_permissions=True)

    def setUp(self):
        frappe.set_user("Administrator")
        frappe.local.response.http_status_code = 200
        self._commit = patch.object(frappe.db, "commit", lambda *a, **k: None)
        self._commit.start()
        self._code = patch.object(otp_lib.secrets, "randbelow", return_value=CODE)
        self._code.start()

    def tearDown(self):
        self._code.stop()
        self._commit.stop()
        frappe.set_user("Administrator")
        frappe.local.response.http_status_code = 200
        frappe.db.set_single_value("Delivery Settings", "require_otp", 0)
        super().tearDown()

    # --- fixtures ------------------------------------------------------

    @classmethod
    def _make_user(cls, key, role):
        return frappe.get_doc({
            "doctype": "User", "email": f"otp-{key}-{cls.tag}@example.com",
            "first_name": f"OTP {key}", "send_welcome_email": 0, "roles": [{"role": role}],
        }).insert(ignore_permissions=True).name

    @classmethod
    def _make_rider(cls, key):
        user = cls._make_user(key, "Delivery Rider")
        emp = frappe.get_doc({
            "doctype": "Employee", "first_name": "OTP", "last_name": f"{key}-{cls.tag}",
            "company": cls.company, "status": "Active",
            "gender": frappe.db.get_value("Gender", {}, "name") or "Male",
            "date_of_birth": "1995-01-01", "date_of_joining": nowdate(), "user_id": user,
        }).insert(ignore_permissions=True).name
        rider = frappe.get_doc({
            "doctype": "Rider Profile", "rider_name": f"OTP Rider {key} {cls.tag}",
            "employee": emp, "company": cls.company, "employment_status": "Active",
        }).insert(ignore_permissions=True).name
        return user, rider

    def _job(self, status=lc.ARRIVED, rider=None, phone=PHONE, **kw):
        frappe.set_user("Administrator")
        job = frappe.get_doc({
            "doctype": "Delivery Job", "customer": self.customer, "company": self.company,
            "scheduled_date": nowdate(), "customer_contact": phone, **kw,
        }).insert(ignore_permissions=True)
        path = [lc.ASSIGNED, lc.ACCEPTED, lc.OUT_FOR_DELIVERY, lc.ARRIVED]
        for step in path[: path.index(status) + 1] if status in path else []:
            job.transition(step, actor_role=lc.SYSTEM,
                           rider_profile=(rider or self.rider_a) if step == lc.ASSIGNED else None)
        job.reload()
        return job

    def _eid(self, label):
        return f"otp-{self.tag}-{label}-{uuid.uuid4().hex[:6]}"

    def _status(self):
        code = frappe.local.response.http_status_code
        frappe.local.response.http_status_code = 200
        return code

    def _request(self, job, user=None, eid=None):
        frappe.set_user(user or self.user_a)
        return request_otp(job.name, eid or self._eid("req"))

    def _age_sends(self, job, seconds=120):
        """Move the job's sends into the past (beyond the resend cooldown)."""
        frappe.db.sql(
            "UPDATE `tabDelivery OTP` SET sent_at = %s WHERE delivery_job = %s",
            (now_datetime() - timedelta(seconds=seconds), job.name),
        )

    def _pod(self, job, otp=None, eid=None, **kw):
        frappe.set_user(self.user_a)
        return submit_pod(job.name, eid or self._eid("pod"), otp=otp, recipient_name="Mary", **kw)

    # --- request_delivery_otp -------------------------------------------

    def test_request_only_when_arrived_and_own_job(self):
        early = self._job(lc.OUT_FOR_DELIVERY)
        res = self._request(early)
        self.assertEqual((self._status(), res["error"]), (409, "invalid_transition"))
        self.assertEqual(res["job"]["status"], lc.OUT_FOR_DELIVERY)

        other = self._job(rider=self.rider_b)
        res = self._request(other)
        self.assertEqual((self._status(), res["error"]), (403, "forbidden"))
        self.assertEqual(frappe.db.count("Delivery OTP", {"delivery_job": ["in", [early.name, other.name]]}), 0)

    def test_request_sends_hash_only_and_never_returns_code(self):
        job = self._job()
        res = self._request(job)
        self.assertEqual(self._status(), 200)
        self.assertTrue(res["ok"])
        self.assertEqual(res["sent_to"], "+2547****123")
        self.assertEqual(res["channel"], "developer_console")
        self.assertEqual(res["sends_left"], 4)
        self.assertNotIn(CODE_STR, json.dumps(res))

        rec = frappe.get_doc("Delivery OTP", {"delivery_job": job.name})
        self.assertEqual((rec.status, rec.attempts, rec.sent_to), ("Active", 0, "+2547****123"))
        self.assertEqual(len(rec.code_hash), 64)
        self.assertNotIn(CODE_STR, rec.code_hash)
        self.assertNotIn(CODE_STR, json.dumps(rec.as_dict(), default=str))
        # Developer mode, no gateway: the code is only in the cache for the form.
        self.assertEqual(otp_lib.dev_code(job.name)["code"], CODE_STR)

    def test_cooldown_replay_and_send_limit(self):
        job = self._job()
        eid = self._eid("first")
        first = self._request(job, eid=eid)
        again = self._request(job, eid=eid)
        self.assertTrue(again["duplicate"])
        self.assertEqual(frappe.db.count("Delivery OTP", {"delivery_job": job.name}), 1)

        res = self._request(job)
        self.assertEqual((self._status(), res["error"]), (409, "otp_cooldown"))
        self.assertEqual(res["resend_after"], first["resend_after"])

        for _ in range(4):
            self._age_sends(job)
            self.assertTrue(self._request(job)["ok"])
        self.assertEqual(frappe.db.count("Delivery OTP", {"delivery_job": job.name, "status": "Active"}), 1)
        self._age_sends(job)
        res = self._request(job)
        self.assertEqual((self._status(), res["error"]), (409, "otp_send_limit"))

    def test_no_phone_and_no_sms(self):
        res = self._request(self._job(phone=""))
        self.assertEqual((self._status(), res["error"]), (409, "no_customer_phone"))
        with patch.dict(frappe.conf, {"developer_mode": 0}):
            res = self._request(self._job())
        self.assertEqual((self._status(), res["error"]), (409, "sms_unavailable"))

    def test_sms_gateway_success_failure_and_log_scrubbed(self):
        from frappe.core.doctype.sms_settings import sms_settings

        frappe.db.set_single_value("SMS Settings", {
            "sms_gateway_url": "https://sms.example.invalid/send",
            "message_parameter": "text", "receiver_parameter": "to",
        })
        sent = []
        with patch.object(sms_settings, "send_request",
                          side_effect=lambda url, params, *a, **k: sent.append(dict(params)) or 200):
            job = self._job()
            res = self._request(job)
        self.assertEqual((self._status(), res["channel"]), (200, "sms"))
        self.assertIn(CODE_STR, sent[0]["text"], "the customer gets the code")
        self.assertIn("700000123", sent[0]["to"])
        if frappe.db.exists("DocType", "SMS Log"):
            logs = frappe.get_all("SMS Log", filters={"message": ["like", f"%{job.name}%"]}, pluck="message")
            self.assertTrue(logs)
            for message in logs:
                self.assertNotIn(CODE_STR, message)
                self.assertIn("******", message)

        def fail(*a, **k):
            raise requests.HTTPError("502 Bad Gateway")

        with patch.object(sms_settings, "send_request", side_effect=fail):
            failed_job = self._job()
            res = self._request(failed_job)
        self.assertEqual((self._status(), res["error"]), (409, "sms_failed"))
        self.assertEqual(frappe.db.count("Delivery OTP", {"delivery_job": failed_job.name}), 0)
        frappe.db.set_single_value("SMS Settings", "sms_gateway_url", "")

    # --- submit_proof_of_delivery -----------------------------------------

    def test_success_creates_pod_and_replay_is_idempotent(self):
        dn = frappe.get_doc({
            "doctype": "Delivery Note", "customer": self.customer, "company": self.company,
            "posting_date": nowdate(), "items": [{"item_code": self.item, "qty": 1, "rate": 100}],
        }).insert(ignore_permissions=True)
        dn.submit()
        before = frappe.db.get_value("Delivery Note", dn.name, ["status", "docstatus", "modified"], as_dict=True)
        frappe.db.set_single_value("Delivery Settings", "require_otp", 1)

        job = self._job(delivery_note=dn.name)
        self._request(job)
        eid = self._eid("ok")
        res = self._pod(job, otp=CODE_STR, eid=eid, lat=-1.28, lng=36.82)
        self.assertEqual(self._status(), 200)
        self.assertEqual((res["ok"], res["duplicate"], res["job"]["status"], res["verification_method"]),
                         (True, False, lc.DELIVERED, "OTP"))
        self.assertTrue(res["event_id"])
        pod = frappe.get_doc("Proof of Delivery", res["pod"])
        self.assertEqual((pod.verification_method, pod.outcome, pod.recipient_name, pod.otp_verification_status),
                         ("OTP", lc.DELIVERED, "Mary", "Verified"))
        self.assertEqual((pod.gps_latitude, pod.gps_longitude), (-1.28, 36.82))
        rec = frappe.get_doc("Delivery OTP", pod.delivery_otp)
        self.assertEqual((rec.status, rec.proof_of_delivery), ("Verified", pod.name))

        replay = self._pod(job, otp=CODE_STR, eid=eid)
        self.assertEqual((replay["duplicate"], replay["pod"], replay["event_id"]), (True, pod.name, res["event_id"]))
        self.assertEqual(frappe.db.count("Proof of Delivery", {"delivery_job": job.name}), 1)

        after = frappe.db.get_value("Delivery Note", dn.name, ["status", "docstatus", "modified"], as_dict=True)
        self.assertEqual(before, after, "the Delivery Note is never changed")

    def test_wrong_codes_count_and_lock(self):
        job = self._job()
        self._request(job)
        for left in (4, 3, 2, 1):
            res = self._pod(job, otp="000000")
            self.assertEqual((self._status(), res["error"], res["attempts_left"]), (422, "otp_invalid", left))
        rec = frappe.get_doc("Delivery OTP", {"delivery_job": job.name})
        self.assertEqual((rec.attempts, rec.status), (4, "Active"), "attempts survive the error response")
        res = self._pod(job, otp="000000")
        self.assertEqual((self._status(), res["error"], res["attempts_left"]), (409, "otp_locked", 0))
        res = self._pod(job, otp=CODE_STR)
        self.assertEqual((self._status(), res["error"]), (409, "otp_locked"), "even the right code is refused")
        self.assertEqual(frappe.db.get_value("Delivery Job", job.name, "status"), lc.ARRIVED)

        self._age_sends(job)
        self._request(job)
        self.assertTrue(self._pod(job, otp=CODE_STR)["ok"], "a new code works")

    def test_expired_missing_and_required(self):
        job = self._job()
        frappe.db.set_single_value("Delivery Settings", "require_otp", 1)
        res = self._pod(job)
        self.assertEqual((self._status(), res["error"]), (422, "otp_required"))
        res = self._pod(job, otp=CODE_STR)
        self.assertEqual((self._status(), res["error"]), (409, "otp_not_requested"))
        self._request(job)
        frappe.db.set_value("Delivery OTP", {"delivery_job": job.name}, "expires_at",
                            now_datetime() - timedelta(seconds=1))
        res = self._pod(job, otp=CODE_STR)
        self.assertEqual((self._status(), res["error"]), (409, "otp_expired"))
        self.assertEqual(frappe.db.get_value("Delivery OTP", {"delivery_job": job.name}, "status"), "Expired")
        self.assertEqual(frappe.db.get_value("Delivery Job", job.name, "status"), lc.ARRIVED)

    def test_not_required_when_setting_off(self):
        job = self._job()
        res = self._pod(job)
        self.assertEqual(res["verification_method"], "Not required")

    def test_other_pod_errors(self):
        job = self._job(lc.OUT_FOR_DELIVERY)
        res = self._pod(job)
        self.assertEqual((self._status(), res["error"]), (409, "invalid_transition"))
        arrived = self._job()
        frappe.set_user(self.user_a)
        res = submit_pod(arrived.name, self._eid("x"))
        self.assertEqual((self._status(), res["error"]), (422, "validation_error"))
        self.assertIn("recipient_name", res["message"])
        res = self._pod(arrived, outcome="Completed")
        self.assertEqual((self._status(), res["error"]), (422, "validation_error"))
        other = self._job(rider=self.rider_b)
        res = self._pod(other)
        self.assertEqual((self._status(), res["error"]), (403, "forbidden"))

    # --- dispatcher override ------------------------------------------------

    def test_override_needs_dispatcher_and_is_recorded(self):
        frappe.db.set_single_value("Delivery Settings", "require_otp", 1)
        job = self._job()
        for who in (self.user_a, self.analyst):
            frappe.set_user(who)
            with self.assertRaises(frappe.PermissionError):
                allow_without_code(job.name, "No phone")
        frappe.set_user(self.dispatcher)
        with self.assertRaises(frappe.ValidationError):
            allow_without_code(job.name, "  ")
        with self.assertRaises(lc.InvalidTransitionError):
            allow_without_code(self._job(lc.OUT_FOR_DELIVERY).name, "No phone")
        frappe.set_user(self.dispatcher)
        allow_without_code(job.name, "Customer has no phone")

        frappe.set_user(self.user_a)
        row = next(r for r in get_my_deliveries()["data"] if r["name"] == job.name)
        self.assertFalse(row["otp_required"])
        res = self._pod(job)
        self.assertEqual(res["verification_method"], "Dispatcher override")
        pod = frappe.get_doc("Proof of Delivery", res["pod"])
        self.assertEqual((pod.override_by, pod.override_reason), (self.dispatcher, "Customer has no phone"))

    def test_dev_code_only_for_dispatchers_in_developer_mode(self):
        job = self._job()
        self._request(job)
        frappe.set_user(self.user_a)
        with self.assertRaises(frappe.PermissionError):
            otp_lib.get_dev_delivery_otp(job.name)
        frappe.set_user(self.dispatcher)
        self.assertEqual(otp_lib.get_dev_delivery_otp(job.name)["code"], CODE_STR)
        with patch.dict(frappe.conf, {"developer_mode": 0}):
            with self.assertRaises(frappe.PermissionError):
                otp_lib.get_dev_delivery_otp(job.name)

    def test_meta_describes_completion(self):
        frappe.set_user(self.user_a)
        completion = get_meta()["data"]["completion"]
        self.assertEqual(completion["outcomes"], [lc.DELIVERED, lc.PARTIALLY_DELIVERED])
        self.assertEqual((completion["otp_length"], completion["max_attempts"], completion["max_sends"]), (6, 5, 5))
        self.assertFalse(completion["otp_required"])

    # --- the code is never stored or returned ---------------------------------

    def test_code_never_stored_or_returned(self):
        from frappe.core.doctype.sms_settings import sms_settings

        frappe.db.set_single_value("SMS Settings", {
            "sms_gateway_url": "https://sms.example.invalid/send",
            "message_parameter": "text", "receiver_parameter": "to",
        })
        errors_before = frappe.db.count("Error Log")
        job = self._job()
        responses = []
        with patch.object(sms_settings, "send_request", return_value=200):
            responses.append(self._request(job))
        responses.append(self._pod(job, otp="111111"))   # wrong code
        responses.append(self._pod(job, otp=CODE_STR, notes="left at gate"))
        self.assertTrue(responses[-1]["ok"])
        frappe.db.set_single_value("SMS Settings", "sms_gateway_url", "")

        self.assertNotIn(CODE_STR, json.dumps(responses, default=str))
        like = f"%{CODE_STR}%"
        if frappe.db.exists("DocType", "SMS Log"):
            self.assertFalse(frappe.db.sql("SELECT name FROM `tabSMS Log` WHERE message LIKE %s", like))
        self.assertFalse(frappe.db.sql(
            "SELECT name FROM `tabError Log` WHERE error LIKE %s OR method LIKE %s", (like, like)))
        self.assertEqual(frappe.db.count("Error Log"), errors_before)
        for doctype in ("Delivery Event", "Proof of Delivery", "Delivery OTP"):
            for row in frappe.get_all(doctype, filters={"delivery_job": job.name}, fields=["*"]):
                self.assertNotIn(CODE_STR, json.dumps(row, default=str), doctype)
