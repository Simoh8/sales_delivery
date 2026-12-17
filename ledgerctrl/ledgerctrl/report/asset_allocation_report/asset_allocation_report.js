// Asset Allocation Report (Feature N, PRD section 6). Rows are limited to the companies the
// user can see; leave Company empty for all of them.
frappe.query_reports["Asset Allocation Report"] = {
	filters: [
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
		},
		{
			fieldname: "rider",
			label: __("Rider"),
			fieldtype: "Link",
			options: "Rider Profile",
		},
		{
			fieldname: "vehicle",
			label: __("Vehicle"),
			fieldtype: "Link",
			options: "Vehicle",
		},
		{
			fieldname: "asset_type",
			label: __("Asset Type"),
			fieldtype: "Select",
			options: "\nHand trolley\nPallet jack\nDelivery scanner\nCooler box / insulated bag\nDelivery crate\nGPS device\nSafety equipment\nOther",
		},
		{
			fieldname: "status",
			label: __("Status"),
			fieldtype: "Select",
			options: "\nAvailable\nAssigned\nLost\nRetired",
		},
	],
};
