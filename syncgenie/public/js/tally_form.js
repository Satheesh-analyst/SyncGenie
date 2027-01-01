// "Sync" button and its status on every form whose DocType goes to Tally through a mapping (Doctypes).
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
			button = $(frm.add_custom_button(__("Sync"), () => state.edit ? change_values(frm) : send(frm))).addClass("tally-send");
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
		if (tries < 8 && (state.state === "sending" || (!state.state && recent && !state.edit))) {
			setTimeout(() => { if (frm.doc.name === name && !frm.is_dirty() && $(frm.wrapper).is(":visible")) draw(frm, tries + 1); }, 4000);
		}
	}

	// The add-on "Change values": the voucher's figures, each number in a box. ERPNext's document stays as it is.
	async function change_values(frm) {
		if (frm.is_dirty()) return frappe.msgprint(__("Save your changes first."));
		const forms = (await frappe.call({ method: API + "send_form", type: "GET", args: { doctype: frm.doctype, name: frm.docname }, freeze: true })).message || [];
		if (!forms.length) return send(frm);
		const esc = (v) => frappe.utils.escape_html(String(v ?? "")), paise = (v) => Math.round(Number(v || 0) * 100);
		const box = (f, s, r, field, value) => `<input type="number" step="any" class="form-control" style="text-align:right;height:30px;min-width:90px" aria-label="${esc(field.label)}" data-at="${f}|${s.key}|${r}|${field.key}" value="${value}">`;
		const cell = (f, s, r, field) => field.number ? box(f, s, r, field, s.rows[r][field.key]) : esc(s.rows[r][field.key]);
		const html = forms.map((form, f) => `<div style="margin-bottom:18px"><div style="font-weight:600;margin-bottom:8px">${esc(form.target)} <span class="text-muted" style="font-weight:400">${esc(form.company)} → ${esc(form.tally_company) || "not linked to Tally"}</span></div>
			${form.sections.map((s) => s.table
				? `<div style="overflow-x:auto;margin-bottom:10px"><div class="text-muted" style="margin-bottom:4px">${esc(s.label)}</div><table class="table table-bordered" style="margin:0"><thead><tr>${s.fields.map((x) => `<th>${esc(x.label)}</th>`).join("")}</tr></thead><tbody>${s.rows.map((_, r) => `<tr>${s.fields.map((x) => `<td>${cell(f, s, r, x)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`
				: `<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:10px;margin-bottom:10px">${s.fields.map((x) => `<div><div class="text-muted" style="font-size:12px">${esc(x.label)}</div>${cell(f, s, 0, x)}</div>`).join("")}</div>`).join("")}</div>`).join("");
		const dialog = new frappe.ui.Dialog({
			title: __("Values for Tally: {0}", [frm.docname]), size: "extra-large", fields: [{ fieldname: "ui", fieldtype: "HTML" }], primary_action_label: __("Sync"),
			primary_action: async () => {
				const values = read();
				if (!values) return frappe.show_alert({ message: __("Every box needs a number."), indicator: "red" });
				dialog.disable_primary_action();
				try { await send(frm, values); dialog.hide(); } finally { dialog.enable_primary_action(); }
			},
		});
		const wrapper = dialog.fields_dict.ui.$wrapper;
		wrapper.html(`${html}<div class="text-muted" style="font-size:12px">A new quantity changes the amount of its line, and the total follows. Taxes are not calculated again: change them here too if needed. ERPNext stays as it is.</div>`);
		const input = (f, s, r, k) => wrapper.find("input").get().find((x) => x.dataset.at === [f, s, r, k].join("|"));
		function read() { // only the boxes that were changed make it a changed voucher
			const all = {}; let good = true, changed = false;
			wrapper.find("input").each((_, x) => {
				const [f, s, r, k] = x.dataset.at.split("|"), value = Number(x.value), form = (all[forms[f].mapping] ||= {}), rows = (form[s] ||= []);
				if (x.value.trim() === "" || !Number.isFinite(value)) good = false;
				(rows[r] ||= {})[k] = value;
				changed ||= value !== Number(x.defaultValue);
			});
			return good ? (changed ? all : {}) : null;
		}
		wrapper.on("input", "input", function () {
			const [f, s, r, k] = this.dataset.at.split("|"), form = forms[f], part = (key) => form.sections.find((x) => x.key === key);
			if (s === "items" && k === "qty") {
				const row = part("items").rows[r], amount = input(f, s, r, "amount");
				if (amount && Number(row.qty)) amount.value = (Math.round(Number(row.amount) / Number(row.qty) * Number(this.value) * 100) / 100).toFixed(2);
			}
			const total = input(f, "main", 0, "total");
			if (!total || this === total || !part("items")) return; // payments and journals: the server checks that both sides agree
			const sum = (key) => (part(key)?.rows || []).reduce((all, _, i) => all + paise(input(f, key, i, "amount")?.value), 0), one = (key) => paise(input(f, "adjust", 0, key)?.value);
			total.value = ((sum("items") + sum("ledgers") - one("discount") + one("round_off")) / 100).toFixed(2);
		});
		dialog.show();
	}

	function send(frm, values) {
		if (frm.is_dirty()) return frappe.msgprint(__("Save your changes first."));
		return frappe.call({ method: API + "send", type: "POST", args: { doctype: frm.doctype, name: frm.docname, values: JSON.stringify(values || {}) }, freeze: true, freeze_message: __("Sending to Tally...") }).then((r) => {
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
