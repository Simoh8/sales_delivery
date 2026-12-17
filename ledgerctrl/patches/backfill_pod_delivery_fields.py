import frappe


def execute():
    """Feature J part 2 added Proof of Delivery.delivery_note (for the
    Delivery Note's Connections) and delivered quantities on Delivery Job
    Items. Fill them for records completed before that. Only fills empty
    values; never touches Delivery Notes.
    """
    frappe.db.sql(
        """UPDATE `tabProof of Delivery` pod
           JOIN `tabDelivery Job` job ON job.name = pod.delivery_job
           SET pod.delivery_note = job.delivery_note
           WHERE IFNULL(pod.delivery_note, '') = '' AND IFNULL(job.delivery_note, '') != ''"""
    )
    # Fully delivered jobs: everything was delivered.
    frappe.db.sql(
        """UPDATE `tabDelivery Job Item` item
           JOIN `tabDelivery Job` job ON job.name = item.parent AND item.parenttype = 'Delivery Job'
           SET item.delivered_qty = item.qty, item.undelivered_qty = 0
           WHERE job.status = 'Delivered'
             AND IFNULL(item.delivered_qty, 0) = 0 AND IFNULL(item.undelivered_qty, 0) = 0"""
    )
