import frappe
from frappe import _
from frappe.utils import now_datetime, nowdate, get_datetime
from ledgerctrl.ledgerctrl.api.decorators import jwt_required
from ledgerctrl.ledgerctrl.api.rider_api import update_location, apply_rider_action, rider_endpoint
from ledgerctrl.ledgerctrl.doctype.delivery_otp import delivery_otp as otp_lib
from ledgerctrl.ledgerctrl import lifecycle as lc

ACTIVE_STATUSES = lc.ACTIVE_STATUSES


def _get_rider():
    from ledgerctrl.ledgerctrl.doctype.rider_profile.rider_profile import RiderProfile

    return RiderProfile.get_rider_for_user()


def _require_rider():
    rider = _get_rider()
    if not rider:
        frappe.local.response.http_status_code = 403
        frappe.throw(_("No active Rider Profile found for this user"), frappe.PermissionError)
    return rider


def _check_job_access(job_name, rider=None):
    job = frappe.db.get_value(
        "Delivery Job",
        job_name,
        ["status", "rider_profile", "driver", "vehicle", "customer", "delivery_batch",
         "delivery_note"],
        as_dict=True,
    )
    if not job:
        frappe.throw(_("Delivery Job not found"), frappe.DoesNotExistError)
    if rider:
        employee = frappe.db.get_value("Rider Profile", rider, "employee")
        if job.rider_profile != rider and job.driver != employee:
            frappe.throw(_("Not authorized for this delivery"), frappe.PermissionError)
    return job


@frappe.whitelist()
@jwt_required
def create_delivery_attempt(delivery_job, attempt_status, failure_reason=None,
                            lat=None, lng=None, notes=None, attachment=None,
                            arrival_time=None, completion_time=None,
                            idempotency_key=None):
    """DEPRECATED: attempts are recorded by the delivery lifecycle.

    A failed attempt becomes the rider's "fail" action (Out for Delivery or
    Arrived -> Failed). A successful delivery must go through
    submit_proof_of_delivery.
    """
    if attempt_status not in ("Failed", "Customer Unavailable"):
        frappe.throw(
            _("Record successful deliveries with submit_proof_of_delivery"),
            lc.InvalidTransitionError,
        )
    reason = failure_reason if failure_reason in lc.FAILURE_REASONS else (
        "Customer unavailable" if attempt_status == "Customer Unavailable" else "Other"
    )
    if reason == "Other" and failure_reason and failure_reason not in lc.FAILURE_REASONS:
        notes = f"{failure_reason}. {notes}" if notes else failure_reason
    result = apply_rider_action(
        delivery_job, "fail",
        client_event_id=f"attempt:{idempotency_key}" if idempotency_key else frappe.generate_hash(length=20),
        lat=lat, lng=lng, reason=reason, notes=notes or (failure_reason if reason == "Other" else None),
    )
    attempt = frappe.db.get_value(
        "Delivery Attempt", {"delivery_job": delivery_job}, "name", order_by="creation desc"
    )
    return {"success_key": 1, "attempt": attempt, "duplicate": result["duplicate"], "job": result["job"]}


@frappe.whitelist()
@jwt_required
@rider_endpoint
def submit_proof_of_delivery(delivery_job=None, client_event_id=None, outcome=lc.DELIVERED,
                             otp=None, recipient_name=None, recipient_phone=None,
                             notes=None, lat=None, lng=None, device_time=None,
                             customer_signature=None, delivery_photograph=None,
                             delivery_attempt=None, received_by=None, idempotency_key=None,
                             photo_urls=None, signature_url=None, items=None):
    """Complete an Arrived job with proof of delivery: the only way to reach
    Delivered / Partially Delivered. See docs/rider_api_contract.md.

    Verification: a dispatcher override for this arrival, else the customer's
    delivery code (`otp`), else nothing when Delivery Settings > Require
    customer delivery code is off. Idempotent per client_event_id
    (`idempotency_key` is the old name). Never changes the Delivery Note.

    Evidence: `photo_urls` (up to 3) and `signature_url` from upload_pod_file
    (`delivery_photograph` / `customer_signature` are the old names).
    Partially Delivered needs `items` = [{item, delivered_qty}] for every job
    item; the rider then holds the undelivered items until they're returned.
    """
    from ledgerctrl.ledgerctrl import pod_evidence

    client_event_id = client_event_id or idempotency_key
    missing = [n for n, v in (("delivery_job", delivery_job), ("client_event_id", client_event_id),
                              ("recipient_name", (recipient_name or "").strip())) if not v]
    if missing:
        frappe.throw(_("Missing required parameter(s): {0}").format(", ".join(missing)))
    rider = _require_rider()

    # Replay: answer from the original proof of delivery.
    existing = frappe.db.get_value(
        "Proof of Delivery", {"idempotency_key": client_event_id},
        ["name", "delivery_job", "owner", "verification_method"], as_dict=True,
    )
    if existing:
        if existing.delivery_job != delivery_job or existing.owner != frappe.session.user:
            frappe.throw(
                _("client_event_id {0} was already used for a different action").format(client_event_id),
                lc.ClientEventConflict,
            )
        event = lc.find_event(client_event_id)
        return {"success_key": 1, "ok": True, "job": lc.job_summary(delivery_job),
                "event_id": event.name if event else None, "duplicate": True,
                "pod": existing.name, "verification_method": existing.verification_method,
                "job_status": frappe.db.get_value("Delivery Job", delivery_job, "status")}
    if lc.find_event(client_event_id):
        frappe.throw(
            _("client_event_id {0} was already used for a different action").format(client_event_id),
            lc.ClientEventConflict,
        )

    _check_job_access(delivery_job, rider=rider)
    job_doc = frappe.get_doc("Delivery Job", delivery_job)
    if job_doc.status != lc.ARRIVED:
        frappe.throw(
            _("Proof of delivery can only be submitted once the rider has arrived (this delivery is {0})")
            .format(job_doc.status),
            lc.InvalidTransitionError,
        )
    if outcome not in lc.DELIVERED_STATUSES:
        frappe.throw(_("outcome must be one of: {0}").format(", ".join(lc.DELIVERED_STATUSES)))

    # Evidence and quantities first: a missing photo never uses up a code attempt.
    photos, signature = pod_evidence.evidence(
        job_doc, photo_urls if photo_urls is not None else delivery_photograph,
        signature_url or customer_signature)
    lines = pod_evidence.item_quantities(job_doc, outcome, items)

    method, otp_record, override = otp_lib.check_for_completion(job_doc, otp)

    # Before the transition, so rider availability sees the pending return.
    pod_evidence.apply_item_quantities(delivery_job, lines, outcome)

    result = job_doc.transition(
        outcome,
        actor_role=lc.RIDER,
        client_event_id=client_event_id, device_time=device_time,
        lat=lat, lng=lng, notes=notes, action="proof_of_delivery",
        _via_pod=True,
    )

    now = now_datetime()
    pod = frappe.get_doc({
        "doctype": "Proof of Delivery",
        "delivery_job": delivery_job,
        "delivery_attempt": delivery_attempt or result.attempt,
        "customer": job_doc.customer,
        "outcome": outcome,
        "recipient_name": recipient_name.strip(),
        "recipient_phone": recipient_phone,
        "received_by": received_by or recipient_name.strip(),
        "delivery_timestamp": now,
        "gps_latitude": lat,
        "gps_longitude": lng,
        "delivery_note": job_doc.delivery_note,
        "customer_signature": signature,
        "delivery_photograph": photos[0] if photos else None,
        "photos": [{"file_url": u} for u in photos],
        "items": lines,
        "verification_method": method,
        "delivery_otp": otp_record,
        "override_by": override.override_by if override else None,
        "override_reason": override.override_reason if override else None,
        "otp_verification_status": "Verified" if method == otp_lib.METHOD_OTP else "Not Required",
        "otp_verified_at": now if method == otp_lib.METHOD_OTP else None,
        "idempotency_key": client_event_id,
        "notes": notes,
    })
    pod.insert(ignore_permissions=True)
    job_doc.db_set("proof_of_delivery", pod.name, update_modified=False)
    if method == otp_lib.METHOD_OTP:
        otp_lib.mark_verified(otp_record, pod.name)
    return {"success_key": 1, "ok": True, "job": lc.job_summary(job_doc), "event_id": result.event,
            "duplicate": False, "pod": pod.name, "verification_method": method,
            "job_status": job_doc.status,
            "return_status": frappe.db.get_value("Delivery Job", delivery_job, "return_status") or None,
            "items": [{"item": l["job_item"], "delivered_qty": l["delivered_qty"],
                       "undelivered_qty": l["undelivered_qty"]} for l in lines]}


@frappe.whitelist()
@jwt_required
def update_delivery_stop(stop, stop_status, actual_arrival=None,
                         departure_time=None, lat=None, lng=None, notes=None):
    stop_doc = frappe.get_doc("Delivery Job Stop", stop)
    # Authorization: rider must own the related job/batch
    rider = _require_rider()
    if rider and stop_doc.delivery_job:
        _check_job_access(stop_doc.delivery_job, rider=rider)
    if stop_status:
        stop_doc.stop_status = stop_status
        if stop_status == "Arrived" and not stop_doc.actual_arrival:
            stop_doc.actual_arrival = get_datetime(actual_arrival) if actual_arrival else now_datetime()
        if stop_status in ("Completed", "Failed", "Skipped"):
            stop_doc.departure_time = (
                get_datetime(departure_time) if departure_time else now_datetime()
            )
    if lat is not None:
        stop_doc.latitude = lat
    if lng is not None:
        stop_doc.longitude = lng
    if notes:
        stop_doc.notes = (stop_doc.notes or "") + "\n" + notes
    stop_doc.save(ignore_permissions=True)
    return {"success_key": 1, "stop": stop_doc.name, "status": stop_doc.stop_status}


@frappe.whitelist()
@jwt_required
def submit_vehicle_inspection(vehicle, inspection_type, odometer_reading=None,
                              fuel_level=None, tyre_condition=None, brakes_condition=None,
                              lights_condition=None, engine_condition=None,
                              general_condition=None, defects_identified=None,
                              attachments=None, lat=None, lng=None):
    rider = _require_rider()
    doc = frappe.get_doc(
        {
            "doctype": "Vehicle Inspection",
            "vehicle": vehicle,
            "rider": rider,
            "inspection_date": now_datetime(),
            "inspection_type": inspection_type,
            "odometer_reading": odometer_reading,
            "fuel_level": fuel_level,
            "tyre_condition": tyre_condition,
            "brakes_condition": brakes_condition,
            "lights_condition": lights_condition,
            "engine_condition": engine_condition,
            "general_condition": general_condition,
            "defects_identified": defects_identified,
            "attachments": attachments,
        }
    )
    doc.insert(ignore_permissions=True)
    return {
        "success_key": 1,
        "inspection": doc.name,
        "result": doc.inspection_result,
    }


@frappe.whitelist()
@jwt_required
def submit_fuel_log(vehicle, fuel_date, quantity, unit_price, fuel_type=None,
                    odometer_reading=None, fuel_station=None, payment_method=None,
                    receipt_attachment=None, notes=None, idempotency_key=None):
    """Submit a fuel log. Requires Fleet Manager/Supervisor or Delivery Manager role,
    or the rider assigned to the vehicle."""
    if idempotency_key:
        existing = frappe.db.get_value("Fuel Log", {"idempotency_key": idempotency_key}, "name")
        if existing:
            return {"success_key": 1, "fuel_log": existing, "duplicate": True}

    rider = _get_rider()
    user_roles = frappe.get_roles()
    allowed_roles = {"Fleet Manager", "Fleet Supervisor", "Delivery Manager", "System Manager"}
    if not allowed_roles.intersection(user_roles):
        # Riders may only log fuel for their assigned/default vehicle
        assigned = frappe.db.get_value(
            "Fleet Assignment",
            {"vehicle": vehicle, "assignment_status": "Active"},
            "rider",
        )
        default_vehicle = (
            frappe.db.get_value("Rider Profile", rider, "default_vehicle") if rider else None
        )
        if not rider or (assigned != rider and default_vehicle != vehicle):
            frappe.throw(_("Not authorized to log fuel for this vehicle"), frappe.PermissionError)

    doc = frappe.get_doc(
        {
            "doctype": "Fuel Log",
            "vehicle": vehicle,
            "rider": rider,
            "fuel_date": get_datetime(fuel_date).date() if fuel_date else nowdate(),
            "fuel_type": fuel_type,
            "quantity": quantity,
            "unit_price": unit_price,
            "odometer_reading": odometer_reading,
            "fuel_station": fuel_station,
            "payment_method": payment_method,
            "receipt_attachment": receipt_attachment,
            "idempotency_key": idempotency_key,
            "notes": notes,
        }
    )
    doc.insert(ignore_permissions=True)
    return {
        "success_key": 1,
        "fuel_log": doc.name,
        "total_cost": doc.total_cost,
        "flag_reason": doc.flag_reason,
    }


@frappe.whitelist()
@jwt_required
def submit_delivery_expense(delivery_job=None, delivery_batch=None, vehicle=None,
                            expense_date=None, expense_type=None, amount=None,
                            description=None, receipt_attachment=None,
                            idempotency_key=None):
    if idempotency_key:
        existing = frappe.db.get_value(
            "Delivery Expense", {"idempotency_key": idempotency_key}, "name"
        )
        if existing:
            return {"success_key": 1, "expense": existing, "duplicate": True}

    rider = _get_rider()
    doc = frappe.get_doc(
        {
            "doctype": "Delivery Expense",
            "delivery_job": delivery_job,
            "delivery_batch": delivery_batch,
            "vehicle": vehicle,
            "rider": rider,
            "expense_date": get_datetime(expense_date).date() if expense_date else nowdate(),
            "expense_type": expense_type,
            "amount": amount,
            "description": description,
            "receipt_attachment": receipt_attachment,
            "idempotency_key": idempotency_key,
        }
    )
    doc.insert(ignore_permissions=True)
    return {"success_key": 1, "expense": doc.name}


@frappe.whitelist()
@jwt_required
def sync_offline(payloads):
    """Batch offline-sync endpoint. `payloads` is a list of dicts:
    {"type": "attempt"|"pod"|"fuel_log"|"expense"|"gps", ...fields}
    Each item may carry idempotency_key for deduplication.
    """
    import json

    if isinstance(payloads, str):
        payloads = json.loads(payloads)
    results = []
    for item in payloads or []:
        item_type = item.pop("type", None)
        try:
            if item_type == "attempt":
                res = create_delivery_attempt(**item)
            elif item_type == "pod":
                res = submit_proof_of_delivery(**item)
            elif item_type == "fuel_log":
                res = submit_fuel_log(**item)
            elif item_type == "expense":
                res = submit_delivery_expense(**item)
            elif item_type == "gps":
                res = update_location(**item)
            else:
                res = {"success_key": 0, "error": "unknown type"}
            results.append({"type": item_type, "result": res})
        except Exception as e:
            frappe.db.rollback()
            results.append({"type": item_type, "success_key": 0, "error": str(e)})
    frappe.db.commit()
    return {"success_key": 1, "results": results}


@frappe.whitelist()
@jwt_required
def reject_assignment(delivery_job, reason=None, client_event_id=None):
    """Rider declines an Assigned job; it returns to Pending Dispatch.

    Thin wrapper over rider_api.submit_job_event(action="reject").
    """
    result = apply_rider_action(
        delivery_job, "reject",
        client_event_id=client_event_id or frappe.generate_hash(length=20),
        reason=reason,
    )
    return {"success_key": 1, "delivery_job": delivery_job, "status": result["job"]["status"],
            **result}


_STATUS_TO_ACTION = {status: action for action, status in lc.RIDER_ACTIONS.items()
                     if action != "reject"}


@frappe.whitelist()
@jwt_required
def update_job_status(delivery_job, new_status, notes=None, lat=None, lng=None,
                      reason=None, client_event_id=None):
    """DEPRECATED: use rider_api.submit_job_event.

    Maps the target status to a rider action (Accepted, Out for Delivery,
    Arrived, Failed, Returned). Delivered goes through submit_proof_of_delivery.
    """
    action = _STATUS_TO_ACTION.get(new_status)
    if not action:
        frappe.throw(
            _("Riders can't set {0} directly").format(new_status), lc.InvalidTransitionError
        )
    result = apply_rider_action(
        delivery_job, action,
        client_event_id=client_event_id or frappe.generate_hash(length=20),
        lat=lat, lng=lng, reason=reason, notes=notes,
    )
    return {"success_key": 1, "status": result["job"]["status"], **result}
