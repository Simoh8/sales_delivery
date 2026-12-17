import frappe


def execute():
    """Feature I: Vehicle capacity (kg) and status; existing vehicles start Available."""
    from ledgerctrl.install import create_vehicle_run_fields

    create_vehicle_run_fields()
    frappe.db.sql(
        """UPDATE `tabVehicle` SET custom_vehicle_status = 'Available'
           WHERE custom_vehicle_status IS NULL OR custom_vehicle_status = ''""")
