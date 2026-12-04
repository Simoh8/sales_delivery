import frappe
from frappe.model.document import Document
from frappe.utils import now_datetime, nowdate
from frappe import _

from ledgerctrl.ledgerctrl import lifecycle as lc

# Kept for older imports; the lifecycle module is the source of truth.
ACTIVE_JOB_STATUSES = lc.ACTIVE_STATUSES


class DeliveryBatch(Document):
    """A Delivery Run: Draft -> Assigned -> In Progress -> Completed (or Cancelled)."""

    def autoname(self):
        if not self.batch_id:
            self.batch_id = "DB-{0}-{1:04d}".format(
                nowdate().replace("-", ""), frappe.db.count("Delivery Batch") + 1
            )

    def validate(self):
        self.validate_jobs()
        self.compute_stats()

    def validate_jobs(self):
        if not self.jobs:
            frappe.throw(_("A delivery batch must contain at least one delivery job"))
        for row in self.jobs:
            job = frappe.db.get_value(
                "Delivery Job",
                row.delivery_job,
                ["status", "delivery_batch"],
                as_dict=True,
            )
            if not job:
                frappe.throw(_("Delivery Job {0} not found").format(row.delivery_job))
            if job.status in lc.TERMINAL_STATUSES and self.batch_status == lc.RUN_DRAFT:
                frappe.throw(
                    _("Cannot add {0} job {1} to a batch").format(job.status, row.delivery_job)
                )
            if job.delivery_batch and job.delivery_batch != self.name:
                frappe.throw(
                    _("Delivery Job {0} is already in batch {1}").format(
                        row.delivery_job, job.delivery_batch
                    )
                )
            # Check other active batches containing this job
            other = frappe.db.exists(
                "Delivery Batch Item",
                {"delivery_job": row.delivery_job, "parent": ["!=", self.name or ""]},
            )
            if other:
                parent = frappe.db.get_value("Delivery Batch Item", other, "parent")
                parent_status = frappe.db.get_value(
                    "Delivery Batch", parent, "batch_status"
                )
                if parent_status not in [lc.RUN_COMPLETED, lc.RUN_CANCELLED]:
                    frappe.throw(
                        _("Delivery Job {0} is already in active batch {1}").format(
                            row.delivery_job, parent
                        )
                    )

    def compute_stats(self):
        statuses = frappe.db.get_all(
            "Delivery Job",
            filters={"name": ["in", [r.delivery_job for r in self.jobs]]},
            fields=["status", "estimated_distance"],
        )
        completed = sum(1 for s in statuses if s.status in lc.DELIVERED_STATUSES)
        failed = sum(1 for s in statuses if s.status in (lc.FAILED, lc.RETURNED))
        cancelled = sum(1 for s in statuses if s.status == lc.CANCELLED)
        self.total_jobs = len(statuses)
        self.completed_jobs = completed
        self.failed_jobs = failed
        self.pending_jobs = len(statuses) - completed - failed - cancelled
        self.total_estimated_distance = sum(float(s.estimated_distance or 0) for s in statuses)

        if self.batch_status == lc.RUN_COMPLETED and not self.completion_time:
            self.completion_time = now_datetime()
        if self.batch_status == lc.RUN_ASSIGNED and not self.dispatch_time:
            self.dispatch_time = now_datetime()

    def on_update(self):
        # Reflect batch assignment onto member jobs (a cancelled run releases them)
        if self.batch_status == lc.RUN_CANCELLED:
            return
        for row in self.jobs:
            frappe.db.set_value(
                "Delivery Job",
                row.delivery_job,
                {
                    "delivery_batch": self.name,
                    "delivery_zone": self.delivery_zone or frappe.db.get_value(
                        "Delivery Job", row.delivery_job, "delivery_zone"
                    ),
                },
                update_modified=False,
            )

    @staticmethod
    def refresh_batch_stats(batch_name):
        """Recompute counters and roll the run's status up from its jobs.

        In Progress once any job has left the store; Completed once every job
        is terminal (Failed isn't: the goods still have to come back).
        """
        batch = frappe.get_doc("Delivery Batch", batch_name)
        batch.compute_stats()
        if batch.batch_status in (lc.RUN_ASSIGNED, lc.RUN_IN_PROGRESS):
            statuses = frappe.get_all(
                "Delivery Job",
                filters={"name": ["in", [r.delivery_job for r in batch.jobs]]},
                pluck="status",
            )
            if statuses and all(s in lc.TERMINAL_STATUSES for s in statuses):
                batch.batch_status = lc.RUN_COMPLETED
                batch.completion_time = batch.completion_time or now_datetime()
            elif any(s in lc.STARTED_STATUSES for s in statuses):
                batch.batch_status = lc.RUN_IN_PROGRESS
        batch.db_update()
        return True

    def dispatch(self, actor_role=None):
        """Assign every Pending Dispatch job in the run to the run's rider."""
        actor_role = actor_role or lc.require_staff_actor_role()
        if self.batch_status != lc.RUN_DRAFT:
            frappe.throw(
                _("Only a Draft run can be dispatched (this run is {0})").format(self.batch_status),
                lc.InvalidTransitionError,
            )
        if not self.assigned_rider:
            frappe.throw(_("Assign a rider before dispatching"))
        if not self.jobs:
            frappe.throw(_("Batch has no jobs"))
        for row in self.jobs:
            job = frappe.get_doc("Delivery Job", row.delivery_job)
            if job.status == lc.PENDING_DISPATCH:
                job.transition(
                    lc.ASSIGNED,
                    actor_role=actor_role,
                    rider_profile=self.assigned_rider,
                    vehicle=self.assigned_vehicle,
                    assigned_via="Batch",
                    notes=f"Dispatched via run {self.name}",
                )
        self.reload()
        self.batch_status = lc.RUN_ASSIGNED
        self.dispatch_time = now_datetime()
        self.save(ignore_permissions=True)

    def cancel_run(self, reason, actor_role=None):
        """Cancel before the run starts; its assigned jobs go back to Pending Dispatch."""
        actor_role = actor_role or lc.require_staff_actor_role()
        if self.batch_status not in (lc.RUN_DRAFT, lc.RUN_ASSIGNED):
            frappe.throw(
                _("A run can only be cancelled before it starts (this run is {0})").format(self.batch_status),
                lc.InvalidTransitionError,
            )
        if not (reason or "").strip():
            frappe.throw(_("A reason is required to cancel a run"))
        for row in self.jobs:
            job = frappe.get_doc("Delivery Job", row.delivery_job)
            if job.status in (lc.ASSIGNED, lc.ACCEPTED):
                job.transition(
                    lc.PENDING_DISPATCH,
                    actor_role=actor_role,
                    reason=f"Run {self.name} cancelled: {reason}",
                )
            if frappe.db.get_value("Delivery Job", row.delivery_job, "status") not in lc.TERMINAL_STATUSES:
                # Free the job so it can join another run.
                frappe.db.set_value("Delivery Job", row.delivery_job, "delivery_batch", None,
                                    update_modified=False)
        self.reload()
        self.batch_status = lc.RUN_CANCELLED
        self.notes = ((self.notes or "") + f"\nCancelled: {reason}").strip()
        self.save(ignore_permissions=True)
