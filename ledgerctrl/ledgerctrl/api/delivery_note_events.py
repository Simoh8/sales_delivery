import frappe
import random
from frappe import _
from frappe.exceptions import ValidationError
from ledgerctrl.ledgerctrl.api.decorators import jwt_required


def _otp_fields_available():
    """The OTP custom fields are created on install/migrate; guard so a
    missing field can't break Delivery Note submission."""
    meta = frappe.get_meta("Delivery Note")
    return bool(
        meta.get_field("custom_otp_code")
        and meta.get_field("custom_user_otp")
        and meta.get_field("custom_otp_verified")
    )


def generate_otp(doc, method):
    """
    Generate and assign a 6-digit OTP to the Delivery Note upon first submission.
    This OTP is stored in custom_otp_code.
    """
    if not _otp_fields_available():
        return
    if doc.custom_otp_code:
        return  # OTP already exists; don't regenerate

    otp = _create_otp()
    doc.custom_otp_code = otp

    # OPTIONAL: send OTP via email/SMS (implement based on your needs)
    # _send_otp(doc.customer, otp)

    frappe.msgprint(_("OTP generated for Delivery Note: {0}").format(otp))


def _create_otp(length=6):
    return str(random.randint(10**(length - 1), (10**length) - 1))


# Optional (stub): sending OTP via email or SMS
def _send_otp(customer_name, otp):
    """Stub for integrating OTP delivery via SMS or email."""
    # Example: frappe.sendmail(...)
    # Or integrate Twilio/other providers
    pass



@frappe.whitelist()
@jwt_required
def close_delivery_note_with_otp(delivery_note_name: str, otp_input: str):
    """Verify a delivery OTP for the rider's own job. Kept under its old name.

    It no longer closes or changes the Delivery Note (SCOPE.md: delivery
    execution never changes a submitted Delivery Note). On a match it
    records an "OTP Verification" Delivery Event on the job.
    """
    from ledgerctrl.ledgerctrl import lifecycle as lc
    from ledgerctrl.ledgerctrl.api.rider_api import _require_rider

    if not delivery_note_name or not otp_input:
        raise ValidationError(_("Both delivery note and OTP are required"))

    rider = _require_rider()
    employee = frappe.db.get_value("Rider Profile", rider, "employee")
    job = frappe.db.get_value(
        "Delivery Job",
        {"delivery_note": delivery_note_name, "rider_profile": rider},
        "name",
    ) or (employee and frappe.db.get_value(
        "Delivery Job", {"delivery_note": delivery_note_name, "driver": employee}, "name"
    ))
    if not job:
        frappe.throw(_("Not authorized for this delivery"), frappe.PermissionError)

    stored = (
        frappe.db.get_value("Delivery Note", delivery_note_name, "custom_otp_code")
        if _otp_fields_available() else None
    )
    if not stored:
        raise ValidationError(_("No OTP has been generated for this Delivery Note"))
    if str(otp_input).strip() != str(stored):
        raise ValidationError(_("Incorrect OTP"))

    frappe.get_doc({
        "doctype": "Delivery Event",
        "delivery_job": job,
        "event_type": "OTP Verification",
        "timestamp": frappe.utils.now_datetime(),
        "created_by": frappe.session.user,
        "actor_role": lc.RIDER,
        "notes": f"OTP verified for {delivery_note_name}",
        "created_via": "Mobile App",
    }).insert(ignore_permissions=True)
    return {"ok": True, "verified": True, "delivery_job": job, "delivery_note": delivery_note_name}
