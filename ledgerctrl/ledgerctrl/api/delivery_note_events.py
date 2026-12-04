import frappe
from ledgerctrl.ledgerctrl.api.decorators import jwt_required

# Delivery codes no longer live on the Delivery Note. They are generated per
# Delivery Job when the rider arrives (rider_api.request_delivery_otp) and
# checked in delivery_ops_api.submit_proof_of_delivery. The legacy Delivery
# Note OTP fields are hidden and unused (see install.py, BACKLOG.md).


@frappe.whitelist()
@jwt_required
def close_delivery_note_with_otp(delivery_note_name=None, otp_input=None):
    """Retired. Always answers 409 "deprecated"."""
    frappe.local.response.http_status_code = 409
    return {
        "ok": False,
        "error": "deprecated",
        "message": "Delivery codes are now sent per delivery. Use rider_api.request_delivery_otp "
                   "and delivery_ops_api.submit_proof_of_delivery.",
    }
