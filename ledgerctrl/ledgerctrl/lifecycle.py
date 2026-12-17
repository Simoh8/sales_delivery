"""Retail delivery lifecycle (see SCOPE.md).

The single source of truth for Delivery Job statuses, who may move a job
between them, and the helpers shared by the API modules. The transition
itself is DeliveryJob.transition (doctype/delivery_job/delivery_job.py);
no other code may set Delivery Job.status.
"""

from contextlib import contextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

import frappe
from frappe import _
from frappe.utils import get_system_timezone

# --- statuses -----------------------------------------------------------

PENDING_DISPATCH = "Pending Dispatch"
ASSIGNED = "Assigned"
ACCEPTED = "Accepted"
OUT_FOR_DELIVERY = "Out for Delivery"
ARRIVED = "Arrived"
DELIVERED = "Delivered"
PARTIALLY_DELIVERED = "Partially Delivered"
FAILED = "Failed"
RETURNED = "Returned"
CANCELLED = "Cancelled"

JOB_STATUSES = [
    PENDING_DISPATCH, ASSIGNED, ACCEPTED, OUT_FOR_DELIVERY, ARRIVED,
    DELIVERED, PARTIALLY_DELIVERED, FAILED, RETURNED, CANCELLED,
]
# A rider holds the job.
ACTIVE_STATUSES = [ASSIGNED, ACCEPTED, OUT_FOR_DELIVERY, ARRIVED]
# Goods have left the store (GPS is recorded only in ON_ROAD).
ON_ROAD_STATUSES = [OUT_FOR_DELIVERY, ARRIVED]
DELIVERED_STATUSES = [DELIVERED, PARTIALLY_DELIVERED]
TERMINAL_STATUSES = [DELIVERED, PARTIALLY_DELIVERED, RETURNED, CANCELLED]
# Not finished: still needs someone to act.
OPEN_STATUSES = [PENDING_DISPATCH, *ACTIVE_STATUSES, FAILED]
# The goods have left the store at some point (used for the run roll-up).
STARTED_STATUSES = [OUT_FOR_DELIVERY, ARRIVED, DELIVERED, PARTIALLY_DELIVERED, FAILED, RETURNED]

# Delivery Run (DocType: Delivery Batch)
RUN_DRAFT = "Draft"
RUN_ASSIGNED = "Assigned"
RUN_IN_PROGRESS = "In Progress"
RUN_COMPLETED = "Completed"
RUN_CANCELLED = "Cancelled"

# --- actors -------------------------------------------------------------

RIDER = "Rider"
DISPATCHER = "Dispatcher"
MANAGER = "Manager"
SYSTEM = "System"  # Administrator only: demo data, patches, fixtures

_STAFF = (DISPATCHER, MANAGER)

# (from, to) -> actor roles allowed. SYSTEM may perform any listed transition.
TRANSITIONS = {
    (PENDING_DISPATCH, ASSIGNED): _STAFF,
    (PENDING_DISPATCH, CANCELLED): _STAFF,
    (ASSIGNED, ACCEPTED): (RIDER,),
    (ASSIGNED, PENDING_DISPATCH): (RIDER, *_STAFF),  # rider: reject; staff: unassign
    (ASSIGNED, CANCELLED): _STAFF,
    (ACCEPTED, OUT_FOR_DELIVERY): (RIDER,),
    (ACCEPTED, PENDING_DISPATCH): _STAFF,  # unassign
    (ACCEPTED, CANCELLED): _STAFF,
    (OUT_FOR_DELIVERY, ARRIVED): (RIDER,),
    (OUT_FOR_DELIVERY, FAILED): (RIDER,),
    (ARRIVED, DELIVERED): (RIDER,),  # proof of delivery only
    (ARRIVED, PARTIALLY_DELIVERED): (RIDER,),  # proof of delivery only
    (ARRIVED, FAILED): (RIDER,),
    (FAILED, RETURNED): (RIDER, *_STAFF),
    (FAILED, PENDING_DISPATCH): _STAFF,  # re-attempt
}
POD_ONLY_STATUSES = set(DELIVERED_STATUSES)

# Rider app actions (rider_api.submit_job_event) -> target status.
RIDER_ACTIONS = {
    "accept": ACCEPTED,
    "reject": PENDING_DISPATCH,
    "start": OUT_FOR_DELIVERY,
    "arrive": ARRIVED,
    "fail": FAILED,
    "return": RETURNED,
}

# What each rider action needs besides the job and client_event_id.
ACTION_REQUIREMENTS = {
    "accept": {},
    "reject": {"reason": "required (free text)"},
    "start": {},
    "arrive": {},
    "fail": {"reason": "one of failure_reasons", "notes": "required when reason is Other"},
    "return": {},
}

# Delivery Attempt outcomes (one attempt per trip out, recorded at its outcome).
ATTEMPT_SUCCESSFUL = "Successful"
ATTEMPT_FAILED = "Failed"
ATTEMPT_CUSTOMER_UNAVAILABLE = "Customer Unavailable"
ATTEMPT_FAILED_STATUSES = (ATTEMPT_FAILED, ATTEMPT_CUSTOMER_UNAVAILABLE)

# Assignment History.assignment_status set when the rider rejects a job.
ASSIGNMENT_REJECTED = "Rejected"
# Delivery Event.event_type for every lifecycle transition (old_status -> new_status).
EVENT_STATUS_CHANGE = "Status Change"

FAILURE_REASONS = [
    "Customer unavailable",
    "Customer rejected delivery",
    "Wrong address",
    "Damaged goods",
    "Other",
]

# Status -> Delivery Job timestamp field (server time).
TIMESTAMP_FIELDS = {
    ASSIGNED: "dispatched_at",
    ACCEPTED: "accepted_at",
    OUT_FOR_DELIVERY: "en_route_at",
    ARRIVED: "arrived_at",
    DELIVERED: "completed_at",
    PARTIALLY_DELIVERED: "completed_at",
    FAILED: "failed_at",
    RETURNED: "returned_at",
    CANCELLED: "cancelled_at",
}
# API name -> Delivery Job field.
API_TIMESTAMPS = {
    "assigned_at": "dispatched_at",
    "accepted_at": "accepted_at",
    "out_for_delivery_at": "en_route_at",
    "arrived_at": "arrived_at",
    "delivered_at": "completed_at",
    "failed_at": "failed_at",
    "returned_at": "returned_at",
    "cancelled_at": "cancelled_at",
}


class InvalidTransitionError(frappe.ValidationError):
    """The action isn't allowed in the job's current state (HTTP 409)."""

    http_status_code = 409
    error_code = "invalid_transition"


class ApiError(frappe.ValidationError):
    """An API error with its own HTTP status and error code
    (docs/rider_api_contract.md). keep_changes: the endpoint keeps what was
    written before raising (e.g. a counted wrong delivery code)."""

    def __init__(self, http_status, error, message, keep_changes=False, **extra):
        super().__init__(message)
        self.http_status_code = http_status
        self.error = error
        self.keep_changes = keep_changes
        self.extra = extra


class ClientEventConflict(InvalidTransitionError):
    """A client_event_id reused for a different job or action (HTTP 409)."""

    error_code = "event_id_conflict"


# --- helpers ------------------------------------------------------------


def validate_transition(old_status, new_status, actor_role):
    allowed = TRANSITIONS.get((old_status, new_status))
    if allowed is None:
        frappe.throw(
            _("Cannot move a delivery from {0} to {1}").format(old_status, new_status),
            InvalidTransitionError,
        )
    if actor_role != SYSTEM and actor_role not in allowed:
        frappe.throw(
            _("A {0} cannot move a delivery from {1} to {2}").format(
                actor_role.lower(), old_status, new_status
            ),
            frappe.PermissionError,
        )


def staff_actor_role(user=None):
    """Manager or Dispatcher for the user, from their roles (None if neither)."""
    from ledgerctrl.ledgerctrl import roles

    if not roles.can(roles.DISPATCH, user):
        return None
    return MANAGER if roles.is_manager(user) else DISPATCHER


def require_staff_actor_role():
    role = staff_actor_role()
    if not role:
        frappe.throw(
            _("Only dispatchers and delivery managers can change deliveries"),
            frappe.PermissionError,
        )
    return role


def rider_for_user(user=None):
    from ledgerctrl.ledgerctrl.doctype.rider_profile.rider_profile import RiderProfile

    return RiderProfile.get_rider_for_user(user)


def rider_owns_job(job, rider):
    """True if the job is assigned to the rider via Rider Profile or driver Employee."""
    if not rider:
        return False
    if job.rider_profile == rider:
        return True
    employee = frappe.db.get_value("Rider Profile", rider, "employee")
    return bool(employee) and job.driver == employee


@contextmanager
def as_system():
    """Let server hooks act as the System actor for any user.

    Only ledgerctrl's own Delivery Note hooks use this (cancelling a job when
    its Delivery Note is cancelled). The Delivery Event still records the
    real user in created_by. Outside this block, System is Administrator only.
    """
    previous = frappe.flags.get("ledgerctrl_system_actor")
    frappe.flags.ledgerctrl_system_actor = True
    try:
        yield
    finally:
        frappe.flags.ledgerctrl_system_actor = previous


def user_can_act_as(actor_role, job, user=None):
    user = user or frappe.session.user
    if actor_role == SYSTEM:
        return user == "Administrator" or bool(frappe.flags.get("ledgerctrl_system_actor"))
    if actor_role == RIDER:
        return rider_owns_job(job, rider_for_user(user))
    from ledgerctrl.ledgerctrl import roles

    if actor_role == MANAGER:
        return roles.is_manager(user)
    if actor_role == DISPATCHER:
        return roles.can(roles.DISPATCH, user)
    return False


def parse_device_time(value):
    """ISO-8601 from the device -> naive datetime in the system timezone.

    A value with an offset is converted; a naive value is taken as system time.
    """
    if not value:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        except ValueError:
            frappe.throw(_("device_time must be an ISO-8601 date-time"))
    if dt.tzinfo is not None:
        dt = dt.astimezone(ZoneInfo(get_system_timezone())).replace(tzinfo=None)
    return dt


def find_event(client_event_id):
    if not client_event_id:
        return None
    return frappe.db.get_value(
        "Delivery Event",
        {"client_event_id": client_event_id},
        ["name", "delivery_job", "new_status", "action", "created_by"],
        as_dict=True,
    )


def job_summary(job):
    """{name, status, timestamps} for API responses. `job` is a doc or a name."""
    if isinstance(job, str):
        job = frappe.db.get_value(
            "Delivery Job", job, ["name", "status", "return_status", *API_TIMESTAMPS.values()],
            as_dict=True,
        )
        if not job:
            return None
    return {
        "name": job.name,
        "status": job.status,
        "return_status": job.get("return_status") or None,
        "timestamps": {
            api: (str(job.get(field)) if job.get(field) else None)
            for api, field in API_TIMESTAMPS.items()
        },
    }


def rider_actions_for(status):
    """Rider actions allowed from `status`, derived from TRANSITIONS."""
    return [
        action for action, target in RIDER_ACTIONS.items()
        if RIDER in TRANSITIONS.get((status, target), ())
    ]


def pod_outcomes_for(status):
    """Statuses a rider reaches from `status` only via proof of delivery."""
    return [
        target for (frm, target), roles in TRANSITIONS.items()
        if frm == status and target in POD_ONLY_STATUSES and RIDER in roles
    ]


# --- Holding goods --------------------------------------------------------------
# Undelivered items after Partially Delivered are still with the rider until
# the return is confirmed (rider action return_items, or a dispatcher).
RETURN_PENDING = "Pending"
RETURN_DONE = "Returned"
GOODS_STATUSES = [OUT_FOR_DELIVERY, ARRIVED, FAILED]
# Rider actions that change no status (submit_job_event) -> status they apply to.
ITEM_ACTIONS = {"return_items": PARTIALLY_DELIVERED}


def holds_goods(status, return_status=None):
    """THE definition of "the rider holds goods": Out for Delivery, Arrived,
    Failed (until Returned), or Partially Delivered with the undelivered
    items not yet back. Availability, the Dispatch Board and the Live Map
    all use this."""
    return status in GOODS_STATUSES or (status == PARTIALLY_DELIVERED and return_status == RETURN_PENDING)


def holding_jobs_for(rider, exclude=None):
    """The rider's jobs where they hold goods, as [{name, status, return_status}]."""
    if not rider:
        return []
    employee = frappe.db.get_value("Rider Profile", rider, "employee")
    rows = frappe.db.sql(
        """SELECT name, status, return_status FROM `tabDelivery Job`
           WHERE (rider_profile = %(rider)s OR (%(employee)s != '' AND driver = %(employee)s))
             AND (status IN %(goods)s OR (status = %(partial)s AND return_status = %(pending)s))
             AND name != %(exclude)s
           ORDER BY name""",
        {"rider": rider, "employee": employee or "", "goods": tuple(GOODS_STATUSES),
         "partial": PARTIALLY_DELIVERED, "pending": RETURN_PENDING, "exclude": exclude or ""},
        as_dict=True,
    )
    return [r for r in rows if holds_goods(r.status, r.return_status)]


def rider_actions_for_job(job):
    """rider_actions_for(status) plus return_items while items are pending return."""
    actions = rider_actions_for(job.get("status"))
    if job.get("status") == PARTIALLY_DELIVERED and job.get("return_status") == RETURN_PENDING:
        actions = [*actions, "return_items"]
    return actions
