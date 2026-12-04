import frappe
from frappe.model.document import Document
from frappe.utils import now_datetime, get_datetime
from frappe import _

from ledgerctrl.ledgerctrl import lifecycle as lc

AVAILABLE = "Available"
BUSY = "Busy"
ON_BREAK = "On Break"
OFFLINE = "Offline"  # shown as "Off duty" in the UI
UNAVAILABLE = "Unavailable"

# What a rider or dispatcher may set by hand. Busy comes only from the
# lifecycle (Out for Delivery); Unavailable is kept for old records.
MANUAL_STATUSES = (AVAILABLE, ON_BREAK, OFFLINE)
# Riders in these states can't be assigned. No record counts as Offline.
NOT_ASSIGNABLE = (OFFLINE, ON_BREAK, UNAVAILABLE)
# While a rider holds one of these jobs the goods are with them, so their
# availability can't be changed by hand (it's Busy until the job ends).
HOLDING_STATUSES = (*lc.ON_ROAD_STATUSES, lc.FAILED)

# A location older than this is "stale" (Live Map marker only).
STALE_MINUTES = 10

_FIELDS = (
    "name", "rider", "availability_status", "effective_from", "effective_until",
    "current_delivery_job", "last_location_latitude", "last_location_longitude",
    "last_updated", "notes",
)


class OnDeliveryError(frappe.ValidationError):
    """Availability change refused while the rider holds goods (HTTP 409)."""

    http_status_code = 409

    def __init__(self, message, jobs=None):
        super().__init__(message)
        self.jobs = jobs or []


class RiderAvailability(Document):
    def before_save(self):
        if not self.effective_from:
            self.effective_from = now_datetime()
        self.last_updated = now_datetime()

    def on_update(self):
        self.close_previous_availability()

    def close_previous_availability(self):
        """Close any open availability record for this rider."""
        previous = frappe.get_all(
            "Rider Availability",
            filters={
                "rider": self.rider,
                "name": ["!=", self.name],
                "effective_until": ["is", "not set"],
            },
            fields=["name", "effective_from"],
        )
        for prev in previous:
            if prev.name and prev.name != self.name:
                frappe.db.set_value(
                    "Rider Availability",
                    prev.name,
                    "effective_until",
                    min(get_datetime(self.effective_from), now_datetime()),
                    update_modified=False,
                )

    @staticmethod
    def get_current_status(rider):
        """The rider's current availability. No record means Offline."""
        record = current_availability_map([rider]).get(rider)
        if record:
            return {
                "availability_id": record.name,
                "status": record.availability_status,
                "current_delivery_job": record.current_delivery_job,
                "last_updated": record.last_updated,
                "latitude": record.last_location_latitude,
                "longitude": record.last_location_longitude,
            }
        return {"availability_id": None, "status": OFFLINE, "current_delivery_job": None,
                "last_updated": None, "latitude": None, "longitude": None}

    @staticmethod
    def set_status(rider, status, current_delivery_job=None, lat=None, lng=None, notes=None):
        """Record the rider's availability. Without lat/lng the last known
        location is kept."""
        current = RiderAvailability.get_current_status(rider)
        if lat is None or lng is None:
            lat, lng = current["latitude"], current["longitude"]
        if (
            current["availability_id"]
            and current["status"] == status
            and current["current_delivery_job"] == current_delivery_job
        ):
            # Same state: just refresh location and timestamp on the open record.
            frappe.db.set_value(
                "Rider Availability",
                current["availability_id"],
                {
                    "last_location_latitude": lat,
                    "last_location_longitude": lng,
                    "last_updated": now_datetime(),
                },
                update_modified=False,
            )
            return current["availability_id"]

        doc = frappe.get_doc(
            {
                "doctype": "Rider Availability",
                "rider": rider,
                "availability_status": status,
                "effective_from": now_datetime(),
                "current_delivery_job": current_delivery_job,
                "last_location_latitude": lat,
                "last_location_longitude": lng,
                "last_updated": now_datetime(),
                "notes": notes,
            }
        )
        doc.insert(ignore_permissions=True)
        return doc.name

    @staticmethod
    def is_rider_available(rider):
        status = RiderAvailability.get_current_status(rider)
        return status["status"] == AVAILABLE and not status["current_delivery_job"]


def current_availability_map(riders=None):
    """{rider: record} for each rider's open availability record.

    The open record has no effective_until; if several are open, the newest
    effective_from wins. Riders without one are missing (treat as Offline).
    This is the only definition of "current availability"; use it everywhere.
    """
    filters = {"effective_until": ["is", "not set"]}
    if riders is not None:
        riders = [r for r in riders if r]
        if not riders:
            return {}
        filters["rider"] = ["in", riders]
    rows = frappe.get_all(
        "Rider Availability", filters=filters, fields=list(_FIELDS),
        order_by="effective_from desc, creation desc",
    )
    out = {}
    for r in rows:
        out.setdefault(r.rider, r)
    return out


def availability_of(record):
    """The availability status of a record from current_availability_map."""
    return (record or {}).get("availability_status") or OFFLINE


def holding_jobs(rider):
    """The rider's jobs that are Out for Delivery, Arrived or Failed."""
    or_filters = {"rider_profile": rider}
    employee = frappe.db.get_value("Rider Profile", rider, "employee")
    if employee:
        or_filters["driver"] = employee
    return frappe.get_all(
        "Delivery Job",
        filters={"status": ["in", list(HOLDING_STATUSES)]},
        or_filters=or_filters,
        fields=["name", "status"],
        order_by="name asc",
    )


def change_availability(rider, status, notes=None, lat=None, lng=None):
    """Set availability by hand (rider or dispatcher), enforcing the rules.

    Only Available, On Break and Offline can be set. While the rider holds a
    job that is Out for Delivery, Arrived or Failed, any change is refused
    with OnDeliveryError (409) listing those jobs.
    """
    if status not in MANUAL_STATUSES:
        frappe.throw(
            _("Availability can only be set to {0}").format(", ".join(MANUAL_STATUSES)),
            frappe.ValidationError,
        )
    jobs = holding_jobs(rider)
    if jobs:
        raise OnDeliveryError(
            _("Availability can't be changed while a delivery is in progress ({0}). "
              "It changes automatically when the delivery ends.")
            .format(", ".join(f"{j.name}: {j.status}" for j in jobs)),
            [{"name": j.name, "status": j.status} for j in jobs],
        )
    RiderAvailability.set_status(rider, status, lat=lat, lng=lng, notes=notes)
    return RiderAvailability.get_current_status(rider)


def last_seen(record, gps=None):
    """Newest of the GPS Log timestamp and the availability record's update."""
    times = []
    if gps and gps.get("timestamp"):
        times.append(get_datetime(gps["timestamp"]))
    if record and record.get("last_updated"):
        times.append(get_datetime(record["last_updated"]))
    return max(times) if times else None


def is_stale(seen, now=None):
    """True if the rider hasn't been seen for STALE_MINUTES (or ever)."""
    if not seen:
        return True
    return ((now or now_datetime()) - get_datetime(seen)).total_seconds() > STALE_MINUTES * 60
