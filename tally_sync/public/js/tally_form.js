// "Send to Tally" button on every form whose DocType has a mapping that is switched on
$(document).on("form-refresh", (e, frm) => {
	const on = (frappe.boot.tally_sync?.doctypes || []).includes(frm.doctype);
	if (!on || frm.is_new() || frm.doc.docstatus === 2 || (frm.meta.is_submittable && frm.doc.docstatus !== 1)) return;
	frm.add_custom_button(__("Send to Tally"), () => {
		if (frm.is_dirty()) return frappe.msgprint(__("Save your changes first."));
		frappe.call({
			method: "tally_sync.api.send",
			args: { doctype: frm.doctype, name: frm.docname },
			freeze: true,
			freeze_message: __("Sending to Tally..."),
		}).then((r) => {
			const rows = r.message || [];
			const bad = rows.some((x) => !["Success", "Skipped"].includes(x.status));
			frappe.msgprint({
				title: bad ? __("Not sent to Tally") : __("Tally"),
				indicator: bad ? "red" : "green",
				message: rows.map((x) => frappe.utils.escape_html(x.message)).join("<br>"),
			});
		});
	});
});
