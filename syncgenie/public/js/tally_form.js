// "Sync" button and its status on every form whose DocType goes to Tally through a mapping (Documents > More documents).
// Sales invoices and credit notes have their own popup: sales_invoice.js.
(() => {
	const API = "syncgenie.api.";
	let documents = frappe.boot.syncgenie?.doctypes || [], asked = 0;

	// The list is asked again now and then, so a mapping works as soon as it is switched on, without reloading the desk
	async function load_documents() {
		if (Date.now() - asked < 30000) return;
		asked = Date.now();
		try {
			documents = (await frappe.call({ method: API + "form_documents", type: "GET", silent: true })).message || documents;
		} catch (e) { /* the list we have stays */ }
	}

	const TEXT = { synced: ["Synced", "green"], sending: ["Sending", "orange"], failed: ["Not synced", "red"], cancelled: ["Cancelled in Tally", "gray"] };

	async function draw(frm, tries = 0) {
		const name = frm.doc.name, doctype = frm.doctype;
		let state;
		try {
			state = (await frappe.call({ method: API + "document_state", type: "GET", args: { doctype, name }, silent: true })).message || {};
		} catch (e) {
			return; // no button is better than an error on every form
		}
		if (frm.doc.name !== name || frm.doctype !== doctype || frm.is_new()) return;
		const toolbar = $(frm.page.inner_toolbar), can_send = !frm.meta.is_submittable || frm.doc.docstatus === 1;
		toolbar.find(".tally-status, .tally-send").remove();
		if (!state.applies && !state.state) return;
		let button = null;
		if (state.applies && can_send) {
			button = $(frm.add_custom_button(__("Sync"), () => send(frm))).addClass("tally-send");
			// a voucher cannot change after submit, a customer or supplier can
			const done = state.state === "synced" && !!frm.meta.is_submittable;
			button.prop("disabled", done).css({ opacity: done ? 0.45 : "", pointerEvents: done ? "none" : "" });
		}
		const [text, color] = TEXT[state.state] || [];
		if (text) {
			const place = [state.company, state.voucher_id && `voucher ID ${state.voucher_id}`].filter(Boolean).join(", ");
			const label = $('<span class="tally-status"></span>').text(__(text))
				.attr("title", state.state === "failed" ? state.message + (state.again ? " It is tried again every 10 minutes." : "") : place)
				.css({ alignSelf: "center", whiteSpace: "nowrap", fontSize: "12px", fontWeight: 500, margin: "0 4px", color: `var(--text-on-${color}, ${color})` });
			if (button) label.insertBefore(button); else label.prependTo(toolbar);
		}
		// sent in the background after save or submit: look again until it is done
		const recent = frappe.datetime.get_minute_diff(frappe.datetime.now_datetime(), frm.doc.modified) < 3;
		if (tries < 8 && (state.state === "sending" || (!state.state && recent))) {
			setTimeout(() => { if (frm.doc.name === name && !frm.is_dirty() && $(frm.wrapper).is(":visible")) draw(frm, tries + 1); }, 4000);
		}
	}

	function send(frm) {
		if (frm.is_dirty()) return frappe.msgprint(__("Save your changes first."));
		frappe.call({ method: API + "send", type: "POST", args: { doctype: frm.doctype, name: frm.docname }, freeze: true, freeze_message: __("Sending to Tally...") }).then((r) => {
			const rows = r.message || [], bad = rows.some((x) => !["Success", "Skipped"].includes(x.status));
			frappe.msgprint({ title: bad ? __("Not sent to Tally") : __("Tally"), indicator: bad ? "red" : "green", message: rows.map((x) => frappe.utils.escape_html(x.message)).join("<br>") });
			draw(frm, 8);
		});
	}

	$(document).on("form-refresh", async (e, frm) => {
		if (!frm || frm.is_new() || frm.doctype === "Sales Invoice") return;
		if (documents.includes(frm.doctype)) { load_documents(); return draw(frm); }
		await load_documents();
		if (documents.includes(frm.doctype)) draw(frm);
	});
})();
