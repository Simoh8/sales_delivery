import frappe
from frappe.model.document import Document
from frappe.utils import now_datetime, get_datetime, getdate, get_time
from datetime import datetime, timedelta
from frappe import _

from ledgerctrl.ledgerctrl import lifecycle as lc

# Kept for older imports; the lifecycle module is the source of truth.
ACTIVE_STATUSES = lc.ACTIVE_STATUSES


class DeliveryJob(Document):
    def validate(self):
        if self.is_new():
            from ledgerctrl.ledgerctrl import companies

            companies.require_active(self.company, _("no new delivery jobs"))
        self.guard_status()

    def before_save(self):
        """Validate and set timestamps before saving."""
        if not self.company:
            self.company = self._resolve_company()
        self.check_idempotency()
        self.set_actual_duration()
        self.calculate_delay()
        self.calculate_revenue()
        self.update_sla_status()

    def guard_status(self):
        """Status changes only through transition()."""
        if self.flags.in_transition:
            return
        if self.is_new():
            if self.status and self.status != lc.PENDING_DISPATCH:
                frappe.throw(
                    _("New delivery jobs start as {0}").format(lc.PENDING_DISPATCH),
                    lc.InvalidTransitionError,
                )
            self.status = lc.PENDING_DISPATCH
            return
        before = self.get_doc_before_save()
        if before and before.status != self.status:
            frappe.throw(
                _("Delivery status can only change through the delivery lifecycle"),
                lc.InvalidTransitionError,
            )

    def _resolve_company(self):
        """Resolve company from user default, assigned employee, or first company."""
        company = frappe.defaults.get_user_default("Company")
        if company:
            return company
        employee = self.assigned_employee or self.driver
        if not employee and self.rider_profile:
            employee = frappe.db.get_value("Rider Profile", self.rider_profile, "employee")
        if employee:
            company = frappe.db.get_value("Employee", employee, "company")
            if company:
                return company
        return frappe.db.get_value("Company", {}, "name")

    def check_idempotency(self):
        if self.idempotency_key and not self.is_new():
            existing = frappe.db.get_value(
                "Delivery Job",
                {"idempotency_key": self.idempotency_key, "name": ["!=", self.name]},
                "name",
            )
            if existing:
                frappe.throw(
                    _("Duplicate delivery submission detected (idempotency key already used)"),
                    frappe.DuplicateEntryError,
                )

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def transition(self, new_status, *, actor_role, reason=None, notes=None,
                   client_event_id=None, device_time=None, lat=None, lng=None,
                   rider_profile=None, vehicle=None, action=None,
                   assigned_via="Manual", _via_pod=False):
        """The only way to change a Delivery Job's status.

        Validates the transition and the actor, sets the server timestamp,
        updates assignment, attempts and rider availability, appends a
        Delivery Event and rolls up the job's Delivery Run.

        Re-sending a client_event_id that was already applied returns the
        original event without applying anything (duplicate=True).
        Returns frappe._dict(event, duplicate, attempt).
        """
        # Serialise transitions on this job, then work on fresh data.
        frappe.db.sql("SELECT name FROM `tabDelivery Job` WHERE name = %s FOR UPDATE", self.name)
        self.reload()

        existing = lc.find_event(client_event_id)
        if existing:
            if existing.delivery_job != self.name or existing.new_status != new_status:
                frappe.throw(
                    _("client_event_id {0} was already used for a different action").format(
                        client_event_id
                    ),
                    lc.ClientEventConflict,
                )
            return frappe._dict(event=existing.name, duplicate=True, attempt=None)

        old_status = self.status
        lc.validate_transition(old_status, new_status, actor_role)
        if not lc.user_can_act_as(actor_role, self):
            frappe.throw(_("Not authorized for this delivery"), frappe.PermissionError)
        if new_status in lc.POD_ONLY_STATUSES and not _via_pod:
            frappe.throw(
                _("{0} is recorded through proof of delivery").format(new_status),
                lc.InvalidTransitionError,
            )
        self._validate_reason(old_status, new_status, actor_role, reason, notes)

        device_dt = lc.parse_device_time(device_time)
        now = now_datetime()
        previous_rider = self.rider_profile

        if new_status == lc.ASSIGNED:
            self._apply_assignment(rider_profile or self.rider_profile, vehicle, actor_role)
        elif new_status == lc.PENDING_DISPATCH:
            self.rider_profile = None
            self.driver = None
            self.assigned_employee = None
            self.vehicle = None
        if new_status == lc.FAILED:
            self.failure_reason = reason
        if new_status in lc.DELIVERED_STATUSES:
            self.actual_delivery_time = now

        stamp = lc.TIMESTAMP_FIELDS.get(new_status)
        if stamp:
            self.set(stamp, now)
        self.status = new_status

        self.flags.in_transition = True
        self.flags.ignore_permissions = True
        try:
            self.save()
        finally:
            self.flags.in_transition = False

        self._update_assignment_history(old_status, new_status, actor_role, reason, now, assigned_via)
        attempt = self._record_attempt(new_status, reason, notes, lat, lng, now, previous_rider)

        event = frappe.get_doc({
            "doctype": "Delivery Event",
            "delivery_job": self.name,
            "event_type": lc.EVENT_STATUS_CHANGE,
            "timestamp": now,
            "created_by": frappe.session.user,
            "actor_role": actor_role,
            "action": action,
            "old_status": old_status,
            "new_status": new_status,
            "reason": reason,
            "notes": notes,
            "latitude": lat,
            "longitude": lng,
            "created_via": {lc.RIDER: "Mobile App", lc.SYSTEM: "System"}.get(actor_role, "Manual"),
            "client_event_id": client_event_id or None,
            "device_time": device_dt,
        }).insert(ignore_permissions=True)

        self._update_rider_availability(old_status, new_status, previous_rider)
        if self.delivery_batch:
            from ledgerctrl.ledgerctrl.doctype.delivery_batch.delivery_batch import DeliveryBatch

            # Rolls the run up, or takes the job out of it (back to Pending
            # Dispatch from a dispatched run; cancelled from a Draft).
            DeliveryBatch.after_job_transition(self, old_status, new_status)

        return frappe._dict(event=event.name, duplicate=False, attempt=attempt)

    def _validate_reason(self, old_status, new_status, actor_role, reason, notes):
        if new_status == lc.FAILED:
            if reason not in lc.FAILURE_REASONS:
                frappe.throw(
                    _("A failure reason is required: {0}").format(", ".join(lc.FAILURE_REASONS))
                )
            if reason == "Other" and not (notes or "").strip():
                frappe.throw(_("Notes are required when the failure reason is Other"))
        elif new_status == lc.PENDING_DISPATCH and actor_role == lc.RIDER:
            if not (reason or "").strip():
                frappe.throw(_("A reason is required to reject a delivery"))
        elif new_status == lc.CANCELLED and actor_role != lc.SYSTEM:
            if not (reason or "").strip():
                frappe.throw(_("A reason is required to cancel a delivery"))

    def _apply_assignment(self, rider_profile, vehicle, actor_role):
        if not rider_profile:
            frappe.throw(_("Choose a rider to assign the delivery to"))
        rp = frappe.db.get_value(
            "Rider Profile", rider_profile, ["name", "employee", "employment_status", "default_vehicle", "company"],
            as_dict=True,
        )
        if not rp:
            frappe.throw(_("Rider Profile {0} not found").format(rider_profile), frappe.DoesNotExistError)
        if rp.employment_status != "Active":
            frappe.throw(_("Rider {0} is not active").format(rider_profile))

        # One active job per rider for standalone jobs, unless settings allow
        # more. Jobs in a Delivery Run are exempt; so is the system actor.
        if actor_role != lc.SYSTEM and not self.delivery_batch and not frappe.db.get_single_value(
            "Delivery Settings", "allow_multiple_active_deliveries"
        ):
            busy = frappe.db.get_value(
                "Delivery Job",
                {"rider_profile": rider_profile, "status": ["in", lc.ACTIVE_STATUSES], "name": ["!=", self.name]},
                "name",
            )
            if busy:
                frappe.throw(_("Rider {0} already has active delivery {1}").format(rider_profile, busy))

        # Same company: a company-B rider or vehicle can't take a company-A job.
        from ledgerctrl.ledgerctrl import companies

        companies.check_same_company(_("Rider {0}").format(rider_profile), rp.company,
                                     self.company, _("delivery {0}").format(self.name))
        vehicle = vehicle or self.vehicle or rp.default_vehicle
        if vehicle:
            companies.check_same_company(_("Vehicle {0}").format(vehicle),
                                         frappe.db.get_value("Vehicle", vehicle, "company"),
                                         self.company, _("delivery {0}").format(self.name))

        self.rider_profile = rp.name
        self.driver = rp.employee
        self.assigned_employee = rp.employee
        self.vehicle = vehicle
        self.failure_reason = None

    def _open_assignment(self):
        return frappe.db.get_value(
            "Assignment History",
            {"delivery_job": self.name, "assignment_status": ["in", ["Assigned", "Accepted"]]},
            "name",
            order_by="assigned_at desc, creation desc",
        )

    def _update_assignment_history(self, old_status, new_status, actor_role, reason, now, assigned_via):
        if new_status == lc.ASSIGNED:
            frappe.get_doc({
                "doctype": "Assignment History",
                "delivery_job": self.name,
                "driver": self.driver,
                "driver_name": frappe.db.get_value("Rider Profile", self.rider_profile, "rider_name"),
                "vehicle": self.vehicle,
                "assigned_by": frappe.session.user,
                "assigned_at": now,
                "assigned_via": assigned_via,
                "assignment_status": "Assigned",
                "reason_for_change": reason,
            }).insert(ignore_permissions=True)
            return

        current = self._open_assignment()
        if not current:
            return
        if new_status == lc.ACCEPTED:
            updates = {"assignment_status": "Accepted", "accepted_at": now}
        elif new_status == lc.PENDING_DISPATCH and actor_role == lc.RIDER:
            updates = {"assignment_status": lc.ASSIGNMENT_REJECTED, "rejected_at": now, "reason_for_change": reason}
        elif new_status in (lc.PENDING_DISPATCH, lc.CANCELLED):
            updates = {"assignment_status": "Unassigned", "unassigned_at": now,
                       "reason_for_change": reason or new_status}
        elif new_status in lc.DELIVERED_STATUSES or new_status == lc.RETURNED:
            updates = {"assignment_status": "Completed"}
        else:
            return
        frappe.db.set_value("Assignment History", current, updates)

    def _record_attempt(self, new_status, reason, notes, lat, lng, now, rider):
        """One Delivery Attempt per trip out: recorded at its outcome."""
        if new_status == lc.FAILED:
            attempt_status = lc.ATTEMPT_CUSTOMER_UNAVAILABLE if reason == "Customer unavailable" else lc.ATTEMPT_FAILED
            failure = reason + (f": {notes}" if notes else "")
        elif new_status in lc.DELIVERED_STATUSES:
            attempt_status, failure = lc.ATTEMPT_SUCCESSFUL, None
        else:
            return None
        attempt = frappe.get_doc({
            "doctype": "Delivery Attempt",
            "delivery_job": self.name,
            "rider": rider,
            "vehicle": self.vehicle,
            "attempt_date": now.date(),
            "arrival_time": self.arrived_at,
            "completion_time": now,
            "attempt_status": attempt_status,
            "failure_reason": failure,
            "gps_latitude": lat,
            "gps_longitude": lng,
            "notes": notes if new_status != lc.FAILED else None,
        }).insert(ignore_permissions=True)
        return attempt.name

    def _update_rider_availability(self, old_status, new_status, rider):
        """Busy while the rider holds goods (lc.holds_goods); released when
        their part ends. Partially Delivered keeps them Busy until the
        undelivered items are confirmed back (confirm_items_returned)."""
        if not rider:
            return
        if new_status == lc.OUT_FOR_DELIVERY or lc.holds_goods(new_status, self.return_status):
            self._set_rider_busy(rider, f"{self.name}: {new_status}")
            return
        releases = (
            new_status in (lc.DELIVERED, lc.PARTIALLY_DELIVERED, lc.RETURNED, lc.CANCELLED)
            or (new_status == lc.PENDING_DISPATCH and old_status in lc.ACTIVE_STATUSES + [lc.FAILED])
        )
        if releases:
            self._release_rider(rider, f"{self.name}: {new_status}")

    def _set_rider_busy(self, rider, note):
        try:
            from ledgerctrl.ledgerctrl.doctype.rider_availability.rider_availability import (
                RiderAvailability,
            )

            RiderAvailability.set_status(rider, "Busy", current_delivery_job=self.name, notes=note)
        except Exception:
            frappe.log_error(frappe.get_traceback(), "Rider availability update failed")

    def _release_rider(self, rider, note):
        """Available again, unless the rider still holds goods on another job."""
        try:
            from ledgerctrl.ledgerctrl.doctype.rider_availability.rider_availability import (
                RiderAvailability,
            )

            current = RiderAvailability.get_current_status(rider)
            if current["status"] != "Busy":
                return  # don't override Offline / On Break set by the rider
            other = lc.holding_jobs_for(rider, exclude=self.name)
            holding = other[0].name if other else None
            RiderAvailability.set_status(
                rider, "Busy" if holding else "Available", current_delivery_job=holding, notes=note,
            )
        except Exception:
            frappe.log_error(frappe.get_traceback(), "Rider availability update failed")

    def confirm_items_returned(self, *, actor_role, client_event_id=None, notes=None):
        """Undelivered items of a Partially Delivered job are back at the store.

        The rider (return_items) or a dispatcher confirms it. Records who and
        when, adds an "Items Returned" Delivery Event and releases the rider.
        Idempotent per client_event_id. Status stays Partially Delivered.
        """
        frappe.db.sql("SELECT name FROM `tabDelivery Job` WHERE name = %s FOR UPDATE", self.name)
        self.reload()
        existing = lc.find_event(client_event_id)
        if existing:
            if existing.delivery_job != self.name or existing.action != "return_items":
                frappe.throw(
                    _("client_event_id {0} was already used for a different action").format(client_event_id),
                    lc.ClientEventConflict,
                )
            return frappe._dict(event=existing.name, duplicate=True)
        if not lc.user_can_act_as(actor_role, self):
            frappe.throw(_("Not authorized for this delivery"), frappe.PermissionError)
        if self.status != lc.PARTIALLY_DELIVERED or self.return_status != lc.RETURN_PENDING:
            frappe.throw(
                _("There are no undelivered items waiting to be returned on this delivery ({0})")
                .format(self.status),
                lc.InvalidTransitionError,
            )
        now = now_datetime()
        self.db_set({"return_status": lc.RETURN_DONE, "items_returned_at": now,
                     "items_returned_by": frappe.session.user}, update_modified=False)
        event = frappe.get_doc({
            "doctype": "Delivery Event",
            "delivery_job": self.name,
            "event_type": "Items Returned",
            "timestamp": now,
            "created_by": frappe.session.user,
            "actor_role": actor_role,
            "action": "return_items",
            "old_status": self.status,
            "new_status": self.status,
            "notes": notes,
            "created_via": {lc.RIDER: "Mobile App", lc.SYSTEM: "System"}.get(actor_role, "Manual"),
            "client_event_id": client_event_id or None,
        }).insert(ignore_permissions=True)
        self._release_rider(self.rider_profile, f"{self.name}: undelivered items returned")
        return frappe._dict(event=event.name, duplicate=False)

    # ------------------------------------------------------------------
    # Derived fields
    # ------------------------------------------------------------------

    def set_actual_duration(self):
        """Minutes from leaving the store (Out for Delivery) to delivery."""
        if self.en_route_at and self.completed_at:
            duration = get_datetime(self.completed_at) - get_datetime(self.en_route_at)
            self.actual_duration = int(duration.total_seconds() / 60)

    def calculate_delay(self):
        """Calculate delay in minutes."""
        if self.completed_at and self.scheduled_date and self.scheduled_time:
            scheduled_datetime = datetime.combine(
                getdate(self.scheduled_date),
                get_time(self.scheduled_time)
            )
            delay = get_datetime(self.completed_at) - scheduled_datetime
            self.delay_minutes = int(delay.total_seconds() / 60)

    def calculate_revenue(self):
        charge = float(self.customer_delivery_charge or self.grand_total or 0)
        cost = float(self.actual_delivery_cost or 0)
        if charge or cost:
            self.delivery_revenue = round(charge - cost, 2)

    def update_sla_status(self):
        """Evaluate SLA status from scheduled window + SLA definition."""
        if not self.delivery_sla:
            if not self.sla_status or self.sla_status == "No SLA":
                self.sla_status = "No SLA"
            return
        sla = frappe.db.get_value(
            "Delivery SLA", self.delivery_sla, "maximum_delivery_duration", as_dict=True
        )
        if not sla or not sla.maximum_delivery_duration:
            self.sla_status = "On Track"
            return

        deadline = None
        if self.scheduled_delivery_end:
            deadline = get_datetime(self.scheduled_delivery_end)
        elif self.scheduled_delivery_start:
            deadline = get_datetime(self.scheduled_delivery_start) + timedelta(
                minutes=sla.maximum_delivery_duration
            )
        elif self.dispatched_at:
            deadline = get_datetime(self.dispatched_at) + timedelta(
                minutes=sla.maximum_delivery_duration
            )
        if not deadline:
            self.sla_status = "On Track"
            return

        now = now_datetime()
        if self.completed_at:
            self.sla_status = "Met" if get_datetime(self.completed_at) <= deadline else "Breached"
        elif now > deadline:
            self.sla_status = "Breached"
        else:
            remaining = (deadline - now).total_seconds() / 60
            self.sla_status = "At Risk" if remaining <= 30 else "On Track"

    # ------------------------------------------------------------------
    # Helpers kept for existing callers
    # ------------------------------------------------------------------

    def add_gps_log(self, latitude, longitude, accuracy=None, speed=None):
        """Add a GPS log entry for this delivery job."""
        frappe.get_doc({
            "doctype": "GPS Log",
            "delivery_job": self.name,
            "driver": self.driver,
            "vehicle": self.vehicle,
            "latitude": latitude,
            "longitude": longitude,
            "location_accuracy": accuracy,
            "speed": speed,
            "timestamp": now_datetime(),
        }).insert(ignore_permissions=True)

    def assign_driver(self, driver_id, vehicle_id=None):
        """Assign the job to the rider whose Employee is driver_id (via transition)."""
        rider = frappe.db.get_value(
            "Rider Profile", {"employee": driver_id, "employment_status": "Active"}, "name"
        )
        if not rider:
            frappe.throw(_("Employee {0} has no active Rider Profile").format(driver_id))
        return self.transition(
            lc.ASSIGNED,
            actor_role=lc.require_staff_actor_role(),
            rider_profile=rider,
            vehicle=vehicle_id,
        )
