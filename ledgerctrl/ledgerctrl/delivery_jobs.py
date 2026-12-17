"""Delivery Jobs from submitted Delivery Notes (Feature F).

Delivery is opt-in: a job is created only for Delivery Notes marked
"Deliver to customer" (otherwise the customer collects from the store).
Returns and internal transfers never get one. The Delivery Note is never
written by this code, except for the delivery-fee item row the user asks for
before submitting.

Hooks (hooks.py, Delivery Note):
  before_validate -> apply_delivery_fee
  on_submit       -> on_submit   (create the job; never blocks the submit)
  on_cancel       -> on_cancel   (cancel or flag the job; never blocks the cancel)
"""

import html
import re

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, now_datetime

from ledgerctrl.ledgerctrl import lifecycle as lc

# A Delivery Note cancel cancels the job only before the rider leaves with the goods.
CANCELLABLE = (lc.PENDING_DISPATCH, lc.ASSIGNED, lc.ACCEPTED)
LOG_TITLE = "Delivery Job from Delivery Note"
CANCEL_REASON = "Delivery Note cancelled"
# Delivery Company Settings "Active" off (Feature M).
INACTIVE_REASON = "deliveries are switched off for {0}"


class AlreadyHasJob(frappe.ValidationError):
    pass


def _setting(field):
    return frappe.db.get_single_value("Delivery Settings", field)


def _is_staff(user=None):
    from ledgerctrl.ledgerctrl import roles

    return roles.can(roles.DISPATCH, user)


# --- delivery fee row (before submit only) -------------------------------------


def apply_delivery_fee(dn, method=None):
    """Keep ONE delivery-charge item row in step with "Charge delivery fee".

    Runs in before_validate, so ERPNext's totals include the row. Only on
    draft Delivery Notes (never after submit) and never on returns.
    """
    if dn.docstatus != 0 or cint(dn.get("is_return")):
        return
    if dn.meta.get_field("custom_charge_delivery_fee") is None:
        return
    charge_item = _setting("delivery_charge_item")
    deliver = cint(dn.get("custom_deliver_to_customer"))
    if cint(dn.get("custom_charge_delivery_fee")) and not deliver:
        dn.custom_charge_delivery_fee = 0  # the fee only applies to deliveries
    charging = cint(dn.get("custom_charge_delivery_fee"))

    if charging:
        if not charge_item:
            frappe.throw(_("Set a Delivery charge item in Delivery Settings before charging a delivery fee."),
                         title=_("No delivery charge item"))
        item = frappe.db.get_value("Item", charge_item,
                                   ["item_name", "stock_uom", "description", "is_stock_item"], as_dict=True)
        if not item:
            frappe.throw(_("The Delivery charge item {0} doesn't exist.").format(charge_item))
        if cint(item.is_stock_item):
            frappe.throw(_("The Delivery charge item {0} must be a non-stock service item.").format(charge_item))
        fee = flt(dn.get("custom_delivery_fee"))
        if fee <= 0:
            frappe.throw(_("Enter the delivery fee."), title=_("Delivery fee"))
        rows = [d for d in dn.get("items") if d.item_code == charge_item]
        row = rows[0] if rows else dn.append("items", {"item_code": charge_item})
        for extra in rows[1:]:
            dn.remove(extra)
        row.update({
            "item_name": item.item_name, "description": item.description or item.item_name,
            "uom": item.stock_uom, "stock_uom": item.stock_uom, "conversion_factor": 1,
            "qty": 1, "rate": fee, "price_list_rate": fee, "discount_percentage": 0,
            "amount": fee,
        })
    elif charge_item:
        for d in [d for d in dn.get("items") if d.item_code == charge_item]:
            dn.remove(d)
    for i, d in enumerate(dn.get("items"), start=1):
        d.idx = i


# --- which Delivery Notes get a job ----------------------------------------------


def skip_reason(dn, manual=False, treat_as_delivery=False):
    """Why this Delivery Note gets no job (None = it should get one)."""
    if dn.docstatus != 1:
        return _("not submitted")
    if cint(dn.get("is_return")):
        return _("return")
    if cint(dn.get("is_internal_customer")):
        return _("internal transfer")
    from ledgerctrl.ledgerctrl import companies

    if not companies.is_active(dn.get("company")):
        return INACTIVE_REASON.format(dn.get("company"))
    if not (manual or treat_as_delivery or cint(dn.get("custom_deliver_to_customer"))):
        return _("customer collects (Deliver to customer not ticked)")
    return None


def open_job(dn_name):
    """The Delivery Note's job, unless it was cancelled."""
    return frappe.db.get_value(
        "Delivery Job", {"delivery_note": dn_name, "status": ["!=", lc.CANCELLED]}, ["name", "status"], as_dict=True)


# --- field mapping ----------------------------------------------------------------


def _plain_address(value):
    """Delivery Note address HTML ("Street<br>Town<br>") -> plain lines."""
    if not value:
        return None
    text = re.sub(r"<\s*br\s*/?>|</p>|</div>", "\n", value, flags=re.I)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return "\n".join(lines) or None


def _valid_latlng(lat, lng):
    try:
        lat, lng = float(lat), float(lng)
    except (TypeError, ValueError):
        return False
    return -90 <= lat <= 90 and -180 <= lng <= 180 and not (abs(lat) < 1e-6 and abs(lng) < 1e-6)


def address_coordinates(address):
    """(lat, lng) from the Address if it has coordinate fields with real
    values (custom_latitude/custom_longitude or latitude/longitude)."""
    if not address:
        return None
    meta = frappe.get_meta("Address")
    for lat_f, lng_f in (("custom_latitude", "custom_longitude"), ("latitude", "longitude")):
        if meta.has_field(lat_f) and meta.has_field(lng_f):
            lat, lng = frappe.db.get_value("Address", address, [lat_f, lng_f]) or (None, None)
            if _valid_latlng(lat, lng):
                return float(lat), float(lng)
    return None


def scheduled_date(dn):
    """The Sales Order delivery date when the note came from a Sales Order
    (earliest, not before posting), else the posting date."""
    posting = getdate(dn.posting_date)
    so_rows = [d.so_detail for d in dn.get("items") if d.get("so_detail")]
    dates = set(frappe.get_all("Sales Order Item", filters={"name": ["in", so_rows]}, pluck="delivery_date")) if so_rows else set()
    orders = {d.against_sales_order for d in dn.get("items") if d.get("against_sales_order")}
    if orders and not dates:
        dates = set(frappe.get_all("Sales Order", filters={"name": ["in", list(orders)]}, pluck="delivery_date"))
    dates = [getdate(d) for d in dates if d and getdate(d) >= posting]
    return min(dates) if dates else posting


def payment(dn):
    """(payment_status, cod_expected) from linked submitted Sales Invoices.

    Without an invoice: Unpaid, collect the Delivery Note total (the delivery
    fee is already in it as an item row, so it's counted once).
    """
    due = flt(dn.get("rounded_total")) or flt(dn.grand_total)
    via_dn = {d.against_sales_invoice for d in dn.get("items") if d.get("against_sales_invoice")}
    via_si = set(frappe.get_all("Sales Invoice Item", filters={"delivery_note": dn.name, "docstatus": 1},
                                pluck="parent"))
    invoices = frappe.get_all(
        "Sales Invoice",
        filters={"name": ["in", list(via_dn | via_si) or [""]], "docstatus": 1, "is_return": 0},
        fields=["name", "outstanding_amount"],
    )
    if not invoices:
        return "Unpaid", due
    outstanding = 0.0
    for si in invoices:
        si_items = frappe.get_all("Sales Invoice Item", filters={"parent": si.name},
                                  fields=["amount", "delivery_note"])
        si_total = sum(flt(i.amount) for i in si_items)
        mine = sum(flt(i.amount) for i in si_items if i.delivery_note == dn.name) or sum(
            flt(d.amount) for d in dn.get("items") if d.get("against_sales_invoice") == si.name)
        share = min(1.0, mine / si_total) if si_total else 1.0
        outstanding += flt(si.outstanding_amount) * share
    outstanding = round(max(outstanding, 0), 2)
    if outstanding <= 0.005:
        return "Paid", 0
    if outstanding < due - 0.005:
        return "Partial", outstanding
    return "Unpaid", outstanding


def job_values(dn):
    """The Delivery Job (as a dict) for a Delivery Note."""
    charge_item = _setting("delivery_charge_item")
    address = dn.get("shipping_address_name") or dn.get("customer_address")
    contact = dn.get("contact_person") or ((dn.get("contact_mobile") or "").splitlines() or [None])[0]
    status, cod = payment(dn)
    values = {
        "doctype": "Delivery Job",
        "delivery_note": dn.name,
        "customer": dn.customer,
        "customer_name": dn.get("customer_name"),
        "customer_address": address,
        "address_display": _plain_address(dn.get("shipping_address") or dn.get("address_display")),
        "customer_contact": contact,
        "company": dn.company,
        "scheduled_date": scheduled_date(dn),
        "special_instructions": dn.get("instructions"),
        "grand_total": dn.grand_total,
        "customer_delivery_charge": sum(flt(d.amount) for d in dn.get("items") if charge_item and d.item_code == charge_item),
        "payment_status": status,
        "cod_expected": cod,
        "created_via": "Delivery Note",
        "idempotency_key": f"dn:{dn.name}",
        "created_by": frappe.session.user,
        # The fee row is a charge, not goods for the rider to hand over.
        "items": [
            {"item_code": d.item_code, "item_name": d.item_name, "qty": d.qty, "uom": d.uom,
             "rate": d.rate, "amount": d.amount}
            for d in dn.get("items") if not (charge_item and d.item_code == charge_item)
        ],
    }
    coords = address_coordinates(address)
    if coords:
        values["latitude"], values["longitude"] = coords
    return values


def create_job(dn):
    """Insert the Pending Dispatch job; refuses if a non-cancelled one exists."""
    frappe.db.sql("SELECT name FROM `tabDelivery Note` WHERE name = %s FOR UPDATE", dn.name)
    existing = open_job(dn.name)
    if existing:
        raise AlreadyHasJob(_("Delivery Note {0} already has Delivery Job {1}").format(dn.name, existing.name))
    return frappe.get_doc(job_values(dn)).insert(ignore_permissions=True)


# --- Delivery Note hooks ------------------------------------------------------------


def on_submit(dn, method=None):
    """Create the job. Any failure is logged and shown, never blocks the submit."""
    reason = skip_reason(dn)
    if cint(_setting("auto_create_delivery_jobs")) and cint(dn.get("custom_deliver_to_customer")) \
            and reason == INACTIVE_REASON.format(dn.get("company")):
        # The Delivery Note still submits; the user is told why there's no job.
        frappe.msgprint(_("No delivery job was created for {0}: deliveries are switched off for {1}.")
                        .format(dn.name, dn.company), title=_("No delivery job"), indicator="orange")
        return
    if not cint(_setting("auto_create_delivery_jobs")) or reason:
        return
    savepoint = "ledgerctrl_dn_job"
    frappe.db.savepoint(savepoint)
    try:
        job = create_job(dn)
    except AlreadyHasJob:
        frappe.db.rollback(save_point=savepoint)
        return
    except Exception:
        frappe.db.rollback(save_point=savepoint)
        frappe.log_error(title=LOG_TITLE, message=frappe.get_traceback(),
                         reference_doctype="Delivery Note", reference_name=dn.name)
        frappe.msgprint(
            _("No delivery job was created for {0} (see Error Log). Use Create Delivery Job to try again.")
            .format(dn.name),
            title=_("Delivery job not created"), indicator="orange")
        return
    frappe.msgprint(_("Delivery Job {0} created for dispatch.").format(job.name), indicator="green", alert=True)


def on_cancel(dn, method=None):
    """Cancel the job if the rider hasn't left with the goods; otherwise flag
    it for dispatchers. Never blocks the Delivery Note cancel."""
    for row in frappe.get_all("Delivery Job", filters={"delivery_note": dn.name, "status": ["!=", lc.CANCELLED]},
                              fields=["name", "status"]):
        savepoint = "ledgerctrl_dn_cancel"
        frappe.db.savepoint(savepoint)
        try:
            job = frappe.get_doc("Delivery Job", row.name)
            if job.status in CANCELLABLE:
                with lc.as_system():
                    job.transition(lc.CANCELLED, actor_role=lc.SYSTEM, reason=CANCEL_REASON)
                frappe.msgprint(_("Delivery Job {0} was cancelled.").format(job.name), indicator="orange", alert=True)
            else:
                now = now_datetime()
                frappe.db.set_value("Delivery Job", job.name, {"dn_cancelled": 1, "dn_cancelled_at": now},
                                    update_modified=False)
                frappe.get_doc({
                    "doctype": "Delivery Event", "delivery_job": job.name, "event_type": "Exception",
                    "timestamp": now, "created_by": frappe.session.user, "actor_role": lc.SYSTEM,
                    "action": "delivery_note_cancelled", "old_status": job.status, "new_status": job.status,
                    "notes": f"Delivery Note {dn.name} was cancelled while the job was {job.status}.",
                    "created_via": "System",
                }).insert(ignore_permissions=True)
                frappe.msgprint(
                    _("Delivery Job {0} is already {1}, so it wasn't cancelled. It is flagged for the dispatcher.")
                    .format(job.name, job.status),
                    title=_("Delivery in progress"), indicator="orange")
        except Exception:
            frappe.db.rollback(save_point=savepoint)
            frappe.log_error(title=LOG_TITLE, message=frappe.get_traceback(),
                             reference_doctype="Delivery Note", reference_name=dn.name)
            frappe.msgprint(_("Delivery Job {0} couldn't be updated (see Error Log).").format(row.name),
                            indicator="orange")


# --- desk: button, form defaults, backfill ----------------------------------------------


@frappe.whitelist()
def get_delivery_note_context(delivery_note=None):
    """For the Delivery Note form: defaults for new notes and whether to show
    the Create Delivery Job button."""
    out = {
        "deliver_by_default": cint(_setting("deliver_to_customer_by_default")),
        "delivery_charge_item": _setting("delivery_charge_item"),
        "default_delivery_fee": flt(_setting("default_delivery_fee")),
        "job": None,
        "can_create_job": False,
    }
    if delivery_note and frappe.db.exists("Delivery Note", delivery_note):
        dn = frappe.get_doc("Delivery Note", delivery_note)
        dn.check_permission("read")
        out["job"] = open_job(dn.name)
        out["can_create_job"] = bool(_is_staff() and not out["job"] and not skip_reason(dn, manual=True))
    return out


@frappe.whitelist(methods=["POST"])
def create_delivery_job(delivery_note):
    """Manual "Create Delivery Job" (dispatcher roles). Works whether or not
    Deliver to customer was ticked and whatever the global switch says."""
    if not _is_staff():
        frappe.throw(_("Only dispatchers and delivery managers can create delivery jobs."), frappe.PermissionError)
    dn = frappe.get_doc("Delivery Note", delivery_note)
    reason = skip_reason(dn, manual=True)
    if reason:
        frappe.throw(_("No delivery job for {0}: {1}").format(dn.name, reason))
    try:
        job = create_job(dn)
    except AlreadyHasJob as e:
        frappe.throw(str(e))
    return {"ok": True, "delivery_job": job.name}


@frappe.whitelist()
def backfill_delivery_jobs(dry_run=1, treat_as_delivery=0, from_date=None, limit=500):
    """Create jobs for submitted Delivery Notes that have none.

    Skips Delivery Notes with any job (even a cancelled one), returns,
    internal transfers and, unless treat_as_delivery=1, notes without
    "Deliver to customer". dry_run=1 only reports. System Manager only.
    bench --site SITE execute ledgerctrl.ledgerctrl.delivery_jobs.backfill_delivery_jobs \
        --kwargs "{'dry_run': 1, 'treat_as_delivery': 1}"
    """
    from ledgerctrl.ledgerctrl import roles

    if roles.SYSTEM_MANAGER not in roles.roles_of():
        frappe.throw(_("Only a System Manager can backfill delivery jobs."), frappe.PermissionError)
    dry_run, treat = cint(dry_run), cint(treat_as_delivery)
    filters = {"docstatus": 1}
    if from_date:
        filters["posting_date"] = [">=", getdate(from_date)]
    with_jobs = set(frappe.get_all("Delivery Job", filters={"delivery_note": ["is", "set"]}, pluck="delivery_note"))
    names = [n for n in frappe.get_all("Delivery Note", filters=filters, pluck="name",
                                       order_by="posting_date asc, name asc") if n not in with_jobs][: cint(limit)]
    result = {"dry_run": bool(dry_run), "treat_as_delivery": bool(treat),
              "created" if not dry_run else "would_create": [], "skipped": [], "errors": []}
    key = "would_create" if dry_run else "created"
    for name in names:
        dn = frappe.get_doc("Delivery Note", name)
        reason = skip_reason(dn, treat_as_delivery=treat)
        if reason:
            result["skipped"].append({"delivery_note": name, "reason": reason})
            continue
        if dry_run:
            result[key].append({"delivery_note": name, "customer": dn.customer, "posting_date": str(dn.posting_date)})
            continue
        savepoint = "ledgerctrl_backfill"
        frappe.db.savepoint(savepoint)
        try:
            job = create_job(dn)
            result[key].append({"delivery_note": name, "delivery_job": job.name})
        except Exception as e:
            frappe.db.rollback(save_point=savepoint)
            result["errors"].append({"delivery_note": name, "error": str(e)})
    if not dry_run:
        frappe.db.commit()
    print(frappe.as_json(result))
    return result
