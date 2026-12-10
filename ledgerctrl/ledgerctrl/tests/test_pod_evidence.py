"""Feature J part 2: photo/signature evidence, partial deliveries with item
quantities, and returning undelivered items.

All data is rolled back by IntegrationTestCase; image files written to disk
are removed in tearDownClass.
"""

import inspect
import io
import json
import os
import uuid
from datetime import timedelta
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import now_datetime, nowdate
from PIL import Image
from werkzeug.datastructures import FileStorage

from ledgerctrl.ledgerctrl import lifecycle as lc
from ledgerctrl.ledgerctrl import pod_evidence
from ledgerctrl.ledgerctrl.api import command_center_api as cc
from ledgerctrl.ledgerctrl.api import delivery_ops_api, rider_api
from ledgerctrl.ledgerctrl.doctype.rider_availability import rider_availability as ra

upload = rider_api.rider_endpoint(inspect.unwrap(rider_api.upload_pod_file))
submit_pod = rider_api.rider_endpoint(inspect.unwrap(delivery_ops_api.submit_proof_of_delivery))
job_event = rider_api.rider_endpoint(inspect.unwrap(rider_api.submit_job_event))
set_availability = rider_api.rider_endpoint(inspect.unwrap(rider_api.set_availability))
get_meta = rider_api.rider_endpoint(inspect.unwrap(rider_api.get_lifecycle_meta))
get_my_deliveries = rider_api.rider_endpoint(inspect.unwrap(rider_api.get_my_deliveries))
mark_items_returned = inspect.unwrap(cc.mark_items_returned)
get_available_riders = inspect.unwrap(cc.get_available_riders)


_shade = [0]


def image_bytes(fmt="JPEG", size=(400, 300), exif=False):
    # A different colour each time: Frappe shares one file URL for identical content.
    _shade[0] = (_shade[0] + 7) % 250
    img = Image.new("RGB", size, (200, 30 + _shade[0], 30))
    out = io.BytesIO()
    kwargs = {}
    if exif:
        e = Image.Exif()
        e[0x010F] = "SecretPhoneMaker"  # Make
        kwargs["exif"] = e.tobytes()
    img.save(out, fmt, **kwargs)
    return out.getvalue()


def storage(data, name="x.jpg"):
    return FileStorage(stream=io.BytesIO(data), filename=name)


class TestPodEvidence(IntegrationTestCase):
    written = []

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
            "require_photograph": 0, "require_signature": 0,
        })
        cls.user_a, cls.rider_a = cls._make_rider("a")
        cls.user_b, cls.rider_b = cls._make_rider("b")
        cls.dispatcher = cls._make_user("dispatcher", "Delivery Dispatcher")
        cls.analyst = cls._make_user("analyst", "Delivery Analyst")
        cls.customer = frappe.get_doc({
            "doctype": "Customer", "customer_name": f"POD Cust {cls.tag}", "customer_type": "Individual",
            "customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
            "territory": frappe.db.get_value("Territory", {"is_group": 0}, "name"),
        }).insert(ignore_permissions=True).name
        cls.items = []
        for n in ("1", "2"):
            code = f"POD Item {n} {cls.tag}"
            frappe.get_doc({
                "doctype": "Item", "item_code": code, "item_name": code,
                "item_group": frappe.db.get_value("Item Group", {"is_group": 0}, "name"),
                "stock_uom": "Nos", "is_stock_item": 0,
            }).insert(ignore_permissions=True)
            cls.items.append(code)

    @classmethod
    def tearDownClass(cls):
        for name in cls.written:
            path = frappe.get_site_path("private", "files", name)
            if os.path.exists(path):
                os.remove(path)
        super().tearDownClass()

    def setUp(self):
        frappe.set_user("Administrator")
        frappe.local.response.http_status_code = 200
        self._commit = patch.object(frappe.db, "commit", lambda *a, **k: None)
        self._commit.start()
        ra.RiderAvailability.set_status(self.rider_a, ra.AVAILABLE)

    def tearDown(self):
        self._commit.stop()
        frappe.set_user("Administrator")
        frappe.local.response.http_status_code = 200
        frappe.local.request = None
        frappe.db.set_single_value("Delivery Settings", {"require_photograph": 0, "require_signature": 0})
        super().tearDown()

    # --- fixtures ------------------------------------------------------

    @classmethod
    def _make_user(cls, key, role):
        return frappe.get_doc({
            "doctype": "User", "email": f"pe-{key}-{cls.tag}@example.com", "first_name": f"PE {key}",
            "send_welcome_email": 0, "roles": [{"role": role}],
        }).insert(ignore_permissions=True).name

    def _fresh_rider(self):
        """A rider holding nothing yet (class data is shared between tests)."""
        frappe.set_user("Administrator")
        user, rider = self._make_rider(uuid.uuid4().hex[:5])
        ra.RiderAvailability.set_status(rider, ra.AVAILABLE)
        return user, rider

    @classmethod
    def _make_rider(cls, key):
        user = cls._make_user(key, "Delivery Rider")
        emp = frappe.get_doc({
            "doctype": "Employee", "first_name": "PE", "last_name": f"{key}-{cls.tag}",
            "company": cls.company, "status": "Active",
            "gender": frappe.db.get_value("Gender", {}, "name") or "Male",
            "date_of_birth": "1995-01-01", "date_of_joining": nowdate(), "user_id": user,
        }).insert(ignore_permissions=True).name
        rider = frappe.get_doc({
            "doctype": "Rider Profile", "rider_name": f"PE Rider {key} {cls.tag}",
            "employee": emp, "company": cls.company, "employment_status": "Active",
        }).insert(ignore_permissions=True).name
        return user, rider

    def _job(self, status=lc.ARRIVED, rider=None, **kw):
        frappe.set_user("Administrator")
        job = frappe.get_doc({
            "doctype": "Delivery Job", "customer": self.customer, "company": self.company,
            "scheduled_date": nowdate(),
            "items": [
                {"item_code": self.items[0], "item_name": self.items[0], "qty": 2, "rate": 50, "amount": 100},
                {"item_code": self.items[1], "item_name": self.items[1], "qty": 3, "rate": 10, "amount": 30},
            ],
            **kw,
        }).insert(ignore_permissions=True)
        path = [lc.ASSIGNED, lc.ACCEPTED, lc.OUT_FOR_DELIVERY, lc.ARRIVED]
        for step in path[: path.index(status) + 1] if status in path else []:
            job.transition(step, actor_role=lc.SYSTEM,
                           rider_profile=(rider or self.rider_a) if step == lc.ASSIGNED else None)
        job.reload()
        return job

    def _eid(self, label):
        return f"pe-{self.tag}-{label}-{uuid.uuid4().hex[:6]}"

    def _status(self):
        code = frappe.local.response.http_status_code
        frappe.local.response.http_status_code = 200
        return code

    def _upload(self, job, kind="photo", data=None, user=None, name="x.jpg"):
        frappe.set_user(user or self.user_a)
        res = upload(job.name, kind, storage(data if data is not None else image_bytes(), name))
        if res.get("ok"):
            type(self).written.append(res["file_name"])
        return res

    def _rows(self, job, delivered):
        rows = [d.name for d in job.items]
        return [{"item": rows[i], "delivered_qty": q} for i, q in enumerate(delivered)]

    def _pod(self, job, user=None, eid=None, **kw):
        frappe.set_user(user or self.user_a)
        return submit_pod(job.name, eid or self._eid("pod"), recipient_name="Mary", **kw)

    def _availability(self, rider=None):
        return ra.RiderAvailability.get_current_status(rider or self.rider_a)["status"]

    # --- uploads ------------------------------------------------------------

    def test_upload_photo_is_private_resized_and_stripped(self):
        job = self._job()
        res = self._upload(job, data=image_bytes(size=(3200, 2000), exif=True))
        self.assertEqual((self._status(), res["ok"], res["kind"], res["content_type"]), (200, True, "photo", "image/jpeg"))
        self.assertTrue(res["file_url"].startswith("/private/files/pod-photo-"))
        f = frappe.get_doc("File", {"file_url": res["file_url"]})
        self.assertEqual((f.is_private, f.attached_to_doctype, f.attached_to_name, f.owner),
                         (1, "Delivery Job", job.name, self.user_a))
        with Image.open(io.BytesIO(f.get_content())) as img:
            self.assertEqual(img.size, (1600, 1000), "longest side 1600, aspect kept")
            self.assertNotIn(0x010F, img.getexif(), "EXIF removed")

    def test_upload_signature_png_and_webp_photo(self):
        job = self._job()
        sig = self._upload(job, "signature", image_bytes("PNG", (2400, 600)), name="sig.png")
        self.assertEqual(sig["content_type"], "image/png")
        f = frappe.get_doc("File", {"file_url": sig["file_url"]})
        with Image.open(io.BytesIO(f.get_content())) as img:
            self.assertEqual(img.size, (2400, 600), "signatures aren't downscaled")
        webp = self._upload(job, data=image_bytes("WEBP"), name="p.webp")
        self.assertEqual(webp["content_type"], "image/webp")
        res = self._upload(job, "signature", image_bytes("JPEG"))
        self.assertEqual((self._status(), res["error"]), (422, "file_type_not_allowed"))

    def test_upload_rejections(self):
        job = self._job()
        res = self._upload(job, data=b"just some text, renamed", name="x.jpg")
        self.assertEqual((self._status(), res["error"]), (422, "file_type_not_allowed"))
        res = self._upload(job, data=image_bytes("GIF"), name="x.gif")
        self.assertEqual((self._status(), res["error"]), (422, "file_type_not_allowed"))
        res = self._upload(job, data=b"\xff\xd8\xff" + b"0" * (5 * 1024 * 1024), name="big.jpg")
        self.assertEqual((self._status(), res["error"]), (422, "file_too_large"))
        res = self._upload(job, kind="selfie")
        self.assertEqual((self._status(), res["error"]), (422, "validation_error"))
        frappe.set_user(self.user_a)
        res = upload(job.name, "photo", None)
        self.assertEqual((self._status(), res["error"]), (422, "file_required"))

        res = self._upload(self._job(lc.OUT_FOR_DELIVERY))
        self.assertEqual((self._status(), res["error"]), (409, "invalid_transition"))
        res = self._upload(self._job(rider=self.rider_b))
        self.assertEqual((self._status(), res["error"]), (403, "forbidden"))
        self.assertEqual(frappe.db.count("File", {"attached_to_name": job.name}), 0)

    def test_upload_from_multipart_request_and_limit(self):
        job = self._job()
        frappe.set_user(self.user_a)
        frappe.local.request = frappe._dict(files={"file": storage(image_bytes())}, headers={}, args={})
        res = upload(job.name, "photo")
        self.assertTrue(res["ok"], res)
        type(self).written.append(res["file_name"])
        frappe.local.request = None
        with patch.object(pod_evidence, "MAX_UPLOADS_PER_ARRIVAL", 1):
            res = self._upload(job)
        self.assertEqual((self._status(), res["error"]), (409, "upload_limit"))

    def test_dispatcher_can_open_private_file_other_rider_cannot(self):
        job = self._job()
        url = self._upload(job)["file_url"]
        f = frappe.get_doc("File", {"file_url": url})
        for user, allowed in ((self.dispatcher, True), (self.analyst, True), (self.user_b, False)):
            frappe.set_user(user)
            self.assertEqual(bool(f.is_downloadable()), allowed, user)

    # --- evidence on proof of delivery ----------------------------------------

    def test_photo_and_signature_requirements(self):
        frappe.db.set_single_value("Delivery Settings", {"require_photograph": 1, "require_signature": 1})
        job = self._job()
        res = self._pod(job)
        self.assertEqual((self._status(), res["error"]), (422, "photo_required"))
        photo = self._upload(job)["file_url"]
        res = self._pod(job, photo_urls=[photo])
        self.assertEqual((self._status(), res["error"]), (422, "signature_required"))
        sig = self._upload(job, "signature", image_bytes("PNG"), name="s.png")["file_url"]
        res = self._pod(job, photo_urls=json.dumps([photo]), signature_url=sig)
        self.assertTrue(res["ok"], res)
        pod = frappe.get_doc("Proof of Delivery", res["pod"])
        self.assertEqual(([p.file_url for p in pod.photos], pod.customer_signature, pod.delivery_photograph),
                         ([photo], sig, photo))

    def test_files_must_be_this_riders_for_this_job(self):
        job = self._job()
        other_job = self._job()
        mine_elsewhere = self._upload(other_job)["file_url"]
        res = self._pod(job, photo_urls=[mine_elsewhere])
        self.assertEqual((self._status(), res["error"]), (422, "file_invalid"))
        sig_as_photo = self._upload(job, "signature", image_bytes("PNG"), name="s.png")["file_url"]
        res = self._pod(job, photo_urls=[sig_as_photo])
        self.assertEqual((self._status(), res["error"]), (422, "file_invalid"))
        photos = [self._upload(job)["file_url"] for _ in range(4)]
        res = self._pod(job, photo_urls=photos)
        self.assertEqual((self._status(), res["error"]), (422, "too_many_photos"))
        res = self._pod(job, photo_urls=["/private/files/not-there.jpg"])
        self.assertEqual((self._status(), res["error"]), (422, "file_invalid"))
        self.assertEqual(frappe.db.get_value("Delivery Job", job.name, "status"), lc.ARRIVED)

    # --- partial deliveries -------------------------------------------------------

    def test_partial_validation(self):
        job = self._job()
        rows = [d.name for d in job.items]
        cases = [
            (None, "items_required"),
            ([{"item": rows[0], "delivered_qty": 1}], "items_invalid"),                       # missing row
            (self._rows(job, [1, 1]) + [{"item": rows[0], "delivered_qty": 1}], "items_invalid"),  # duplicate
            ([{"item": "nope", "delivered_qty": 1}, *self._rows(job, [1, 1])], "items_invalid"),
            (self._rows(job, [3, 1]), "items_invalid"),   # over ordered qty
            (self._rows(job, [-1, 1]), "items_invalid"),
            (self._rows(job, ["x", 1]), "items_invalid"),
            (self._rows(job, [2, 3]), "not_partial"),     # everything delivered
            (self._rows(job, [0, 0]), "not_partial"),     # nothing delivered
        ]
        for items, error in cases:
            res = self._pod(job, outcome=lc.PARTIALLY_DELIVERED, items=items)
            self.assertEqual((self._status(), res.get("error")), (422, error), items)
        res = self._pod(job, outcome=lc.DELIVERED, items=self._rows(job, [1, 3]))
        self.assertEqual((self._status(), res["error"]), (422, "not_partial"))
        self.assertEqual(frappe.db.get_value("Delivery Job", job.name, "status"), lc.ARRIVED)

    def test_partial_delivery_holds_rider_until_items_returned(self):
        dn = frappe.get_doc({
            "doctype": "Delivery Note", "customer": self.customer, "company": self.company,
            "posting_date": nowdate(), "items": [{"item_code": self.items[0], "qty": 2, "rate": 50}],
        }).insert(ignore_permissions=True)
        dn.submit()
        before = frappe.db.get_value("Delivery Note", dn.name, ["status", "docstatus", "modified"], as_dict=True)

        user, rider = self._fresh_rider()
        job = self._job(delivery_note=dn.name, rider=rider)
        eid = self._eid("partial")
        res = self._pod(job, user=user, eid=eid, outcome=lc.PARTIALLY_DELIVERED,
                        items=json.dumps(self._rows(job, [2, 1])), notes="2 boxes refused")
        self.assertEqual((res["ok"], res["job"]["status"], res["return_status"]),
                         (True, lc.PARTIALLY_DELIVERED, lc.RETURN_PENDING))
        job.reload()
        self.assertEqual([(d.delivered_qty, d.undelivered_qty) for d in job.items], [(2, 0), (1, 2)])
        pod = frappe.get_doc("Proof of Delivery", res["pod"])
        self.assertEqual([(i.delivered_qty, i.undelivered_qty) for i in pod.items], [(2, 0), (1, 2)])
        self.assertEqual((pod.outcome, pod.delivery_note), (lc.PARTIALLY_DELIVERED, dn.name))

        replay = self._pod(job, user=user, eid=eid, outcome=lc.PARTIALLY_DELIVERED, items=self._rows(job, [2, 1]))
        self.assertEqual((replay["duplicate"], replay["pod"]), (True, pod.name))

        # Still holding the undelivered items: Busy, On delivery, can't go off duty.
        self.assertEqual(self._availability(rider), ra.BUSY)
        frappe.set_user("Administrator")
        row = next(r for r in get_available_riders()["riders"] if r["rider"] == rider)
        self.assertEqual(row["board_group"], "on_delivery")
        holding = next(h for h in row["holding_jobs"] if h["name"] == job.name)
        self.assertEqual((holding["return_status"], holding["returning_qty"]), (lc.RETURN_PENDING, 2))
        frappe.set_user(user)
        res = set_availability(ra.OFFLINE)
        self.assertEqual((self._status(), res["error"]), (409, "on_delivery"))
        mine = next(r for r in get_my_deliveries()["data"] if r["name"] == job.name)
        self.assertEqual((mine["return_status"], mine["allowed_actions"]), (lc.RETURN_PENDING, ["return_items"]))
        self.assertEqual([(i["delivered_qty"], i["undelivered_qty"]) for i in mine["items"]], [(2, 0), (1, 2)])

        ret_eid = self._eid("ret")
        res = job_event(job.name, "return_items", ret_eid)
        self.assertEqual((res["ok"], res["job"]["status"], res["job"]["return_status"]),
                         (True, lc.PARTIALLY_DELIVERED, lc.RETURN_DONE))
        self.assertTrue(job_event(job.name, "return_items", ret_eid)["duplicate"])
        res = job_event(job.name, "return_items", self._eid("again"))
        self.assertEqual((self._status(), res["error"]), (409, "invalid_transition"))
        job.reload()
        self.assertEqual((job.return_status, job.items_returned_by), (lc.RETURN_DONE, user))
        self.assertIsNotNone(job.items_returned_at)
        self.assertEqual(self._availability(rider), ra.AVAILABLE)

        after = frappe.db.get_value("Delivery Note", dn.name, ["status", "docstatus", "modified"], as_dict=True)
        self.assertEqual(before, after, "the Delivery Note is never changed")

    def test_full_delivery_fills_quantities_and_releases(self):
        user, rider = self._fresh_rider()
        job = self._job(rider=rider)
        res = self._pod(job, user=user)
        self.assertIsNone(res["return_status"])
        job.reload()
        self.assertEqual([(d.delivered_qty, d.undelivered_qty) for d in job.items], [(2, 0), (3, 0)])
        self.assertEqual(self._availability(rider), ra.AVAILABLE)

    def test_dispatcher_marks_items_returned(self):
        user, rider = self._fresh_rider()
        job = self._job(rider=rider)
        self._pod(job, user=user, outcome=lc.PARTIALLY_DELIVERED, items=self._rows(job, [1, 3]))
        self.assertEqual(self._availability(rider), ra.BUSY)
        for who in (user, self.analyst):
            frappe.set_user(who)
            with self.assertRaises(frappe.PermissionError):
                mark_items_returned(job.name)
        frappe.set_user(self.dispatcher)
        res = mark_items_returned(job.name, notes="Checked in at the counter")
        self.assertEqual(res["job"]["return_status"], lc.RETURN_DONE)
        self.assertEqual(frappe.db.get_value("Delivery Job", job.name, "items_returned_by"), self.dispatcher)
        self.assertEqual(self._availability(rider), ra.AVAILABLE)
        with self.assertRaises(lc.InvalidTransitionError):
            mark_items_returned(job.name)

    # --- visibility, metadata, housekeeping ------------------------------------------

    def test_pod_in_delivery_note_connections(self):
        dn = frappe.get_doc({
            "doctype": "Delivery Note", "customer": self.customer, "company": self.company,
            "posting_date": nowdate(), "items": [{"item_code": self.items[0], "qty": 1, "rate": 50}],
        }).insert(ignore_permissions=True)
        dn.submit()
        job = self._job(delivery_note=dn.name)
        self._pod(job)
        frappe.set_user("Administrator")
        data = frappe.get_meta("Delivery Note").get_dashboard_data()
        groups = {t["label"]: t["items"] for t in data.transactions}
        self.assertEqual(groups.get("Delivery"), ["Delivery Job", "Proof of Delivery"])
        from frappe.desk.notifications import get_open_count

        found = {r["doctype"]: r["count"] for r in get_open_count("Delivery Note", dn.name)["count"]["external_links_found"]}
        self.assertEqual((found.get("Delivery Job"), found.get("Proof of Delivery")), (1, 1))

    def test_meta_describes_evidence_and_return_items(self):
        frappe.set_user(self.user_a)
        meta = get_meta()["data"]
        self.assertEqual(meta["conditional_actions"]["return_items"],
                         {"status": lc.PARTIALLY_DELIVERED, "when": {"return_status": lc.RETURN_PENDING}})
        c = meta["completion"]
        self.assertEqual((c["max_photos"], c["max_file_mb"], c["photo_max_side_px"], c["partial"]),
                         (3, 5, 1600, {"items_required": True}))
        self.assertFalse(c["photo_required"])

    def test_orphan_uploads_cleanup(self):
        job = self._job()
        old_orphan = self._upload(job)["file_url"]
        recent_orphan = self._upload(job)["file_url"]
        used = self._upload(job)["file_url"]
        self._pod(job, photo_urls=[used])
        old = now_datetime() - timedelta(days=8)
        for url in (old_orphan, used):
            frappe.db.set_value("File", {"file_url": url}, "creation", old, update_modified=False)
        frappe.set_user("Administrator")
        self.assertEqual(pod_evidence.cleanup_orphan_uploads(), 1)
        self.assertFalse(frappe.db.exists("File", {"file_url": old_orphan}))
        self.assertTrue(frappe.db.exists("File", {"file_url": recent_orphan}))
        self.assertTrue(frappe.db.exists("File", {"file_url": used}))
