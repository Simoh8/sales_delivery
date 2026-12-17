"""Convert Delivery Job and Delivery Batch statuses to the retail lifecycle.

post_model_sync: the new Select options are already in place. Each UPDATE
only touches rows still holding an old value, so running it again does
nothing. Past Delivery Event old/new status text is left as it was (audit).
"""

import frappe

JOB_STATUS_MAP = {
    "Pending": "Pending Dispatch",
    "Dispatched": "Assigned",
    "En Route": "Out for Delivery",
    "In Progress": "Arrived",
    "Completed": "Delivered",
    # Accepted, Arrived, Failed and Cancelled keep their names.
}

RUN_STATUS_MAP = {
    "Ready": "Draft",
    "Dispatched": "Assigned",
    # Draft, In Progress, Completed and Cancelled keep their names.
}


def execute():
    for old, new in JOB_STATUS_MAP.items():
        frappe.db.sql("UPDATE `tabDelivery Job` SET status = %s WHERE status = %s", (new, old))
    for old, new in RUN_STATUS_MAP.items():
        frappe.db.sql(
            "UPDATE `tabDelivery Batch` SET batch_status = %s WHERE batch_status = %s", (new, old)
        )
