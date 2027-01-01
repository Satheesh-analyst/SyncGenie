// Sales invoices and credit notes (a credit note is a Sales Invoice with "Is Return" ticked).
//
// They go to Tally on submit, with ERPNext's own figures. "Sync" sends one that is not there yet.
// With the add-on "Change values" nothing is sent on submit, and "Sync" opens this popup:
//
// Only the figures in the popup go to Tally. Quantity, rate, each tax, round off and grand total can be edited:
//   quantity or rate changed  -> taxes, round off and total are calculated again
//   a tax changed             -> round off and total are calculated again
//   round off changed         -> total follows;  total changed -> round off takes the difference
// A credit note starts with the figures that its sales invoice holds in Tally now, not with ERPNext's.
// The invoice's Additional Discount is not sent. The ERPNext document is never changed.
(() => {
    const METHOD = "syncgenie.tally.live_sync.";

    frappe.ui.form.on("Sales Invoice", {
        refresh(frm) {
            if (!frappe.boot.syncgenie?.invoices) return;
            frm.tally_sync_button = frm.doc.docstatus === 1 ? frm.add_custom_button(__("Sync"), () => frm.tally_edit ? open_popup(frm) : send_as_it_is(frm)) : null;
            if (frm.doc.docstatus) show_status(frm);
            ask_before_delete(frm);
        }
    });

    // ==================== STATUS next to the Sync button: Synced / Waiting / Not synced ====================
    async function show_status(frm) {
        const name = frm.doc.name, submitted = frm.doc.docstatus === 1;
        let voucher;
        try {
            voucher = (await frappe.call({ method: METHOD + "voucher_state", args: { invoice: name }, silent: true })).message || {};
        } catch (error) {
            return; // no status is better than an error on every invoice
        }
        const toolbar = $(frm.page.inner_toolbar);
        if (frm.doc.name !== name || frm.is_new()) return;
        frm.tally_edit = !!voucher.edit;
        const place = `${voucher.company || "Tally"}${voucher.voucher_id ? `, voucher ID ${voucher.voucher_id}` : ""}`;
        const [text, color, title] = submitted
            ? voucher.in_tally && !voucher.cancelled ? ["Synced", "green", `In Tally: ${place}`]
                : voucher.waiting ? ["Waiting", "orange", `${voucher.reason || "Tally was not available."} It is sent automatically.`]
                : voucher.reason ? ["Not synced", "red", voucher.reason] : []
            : voucher.cancel_waiting ? ["Waiting to cancel in Tally", "orange", "It is cancelled automatically when Tally is available."]
                : voucher.in_tally && voucher.cancelled ? ["Cancelled in Tally", "gray", `In Tally: ${place}`] : [];
        toolbar.find(".tally-status").remove();
        const button = $(frm.tally_sync_button || []), done = text === "Synced";
        button.prop("disabled", done).css({ opacity: done ? 0.45 : "", pointerEvents: done ? "none" : "" }).attr("title", done ? "Already in Tally" : "");
        const recent = frappe.datetime.get_minute_diff(frappe.datetime.now_datetime(), frm.doc.modified) < 2;
        if (!text && submitted && !voucher.edit && recent) setTimeout(() => { if (frm.doc.name === name && $(frm.wrapper).is(":visible")) show_status(frm); }, 4000); // just submitted: it is being sent
        if (!text) return;
        const label = $('<span class="tally-status"></span>').text(text).attr("title", title)
            .css({ alignSelf: "center", whiteSpace: "nowrap", fontSize: "12px", fontWeight: 500, margin: "0 4px", color: `var(--text-on-${color}, ${color})` });
        if (submitted && button.length) label.insertBefore(button); else label.prependTo(toolbar);
        if (color === "orange") setTimeout(() => { if (label[0].isConnected && frm.doc.name === name) show_status(frm); }, 20000); // the queue may have sent it
    }

    // ==================== SYNC without the popup ====================
    async function send_as_it_is(frm) {
        if (frm.is_dirty()) return frappe.msgprint(__("Reload the document before syncing."));
        try {
            const result = (await frappe.call({ method: METHOD + "push_configured_invoice", type: "POST", args: { payload: JSON.stringify({ sales_invoice_id: frm.doc.name, auto: 1 }) }, freeze: true, freeze_message: __("Sending to Tally...") })).message || {};
            const [text, indicator] = result.ok && result.queued ? [result.message, "orange"] : result.ok ? [`${frm.doc.name} is in Tally.`, "green"] : [result.error || "The sync failed.", "red"];
            frappe.show_alert({ message: frappe.utils.escape_html(text), indicator }, indicator === "green" ? 5 : 12);
        } finally {
            show_status(frm);
        }
    }

    // ==================== DELETE: first ask what happens to the voucher in Tally ====================
    // (Cancel needs nothing here: the server cancels the voucher in Tally and tells the user.)
    function ask_before_delete(frm) {
        if (frm.tally_delete_ready) return;
        frm.tally_delete_ready = true;
        const erpnext_delete = frm.savetrash;
        frm.savetrash = async function (...args) {
            const name = frm.doc.name;
            let voucher;
            try {
                voucher = frm.is_new() ? null : (await frappe.call({ method: METHOD + "voucher_state", args: { invoice: name } })).message;
            } catch (error) {
                return; // Frappe has shown the error; nothing is deleted
            }
            if (voucher?.in_tally && voucher.delete) { // the add-on "Delete in Tally too"
                const action = await choose_tally_action(frm, voucher);
                if (!action || frm.doc.name !== name) return;
                await frappe.call({ method: METHOD + "choose_tally_action", type: "POST", args: { invoice: name, action } });
            }
            return erpnext_delete.apply(frm, args); // ERPNext's own delete, with its own confirmation
        };
    }

    const choose_tally_action = (frm, voucher) => new Promise(resolve => {
        const escape = value => frappe.utils.escape_html(String(value ?? ""));
        const label = Number(frm.doc.is_return) ? "credit note" : "sales invoice";
        const place = `<b>${escape(voucher.company || "Tally")}</b>`;
        let action = null;
        const choose = value => () => { action = value; dialog.hide(); };
        const dialog = new frappe.ui.Dialog({
            title: `Delete ${frm.doc.name}: what about Tally?`,
            fields: [{ fieldname: "text", fieldtype: "HTML" }],
            primary_action_label: voucher.cancelled ? "Keep cancelled in Tally" : "Cancel in Tally",
            primary_action: choose("cancel"),
            secondary_action_label: "Delete in Tally",
            secondary_action: choose("delete")
        });
        dialog.fields_dict.text.$wrapper.html(`<div style="font-size:13px;line-height:1.7">
            This ${label} is in ${place}${voucher.voucher_id ? ` (voucher ID ${escape(voucher.voucher_id)})` : ""}${voucher.cancelled ? ", already cancelled there" : ""}.
            <ul style="margin:10px 0 10px 18px;padding:0">
                <li><b>${voucher.cancelled ? "Keep cancelled in Tally" : "Cancel in Tally"}</b>: the voucher number stays in Tally, marked as cancelled, without amounts.</li>
                <li><b>Delete in Tally</b>: the voucher is removed from Tally. This cannot be undone.</li>
            </ul>
            The ${label} is then deleted in ERPNext. Close this window to delete nothing.</div>`);
        dialog.onhide = () => resolve(action);
        dialog.show();
    });

    // ==================== TOTALS (in paise) ====================
    const signed_paise = value => Math.trunc(value * 100 + (value >= 0 ? 0.5 : -0.5));

    function half_up(number, divisor) { // BigInt: large invoices must not lose a paisa
        if (!divisor) return 0;
        const size = number < 0n ? -number : number;
        const value = Number((2n * size + divisor) / (2n * divisor));
        return number < 0n ? -value : value;
    }

    const line_amount = row => Math.floor((Math.round(row.qty * 1000) * Math.round(row.rate * 100) + 500) / 1000);

    function item_rates(item) {
        let rates = {};
        try { rates = JSON.parse(item.item_tax_rate || "{}"); } catch (e) { /* none */ }
        return rates;
    }

    function tax_amounts(taxes, rows, subtotal, sign) {
        const amounts = [], sum = n => amounts.slice(0, n).reduce((a, b) => a + b, 0);
        for (const tax of taxes) {
            const milli = value => BigInt(Math.round(Number(value || 0) * 1000)), rate = milli(tax.rate);
            if (Number(tax.included_in_print_rate)) throw new Error("Tax included in the item rate cannot be synced yet.");
            if (tax.charge_type === "On Net Total") {
                let total = 0n;
                for (const row of rows) {
                    const own = row.tax_rates[tax.account_head];
                    total += BigInt(line_amount(row)) * (own === undefined ? rate : milli(own));
                }
                amounts.push(half_up(total, 100000n));
            } else if (tax.charge_type === "On Previous Row Amount") {
                amounts.push(half_up(BigInt(amounts[Number(tax.row_id) - 1]) * rate, 100000n));
            } else if (tax.charge_type === "On Previous Row Total") {
                amounts.push(half_up(BigInt(subtotal + sum(Number(tax.row_id))) * rate, 100000n));
            } else if (tax.charge_type === "Actual") {
                amounts.push(sign * signed_paise(Number(tax.tax_amount || 0)));
            } else {
                throw new Error(`Tax type "${tax.charge_type}" cannot be synced yet.`);
            }
        }
        return amounts;
    }

    const sum = amounts => amounts.reduce((a, b) => a + b, 0);
    const full_rupee = exact => Math.floor((exact + 50) / 100) * 100; // below 50 paise down, 50 and above up

    function calculate(doc, rows, apply_taxes) {
        const subtotal = sum(rows.map(line_amount));
        const taxes = tax_amounts(apply_taxes ? (doc.taxes || []) : [], rows, subtotal, Number(doc.is_return) ? -1 : 1);
        return adjust({ subtotal, taxes });
    }

    // One figure typed by the user; the others follow so that the voucher always adds up
    function adjust(totals, field, value, index) {
        const taxes = [...totals.taxes];
        if (field === "tax") taxes[index] = value;
        const exact = totals.subtotal + sum(taxes);
        const round_off = field === "round_off" ? value : field === "total" ? value - exact : full_rupee(exact) - exact;
        return { subtotal: totals.subtotal, taxes, round_off, total: exact + round_off };
    }

    function valid_row(row) {
        const qty = Math.round(row.qty * 1000), rate = Math.round(row.rate * 100);
        return Number.isFinite(row.qty) && row.qty > 0 && row.qty <= 1000000 &&
            Number.isFinite(row.rate) && row.rate >= 0 && row.rate <= 1000000 &&
            Math.abs(row.qty * 1000 - qty) < 0.000001 && Math.abs(row.rate * 100 - rate) < 0.000001 &&
            Number.isSafeInteger(qty * rate + 500);
    }

    function build_payload(doc, rows, apply_taxes, t) {
        return {
            sales_invoice_id: doc.name,
            customer: doc.customer_name || doc.customer,
            items: rows.map(row => ({
                row_id: row.row_id, item_code: row.item_code, qty: row.qty, rate: row.rate, amount: line_amount(row) / 100
            })),
            subtotal: t.subtotal / 100,
            apply_taxes,
            taxes: t.taxes.map((amount, i) => ({ row_id: doc.taxes[i].name, amount: amount / 100 })),
            round_off: t.round_off / 100,
            grand_total: t.total / 100
        };
    }

    function typed_paise(text) { // "" or more than 2 decimals: null
        const paise = Math.round(Number(text) * 100);
        return String(text).trim() !== "" && Math.abs(Number(text) * 100 - paise) < 0.0001 && Number.isSafeInteger(paise) ? paise : null;
    }

    const popup_rows = doc => (doc.items || []).map(item => ({ // credit notes hold negative quantities; the popup shows them positive
        row_id: item.name, item_code: item.item_code, item_name: item.item_name,
        qty: Math.abs(Number(item.qty)), rate: Number(item.rate), tax_rates: item_rates(item)
    }));
    // Credit note: put in what its sales invoice holds in Tally. Returns the totals when the whole invoice comes back.
    function use_sent_values(rows, sent) {
        rows.forEach(row => {
            const value = sent.rows[row.row_id];
            if (!value) return void (row.unknown = true);
            row.erp = { qty: row.qty, rate: row.rate };
            Object.assign(row, value);
        });
        if (!sent.exact) return null;
        const subtotal = sum(rows.map(line_amount)), taxes = sent.exact.taxes.map(signed_paise), round_off = signed_paise(sent.exact.round_off);
        return { subtotal, taxes, round_off, total: subtotal + sum(taxes) + round_off };
    }
    // ==================== END TOTALS ====================

    const STYLE = `<style>
        .tally-config { font-size: 13px; font-weight: 500; color: var(--text-color); }
        .tally-config .company-info { font-size: 12px; color: var(--text-muted); margin-bottom: 12px; }
        .tally-config .not-linked { color: var(--red-600, #c0392b); }
        .tally-config .source { font-size: 12px; margin-bottom: 10px; }
        .tally-config .source.missing { color: var(--orange-600, #b7600b); }
        .tally-config .from-erp { font-size: 11px; color: var(--text-muted); text-align: right; margin-top: 4px; }
        .tally-config .table-wrap { overflow-x: auto; border: 1px solid var(--border-color); border-radius: 6px; }
        .tally-config table { width: 100%; min-width: 500px; border-collapse: collapse; table-layout: fixed; }
        .tally-config th, .tally-config td { padding: 10px; border-bottom: 1px solid var(--border-color); vertical-align: middle; }
        .tally-config th { background: var(--subtle-fg); font-weight: 600; font-size: 12px; }
        .tally-config tr:last-child td { border-bottom: 0; }
        .tally-config .item-code { font-weight: 600; overflow-wrap: anywhere; }
        .tally-config .item-name { font-size: 11px; color: var(--text-muted); margin-top: 4px; overflow-wrap: anywhere; }
        .tally-config .form-control { height: 32px; text-align: right; font-weight: 600; padding: 5px 8px; }
        .tally-config input[type="number"] { appearance: textfield; -moz-appearance: textfield; }
        .tally-config input::-webkit-inner-spin-button, .tally-config input::-webkit-outer-spin-button { -webkit-appearance: none; margin: 0; }
        .tally-config .amount { text-align: right; font-weight: 600; white-space: nowrap; }
        .tally-config .bottom { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 12px; margin-top: 14px; }
        .tally-config .reference { color: var(--text-muted); padding: 6px 0; }
        .tally-config .reference b { color: var(--text-color); }
        .tally-config .summary { width: 340px; max-width: 100%; margin-left: auto; }
        .tally-config .summary-row { display: flex; justify-content: space-between; align-items: center; gap: 12px; padding: 6px 0; font-weight: 600; }
        .tally-config .summary-row span:last-child { white-space: nowrap; }
        .tally-config .tax-row { padding-left: 21px; font-weight: 500; }
        .tally-config label { display: flex; align-items: center; gap: 7px; margin: 0; cursor: pointer; }
        .tally-config .summary-row .form-control { width: 130px; flex: none; }
        .tally-config .reset { font-size: 12px; font-weight: 500; }
        .tally-config .warning { color: var(--orange-600, #b7600b); text-align: right; font-size: 12px; }
        .tally-config .grand-total { border-top: 1px solid var(--border-color); font-size: 14px; padding-top: 10px; margin-top: 4px; }
        .tally-config .problem { color: var(--red-600, #c0392b); text-align: right; }
    </style>`;

    async function open_popup(frm) {
        const doc = frm.doc, escape = value => frappe.utils.escape_html(String(value ?? ""));
        if (frm.is_dirty()) return frappe.msgprint(__("Reload the document before syncing."));

        const label = Number(doc.is_return) ? "Credit Note" : "Sales Invoice";
        const rows = popup_rows(doc), taxes = doc.taxes || [];
        const tally_company = (await frappe.call({ method: METHOD + "linked_company", args: { company: doc.company } })).message || "";
        let sent = null; // credit note: the figures of its sales invoice in Tally
        if (Number(doc.is_return) && doc.return_against) {
            try {
                sent = (await frappe.call({ method: METHOD + "return_values", args: { credit_note: doc.name }, silent: true, freeze: true, freeze_message: __("Reading the invoice from Tally...") })).message;
            } catch (error) { /* told in the popup */ }
            sent = sent?.off ? null : sent?.invoice ? sent : { found: false }; // off: the switch under Doctypes
        }
        const exact_totals = sent?.found ? use_sent_values(rows, sent) : null;
        const money = paise => new Intl.NumberFormat("en-IN", { style: "currency", currency: doc.currency || "INR" }).format(paise / 100);
        const ledger = account => String(account || "").replace(/ - [^-]*$/, ""); // "Output CGST @ 9% - TWPL"

        let apply_taxes = taxes.length > 0 && (!sent?.found || sent.apply_taxes), syncing = false, payload = null, totals = null, edited = false;
        const typed_wrong = new Set(); // boxes that do not hold a valid amount

        const dialog = new frappe.ui.Dialog({
            title: `Sync ${label} to Tally`, size: "large", fields: [{ fieldname: "ui", fieldtype: "HTML" }]
        });
        const wrapper = dialog.fields_dict.ui.$wrapper;
        const amount_row = (css, text, field, index = 0) => `<div class="summary-row ${css}"><span>${text}</span>
            <input type="number" step="0.01" class="form-control" aria-label="${text}" data-total="${field}" data-index="${index}"></div>`;
        const from_erp = (row, key) => row.erp && row.erp[key] !== row[key] ? `<div class="from-erp">ERPNext: ${row.erp[key]}</div>` : "";
        const unknown = rows.filter(row => row.unknown).map(row => row.item_code);
        const source = !sent ? "" : !sent.found
            ? `<div class="source missing">The Tally values of ${escape(doc.return_against)} were not found${sent.reason ? ` (${escape(sent.reason)})` : ""}. These are the ERPNext values: check them before you sync.</div>`
            : (sent.live ? `<div class="source">Values taken from <b>${escape(doc.return_against)}</b>, as it is in Tally now.</div>`
                : `<div class="source missing">Tally could not be read (${escape(sent.reason)}). These are the values of <b>${escape(doc.return_against)}</b> as they were sent to Tally.</div>`) +
              (unknown.length ? `<div class="source missing">Not found in it, so the ERPNext value is shown: ${escape(unknown.join(", "))}. Check before you sync.</div>` : "");
        const summary = (css, text) => `<div class="summary-row ${css}"><span>${text}</span><span class="value"></span></div>`;

        wrapper.html(`${STYLE}
            <div class="tally-config">
                <div class="company-info">${escape(doc.company)} &nbsp;→&nbsp;
                    ${tally_company ? `<b>${escape(tally_company)}</b>` : '<b class="not-linked">Not linked to Tally</b>'}
                </div>
                ${source}
                <div class="table-wrap"><table>
                    <thead><tr>
                        <th style="width:8%;text-align:center">S.No</th><th style="width:36%">Item</th>
                        <th style="width:14%;text-align:right">Qty</th><th style="width:20%;text-align:right">Rate</th>
                        <th style="width:22%;text-align:right">Amount</th>
                    </tr></thead>
                    <tbody>${rows.map((row, i) => `<tr data-row="${i}">
                        <td style="text-align:center">${i + 1}</td>
                        <td><div class="item-code">${escape(row.item_code)}</div>
                            ${row.item_name && row.item_name !== row.item_code ? `<div class="item-name">${escape(row.item_name)}</div>` : ""}</td>
                        <td><input type="number" aria-label="Quantity" class="form-control" data-key="qty" min="0" step="0.001" value="${row.qty}">${from_erp(row, "qty")}</td>
                        <td><input type="number" aria-label="Rate" class="form-control" data-key="rate" min="0" step="0.01" value="${row.rate}">${from_erp(row, "rate")}</td>
                        <td class="amount"></td></tr>`).join("")}</tbody>
                </table></div>
                <div class="bottom">
                ${Number(doc.is_return) ? `<div class="reference">Reference: <b>${escape(doc.return_against || "None")}</b></div>` : ""}
                <div class="summary">
                    ${summary("subtotal", "Subtotal")}
                    ${taxes.length ? `<div class="summary-row"><label><input type="checkbox" class="apply-taxes" ${apply_taxes ? "checked" : ""}> Taxes</label></div>` : ""}
                    ${taxes.map((tax, i) => amount_row("tax-row", escape(ledger(tax.account_head)), "tax", i)).join("")}
                    ${amount_row("round-off", "Round Off", "round_off")}
                    ${amount_row("grand-total", "Grand Total", "total")}
                    <div style="text-align:right"><a href="#" class="reset">Calculate again</a></div>
                    <div class="warning"></div>
                    <div class="problem" role="alert"></div>
                </div>
                </div>
            </div>`);

        const large_round_off = () => totals && Math.abs(totals.round_off) > 100
            ? `Round Off is ${money(totals.round_off)}, more than ₹1.` : "";

        function recalculate() { // quantity, rate or the Taxes tick changed: every figure below is calculated again
            totals = null;
            edited = false;
            typed_wrong.clear();
            show();
        }

        function show(typing) { // typing: the box being typed in, left as it is
            payload = null;
            let problem = "";
            rows.forEach((row, i) => {
                const good = valid_row(row);
                if (!good && !problem) problem = `Check quantity and rate in row ${i + 1}.`;
                wrapper.find(`tr[data-row="${i}"] .amount`).text(good ? money(line_amount(row)) : "--");
            });
            if (!problem && !totals) {
                try { totals = calculate(doc, rows, apply_taxes); } catch (error) { problem = error.message; }
            }
            if (!problem && typed_wrong.size) problem = `Check ${[...typed_wrong].map(box => box.getAttribute("aria-label")).join(", ")}: enter an amount with up to 2 decimals.`;
            if (!problem && totals.total <= 0) problem = "The Grand Total must be more than zero.";
            if (!problem && Number(doc.is_return) && !doc.return_against) problem = "Return Against is empty in this credit note.";
            if (!problem) payload = build_payload(doc, rows, apply_taxes, totals);

            wrapper.find(".subtotal .value").text(totals ? money(totals.subtotal) : "--");
            wrapper.find(".tax-row").toggle(apply_taxes);
            wrapper.find("input[data-total]").each((i, box) => {
                if (box === typing || typed_wrong.has(box)) return;
                const { total: field, index } = box.dataset;
                const value = !totals ? null : field === "tax" ? totals.taxes[index] : totals[field];
                box.value = value == null ? "" : (value / 100).toFixed(2);
            });
            wrapper.find("input[data-total]").prop("disabled", !totals || syncing);
            wrapper.find(".reset").toggle(edited);
            wrapper.find(".warning").text(problem ? "" : large_round_off());
            wrapper.find(".problem").text(problem);
            dialog.get_primary_btn().prop("disabled", !payload || syncing);
        }

        wrapper.on("input", "input[data-key]", function () {
            rows[$(this).closest("tr").data("row")][this.dataset.key] = this.value === "" ? NaN : Number(this.value);
            recalculate();
        });
        wrapper.on("input", "input[data-total]", function () {
            const value = typed_paise(this.value);
            edited = true;
            if (value === null) {
                typed_wrong.add(this);
            } else {
                // round off and total are calculated from this box now, also when one of them held a wrong entry
                [this, ...wrapper.find(".round-off input, .grand-total input")].forEach(box => typed_wrong.delete(box));
                totals = adjust(totals, this.dataset.total, value, Number(this.dataset.index));
            }
            show(this);
        });
        wrapper.on("change", "input[data-total]", () => show()); // leaving the box: 270.1 -> 270.10
        wrapper.on("wheel", "input[type=number]", function () { this.blur(); }); // scrolling must not change an amount
        wrapper.find(".apply-taxes").on("change", function () { apply_taxes = this.checked; recalculate(); });
        wrapper.find(".reset").on("click", event => { event.preventDefault(); if (!syncing) recalculate(); });

        const lines = pairs => `<div style="font-size:13px;line-height:1.9">${pairs.map(([k, v]) => `${k}: <b>${escape(v)}</b>`).join("<br>")}</div>`;
        const confirm_sync = () => new Promise(resolve => {
            const box = frappe.confirm(
                `Send this ${label.toLowerCase()} to Tally?<br><br>` +
                lines([["Tally company", tally_company], [label, doc.name], ["Grand Total", money(Math.round(payload.grand_total * 100))]]) +
                (large_round_off() ? `<br><b>${large_round_off()}</b>` : "") +
                `<br>The document in ERPNext stays unchanged.`,
                () => resolve(true), () => resolve(false));
            box?.$wrapper?.one("hidden.bs.modal", () => resolve(false));
        });

        dialog.set_primary_action(__("Sync"), async () => {
            if (syncing || !payload) return;
            if (!tally_company) {
                return frappe.msgprint({ title: "Company not linked", indicator: "red", message: `${escape(doc.company)} is not linked to a Tally company. Nothing was sent. A SyncGenie Manager can link it in SyncGenie > Link companies.` });
            }
            const button = dialog.get_primary_btn(), inputs = wrapper.find("input"), sending = payload;
            syncing = true;
            button.prop("disabled", true);
            inputs.prop("disabled", true);
            try {
                if (!await confirm_sync()) return;
                button.text("Syncing...");
                const result = (await frappe.call({
                    method: METHOD + "push_configured_invoice", type: "POST", args: { payload: JSON.stringify(sending) }
                })).message;
                if (!result) throw new Error("No reply from the server.");

                if (result.ok && result.queued) {
                    dialog.hide();
                    frappe.msgprint({ title: "Waiting for Tally", indicator: "orange", message: escape(result.message) });
                } else if (result.ok) {
                    dialog.hide();
                    frappe.msgprint({
                        title: result.recovered ? `${label} was already in Tally` : `${label} sent to Tally`, indicator: "green",
                        message: (result.recovered ? "The earlier try had reached Tally, so nothing was sent again.<br><br>" : "") + lines([["Tally company", result.tally_company], [label, doc.name], ["Voucher type", result.voucher_type],
                            ["Voucher ID", result.tally_voucher_id || "Not returned"], ["Grand Total", money(Math.round(result.rounded_total * 100))]])
                    });
                } else {
                    frappe.msgprint({
                        title: "Not sent to Tally", indicator: "red",
                        message: `${escape(result.error || "The sync failed.")}<br><br>` + (result.voucher_attempted === false
                            ? "Nothing was sent. Fix this, then try again."
                            : `Check in Tally whether ${escape(doc.name)} is there before you try again.`)
                    });
                }
            } catch (error) {
                console.error("Tally sync:", error);
                frappe.msgprint({
                    title: "Not confirmed by Tally", indicator: "red",
                    message: `${escape(error.message || "The server did not reply.")}<br><br>Check in Tally whether ${escape(doc.name)} is there before you try again.`
                });
            } finally {
                syncing = false;
                show_status(frm);
                button.text(__("Sync"));
                inputs.prop("disabled", false);
                show();
            }
        });

        if (exact_totals && exact_totals.taxes.length === (apply_taxes ? taxes.length : 0)) {
            totals = exact_totals; // the whole invoice comes back: the same taxes, round off and total as in Tally
            try { edited = JSON.stringify(calculate(doc, rows, apply_taxes)) !== JSON.stringify(totals); } catch (error) { edited = true; }
        }
        dialog.show();
        show();
    }
})();
