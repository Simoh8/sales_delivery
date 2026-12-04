// Developer mode only: show the latest customer delivery code to dispatchers,
// so deliveries can be completed in testing without an SMS gateway.
// The server refuses this outside developer mode and for other roles.
frappe.ui.form.on("Delivery Job", {
	refresh(frm) {
		const staff = ["Delivery Dispatcher", "Delivery Supervisor", "Delivery Manager", "System Manager"];
		if (frm.is_new() || frm.doc.status !== "Arrived" || !frappe.boot.developer_mode) return;
		if (!staff.some((r) => frappe.user.has_role(r))) return;
		frappe.call({
			method: "ledgerctrl.ledgerctrl.doctype.delivery_otp.delivery_otp.get_dev_delivery_otp",
			args: { delivery_job: frm.doc.name },
			callback(r) {
				const d = r.message;
				if (!d || !d.code) return;
				frm.set_intro(
					__("Developer mode: delivery code {0} (expires {1}). Not shown outside developer mode.", [
						`<b>${frappe.utils.escape_html(d.code)}</b>`,
						frappe.datetime.str_to_user(d.expires_at),
					]),
					"orange"
				);
			},
		});
	},
});
