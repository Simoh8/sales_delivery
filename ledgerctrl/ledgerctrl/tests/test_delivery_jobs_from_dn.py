"""Feature F: Delivery Jobs from submitted Delivery Notes (opt-in "Deliver to
customer"), the optional delivery fee, Delivery Note cancel handling, the
manual button and the backfill. All data is rolled back by IntegrationTestCase.
"""

import inspect
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate, nowdate

from ledgerctrl.ledgerctrl import delivery_jobs as dj
from ledgerctrl.ledgerctrl import lifecycle as lc
from ledgerctrl.ledgerctrl.api import command_center_api as cc

get_board = inspect.unwrap(cc.get_dispatch_board_data)


class TestDeliveryJobsFromDN(IntegrationTestCase):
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
            "auto_create_delivery_jobs": 1, "deliver_to_customer_by_default": 0,
            "delivery_charge_item": None, "default_delivery_fee": 0,
            "allow_multiple_active_deliveries": 1,
        })
        group = frappe.db.get_value("Item Group", {"is_group": 0}, "name")
        cls.item = cls._item(f"DN Item {cls.tag}", group)
        cls.fee_item = cls._item(f"Delivery Charge {cls.tag}", group)
        cls.customer = frappe.get_doc({
            "doctype": "Customer", "customer_name": f"DN Cust {cls.tag}", "customer_type": "Individual",
            "customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
            "territory": frappe.db.get_value("Territory", {"is_group": 0}, "name"),
        }).insert(ignore_permissions=True).name
        cls.address = frappe.get_doc({
            "doctype": "Address", "address_title": f"DN Addr {cls.tag}", "address_type": "Shipping",
            "address_line1": "12 Riverside Drive", "city": "Nairobi", "country": "Kenya",
            "links": [{"link_doctype": "Customer", "link_name": cls.customer}],
        }).insert(ignore_permissions=True).name
        cls.contact = frappe.get_doc({
            "doctype": "Contact", "first_name": f"Ann {cls.tag}",
            "phone_nos": [{"phone": "+254700111222", "is_primary_mobile_no": 1}],
            "links": [{"link_doctype": "Customer", "link_name": cls.customer}],
        }).insert(ignore_permissions=True).name
        cls.dispatcher = cls._user("dispatcher", ["Delivery Dispatcher", "Stock User"])
        cls.analyst = cls._user("analyst", ["Delivery Analyst"])
        cls.stock_manager = cls._user("stock", ["Stock Manager", "Stock User", "Sales User"])

    def setUp(self):
        frappe.set_user("Administrator")
        self._commit = patch.object(frappe.db, "commit", lambda *a, **k: None)
        self._commit.start()

    def tearDown(self):
        self._commit.stop()
        frappe.set_user("Administrator")
        frappe.db.set_single_value("Delivery Settings", {
            "auto_create_delivery_jobs": 1, "delivery_charge_item": None, "default_delivery_fee": 0})
        super().tearDown()

    # --- fixtures ------------------------------------------------------

    @classmethod
    def _item(cls, code, group):
        frappe.get_doc({
            "doctype": "Item", "item_code": code, "item_name": code, "item_group": group,
            "stock_uom": "Nos", "is_stock_item": 0,
        }).insert(ignore_permissions=True)
        return code

    @classmethod
    def _user(cls, key, roles):
        return frappe.get_doc({
            "doctype": "User", "email": f"dnj-{key}-{cls.tag}@example.com", "first_name": f"DNJ {key}",
            "send_welcome_email": 0, "roles": [{"role": r} for r in roles],
        }).insert(ignore_permissions=True).name

    def _dn(self, deliver=1, submit=True, **kw):
        frappe.set_user("Administrator")
        dn = frappe.get_doc({
            "doctype": "Delivery Note", "customer": self.customer, "company": self.company,
            "posting_date": nowdate(), "shipping_address_name": self.address,
            "contact_person": self.contact, "instructions": "Ring the bell",
            "custom_deliver_to_customer": deliver,
            "items": [{"item_code": self.item, "qty": 2, "rate": 100}],
            **kw,
        }).insert(ignore_permissions=True)
        if submit:
            dn.submit()
        return dn

    def _jobs(self, dn_name):
        return frappe.get_all("Delivery Job", filters={"delivery_note": dn_name},
                              fields=["name", "status"], order_by="creation asc")

    def _job(self, dn_name):
        return frappe.get_doc("Delivery Job", self._jobs(dn_name)[0].name)

    # --- creation ------------------------------------------------------------

    def test_submit_creates_one_pending_job_with_the_right_fields(self):
        dn = self._dn()
        jobs = self._jobs(dn.name)
        self.assertEqual([j.status for j in jobs], [lc.PENDING_DISPATCH])
        job = self._job(dn.name)
        self.assertEqual((job.customer, job.customer_address, job.customer_contact, job.company),
                         (self.customer, self.address, self.contact, self.company))
        self.assertIn("12 Riverside Drive", job.address_display or "")
        self.assertNotIn("<", job.address_display or "", "plain text, not HTML")
        self.assertEqual((job.created_via, job.idempotency_key, job.special_instructions),
                         ("Delivery Note", f"dn:{dn.name}", "Ring the bell"))
        self.assertEqual(getdate(job.scheduled_date), getdate(dn.posting_date))
        self.assertEqual([(i.item_code, i.qty, i.rate, i.amount) for i in job.items], [(self.item, 2, 100, 200)])
        self.assertEqual((job.grand_total, job.payment_status), (dn.grand_total, "Unpaid"))
        self.assertEqual(job.cod_expected, dn.rounded_total or dn.grand_total)
        self.assertEqual((job.latitude, job.longitude), (0, 0), "no coordinates when Address has none")

        # The board shows it with its Delivery Note.
        row = next(j for j in get_board()["unassigned_jobs"] if j.name == job.name)
        self.assertEqual(row.delivery_note, dn.name)

    def test_no_duplicates(self):
        dn = self._dn()
        dj.on_submit(dn)  # the hook again
        frappe.set_user(self.dispatcher)
        with self.assertRaises(frappe.ValidationError):
            dj.create_delivery_job(dn.name)
        self.assertEqual(len(self._jobs(dn.name)), 1)

    def test_opt_in_and_skips(self):
        self.assertEqual(self._jobs(self._dn(deliver=0).name), [], "customer collects by default")
        frappe.db.set_single_value("Delivery Settings", "auto_create_delivery_jobs", 0)
        self.assertEqual(self._jobs(self._dn().name), [], "global switch off")
        frappe.db.set_single_value("Delivery Settings", "auto_create_delivery_jobs", 1)

        base = dict(docstatus=1, is_return=0, is_internal_customer=0, custom_deliver_to_customer=1)
        self.assertIsNone(dj.skip_reason(frappe._dict(base)))
        self.assertEqual(dj.skip_reason(frappe._dict(base, is_return=1)), "return")
        self.assertEqual(dj.skip_reason(frappe._dict(base, is_internal_customer=1)), "internal transfer")
        self.assertEqual(dj.skip_reason(frappe._dict(base, is_internal_customer=1), manual=True), "internal transfer")

        from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_return

        original = self._dn()
        ret = make_sales_return(original.name)
        ret.custom_deliver_to_customer = 1
        ret.insert(ignore_permissions=True)
        ret.submit()
        self.assertEqual(self._jobs(ret.name), [], "returns never get a job, even when ticked")

    def test_scheduled_date_from_sales_order(self):
        so = frappe.get_doc({
            "doctype": "Sales Order", "customer": self.customer, "company": self.company,
            "transaction_date": nowdate(), "delivery_date": add_days(nowdate(), 3),
            "items": [{"item_code": self.item, "qty": 2, "rate": 100, "delivery_date": add_days(nowdate(), 3)}],
        }).insert(ignore_permissions=True)
        so.submit()
        dn = self._dn(items=[{"item_code": self.item, "qty": 2, "rate": 100,
                              "against_sales_order": so.name, "so_detail": so.items[0].name}])
        self.assertEqual(getdate(self._job(dn.name).scheduled_date), getdate(add_days(nowdate(), 3)))

    def test_coordinates_only_when_valid(self):
        meta = SimpleNamespace(has_field=lambda f: f in ("custom_latitude", "custom_longitude"))
        with patch.object(dj.frappe, "get_meta", return_value=meta), \
                patch.object(dj.frappe.db, "get_value", return_value=(-1.2833, 36.8167)):
            self.assertEqual(dj.address_coordinates("X"), (-1.2833, 36.8167))
        with patch.object(dj.frappe, "get_meta", return_value=meta), \
                patch.object(dj.frappe.db, "get_value", return_value=(0, 0)):
            self.assertIsNone(dj.address_coordinates("X"), "0,0 is not a location")
        with patch.object(dj, "address_coordinates", return_value=(-1.2833, 36.8167)):
            job = self._job(self._dn().name)
        self.assertEqual((job.latitude, job.longitude), (-1.2833, 36.8167))

    def test_payment_from_linked_invoice(self):
        from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_invoice

        dn = self._dn()
        si = make_sales_invoice(dn.name)
        si.insert(ignore_permissions=True)
        si.submit()
        total = si.rounded_total or si.grand_total
        self.assertEqual(dj.payment(dn), ("Unpaid", total))
        frappe.db.set_value("Sales Invoice", si.name, "outstanding_amount", 50)  # part paid
        self.assertEqual(dj.payment(dn), ("Partial", 50))
        frappe.db.set_value("Sales Invoice", si.name, "outstanding_amount", 0)
        self.assertEqual(dj.payment(dn), ("Paid", 0))

    def test_creation_error_never_blocks_submit(self):
        before = frappe.db.count("Error Log", {"reference_doctype": "Delivery Note"})
        with patch.object(dj, "job_values", side_effect=RuntimeError("boom")):
            dn = self._dn()
        self.assertEqual(frappe.db.get_value("Delivery Note", dn.name, "docstatus"), 1)
        self.assertEqual(self._jobs(dn.name), [])
        self.assertEqual(frappe.db.count("Error Log", {"reference_doctype": "Delivery Note"}), before + 1)
        self.assertTrue(frappe.db.exists("Error Log", {"reference_name": dn.name, "method": dj.LOG_TITLE}))

    # --- delivery fee -------------------------------------------------------------

    def test_delivery_fee_row(self):
        frappe.db.set_single_value("Delivery Settings", {"delivery_charge_item": self.fee_item,
                                                         "default_delivery_fee": 150})
        dn = self._dn(submit=False, custom_charge_delivery_fee=1, custom_delivery_fee=150)
        fee_rows = [d for d in dn.items if d.item_code == self.fee_item]
        self.assertEqual([(d.qty, d.rate, d.amount) for d in fee_rows], [(1, 150, 150)])
        self.assertEqual(dn.total, 350)
        dn.custom_delivery_fee = 200
        dn.save()
        self.assertEqual([(d.qty, d.rate) for d in dn.items if d.item_code == self.fee_item], [(1, 200)],
                         "one row, updated")
        dn.custom_charge_delivery_fee = 0
        dn.save()
        self.assertEqual([d for d in dn.items if d.item_code == self.fee_item], [], "unticking removes it")
        dn.custom_charge_delivery_fee = 1
        dn.custom_deliver_to_customer = 0
        dn.save()
        self.assertEqual((dn.custom_charge_delivery_fee, [d for d in dn.items if d.item_code == self.fee_item]),
                         (0, []), "no fee for customer collection")

        dn.custom_deliver_to_customer = 1
        dn.custom_charge_delivery_fee = 1
        dn.save()
        dn.submit()
        job = self._job(dn.name)
        self.assertEqual([i.item_code for i in job.items], [self.item], "the fee isn't goods to deliver")
        self.assertEqual(job.customer_delivery_charge, 200)
        self.assertEqual(job.cod_expected, dn.rounded_total or dn.grand_total, "fee counted once (it's in the total)")

    def test_fee_needs_a_charge_item(self):
        with self.assertRaises(frappe.ValidationError):
            self._dn(submit=False, custom_charge_delivery_fee=1, custom_delivery_fee=100)

    # --- cancel ------------------------------------------------------------------

    def _cancel_as_stock_manager(self, dn):
        frappe.set_user(self.stock_manager)
        doc = frappe.get_doc("Delivery Note", dn.name)
        doc.cancel()
        frappe.set_user("Administrator")

    def test_cancel_before_pickup_cancels_the_job(self):
        for steps in ([], [lc.ASSIGNED], [lc.ASSIGNED, lc.ACCEPTED]):
            dn = self._dn()
            job = self._job(dn.name)
            rider = frappe.get_all("Rider Profile", filters={"employment_status": "Active"}, pluck="name", limit=1)
            for step in steps:
                job.transition(step, actor_role=lc.SYSTEM, rider_profile=rider[0] if step == lc.ASSIGNED else None)
            self._cancel_as_stock_manager(dn)
            job.reload()
            self.assertEqual(job.status, lc.CANCELLED, steps)
            if steps:
                self.assertEqual(job.rider_profile, rider[0], "rider kept on the cancelled job")
                self.assertEqual(frappe.db.get_value("Assignment History", {"delivery_job": job.name}, "assignment_status"),
                                 "Unassigned")
            event = frappe.get_all("Delivery Event", filters={"delivery_job": job.name, "new_status": lc.CANCELLED},
                                   fields=["actor_role", "created_by", "reason"])[0]
            self.assertEqual((event.actor_role, event.created_by, event.reason),
                             (lc.SYSTEM, self.stock_manager, dj.CANCEL_REASON))

    def test_cancel_after_pickup_flags_the_job(self):
        dn = self._dn()
        job = self._job(dn.name)
        rider = frappe.get_all("Rider Profile", filters={"employment_status": "Active"}, pluck="name", limit=1)[0]
        for step in (lc.ASSIGNED, lc.ACCEPTED, lc.OUT_FOR_DELIVERY):
            job.transition(step, actor_role=lc.SYSTEM, rider_profile=rider if step == lc.ASSIGNED else None)
        self._cancel_as_stock_manager(dn)
        self.assertEqual(frappe.db.get_value("Delivery Note", dn.name, "docstatus"), 2, "the cancel went through")
        job.reload()
        self.assertEqual((job.status, job.dn_cancelled), (lc.OUT_FOR_DELIVERY, 1))
        self.assertIsNotNone(job.dn_cancelled_at)
        self.assertTrue(frappe.db.exists("Delivery Event", {"delivery_job": job.name, "event_type": "Exception",
                                                            "action": "delivery_note_cancelled"}))

    def test_amended_note_gets_its_own_job(self):
        dn = self._dn()
        self._cancel_as_stock_manager(dn)
        amended = frappe.copy_doc(frappe.get_doc("Delivery Note", dn.name))
        amended.amended_from = dn.name
        amended.docstatus = 0
        amended.insert(ignore_permissions=True)
        amended.submit()
        self.assertEqual([j.status for j in self._jobs(dn.name)], [lc.CANCELLED])
        self.assertEqual([j.status for j in self._jobs(amended.name)], [lc.PENDING_DISPATCH])

    # --- manual and backfill -------------------------------------------------------

    def test_manual_button(self):
        dn = self._dn(deliver=0)
        for who in (self.analyst, self.stock_manager):
            frappe.set_user(who)
            with self.assertRaises(frappe.PermissionError):
                dj.create_delivery_job(dn.name)
        frappe.set_user(self.dispatcher)
        ctx = dj.get_delivery_note_context(dn.name)
        self.assertTrue(ctx["can_create_job"])
        frappe.db.set_single_value("Delivery Settings", "auto_create_delivery_jobs", 0)
        res = dj.create_delivery_job(dn.name)
        self.assertEqual(self._jobs(dn.name)[0].name, res["delivery_job"])
        self.assertFalse(dj.get_delivery_note_context(dn.name)["can_create_job"])

    def test_backfill_dry_run_and_real(self):
        ticked = self._dn()
        unticked = self._dn(deliver=0)
        frappe.db.delete("Delivery Job", {"delivery_note": ticked.name})  # as if it predates the hook
        before = frappe.db.get_value("Delivery Note", unticked.name, "modified")

        dry = dj.backfill_delivery_jobs(dry_run=1)
        names = lambda key, res: {r["delivery_note"] for r in res[key]}
        self.assertIn(ticked.name, names("would_create", dry))
        self.assertIn(unticked.name, names("skipped", dry))
        self.assertEqual(self._jobs(ticked.name), [], "dry run creates nothing")

        self.assertIn(unticked.name, names("would_create", dj.backfill_delivery_jobs(dry_run=1, treat_as_delivery=1)))
        real = dj.backfill_delivery_jobs(dry_run=0, treat_as_delivery=1)
        self.assertTrue({ticked.name, unticked.name} <= names("created", real))
        self.assertEqual(len(self._jobs(ticked.name)), 1)
        again = dj.backfill_delivery_jobs(dry_run=0, treat_as_delivery=1)
        self.assertFalse({ticked.name, unticked.name} & names("created", again), "never twice")
        self.assertEqual(frappe.db.get_value("Delivery Note", unticked.name, "modified"), before,
                         "the Delivery Note is never changed")

        frappe.set_user(self.dispatcher)
        with self.assertRaises(frappe.PermissionError):
            dj.backfill_delivery_jobs()
