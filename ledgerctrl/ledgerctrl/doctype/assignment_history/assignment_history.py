import frappe
from frappe.model.document import Document
from frappe.utils import now_datetime
from frappe import _


class AssignmentHistory(Document):
    def before_save(self):
        """Validate assignment history before saving."""
        self.validate_assignment_status()

    def validate_assignment_status(self):
        """Ensure status changes are valid."""
        if self.get_doc_before_save():
            old_status = self.get_doc_before_save().assignment_status
            new_status = self.assignment_status

            valid_transitions = {
                "Assigned": ["Accepted", "Rejected", "Unassigned"],
                "Accepted": ["Unassigned", "Completed"],
                "Rejected": ["Unassigned"],
                "Unassigned": [],
                "Completed": []
            }

            if new_status not in valid_transitions.get(old_status, []):
                frappe.throw(
                    _(f"Cannot transition from {old_status} to {new_status}"),
                    frappe.ValidationError
                )

            # Set timestamp based on status
            if new_status == "Accepted" and not self.accepted_at:
                self.accepted_at = now_datetime()
            elif new_status == "Rejected" and not self.rejected_at:
                self.rejected_at = now_datetime()
            elif new_status == "Unassigned" and not self.unassigned_at:
                self.unassigned_at = now_datetime()
