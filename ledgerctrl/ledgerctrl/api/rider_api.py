import inspect
from functools import wraps

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, now_datetime, nowdate, get_datetime
from ledgerctrl.ledgerctrl.api.decorators import jwt_required
from ledgerctrl.ledgerctrl import lifecycle as lc
from ledgerctrl.ledgerctrl.doctype.rider_availability import rider_availability as ra
from ledgerctrl.ledgerctrl.doctype.delivery_otp import delivery_otp as otp_lib

ACTIVE_JOB_STATUSES = lc.ACTIVE_STATUSES


def _error(http_status, error, message, **extra):
    """Standard rider-app error: HTTP status + {ok: false, error, message, ...}."""
    frappe.clear_messages()
    frappe.local.response.http_status_code = http_status
    return {"ok": False, "error": error, "message": message, **extra}


def rider_endpoint(fn):
    """Turn errors into the standard rider-app error bodies (docs/rider_api_contract.md).

    403 forbidden, 404 not_found, 409 on_delivery / invalid_transition /
    event_id_conflict, 422 validation_error, plus the delivery-code errors
    (otp_*, sms_*, no_customer_phone). Anything else is left to Frappe (500).
    Writes made before the error are rolled back to a savepoint, because a
    returned error body is otherwise committed like a success; the one
    exception is a counted wrong code (keep_changes).
    """
    signature = inspect.signature(fn)

    @wraps(fn)
    def wrapper(*args, **kwargs):
        savepoint = "rider_endpoint"
        frappe.db.savepoint(savepoint)
        try:
            return fn(*args, **kwargs)
        except Exception as e:
            try:
                params = signature.bind_partial(*args, **kwargs).arguments
            except TypeError:
                params = kwargs
            body = _error_body(e, params)
            if body is None:
                raise
            if not getattr(e, "keep_changes", False):
                try:
                    frappe.db.rollback(save_point=savepoint)
                except Exception:
                    pass  # the endpoint committed; nothing left to undo
            status, error, message, extra = body
            return _error(status, error, message, **extra)
    return wrapper


def _error_body(e, params):
    """(http status, error, message, extra fields) for a known error, else None."""
    if isinstance(e, lc.ApiError):
        return e.http_status_code, e.error, str(e), dict(e.extra)
    if isinstance(e, frappe.PermissionError):
        return 403, "forbidden", str(e) or _("Not permitted"), {}
    if isinstance(e, frappe.DoesNotExistError):
        return 404, "not_found", str(e) or _("Not found"), {}
    if isinstance(e, ra.OnDeliveryError):
        return 409, "on_delivery", str(e), {"jobs": e.jobs}
    if isinstance(e, lc.InvalidTransitionError):
        job = params.get("delivery_job")
        return 409, getattr(e, "error_code", "invalid_transition"), str(e), \
            {"job": lc.job_summary(job) if job else None}
    if isinstance(e, frappe.ValidationError):
        return 422, "validation_error", str(e), {}
    return None


def _get_rider_profile():
    """Resolve the Rider Profile for the current session user."""
    from ledgerctrl.ledgerctrl.doctype.rider_profile.rider_profile import RiderProfile

    return RiderProfile.get_rider_for_user()


def _support_contact(company):
    from ledgerctrl.ledgerctrl import companies

    s = companies.settings_of(company)
    return {"company": company, "support_contact": s.delivery_contact_name or None,
            "support_phone": s.delivery_phone or None}


def _require_rider():
    rider = _get_rider_profile()
    if not rider:
        frappe.local.response.http_status_code = 403
        frappe.throw(_("No active Rider Profile found for this user"), frappe.PermissionError)
    return rider


@frappe.whitelist()
@jwt_required
@rider_endpoint
def get_my_profile():
    rider = _require_rider()
    from ledgerctrl.ledgerctrl import fleet
    from ledgerctrl.ledgerctrl.assets import rider_app_equipment

    profile = frappe.get_doc("Rider Profile", rider)
    licence = fleet.expiry_state(profile.licence_expiry)
    return {
        "success_key": 1,
        "ok": True,
        "data": {
            "name": profile.name,
            "rider_name": profile.rider_name,
            "employee": profile.employee,
            "mobile_number": profile.mobile_number,
            "employment_status": profile.employment_status,
            "verification_status": profile.verification_status,
            "default_vehicle": profile.default_vehicle,
            "operating_zones": [r.zone for r in profile.operating_zones],
            # Driving licence (read-only in the app). licence_state:
            # ok | soon (within the warning days) | expired | missing.
            "licence_number": profile.licence_number,
            "licence_class": profile.licence_class,
            "licence_expiry": str(profile.licence_expiry) if profile.licence_expiry else None,
            "licence_state": licence["state"],
            "licence_days_left": licence["days"],
            # Same rows as get_my_equipment.
            "assigned_equipment": rider_app_equipment(rider),
            # Who the rider calls about deliveries (Delivery Company Settings).
            **_support_contact(profile.company),
        },
    }


def _availability_payload(rider):
    current = ra.RiderAvailability.get_current_status(rider)
    gps = None
    employee = frappe.db.get_value("Rider Profile", rider, "employee")
    if employee:
        gps = frappe.db.get_value(
            "GPS Log", {"driver": employee}, ["timestamp"], as_dict=True, order_by="timestamp desc",
        )
    seen = ra.last_seen(current, gps)
    return {
        "status": current["status"],
        "last_updated": str(current["last_updated"]) if current["last_updated"] else None,
        "last_seen": str(seen) if seen else None,
        "current_delivery_job": current["current_delivery_job"],
    }


@frappe.whitelist()
@jwt_required
@rider_endpoint
def get_availability():
    """The rider's availability. No record means Offline (off duty)."""
    rider = _require_rider()
    return {"success_key": 1, "ok": True, "data": _availability_payload(rider)}


@frappe.whitelist()
@jwt_required
@rider_endpoint
def set_availability(status=None, lat=None, lng=None, notes=None):
    """Set Available, On Break or Offline (off duty).

    Busy is set only by the lifecycle. While the rider holds a job that is
    Out for Delivery, Arrived or Failed, every change (including to
    Available) is refused with 409 on_delivery, listing those jobs.
    """
    rider = _require_rider()
    if not status:
        frappe.throw(_("status is required"))
    ra.change_availability(rider, status, notes=notes, lat=lat, lng=lng)
    return {"success_key": 1, "ok": True, "data": _availability_payload(rider)}


@frappe.whitelist()
@jwt_required
@rider_endpoint
def update_location(lat, lng, accuracy=None, speed=None, delivery_job=None):
    """Update the rider's last known location.

    With delivery_job, also writes a GPS Log for it. The job must be the
    rider's own (else 403) and Out for Delivery or Arrived (else 409).
    Without delivery_job, only Rider Availability's last location changes.
    """
    rider = _require_rider()
    job = None
    if delivery_job:
        job = frappe.db.get_value(
            "Delivery Job", delivery_job,
            ["name", "status", "rider_profile", "driver", "vehicle"], as_dict=True,
        )
        if not job:
            frappe.throw(_("Delivery Job {0} not found").format(delivery_job), frappe.DoesNotExistError)
        if not lc.rider_owns_job(job, rider):
            frappe.throw(_("Not authorized for this delivery"), frappe.PermissionError)
        if job.status not in lc.ON_ROAD_STATUSES:
            frappe.throw(
                _("GPS is only recorded while a delivery is Out for Delivery or Arrived (this one is {0})")
                .format(job.status),
                lc.InvalidTransitionError,
            )

    status = ra.RiderAvailability.get_current_status(rider)
    if status["availability_id"]:
        frappe.db.set_value(
            "Rider Availability",
            status["availability_id"],
            {
                "last_location_latitude": lat,
                "last_location_longitude": lng,
                "last_updated": now_datetime(),
            },
            update_modified=False,
        )
    else:
        # No record yet: keep the location on an Offline record. A ping
        # never makes a rider Available.
        ra.RiderAvailability.set_status(rider, ra.OFFLINE, lat=lat, lng=lng, notes="Location update")

    if job:
        frappe.get_doc(
            {
                "doctype": "GPS Log",
                "delivery_job": job.name,
                "driver": job.driver,
                "vehicle": job.vehicle,
                "latitude": lat,
                "longitude": lng,
                "location_accuracy": accuracy,
                "speed": speed,
                "timestamp": now_datetime(),
                "created_via": "Mobile App",
            }
        ).insert(ignore_permissions=True)

    return {"success_key": 1, "ok": True, "gps_logged": bool(job)}


def apply_rider_action(delivery_job, action, client_event_id, device_time=None,
                       lat=None, lng=None, reason=None, notes=None):
    """Apply a rider app action to the rider's own job (no JWT handling).

    Returns {ok, job, event_id, duplicate}. Raises lc.InvalidTransitionError
    (409) when the action isn't allowed in the job's state, and
    lc.ClientEventConflict (409) when client_event_id was used for a
    different job or action.
    """
    missing = [n for n, v in (("delivery_job", delivery_job), ("action", action),
                              ("client_event_id", client_event_id)) if not v]
    if missing:
        frappe.throw(_("Missing required parameter(s): {0}").format(", ".join(missing)))
    all_actions = [*lc.RIDER_ACTIONS, *lc.ITEM_ACTIONS]
    if action not in all_actions:
        frappe.throw(_("Unknown action {0}. Use one of: {1}").format(action, ", ".join(all_actions)))
    rider = _require_rider()
    if action in lc.ITEM_ACTIONS:
        return _apply_item_action(delivery_job, action, client_event_id, rider, notes=notes)
    new_status = lc.RIDER_ACTIONS[action]

    # A replay is answered from the original event, even after a reject has
    # removed the rider from the job.
    existing = lc.find_event(client_event_id)
    if existing:
        if (existing.delivery_job != delivery_job or existing.new_status != new_status
                or existing.created_by != frappe.session.user):
            frappe.throw(
                _("client_event_id {0} was already used for a different action").format(client_event_id),
                lc.ClientEventConflict,
            )
        return {"ok": True, "job": lc.job_summary(delivery_job), "event_id": existing.name,
                "duplicate": True}

    if not frappe.db.exists("Delivery Job", delivery_job):
        frappe.throw(_("Delivery Job {0} not found").format(delivery_job), frappe.DoesNotExistError)
    job = frappe.get_doc("Delivery Job", delivery_job)
    if not lc.rider_owns_job(job, rider):
        frappe.throw(_("Not authorized for this delivery"), frappe.PermissionError)
    if action not in lc.rider_actions_for(job.status):
        frappe.throw(
            _("Can't {0} a delivery that is {1}").format(action, job.status),
            lc.InvalidTransitionError,
        )

    result = job.transition(
        new_status, actor_role=lc.RIDER, reason=reason, notes=notes,
        client_event_id=client_event_id, device_time=device_time,
        lat=lat, lng=lng, action=action,
    )
    return {"ok": True, "job": lc.job_summary(job), "event_id": result.event,
            "duplicate": result.duplicate}


def _apply_item_action(delivery_job, action, client_event_id, rider, notes=None):
    """return_items: the rider confirms the undelivered items are back at the store."""
    existing = lc.find_event(client_event_id)
    if existing:
        if (existing.delivery_job != delivery_job or existing.action != action
                or existing.created_by != frappe.session.user):
            frappe.throw(
                _("client_event_id {0} was already used for a different action").format(client_event_id),
                lc.ClientEventConflict,
            )
        return {"ok": True, "job": lc.job_summary(delivery_job), "event_id": existing.name,
                "duplicate": True}
    if not frappe.db.exists("Delivery Job", delivery_job):
        frappe.throw(_("Delivery Job {0} not found").format(delivery_job), frappe.DoesNotExistError)
    job = frappe.get_doc("Delivery Job", delivery_job)
    if not lc.rider_owns_job(job, rider):
        frappe.throw(_("Not authorized for this delivery"), frappe.PermissionError)
    result = job.confirm_items_returned(actor_role=lc.RIDER, client_event_id=client_event_id, notes=notes)
    return {"ok": True, "job": lc.job_summary(job.name), "event_id": result.event,
            "duplicate": result.duplicate}


@frappe.whitelist()
@jwt_required
@rider_endpoint
def upload_pod_file(delivery_job=None, kind=None, file=None):
    """Upload one proof-of-delivery photo or the customer's signature
    (multipart form, file in the "file" field). Arrived jobs only, own job.

    JPEG/PNG/WebP up to 5 MB (signatures: PNG). Stored as a private file on
    the Delivery Job, re-saved without EXIF; photos are downscaled to 1600 px
    on the longest side. Returns {ok, file_url, file_name, kind}.
    """
    from ledgerctrl.ledgerctrl import pod_evidence

    missing = [n for n, v in (("delivery_job", delivery_job), ("kind", kind)) if not v]
    if missing:
        frappe.throw(_("Missing required parameter(s): {0}").format(", ".join(missing)))
    rider = _require_rider()
    if not frappe.db.exists("Delivery Job", delivery_job):
        frappe.throw(_("Delivery Job {0} not found").format(delivery_job), frappe.DoesNotExistError)
    job = frappe.get_doc("Delivery Job", delivery_job)
    if not lc.rider_owns_job(job, rider):
        frappe.throw(_("Not authorized for this delivery"), frappe.PermissionError)
    if file is None and getattr(frappe, "request", None) is not None and getattr(frappe.request, "files", None):
        file = frappe.request.files.get("file")
    return {"success_key": 1, **pod_evidence.save_upload(job, kind, file)}


@frappe.whitelist()
@jwt_required
@rider_endpoint
def submit_job_event(delivery_job=None, action=None, client_event_id=None, device_time=None,
                     lat=None, lng=None, reason=None, notes=None):
    """Rider app lifecycle action: accept, reject, start, arrive, fail, return,
    or return_items (undelivered items of a Partially Delivered job are back).

    Idempotent per client_event_id. See docs/rider_api_contract.md:
      200 {ok: true, job: {name, status, timestamps}, event_id, duplicate}
      403 forbidden · 404 not_found · 409 invalid_transition / event_id_conflict
      422 validation_error (missing parameter, reason or notes)
    """
    return apply_rider_action(
        delivery_job, action, client_event_id, device_time=device_time,
        lat=lat, lng=lng, reason=reason, notes=notes,
    )


@frappe.whitelist()
@jwt_required
@rider_endpoint
def get_lifecycle_meta():
    """Statuses, rider actions allowed per status (derived from the
    transition table), what each action needs, and failure reasons.

    Delivered and Partially Delivered are reached only through proof of
    delivery (pod_outcomes), never through submit_job_event.
    """
    _require_rider()
    return {
        "success_key": 1,
        "ok": True,
        "data": {
            "statuses": list(lc.JOB_STATUSES),
            "terminal_statuses": list(lc.TERMINAL_STATUSES),
            "actions": dict(lc.RIDER_ACTIONS),
            "allowed_actions": {s: lc.rider_actions_for(s) for s in lc.JOB_STATUSES},
            "pod_outcomes": {s: o for s in lc.JOB_STATUSES if (o := lc.pod_outcomes_for(s))},
            "requirements": dict(lc.ACTION_REQUIREMENTS),
            "failure_reasons": list(lc.FAILURE_REASONS),
            "timestamps": list(lc.API_TIMESTAMPS),
            # Actions that depend on more than the status.
            "conditional_actions": {
                "return_items": {"status": lc.PARTIALLY_DELIVERED,
                                 "when": {"return_status": lc.RETURN_PENDING}},
            },
            # How an Arrived job is completed (submit_proof_of_delivery).
            "completion": {
                "from": [lc.ARRIVED],
                "outcomes": list(lc.DELIVERED_STATUSES),
                "otp_required": otp_lib.otp_required(),
                "otp_length": otp_lib.OTP_LENGTH,
                "otp_ttl_seconds": otp_lib.OTP_TTL_SECONDS,
                "resend_cooldown_seconds": otp_lib.RESEND_COOLDOWN_SECONDS,
                "max_sends": otp_lib.MAX_SENDS,
                "max_attempts": otp_lib.MAX_ATTEMPTS,
                "requires": {"recipient_name": "required"},
                "photo_required": bool(cint(frappe.db.get_single_value("Delivery Settings", "require_photograph"))),
                "signature_required": bool(cint(frappe.db.get_single_value("Delivery Settings", "require_signature"))),
                "max_photos": 3,
                "max_file_mb": 5,
                "file_types": ["image/jpeg", "image/png", "image/webp"],
                "signature_type": "image/png",
                "photo_max_side_px": 1600,
                "partial": {"items_required": True},
            },
        },
    }


@frappe.whitelist()
@jwt_required
@rider_endpoint
def request_delivery_otp(delivery_job=None, client_event_id=None):
    """Send the customer a 6-digit delivery code by SMS (Arrived jobs only).

    The code is valid for 10 minutes, can be resent after 60 seconds, and at
    most 5 times per job. It is never returned or stored in clear. Idempotent
    per client_event_id. See docs/rider_api_contract.md.
    """
    missing = [n for n, v in (("delivery_job", delivery_job), ("client_event_id", client_event_id)) if not v]
    if missing:
        frappe.throw(_("Missing required parameter(s): {0}").format(", ".join(missing)))
    rider = _require_rider()
    if not frappe.db.exists("Delivery Job", delivery_job):
        frappe.throw(_("Delivery Job {0} not found").format(delivery_job), frappe.DoesNotExistError)
    job = frappe.get_doc("Delivery Job", delivery_job)
    if not lc.rider_owns_job(job, rider):
        frappe.throw(_("Not authorized for this delivery"), frappe.PermissionError)
    return {"success_key": 1, **otp_lib.request_code(job, client_event_id)}


@frappe.whitelist()
@jwt_required
def clock_in(opening_odometer=None, shift_start=None, shift_end=None):
    rider = _require_rider()
    today = nowdate()

    existing = frappe.db.get_value(
        "Rider Shift",
        {"rider": rider, "shift_date": today, "shift_status": ["in", ["Scheduled", "Active"]]},
        "name",
    )
    if existing:
        frappe.db.set_value(
            "Rider Shift", existing, "shift_status", "Active", update_modified=False
        )
        frappe.db.set_value(
            "Rider Shift",
            existing,
            "actual_clock_in",
            frappe.db.get_value("Rider Shift", existing, "actual_clock_in") or now_datetime(),
            update_modified=False,
        )
        return {"success_key": 1, "shift": existing, "already_exists": True}

    doc = frappe.get_doc(
        {
            "doctype": "Rider Shift",
            "rider": rider,
            "shift_date": today,
            "shift_start": shift_start,
            "shift_end": shift_end,
            "opening_odometer": opening_odometer,
            "actual_clock_in": now_datetime(),
            "shift_status": "Active",
        }
    )
    doc.insert(ignore_permissions=True)
    from ledgerctrl.ledgerctrl.doctype.rider_availability.rider_availability import (
        RiderAvailability,
    )

    RiderAvailability.set_status(rider, "Available", notes="Clocked in")
    return {"success_key": 1, "shift": doc.name}


@frappe.whitelist()
@jwt_required
def clock_out(closing_odometer=None):
    rider = _require_rider()
    shift_name = frappe.db.get_value(
        "Rider Shift",
        {"rider": rider, "shift_status": "Active"},
        "name",
        order_by="creation desc",
    )
    if not shift_name:
        frappe.throw(_("No active shift found"))
    updates = {
        "actual_clock_out": now_datetime(),
        "shift_status": "Completed",
    }
    if closing_odometer is not None:
        updates["closing_odometer"] = closing_odometer
    frappe.db.set_value("Rider Shift", shift_name, updates)
    from ledgerctrl.ledgerctrl.doctype.rider_shift.rider_shift import RiderShift

    RiderShift.refresh_delivery_stats(shift_name)
    return {"success_key": 1, "shift": shift_name}


@frappe.whitelist()
@jwt_required
def get_my_shifts(limit=20):
    rider = _require_rider()
    shifts = frappe.get_all(
        "Rider Shift",
        filters={"rider": rider},
        fields=[
            "name", "shift_date", "shift_start", "shift_end",
            "actual_clock_in", "actual_clock_out", "shift_status",
            "total_working_hours", "total_deliveries", "completed_deliveries",
            "failed_deliveries", "total_distance_travelled",
        ],
        order_by="shift_date desc",
        limit_page_length=min(int(limit), 100),
    )
    return {"success_key": 1, "data": shifts}


# Job fields returned to the rider app (get_my_deliveries, get_my_runs).
RIDER_JOB_FIELDS = [
    "name", "customer", "customer_name", "customer_address",
    "status", "priority", "scheduled_date", "scheduled_time",
    "latitude", "longitude", "delivery_batch", "delivery_zone",
    "number_of_attempts", "grand_total", "payment_status",
    "completed_at", "creation", "delivery_note", "customer_contact",
    "estimated_distance",  # km (DocType label "Estimated Distance (km)")
    "address_display", "customer_delivery_charge as delivery_fee", "cod_expected",
    "failure_reason", "return_status", "company",
    *(f"{field} as {api}" for api, field in lc.API_TIMESTAMPS.items()),
]


def _rider_jobs_sql(where, params, order_by, limit=""):
    """Delivery Jobs with their run stop number (stop_sequence; null outside a run)."""
    cols = ", ".join(f"j.{f}" for f in RIDER_JOB_FIELDS)
    return frappe.db.sql(
        f"""SELECT {cols}, bi.stop_sequence
            FROM `tabDelivery Job` j
            LEFT JOIN `tabDelivery Batch Item` bi
              ON bi.parenttype = 'Delivery Batch' AND bi.parent = j.delivery_batch AND bi.delivery_job = j.name
            WHERE {where}
            ORDER BY {order_by} {limit}""",
        params, as_dict=True,
    )


def _currency(company):
    """The company's default currency (e.g. "KES"); the site default if the
    company has none."""
    return (frappe.get_cached_value("Company", company, "default_currency") if company else None) \
        or frappe.db.get_default("currency") or None


def _finish_jobs(jobs):
    """Items, address, phone, timestamps as strings, allowed_actions,
    otp_required, currency."""
    _add_job_details(jobs)
    for job in jobs:
        # Amounts (grand_total, cod_expected, delivery_fee, item rates) are in this currency.
        job["currency"] = _currency(job.pop("company", None))
        for api in lc.API_TIMESTAMPS:
            job[api] = str(job[api]) if job.get(api) else None
        job["return_status"] = job.get("return_status") or None
        job["allowed_actions"] = lc.rider_actions_for_job(job)
        # False when codes are off, or a dispatcher allowed completion without one.
        job["otp_required"] = (
            otp_lib.job_otp_required(frappe._dict(name=job.name, status=job.status,
                                                   arrived_at=job.get("arrived_at")))
            if job.status == lc.ARRIVED else otp_lib.otp_required()
        )
    return jobs


@frappe.whitelist()
@jwt_required
@rider_endpoint
def get_my_deliveries(status=None, limit=50, start=0):
    """The logged-in rider's delivery jobs (paginated).

    Each job carries the lifecycle timestamps (assigned_at, accepted_at,
    out_for_delivery_at, arrived_at, delivered_at, failed_at, returned_at,
    cancelled_at; server time, null until reached), allowed_actions and, for
    jobs in a Delivery Run, delivery_batch and stop_sequence. Sorted by
    scheduled date; on each date, run jobs come first, grouped by run in stop
    order, then standalone jobs (newest first).
    """
    rider = _require_rider()
    # A job belongs to the rider if it's assigned via the Rider Profile OR
    # directly via the driver Employee.
    employee = frappe.db.get_value("Rider Profile", rider, "employee")
    jobs = _rider_jobs_sql(
        "(j.rider_profile = %(rider)s OR (%(employee)s != '' AND j.driver = %(employee)s))"
        " AND (%(status)s = '' OR j.status = %(status)s)",
        {"rider": rider, "employee": employee or "", "status": status or ""},
        "j.scheduled_date ASC, (j.delivery_batch IS NULL OR j.delivery_batch = '') ASC, j.delivery_batch ASC,"
        " bi.stop_sequence ASC, j.creation DESC",
        "LIMIT %d OFFSET %d" % (min(int(limit), 100), max(int(start), 0)),
    )
    return {"success_key": 1, "ok": True, "data": _finish_jobs(jobs)}


@frappe.whitelist()
@jwt_required
@rider_endpoint
def get_my_equipment():
    """Delivery equipment the rider has: assigned to them, or to their
    default vehicle or the vehicle of one of their Assigned / In Progress
    runs (held_via "rider" or "vehicle")."""
    from ledgerctrl.ledgerctrl.assets import rider_app_equipment

    rider = _require_rider()
    return {"success_key": 1, "ok": True, "data": rider_app_equipment(rider)}


@frappe.whitelist()
@jwt_required
@rider_endpoint
def get_my_runs():
    """The rider's Delivery Runs: Assigned and In Progress ones, plus runs
    completed today. Draft and Cancelled runs are never shown. Each run has
    its stops in order; a stop has the same fields as get_my_deliveries."""
    rider = _require_rider()
    today = getdate(nowdate())
    batches = frappe.get_all(
        "Delivery Batch",
        filters={"assigned_rider": rider,
                 "batch_status": ["in", [lc.RUN_ASSIGNED, lc.RUN_IN_PROGRESS, lc.RUN_COMPLETED]]},
        fields=["name", "batch_id", "batch_date", "batch_status", "assigned_vehicle",
                "dispatch_time", "completion_time", "company"],
        order_by="batch_date asc, dispatch_time asc",
    )
    batches = [b for b in batches if b.batch_status != lc.RUN_COMPLETED
               or (b.completion_time and getdate(b.completion_time) == today)]
    out = []
    for b in batches:
        stops = _rider_jobs_sql(
            "j.delivery_batch = %(run)s AND j.rider_profile = %(rider)s",
            {"run": b.name, "rider": rider}, "bi.stop_sequence ASC",
        )
        _finish_jobs(stops)
        delivered = sum(1 for s in stops if s.status in lc.DELIVERED_STATUSES)
        failed = sum(1 for s in stops if s.status in (lc.FAILED, lc.RETURNED))
        out.append({
            "run": b.name,
            "batch_id": b.batch_id,
            "date": str(b.batch_date) if b.batch_date else None,
            "status": b.batch_status,
            "vehicle": b.assigned_vehicle,
            "vehicle_plate": frappe.db.get_value("Vehicle", b.assigned_vehicle, "license_plate") if b.assigned_vehicle else None,
            "dispatched_at": str(b.dispatch_time) if b.dispatch_time else None,
            "completed_at": str(b.completion_time) if b.completion_time else None,
            "total_stops": len(stops),
            "delivered": delivered,
            "failed": failed,
            "remaining": sum(1 for s in stops if s.status not in lc.TERMINAL_STATUSES),
            "cod_total": sum(flt(s.cod_expected) for s in stops if s.status not in lc.TERMINAL_STATUSES),
            "currency": _currency(b.company) if b.company else (stops[0]["currency"] if stops else _currency(None)),
            "stops": stops,
        })
    return {"success_key": 1, "ok": True, "data": out}


def _add_job_details(jobs):
    """Attach items, address_display and customer_phone to each job dict."""
    if not jobs:
        return
    items_by_job = {}
    for row in frappe.get_all(
        "Delivery Job Item",
        filters={"parent": ["in", [j.name for j in jobs]], "parenttype": "Delivery Job"},
        fields=["name", "parent", "item_code", "item_name", "qty", "uom", "rate", "amount",
                "delivered_qty", "undelivered_qty"],
        order_by="idx asc",
    ):
        items_by_job.setdefault(row.pop("parent"), []).append(row)

    for job in jobs:
        job["items"] = items_by_job.get(job.name, [])
        # The address copied from the Delivery Note wins; else build it from the Address.
        job["address_display"] = job.get("address_display") or _address_text(job.customer_address)
        job["customer_phone"] = _customer_phone(job)
        job.pop("customer_contact", None)


def _address_text(address_name):
    if not address_name or not frappe.db.exists("Address", address_name):
        return ""
    from frappe.contacts.doctype.address.address import get_address_display

    # Riders have no read permission on Address. Passing a dict renders it
    # without a permission check; the caller has already confirmed the job
    # (and so this address) belongs to the rider.
    html = get_address_display(frappe.get_cached_doc("Address", address_name).as_dict()) or ""
    lines = [
        frappe.utils.strip_html(line).strip()
        for line in html.replace("<br/>", "<br>").replace("<br />", "<br>").split("<br>")
    ]
    return ", ".join(line for line in lines if line)


def _contact_phone(contact_name):
    if not contact_name or not frappe.db.exists("Contact", contact_name):
        return ""
    mobile, phone = frappe.db.get_value("Contact", contact_name, ["mobile_no", "phone"])
    return mobile or phone or ""


def _customer_phone(job):
    """Phone for the job: customer_contact, then the customer's primary
    contact, then the delivery address. Empty string if none."""
    # customer_contact is a Data field: it may hold a Contact name or a number.
    contact = (job.get("customer_contact") or "").strip()
    if contact:
        return _contact_phone(contact) or contact

    if job.customer:
        primary = frappe.db.get_value("Customer", job.customer, "customer_primary_contact")
        if not primary:
            from frappe.contacts.doctype.contact.contact import get_default_contact

            primary = get_default_contact("Customer", job.customer)
        phone = _contact_phone(primary)
        if phone:
            return phone

    if job.customer_address:
        return frappe.db.get_value("Address", job.customer_address, "phone") or ""
    return ""


@frappe.whitelist()
@jwt_required
def get_my_batches():
    rider = _require_rider()
    batches = frappe.get_all(
        "Delivery Batch",
        filters={"assigned_rider": rider, "batch_status": ["!=", lc.RUN_DRAFT]},
        fields=[
            "name", "batch_id", "batch_date", "batch_status",
            "total_jobs", "completed_jobs", "pending_jobs", "failed_jobs",
            "dispatch_time", "completion_time",
        ],
        order_by="batch_date desc",
        limit_page_length=50,
    )
    return {"success_key": 1, "data": batches}


@frappe.whitelist()
@jwt_required
def get_batch_detail(batch):
    rider = _require_rider()
    batch_doc = frappe.get_doc("Delivery Batch", batch)
    if batch_doc.assigned_rider != rider or batch_doc.batch_status == lc.RUN_DRAFT:
        frappe.throw(_("Not authorized for this batch"), frappe.PermissionError)
    jobs = [
        {
            "delivery_job": r.delivery_job,
            "stop_sequence": r.stop_sequence,
            "status": frappe.db.get_value("Delivery Job", r.delivery_job, "status"),
            "customer": frappe.db.get_value("Delivery Job", r.delivery_job, "customer"),
        }
        for r in batch_doc.jobs
    ]
    return {"success_key": 1, "data": {"batch": batch_doc.as_dict(), "jobs": jobs}}


@frappe.whitelist()
@jwt_required
def get_my_performance():
    rider = _require_rider()
    from ledgerctrl.ledgerctrl.api.analytics_api import rider_performance

    return rider_performance(rider_name=rider)
