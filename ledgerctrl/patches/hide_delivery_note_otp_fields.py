import frappe


def execute():
    """Delivery codes moved to the Delivery Job (Delivery OTP).

    Hides the legacy Delivery Note OTP fields and clears the plain-text codes
    stored in them. Does not touch Delivery Settings > require_otp.
    Writes the columns directly so the Delivery Notes' modified time and
    status are unchanged.
    """
    from ledgerctrl.install import hide_delivery_note_otp_fields

    hide_delivery_note_otp_fields()
    columns = set(frappe.db.get_table_columns("Delivery Note"))
    clear = [c for c in ("custom_otp_code", "custom_user_otp") if c in columns]
    if clear:
        frappe.db.sql(
            "UPDATE `tabDelivery Note` SET {0}".format(", ".join(f"`{c}` = NULL" for c in clear))
        )
