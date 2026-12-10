import frappe
from frappe.model.document import Document
from frappe import _


class ProofofDelivery(Document):
    def validate(self):
        self.check_idempotency()

    def check_idempotency(self):
        if self.idempotency_key and not self.is_new():
            existing = frappe.db.get_value(
                "Proof of Delivery",
                {"idempotency_key": self.idempotency_key, "name": ["!=", self.name]},
                "name",
            )
            if existing:
                frappe.throw(
                    _("Duplicate submission detected (idempotency key already used)"),
                    frappe.DuplicateEntryError,
                )

    # Photo and signature requirements are enforced in
    # delivery_ops_api.submit_proof_of_delivery (ledgerctrl.pod_evidence).

    def on_update(self):
        # Link the latest POD to the delivery job
        frappe.db.set_value(
            "Delivery Job",
            self.delivery_job,
            "proof_of_delivery",
            self.name,
            update_modified=False,
        )
