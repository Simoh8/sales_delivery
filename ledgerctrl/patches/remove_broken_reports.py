"""Feature N: delete the 15 pre-MVP reports (all failed with "Must specify a
Query to run": Query Reports with no query). Their files are gone; this
removes their Report records. The PRD's six Script Reports replace them."""

import frappe

OLD_REPORTS = (
    "delivery_attempt_report", "delivery_expense_report", "delivery_failure_analysis", "delivery_job_register",
    "delivery_profitability_report", "delivery_sla_report", "delivery_summary_report",
    "delivery_zone_performance_report", "fleet_utilization_report", "fuel_consumption_report",
    "rider_attendance_productivity_report", "rider_performance_report", "rider_shift_report",
    "vehicle_maintenance_report", "vehicle_operating_cost_report",
)


def execute():
    removed = []
    for name in OLD_REPORTS:
        if frappe.db.exists("Report", name):
            frappe.delete_doc("Report", name, force=1, ignore_permissions=True)
            removed.append(name)
    print(f"  Removed {len(removed)} old reports")
