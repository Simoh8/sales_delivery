// Delivery Note form (ledgerctrl, Feature F).
// - "Deliver to customer" is opt-in; Delivery Settings can tick it on new notes.
// - "Charge delivery fee" keeps one delivery-charge item row in step (the
//   server enforces the same in before_validate).
// - "Create Delivery Job" for submitted notes without a job (dispatcher roles).
// This script never closes or saves a submitted Delivery Note.

const LC_METHOD = 'ledgerctrl.ledgerctrl.delivery_jobs.';

function lcContext(frm, force) {
	const key = frm.doc.__islocal ? '__new__' : frm.doc.name;
	if (!force && frm.__lc_ctx && frm.__lc_ctx_key === key) return Promise.resolve(frm.__lc_ctx);
	return frappe
		.call({ method: LC_METHOD + 'get_delivery_note_context', args: { delivery_note: frm.doc.__islocal ? null : frm.doc.name } })
		.then((r) => {
			frm.__lc_ctx = r.message || {};
			frm.__lc_ctx_key = key;
			return frm.__lc_ctx;
		});
}

function lcRemoveRows(frm, itemCode) {
	(frm.doc.items || [])
		.filter((r) => r.item_code === itemCode)
		.forEach((r) => {
			const gridRow = frm.get_field('items').grid.grid_rows_by_docname[r.name];
			if (gridRow) gridRow.remove();
		});
	frm.refresh_field('items');
}

async function lcSyncFeeRow(frm) {
	if (frm.doc.docstatus !== 0 || frm.doc.is_return) return;
	const ctx = await lcContext(frm);
	const item = ctx.delivery_charge_item;
	if (!item) return;
	const charging = frm.doc.custom_deliver_to_customer && frm.doc.custom_charge_delivery_fee;
	if (!charging) {
		lcRemoveRows(frm, item);
		return;
	}
	const fee = flt(frm.doc.custom_delivery_fee);
	let row = (frm.doc.items || []).find((r) => r.item_code === item);
	if (!row) {
		row = frm.add_child('items');
		await frappe.model.set_value(row.doctype, row.name, 'item_code', item);
	}
	// ERPNext fetches item details asynchronously; set qty/rate after that.
	setTimeout(() => {
		frappe.model.set_value(row.doctype, row.name, { qty: 1, rate: fee });
		frm.refresh_field('items');
	}, 600);
}

frappe.ui.form.on('Delivery Note', {
	onload(frm) {
		if (!frm.doc.__islocal || frm.doc.is_return) return;
		lcContext(frm).then((ctx) => {
			if (ctx.deliver_by_default && !frm.doc.custom_deliver_to_customer) {
				frm.set_value('custom_deliver_to_customer', 1);
			}
		});
	},

	refresh(frm) {
		if (frm.doc.docstatus !== 1 || frm.doc.is_return) return;
		lcContext(frm, true).then((ctx) => {
			if (ctx.job) {
				frm.add_custom_button(__('Delivery Job {0}', [ctx.job.name]), () =>
					frappe.set_route('Form', 'Delivery Job', ctx.job.name)
				);
			} else if (ctx.can_create_job) {
				frm.add_custom_button(__('Create Delivery Job'), () => {
					frappe.call({
						method: LC_METHOD + 'create_delivery_job',
						args: { delivery_note: frm.doc.name },
						freeze: true,
						callback(r) {
							if (r.message && r.message.delivery_job) {
								frappe.show_alert({ message: __('Delivery Job {0} created', [r.message.delivery_job]), indicator: 'green' });
								frappe.set_route('Form', 'Delivery Job', r.message.delivery_job);
							}
						},
					});
				});
			}
		});
	},

	custom_deliver_to_customer(frm) {
		if (!frm.doc.custom_deliver_to_customer && frm.doc.custom_charge_delivery_fee) {
			frm.set_value('custom_charge_delivery_fee', 0);
		}
		lcSyncFeeRow(frm);
	},

	async custom_charge_delivery_fee(frm) {
		if (!frm.doc.custom_charge_delivery_fee) {
			lcSyncFeeRow(frm);
			return;
		}
		const ctx = await lcContext(frm);
		if (!ctx.delivery_charge_item) {
			frappe.msgprint({
				title: __('No delivery charge item'),
				message: __('Set a Delivery charge item in Delivery Settings before charging a delivery fee.'),
				indicator: 'orange',
			});
			frm.set_value('custom_charge_delivery_fee', 0);
			return;
		}
		if (!flt(frm.doc.custom_delivery_fee) && ctx.default_delivery_fee) {
			await frm.set_value('custom_delivery_fee', ctx.default_delivery_fee);
		}
		lcSyncFeeRow(frm);
	},

	custom_delivery_fee(frm) {
		lcSyncFeeRow(frm);
	},
});
