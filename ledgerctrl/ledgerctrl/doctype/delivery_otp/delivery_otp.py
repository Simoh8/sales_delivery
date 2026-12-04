"""Customer delivery confirmation codes (OTP) for Delivery Jobs.

One Delivery OTP record per code sent (or per dispatcher override). The code
itself is never stored: only an HMAC of it, keyed with the site's encryption
key, so a copy of the database alone can't be used to try all codes.
Nothing here touches the Delivery Note.
"""

import hashlib
import hmac
import secrets
from datetime import timedelta

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, get_datetime, now_datetime

from ledgerctrl.ledgerctrl import lifecycle as lc

OTP_LENGTH = 6
OTP_TTL_SECONDS = 600
RESEND_COOLDOWN_SECONDS = 60
MAX_SENDS = 5
MAX_ATTEMPTS = 5

SMS = "SMS"
DEV_CONSOLE = "Developer console"
OVERRIDE = "Override"

ACTIVE, VERIFIED, SUPERSEDED, EXPIRED, LOCKED = "Active", "Verified", "Superseded", "Expired", "Locked"

# Proof of Delivery verification_method values.
METHOD_OTP = "OTP"
METHOD_OVERRIDE = "Dispatcher override"
METHOD_NOT_REQUIRED = "Not required"

DEV_CACHE_KEY = "ledgerctrl:dev_delivery_otp:{0}"
STAFF_ROLES = {"Delivery Dispatcher", "Delivery Supervisor", "Delivery Manager", "System Manager"}


class DeliveryOTP(Document):
    pass


class DeliveryOtpError(frappe.ValidationError):
    """An OTP problem with its own HTTP status and error code.

    keep_changes: the endpoint must keep what was written before raising
    (a wrong attempt is counted even though the request fails).
    """

    def __init__(self, http_status, error, message, keep_changes=False, **extra):
        super().__init__(message)
        self.http_status_code = http_status
        self.error = error
        self.keep_changes = keep_changes
        self.extra = extra


# --- helpers ---------------------------------------------------------------


def otp_required():
    return bool(cint(frappe.db.get_single_value("Delivery Settings", "require_otp")))


def _hash(delivery_job, code):
    from frappe.utils.password import get_encryption_key

    key = get_encryption_key().encode()
    return hmac.new(key, f"{delivery_job}:{code}".encode(), hashlib.sha256).hexdigest()


def mask_phone(phone):
    """+254700000123 -> +2547****123. Never reveals more than 5 + 3 characters."""
    phone = (phone or "").strip().replace(" ", "")
    if len(phone) <= 6:
        return "****" + phone[-2:]
    return phone[:5] + "****" + phone[-3:]


def _sms_configured():
    return bool(frappe.get_hooks("send_sms")) or bool(
        frappe.db.get_single_value("SMS Settings", "sms_gateway_url")
    )


def _message(delivery_job, code):
    minutes = OTP_TTL_SECONDS // 60
    return (f"Your delivery code for {delivery_job} is {code}. Give it to the rider "
            f"only when you receive your goods. Valid {minutes} min.")


def _scrub_sms_log(delivery_job, code):
    """Frappe's SMS sender logs the message text; mask the code in it."""
    if not frappe.db.exists("DocType", "SMS Log"):
        return
    masked = _message(delivery_job, "*" * OTP_LENGTH)
    frappe.db.sql(
        "UPDATE `tabSMS Log` SET message = %s WHERE message LIKE %s",
        (masked, f"%{code}%"),
    )


def _send(delivery_job, phone, code):
    """Send the code; returns the channel used. Raises DeliveryOtpError."""
    if _sms_configured():
        from frappe.core.doctype.sms_settings import sms_settings

        try:
            # _send_sms skips the caller's SMS permission check (riders have none).
            sms_settings._send_sms([phone], _message(delivery_job, code), success_msg=False)
        except Exception as e:
            frappe.clear_messages()
            raise DeliveryOtpError(
                409, "sms_failed",
                _("The delivery code couldn't be sent by SMS. Try again or ask the dispatcher."),
            ) from e
        finally:
            _scrub_sms_log(delivery_job, code)
        frappe.clear_messages()
        return SMS
    if frappe.conf.developer_mode:
        # Development only: the bench console and a 10-minute cache entry
        # that dispatchers can see on the Delivery Job form. Never logged.
        print(f"[ledgerctrl] DEV delivery code for {delivery_job}: {code}")
        frappe.cache.set_value(
            DEV_CACHE_KEY.format(delivery_job),
            {"code": code, "expires_at": str(now_datetime() + timedelta(seconds=OTP_TTL_SECONDS))},
            expires_in_sec=OTP_TTL_SECONDS,
        )
        return DEV_CONSOLE
    raise DeliveryOtpError(
        409, "sms_unavailable",
        _("SMS isn't set up, so the delivery code can't be sent. Ask the dispatcher."),
    )


def _payload(rec, duplicate=False):
    sends = frappe.db.count("Delivery OTP", {"delivery_job": rec.delivery_job, "channel": ["!=", OVERRIDE]})
    resend_after = get_datetime(rec.sent_at) + timedelta(seconds=RESEND_COOLDOWN_SECONDS)
    return {
        "ok": True,
        "sent_to": rec.sent_to,
        "channel": "sms" if rec.channel == SMS else "developer_console",
        "expires_at": str(rec.expires_at),
        "resend_after": str(resend_after),
        "sends_left": max(MAX_SENDS - sends, 0),
        "duplicate": duplicate,
    }


def _event(delivery_job, event_type, notes, client_event_id=None):
    frappe.get_doc({
        "doctype": "Delivery Event",
        "delivery_job": delivery_job,
        "event_type": event_type,
        "timestamp": now_datetime(),
        "created_by": frappe.session.user,
        "actor_role": lc.RIDER if event_type == "OTP Sent" else lc.DISPATCHER,
        "notes": notes,
        "created_via": "Mobile App" if event_type == "OTP Sent" else "Manual",
    }).insert(ignore_permissions=True)


# --- request (rider) -------------------------------------------------------


def request_code(job, client_event_id):
    """Generate, send and record a code for an Arrived job (rider already checked)."""
    existing = frappe.db.get_value(
        "Delivery OTP", {"client_event_id": client_event_id},
        ["name", "delivery_job", "requested_by"], as_dict=True,
    )
    if existing:
        if existing.delivery_job != job.name or existing.requested_by != frappe.session.user:
            frappe.throw(
                _("client_event_id {0} was already used for a different action").format(client_event_id),
                lc.ClientEventConflict,
            )
        return _payload(frappe.get_doc("Delivery OTP", existing.name), duplicate=True)
    if lc.find_event(client_event_id):
        frappe.throw(
            _("client_event_id {0} was already used for a different action").format(client_event_id),
            lc.ClientEventConflict,
        )

    if job.status != lc.ARRIVED:
        frappe.throw(
            _("A delivery code can only be sent once the rider has arrived (this delivery is {0})")
            .format(job.status),
            lc.InvalidTransitionError,
        )

    from ledgerctrl.ledgerctrl.api.rider_api import _customer_phone

    phone = _customer_phone(job)
    if not phone:
        raise DeliveryOtpError(
            409, "no_customer_phone",
            _("The customer has no phone number, so no code can be sent. Ask the dispatcher."),
        )

    sent = frappe.get_all(
        "Delivery OTP",
        filters={"delivery_job": job.name, "channel": ["!=", OVERRIDE]},
        fields=["name", "sent_at"], order_by="sent_at desc",
    )
    if len(sent) >= MAX_SENDS:
        raise DeliveryOtpError(
            409, "otp_send_limit",
            _("The delivery code has been sent {0} times already. Ask the dispatcher.").format(MAX_SENDS),
        )
    now = now_datetime()
    if sent:
        resend_after = get_datetime(sent[0].sent_at) + timedelta(seconds=RESEND_COOLDOWN_SECONDS)
        if now < resend_after:
            raise DeliveryOtpError(
                409, "otp_cooldown",
                _("Wait {0} seconds before sending the code again.")
                .format(int((resend_after - now).total_seconds()) + 1),
                resend_after=str(resend_after),
            )

    code = f"{secrets.randbelow(10 ** OTP_LENGTH):0{OTP_LENGTH}d}"
    channel = _send(job.name, phone, code)

    frappe.db.set_value(
        "Delivery OTP", {"delivery_job": job.name, "status": ACTIVE}, "status", SUPERSEDED,
        update_modified=False,
    )
    rec = frappe.get_doc({
        "doctype": "Delivery OTP",
        "delivery_job": job.name,
        "status": ACTIVE,
        "channel": channel,
        "sent_to": mask_phone(phone),
        "sent_at": now,
        "expires_at": now + timedelta(seconds=OTP_TTL_SECONDS),
        "attempts": 0,
        "requested_by": frappe.session.user,
        "client_event_id": client_event_id,
        "job_arrived_at": job.arrived_at,
        "code_hash": _hash(job.name, code),
    }).insert(ignore_permissions=True)
    _event(job.name, "OTP Sent", f"Delivery code sent to {rec.sent_to} ({channel})")
    return _payload(rec)


# --- completion checks ---------------------------------------------------------


def active_override(job):
    """The dispatcher override for the job's current arrival, if any."""
    if job.status != lc.ARRIVED:
        return None
    rows = frappe.get_all(
        "Delivery OTP",
        filters={"delivery_job": job.name, "status": OVERRIDE},
        fields=["name", "override_by", "override_reason", "job_arrived_at"],
        order_by="creation desc", limit=1,
    )
    if rows and str(rows[0].job_arrived_at or "") == str(job.arrived_at or ""):
        return rows[0]
    return None


def job_otp_required(job):
    """Does completing this job need a code right now?"""
    return otp_required() and not active_override(job)


def check_for_completion(job, otp):
    """How this completion is verified. Returns (method, record name or None,
    override row or None). Raises DeliveryOtpError on a bad or missing code."""
    override = active_override(job)
    if override:
        return METHOD_OVERRIDE, override.name, override
    otp = (str(otp).strip() if otp is not None else "")
    if not otp:
        if otp_required():
            raise DeliveryOtpError(
                422, "otp_required",
                _("Enter the delivery code the customer received."),
            )
        return METHOD_NOT_REQUIRED, None, None

    latest = frappe.db.sql(
        """SELECT name, status, attempts, expires_at, code_hash FROM `tabDelivery OTP`
           WHERE delivery_job = %s AND channel != %s
           ORDER BY creation DESC LIMIT 1 FOR UPDATE""",
        (job.name, OVERRIDE), as_dict=True,
    )
    rec = latest[0] if latest else None
    if not rec or rec.status in (VERIFIED, SUPERSEDED):
        raise DeliveryOtpError(409, "otp_not_requested", _("Send a delivery code to the customer first."))
    if rec.status == LOCKED:
        raise DeliveryOtpError(409, "otp_locked", _("Too many wrong codes. Send a new code."))
    if rec.status == EXPIRED or now_datetime() > get_datetime(rec.expires_at):
        frappe.db.set_value("Delivery OTP", rec.name, "status", EXPIRED, update_modified=False)
        raise DeliveryOtpError(409, "otp_expired", _("The delivery code has expired. Send a new code."),
                               keep_changes=True)

    if hmac.compare_digest(rec.code_hash or "", _hash(job.name, otp)):
        return METHOD_OTP, rec.name, None

    attempts = cint(rec.attempts) + 1
    left = max(MAX_ATTEMPTS - attempts, 0)
    frappe.db.set_value(
        "Delivery OTP", rec.name,
        {"attempts": attempts, "status": LOCKED if left == 0 else ACTIVE},
        update_modified=False,
    )
    if left == 0:
        raise DeliveryOtpError(409, "otp_locked", _("Too many wrong codes. Send a new code."),
                               keep_changes=True, attempts_left=0)
    raise DeliveryOtpError(422, "otp_invalid", _("That code is wrong. {0} attempts left.").format(left),
                           keep_changes=True, attempts_left=left)


def mark_verified(record_name, pod_name):
    frappe.db.set_value(
        "Delivery OTP", record_name,
        {"status": VERIFIED, "verified_at": now_datetime(), "proof_of_delivery": pod_name},
        update_modified=False,
    )


# --- dispatcher ------------------------------------------------------------------


def grant_override(job, reason):
    if job.status != lc.ARRIVED:
        frappe.throw(
            _("Completion without a code can only be allowed once the rider has arrived (this delivery is {0})")
            .format(job.status),
            lc.InvalidTransitionError,
        )
    reason = (reason or "").strip()
    if not reason:
        frappe.throw(_("A reason is required"))
    rec = frappe.get_doc({
        "doctype": "Delivery OTP",
        "delivery_job": job.name,
        "status": OVERRIDE,
        "channel": OVERRIDE,
        "sent_at": now_datetime(),
        "requested_by": frappe.session.user,
        "override_by": frappe.session.user,
        "override_reason": reason,
        "job_arrived_at": job.arrived_at,
    }).insert(ignore_permissions=True)
    _event(job.name, "OTP Override",
           f"Completion without a code allowed by {frappe.session.user}: {reason}")
    return rec


def dev_code(delivery_job):
    """The code for the Delivery Job form, developer mode only."""
    if not frappe.conf.developer_mode:
        return None
    return frappe.cache.get_value(DEV_CACHE_KEY.format(delivery_job))


@frappe.whitelist()
def get_dev_delivery_otp(delivery_job):
    """Developer mode only: the latest code for a job, for dispatchers testing
    without SMS. Shown on the Delivery Job form."""
    if not set(frappe.get_roles()) & STAFF_ROLES:
        frappe.throw(_("Not permitted"), frappe.PermissionError)
    if not frappe.conf.developer_mode:
        frappe.throw(_("Only available in developer mode"), frappe.PermissionError)
    return dev_code(delivery_job)
