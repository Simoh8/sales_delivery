import frappe
from frappe.model.document import Document
from frappe.utils import getdate, now_datetime, nowdate
from frappe import _

from ledgerctrl.ledgerctrl import lifecycle as lc
from ledgerctrl.ledgerctrl import runs

# Kept for older imports; the lifecycle module is the source of truth.
ACTIVE_JOB_STATUSES = lc.ACTIVE_STATUSES


class DeliveryBatch(Document):
    """A Delivery Run: Draft -> Assigned -> In Progress -> Completed (or Cancelled).

    Draft: rider, vehicle, stops and their order can change; its jobs stay
    Pending Dispatch but are reserved (Delivery Job.delivery_batch is set).
    Dispatch assigns every stop at once. After that, stops are added or
    removed only through add_jobs / remove_job, and jobs that go back to
    Pending Dispatch leave the run (release_job). The order of the rows is
    the stop order (stop_sequence = row number).
    """

    def autoname(self):
        if not self.batch_id:
            day = nowdate().replace("-", "")
            n = frappe.db.count("Delivery Batch") + 1
            while frappe.db.exists("Delivery Batch", "DB-{0}-{1:04d}".format(day, n)):
                n += 1
            self.batch_id = "DB-{0}-{1:04d}".format(day, n)

    def validate(self):
        self.guard_dispatched_changes()
        self.validate_jobs()
        self.check_companies()
        if self.assigned_rider:
            self.assigned_employee = frappe.db.get_value("Rider Profile", self.assigned_rider, "employee")
        for i, row in enumerate(self.jobs, start=1):
            row.stop_sequence = i
        self.compute_stats()

    def check_companies(self):
        """The rider and vehicle belong to the run's company (the stops are
        checked in validate_jobs)."""
        from ledgerctrl.ledgerctrl import companies

        run = _("run {0}").format(self.name) if not self.is_new() else _("this run")
        if self.assigned_rider:
            companies.check_same_company(_("Rider {0}").format(self.assigned_rider),
                                         frappe.db.get_value("Rider Profile", self.assigned_rider, "company"),
                                         self.company, run)
        if self.assigned_vehicle:
            companies.check_same_company(_("Vehicle {0}").format(self.assigned_vehicle),
                                         frappe.db.get_value("Vehicle", self.assigned_vehicle, "company"),
                                         self.company, run)

    def guard_dispatched_changes(self):
        """Status, and the stops, rider and vehicle of a dispatched run,
        change only through the run actions (dispatch, add_jobs, remove_job,
        cancel_run)."""
        if self.flags.run_api:
            return
        if self.is_new():
            if self.batch_status != lc.RUN_DRAFT:
                frappe.throw(_("A new run starts as {0}").format(lc.RUN_DRAFT), lc.InvalidTransitionError)
            return
        before = self.get_doc_before_save()
        if not before:
            return
        if before.batch_status != self.batch_status:
            frappe.throw(_("Use Dispatch or Cancel to change a run's status"), lc.InvalidTransitionError)
        if before.batch_status != lc.RUN_DRAFT:
            changed = (
                {r.delivery_job for r in before.jobs} != {r.delivery_job for r in self.jobs}
                or before.assigned_rider != self.assigned_rider
                or before.assigned_vehicle != self.assigned_vehicle
            )
            if changed:
                frappe.throw(
                    _("This run is {0}: add or remove stops with the run actions in the Command Center")
                    .format(before.batch_status),
                    lc.InvalidTransitionError,
                )

    def validate_jobs(self):
        if not self.jobs:
            frappe.throw(_("A run needs at least one stop"))
        before = self.get_doc_before_save() if not self.is_new() else None
        existing = {r.delivery_job for r in before.jobs} if before else set()
        seen = set()
        for row in self.jobs:
            if row.delivery_job in seen:
                frappe.throw(_("Delivery Job {0} is in the run twice").format(row.delivery_job))
            seen.add(row.delivery_job)
            job = frappe.db.get_value(
                "Delivery Job", row.delivery_job,
                ["status", "delivery_batch", "rider_profile", "company"], as_dict=True,
            )
            if not job:
                frappe.throw(_("Delivery Job {0} not found").format(row.delivery_job))
            other = self._other_open_run(row.delivery_job, job.delivery_batch)
            if other:
                frappe.throw(_("Delivery Job {0} is already in run {1}").format(row.delivery_job, other))
            if row.delivery_job in existing:
                continue
            # A new stop: waiting for dispatch, no rider yet.
            if job.status != lc.PENDING_DISPATCH or job.rider_profile:
                frappe.throw(
                    _("Only {0} deliveries without a rider can be added to a run ({1} is {2})")
                    .format(lc.PENDING_DISPATCH, row.delivery_job,
                            job.status if job.status != lc.PENDING_DISPATCH else _("assigned")),
                    lc.InvalidTransitionError,
                )
            if self.company and job.company and job.company != self.company:
                frappe.throw(_("Delivery Job {0} belongs to {1}, not {2}").format(
                    row.delivery_job, job.company, self.company))

    def _other_open_run(self, job, delivery_batch):
        """Another Draft / Assigned / In Progress run holding the job."""
        if delivery_batch and delivery_batch != self.name and frappe.db.get_value(
                "Delivery Batch", delivery_batch, "batch_status") in runs.OPEN_RUN_STATUSES:
            return delivery_batch
        row = frappe.db.sql(
            """SELECT b.name FROM `tabDelivery Batch Item` i JOIN `tabDelivery Batch` b ON b.name = i.parent
               WHERE i.parenttype = 'Delivery Batch' AND i.delivery_job = %s AND b.name != %s
                 AND b.batch_status IN %s LIMIT 1""",
            (job, self.name or "", tuple(runs.OPEN_RUN_STATUSES)),
        )
        return row[0][0] if row else None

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
        # The run's jobs point at it; stops taken out of the run are released.
        if self.batch_status == lc.RUN_CANCELLED:
            return
        current = {r.delivery_job for r in self.jobs}
        for job in current:
            frappe.db.set_value(
                "Delivery Job", job,
                {
                    "delivery_batch": self.name,
                    "delivery_zone": self.delivery_zone or frappe.db.get_value("Delivery Job", job, "delivery_zone"),
                },
                update_modified=False,
            )
        before = self.get_doc_before_save()
        for job in ({r.delivery_job for r in before.jobs} - current) if before else ():
            if frappe.db.get_value("Delivery Job", job, "delivery_batch") == self.name:
                frappe.db.set_value("Delivery Job", job, "delivery_batch", None, update_modified=False)

    # --- roll-up and release -------------------------------------------------

    @staticmethod
    def refresh_batch_stats(batch_name):
        """Recompute counters and roll the run's status up from its jobs.

        In Progress once any job has left the store; Completed once every job
        is terminal (Failed isn't: the goods still have to come back). A
        completed run frees its vehicle.
        """
        batch = frappe.get_doc("Delivery Batch", batch_name)
        was = batch.batch_status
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
        if batch.batch_status == lc.RUN_COMPLETED and was != lc.RUN_COMPLETED:
            runs.set_vehicle_status(batch.assigned_vehicle, runs.VEHICLE_AVAILABLE, only_if=runs.VEHICLE_ASSIGNED)
        return True

    @staticmethod
    def after_job_transition(job, old_status, new_status):
        """Called by DeliveryJob.transition for a job in a run.

        A job that goes back to Pending Dispatch (rider rejects, dispatcher
        unassigns or re-dispatches) leaves a dispatched run; a job cancelled
        while its run is still a Draft leaves the Draft. Otherwise the run's
        counters and status are refreshed.
        """
        run = job.delivery_batch
        status = frappe.db.get_value("Delivery Batch", run, "batch_status")
        if frappe.flags.get("ledgerctrl_run_cancelling") != run and (
            (new_status == lc.PENDING_DISPATCH and status in runs.ACTIVE_RUN_STATUSES)
            or (new_status == lc.CANCELLED and status == lc.RUN_DRAFT)
        ):
            DeliveryBatch.release_job(run, job.name, _("{0} left the run ({1} → {2})").format(
                job.name, old_status, new_status))
            job.delivery_batch = None
            return
        DeliveryBatch.refresh_batch_stats(run)

    @staticmethod
    def release_job(run, job, note):
        """Take a job out of the run: its stop row is removed, the remaining
        stops are renumbered and the job's delivery_batch is cleared. A
        dispatched run left with no stops is cancelled and frees its vehicle."""
        frappe.db.delete("Delivery Batch Item", {"parent": run, "parenttype": "Delivery Batch", "delivery_job": job})
        if frappe.db.get_value("Delivery Job", job, "delivery_batch") == run:
            frappe.db.set_value("Delivery Job", job, "delivery_batch", None, update_modified=False)
        remaining = frappe.get_all("Delivery Batch Item", filters={"parent": run, "parenttype": "Delivery Batch"},
                                   pluck="name", order_by="idx asc")
        for i, name in enumerate(remaining, start=1):
            frappe.db.set_value("Delivery Batch Item", name, {"idx": i, "stop_sequence": i}, update_modified=False)
        status, notes, vehicle = frappe.db.get_value("Delivery Batch", run, ["batch_status", "notes", "assigned_vehicle"])
        notes = ((notes or "") + "\n" + note).strip()
        if not remaining and status in runs.ACTIVE_RUN_STATUSES:
            frappe.db.set_value("Delivery Batch", run, {
                "batch_status": lc.RUN_CANCELLED, "total_jobs": 0, "pending_jobs": 0,
                "notes": notes + "\n" + _("Cancelled: no stops left"),
            })
            runs.set_vehicle_status(vehicle, runs.VEHICLE_AVAILABLE, only_if=runs.VEHICLE_ASSIGNED)
            return
        frappe.db.set_value("Delivery Batch", run, "notes", notes, update_modified=False)
        if remaining:
            DeliveryBatch.refresh_batch_stats(run)

    # --- actions ----------------------------------------------------------------

    def _lock_run(self):
        frappe.db.sql("SELECT name FROM `tabDelivery Batch` WHERE name = %s FOR UPDATE", self.name)
        self.reload()

    def _stops(self):
        return [r.delivery_job for r in self.jobs]

    def _check_jobs_ready(self, jobs, in_this_run):
        """Every job is Pending Dispatch with no rider and (in_this_run) is
        reserved for this run, or (not in_this_run) isn't in another open run."""
        found = {r.name: r for r in frappe.get_all(
            "Delivery Job", filters={"name": ["in", jobs]},
            fields=["name", "status", "rider_profile", "delivery_batch"])}
        bad = []
        for name in jobs:
            r = found.get(name)
            other = r and not in_this_run and self._other_open_run(name, r.delivery_batch)
            if not r:
                bad.append(_("{0} (not found)").format(name))
            elif r.status != lc.PENDING_DISPATCH:
                bad.append(f"{name} ({r.status})")
            elif r.rider_profile:
                bad.append(_("{0} (already has a rider)").format(name))
            elif in_this_run and r.delivery_batch != self.name:
                bad.append(_("{0} (not reserved for this run)").format(name))
            elif other:
                bad.append(_("{0} (in run {1})").format(name, other))
        if bad:
            frappe.throw(
                _("Only {0} deliveries without a rider can go on the run: {1}").format(
                    lc.PENDING_DISPATCH, ", ".join(bad)),
                lc.InvalidTransitionError,
            )

    def _check_crew(self):
        if not self.assigned_rider:
            frappe.throw(_("Choose a rider before dispatching"))
        if not self.assigned_vehicle:
            frappe.throw(_("Choose a vehicle before dispatching"))
        # Licence, insurance and inspection must be valid on the run's date too.
        on = max(getdate(nowdate()), getdate(self.batch_date or nowdate()))
        runs.check_rider(self.assigned_rider, on=on)
        runs.check_vehicle(self.assigned_vehicle, rider=self.assigned_rider, exclude_run=self.name, for_run=True, on=on)

    def _assign_stops(self, jobs, actor_role, note):
        for name in jobs:
            job = frappe.get_doc("Delivery Job", name)
            job.transition(
                lc.ASSIGNED, actor_role=actor_role, rider_profile=self.assigned_rider,
                vehicle=self.assigned_vehicle, assigned_via="Batch", notes=note,
            )

    def dispatch(self, actor_role=None, confirm=False):
        """Assign every stop to the run's rider and vehicle, all or nothing.

        Checks the rider (active, not off duty / on break), the vehicle (set,
        not in Maintenance or Inactive, not on another active run), the
        capacity, and that every stop is still Pending Dispatch. Warnings (no
        address, unknown weight, no capacity set) need confirm=True; without
        it nothing changes and {needs_confirmation, warnings} is returned.
        """
        actor_role = actor_role or lc.require_staff_actor_role()
        self._lock_run()
        if self.batch_status != lc.RUN_DRAFT:
            frappe.throw(
                _("Only a Draft run can be dispatched (this run is {0})").format(self.batch_status),
                lc.InvalidTransitionError,
            )
        if not self.jobs:
            frappe.throw(_("The run has no stops"))
        self._check_crew()
        jobs = self._stops()
        self._check_jobs_ready(jobs, in_this_run=True)
        summary = runs.run_summary(jobs, self.assigned_vehicle)
        runs.check_capacity(summary)
        if summary["warnings"] and not confirm:
            return {"needs_confirmation": True, "warnings": summary["warnings"], "summary": summary}

        savepoint = "run_dispatch"
        frappe.db.savepoint(savepoint)
        try:
            self._assign_stops(jobs, actor_role, f"Dispatched via run {self.name}")
            self.reload()
            self.batch_status = lc.RUN_ASSIGNED
            self.dispatch_time = now_datetime()
            self.flags.run_api = True
            self.save(ignore_permissions=True)
            runs.set_vehicle_status(self.assigned_vehicle, runs.VEHICLE_ASSIGNED)
        except Exception:
            frappe.db.rollback(save_point=savepoint)
            raise
        return {"dispatched": True, "warnings": summary["warnings"], "summary": summary}

    def add_jobs(self, jobs, actor_role=None, confirm=False):
        """Add Pending Dispatch jobs as the last stops.

        Draft: they're reserved for the run. Assigned / In Progress: they're
        assigned straight away, after the same checks as dispatch (rider,
        vehicle, capacity with the open stops plus the new ones, warnings for
        the new stops). If anything fails, nothing is added.
        """
        actor_role = actor_role or lc.require_staff_actor_role()
        self._lock_run()
        jobs = list(dict.fromkeys(j for j in (jobs or []) if j))
        if not jobs:
            frappe.throw(_("Choose deliveries to add"))
        if self.batch_status not in runs.OPEN_RUN_STATUSES:
            frappe.throw(_("Stops can't be added to a {0} run").format(self.batch_status), lc.InvalidTransitionError)
        already = [j for j in jobs if j in self._stops()]
        if already:
            frappe.throw(_("Already in this run: {0}").format(", ".join(already)))
        self._check_jobs_ready(jobs, in_this_run=False)

        if self.batch_status == lc.RUN_DRAFT:
            for name in jobs:
                self.append("jobs", {"delivery_job": name})
            self.save(ignore_permissions=True)
            return {"added": jobs, "warnings": [], "summary": runs.run_summary(self._stops(), self.assigned_vehicle)}

        self._check_crew()
        statuses = dict(frappe.get_all("Delivery Job", filters={"name": ["in", self._stops()]},
                                       fields=["name", "status"], as_list=True))
        open_stops = [j for j in self._stops() if statuses.get(j) not in lc.TERMINAL_STATUSES]
        summary = runs.run_summary(open_stops + jobs, self.assigned_vehicle, warn_jobs=jobs)
        runs.check_capacity(summary)
        if summary["warnings"] and not confirm:
            return {"needs_confirmation": True, "warnings": summary["warnings"], "summary": summary}

        savepoint = "run_add_jobs"
        frappe.db.savepoint(savepoint)
        try:
            for name in jobs:
                self.append("jobs", {"delivery_job": name})
            self.flags.run_api = True
            self.save(ignore_permissions=True)
            self._assign_stops(jobs, actor_role, f"Added to run {self.name}")
        except Exception:
            frappe.db.rollback(save_point=savepoint)
            raise
        return {"added": jobs, "warnings": summary["warnings"], "summary": summary}

    def remove_job(self, job, reason=None, actor_role=None):
        """Take a stop out of the run.

        Draft: the job is simply released. Assigned / In Progress: only a job
        that is still Assigned or Accepted; it goes back to Pending Dispatch
        (and so leaves the run). The run's only stop can't be removed: cancel
        the run instead.
        """
        actor_role = actor_role or lc.require_staff_actor_role()
        self._lock_run()
        if job not in self._stops():
            frappe.throw(_("{0} isn't in run {1}").format(job, self.name))
        if len(self.jobs) == 1:
            frappe.throw(_("This is the run's only stop; cancel the run instead"))
        if self.batch_status == lc.RUN_DRAFT:
            self.jobs = [r for r in self.jobs if r.delivery_job != job]
            self.save(ignore_permissions=True)
            return {"removed": job}
        if self.batch_status not in runs.ACTIVE_RUN_STATUSES:
            frappe.throw(_("Stops can't be removed from a {0} run").format(self.batch_status),
                         lc.InvalidTransitionError)
        doc = frappe.get_doc("Delivery Job", job)
        if doc.status not in (lc.ASSIGNED, lc.ACCEPTED):
            frappe.throw(
                _("Only {0} or {1} stops can be removed ({2} is {3})").format(lc.ASSIGNED, lc.ACCEPTED, job, doc.status),
                lc.InvalidTransitionError,
            )
        doc.transition(lc.PENDING_DISPATCH, actor_role=actor_role,
                       reason=(reason or "").strip() or f"Removed from run {self.name}")
        return {"removed": job}

    def cancel_run(self, reason, actor_role=None):
        """Cancel before the run starts; its assigned jobs go back to Pending
        Dispatch and leave the run, and the vehicle is freed."""
        actor_role = actor_role or lc.require_staff_actor_role()
        if self.batch_status not in (lc.RUN_DRAFT, lc.RUN_ASSIGNED):
            frappe.throw(
                _("A run can only be cancelled before it starts (this run is {0})").format(self.batch_status),
                lc.InvalidTransitionError,
            )
        if not (reason or "").strip():
            frappe.throw(_("A reason is required to cancel a run"))
        previous = frappe.flags.get("ledgerctrl_run_cancelling")
        frappe.flags.ledgerctrl_run_cancelling = self.name
        try:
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
        finally:
            frappe.flags.ledgerctrl_run_cancelling = previous
        self.reload()
        self.batch_status = lc.RUN_CANCELLED
        self.notes = ((self.notes or "") + f"\nCancelled: {reason}").strip()
        self.flags.run_api = True
        self.save(ignore_permissions=True)
        runs.set_vehicle_status(self.assigned_vehicle, runs.VEHICLE_AVAILABLE, only_if=runs.VEHICLE_ASSIGNED)
