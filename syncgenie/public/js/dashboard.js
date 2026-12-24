/* SyncGenie: the page frame and the dashboard (overview, reconciliation, history, company status).
   Plain JavaScript, so no build step is needed. The setup screens are in setup.js, loaded for managers only. */
(() => {
    "use strict";
    const API = "/api/method/syncgenie.tally.dashboard.get_data";
    const SITE = document.body.dataset.site || location.hostname;
    const $ = (selector, root = document) => root.querySelector(selector);
    const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
    const esc = value => String(value ?? "").replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
    const money = value => value == null ? "" : Number(value).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    const two = number => String(number).padStart(2, "0");
    const day = value => /^\d{4}-\d\d-\d\d/.test(value || "") ? value.slice(8, 10) + "-" + value.slice(5, 7) + "-" + value.slice(0, 4) : esc(value);
    const clock = value => {
        const found = /^(\d{1,2}):(\d\d)/.exec(value || "");
        return found ? `${two(found[1] % 12 || 12)}:${found[2]} ${found[1] < 12 ? "AM" : "PM"}` : "";
    };
    const when = value => `${day(value)} ${clock(value.slice(11))}`;
    const iso = date => `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())}`;
    const now = () => { const d = new Date(); return `${day(iso(d))} ${clock(`${d.getHours()}:${two(d.getMinutes())}`)}`; };
    const many = (number, one, more = one + "s") => `${number} ${number === 1 ? one : more}`;
    const group_by = (rows, key) => rows.reduce((map, row) => map.set(key(row), [...(map.get(key(row)) || []), row]), new Map());

    const ARROW = '<svg class="arrow" viewBox="0 0 24 24"><path d="M9 5l7 7-7 7"/></svg>';
    // The document types on top: name, plural, ERPNext address, icon
    const TYPES = {
        "Sales Invoice": ["Sales Invoices", "sales-invoice", '<path d="M6 3h12v18l-3-2-3 2-3-2-3 2zM9 8h6M9 12h6"/>'],
        "Credit Note": ["Credit Notes", "sales-invoice", '<path d="M6 3h12v18l-3-2-3 2-3-2-3 2zM15 10H9M11 7.5L8.5 10l2.5 2.5"/>'],
        Customer: ["Customers", "customer", '<circle cx="12" cy="8" r="3.6"/><path d="M4.8 20c.6-4 3.4-6 7.2-6s6.600 2 7.2 6"/>'],
        Item: ["Items", "item", '<path d="M12 3l8 4.300v9.400L12 21l-8-4.300V7.300zM4 7.300l8 4.400 8-4.400M12 11.700V21"/>'],
    };
    const OTHER = '<path d="M7 3h7l4 4v14H7zM14 3v4h4M10 12h5M10 16h5"/>';
    const type_info = type => TYPES[type] || [type.endsWith("y") ? type.slice(0, -1) + "ies" : type + "s", type.toLowerCase().replace(/ /g, "-"), OTHER];
    const address = (type, name) => `/app/${type_info(type)[1]}/${encodeURIComponent(name)}`;
    const link = (type, name) => `<a href="${address(type, name)}">${esc(name)}</a>`;
    const notice = html => `<div class="notice">${html}</div>`;
    const badge = (css, text) => `<span class="badge ${css}">${esc(text)}</span>`;

    // columns: [label, css]; a serial number is added in front
    const table = (columns, rows) => `<div class="table"><table><thead><tr><th class="no">S.No.</th>${columns.map(([label, css]) => `<th class="${css || ""}">${label}</th>`).join("")}</tr></thead>
        <tbody>${rows.map((cells, n) => `<tr><td class="no" data-label="S.No."><div>${n + 1}</div></td>${cells.map((html, i) =>
            `<td class="${columns[i][1] || ""}${html ? "" : " empty"}" data-label="${columns[i][0]}"><div>${html}</div></td>`).join("")}</tr>`).join("")}</tbody></table></div>`;

    // A section that opens and closes; it stays as the user left it
    const closed = new Set();
    const block = (key, title, count, css, note, html) => `<div class="block"><button class="block_head" type="button" data-block="${esc(key)}" aria-expanded="${!closed.has(key)}">
        <h3>${esc(title)}</h3><span class="pill ${css}">${count}</span><span class="small">${note}</span>${ARROW}</button><div class="fold ${closed.has(key) ? "" : "open"}"><div>${html}</div></div></div>`;
    const stats = figures => `<div class="stats">${figures.map(([label, value, below, css]) => `<div class="stat"><span>${label}</span><strong class="${css || ""}">${value}</strong><div class="small">${below}</div></div>`).join("")}</div>`;

    async function request(url, options = {}) {
        let response, body;
        try {
            response = await fetch(url, { credentials: "same-origin", ...options, headers: { Accept: "application/json", ...options.headers } });
        } catch (error) {
            throw new Error("ERPNext did not reply. Check the connection and try again.");
        }
        try { body = await response.json(); } catch (error) { body = {}; }
        if (response.ok) return body.message;
        let text = "";
        try { text = JSON.parse(body._server_messages).map(message => JSON.parse(message).message).join(" "); } catch (e) { /* no message sent */ }
        text = new DOMParser().parseFromString(text, "text/html").body.textContent.trim();
        const error = new Error(text && response.status !== 401 ? text : [401, 403].includes(response.status) ? "Your sign-in ended, or you have no permission for this. Reload the page and sign in again."
            : "ERPNext could not do this. See its Error Log.");
        error.login = !text && [401, 403].includes(response.status);
        throw error;
    }
    const call = (action, args = {}) => request(API + "?" + new URLSearchParams({ action, ...args }));
    const api = (method, args = {}) => request(`/api/method/syncgenie.api.${method}`, {
        method: "POST", body: JSON.stringify(args), headers: { "Content-Type": "application/json", "X-Frappe-CSRF-Token": document.body.dataset.csrf } });

    function toast(message, bad) {
        const box = document.createElement("div");
        box.className = "toast" + (bad ? " bad" : "");
        box.textContent = message;
        $("#toasts").append(box);
        setTimeout(() => box.remove(), bad ? 9000 : 4000);
    }
    // A question with one action; true when the user agrees
    const ask = (title, text, action, danger) => new Promise(resolve => {
        const box = document.createElement("dialog");
        box.innerHTML = `<h2>${esc(title)}</h2><p>${esc(text)}</p><form method="dialog" class="row"><button class="btn" value="">Cancel</button><button class="btn ${danger ? "danger" : "pri"}" value="yes">${esc(action)}</button></form>`;
        box.addEventListener("close", () => { box.remove(); resolve(box.returnValue === "yes"); });
        document.body.append(box);
        box.showModal();
    });
    // The panel on the right
    let panel_from = null;
    function panel(title, html) {
        if (!$(".drawer")) {
            panel_from = document.activeElement;
            document.body.insertAdjacentHTML("beforeend", '<div class="veil" data-do="close_panel"></div><aside class="drawer" role="dialog" aria-modal="true" tabindex="-1"></aside>');
        }
        $(".drawer").setAttribute("aria-label", title);
        $(".drawer").innerHTML = `<div class="row" style="margin-bottom:14px"><h2 class="grow" style="font-size:20px">${esc(title)}</h2><button class="ico" type="button" data-do="close_panel" aria-label="Close">✕</button></div>${html}`;
        $(".drawer").focus();
    }
    function close_panel() {
        $$(".veil, .drawer").forEach(part => part.remove());
        if (panel_from?.isConnected) panel_from.focus();
        panel_from = null;
    }
    const pretty_xml = text => esc(String(text).replace(/></g, ">\n<"));

    // Saves the rows on screen as a file for Excel
    function save_csv(name, titles, rows) {
        const cell = value => {
            let text = String(value ?? "");
            if (typeof value !== "number" && /^[=+\-@\t\r]/.test(text)) text = "'" + text; // Excel must not run it as a formula
            return `"${text.replace(/"/g, '""')}"`;
        };
        const file = new Blob(["\ufeff" + [titles, ...rows].map(row => row.map(cell).join(",")).join("\r\n")], { type: "text/csv;charset=utf-8" });
        const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(file), download: name });
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 5000);
    }

    // The highlight slides from the chosen button to the next one. change() makes the choice.
    function glide(chosen_one, change) {
        const from = $(chosen_one)?.getBoundingClientRect();
        change();
        const button = $(chosen_one), to = button?.getBoundingClientRect();
        if (!from?.width || !to?.width || from.x === to.x && from.y === to.y) return;
        button.animate([{ transform: `translate(${from.x - to.x}px, ${from.y - to.y}px)`, width: from.width + "px", height: from.height + "px" }, { transform: "none", width: to.width + "px", height: to.height + "px" }],
            { duration: 420, easing: "cubic-bezier(.3, .9, .3, 1)", pseudoElement: "::before" });
    }
    let turn = ""; // the side the next content comes from: right, left or none

    // Puts new content in a page with a short fade
    function put(tab, html) {
        const box = $(`#${tab} .result`);
        box.classList.remove("busy");
        box.innerHTML = `<div class="show ${turn}">${html}</div>`;
        turn = "";
    }
    const failed = error => notice(`<span class="text_problem">${esc(error.message)}</span>` + (error.login ? ` <a href="/login?redirect-to=${encodeURIComponent(location.pathname)}">Sign in</a>` : ""));
    const bones = `<div class="notice" role="status" aria-label="Loading">${'<div class="bone"></div>'.repeat(6)}</div>`;

    // Runs one request for a page; only the newest one is shown. Old content stays, dimmed, until then.
    const newest = {};
    async function load(tab, work) {
        const box = $(`#${tab} .result`), button = $(`#${tab} .primary, #${tab} .title .btn`), mine = newest[tab] = {};
        button.disabled = true;
        if ($(".block", box)) box.classList.add("busy"); else box.innerHTML = bones;
        try {
            const show = await work();
            if (newest[tab] === mine) show();
        } catch (error) {
            if (newest[tab] === mine) put(tab, failed(error));
        } finally {
            if (newest[tab] === mine) button.disabled = false;
        }
    }

    let about = { manager: false, live: 1, ready: true, companies: [] }; // from the server, before the first screen

    // What is chosen on each page
    const chosen = {
        reconcile: { type: "Sales Invoice", key: "", search: "" },
        history: { type: "Sales Invoice", key: "", search: "", view: "document", company: "" },
    };

    // Keeps the focus where it was when a list is drawn again
    function draw(box, html) {
        const old = box.contains(document.activeElement) ? document.activeElement.dataset.key : null;
        box.innerHTML = html;
        if (old != null) $$("[data-key]", box).find(button => button.dataset.key === old)?.focus();
    }
    // The document types on top: [type, count text, is it a problem]
    function draw_types(tab, types) {
        const box = $(`#${tab} .types`), buttons = $$(".type", box);
        glide(`#${tab} .type[aria-pressed="true"]`, () => {
            if (buttons.length !== types.length || buttons.some((button, n) => button.dataset.key !== types[n][0])) { draw(box, types.map(([type, text, bad]) => `<button class="type" type="button" data-key="${type}" aria-pressed="${type === chosen[tab].type}">
        <span class="icon"><svg viewBox="0 0 24 24">${type_info(type)[2]}</svg></span><span><strong>${type_info(type)[0]}</strong><span class="small${bad ? " bad" : ""}">${text}</span></span></button>`).join("")); return; }
            types.forEach(([type, text, bad], n) => { // only the choice and the counts change: the colours fade
                buttons[n].setAttribute("aria-pressed", type === chosen[tab].type);
                const small = $(".small", buttons[n]);
                small.textContent = text;
                small.classList.toggle("bad", !!bad);
            });
        });
    }
    // The list under a sidebar entry: [key, label, count, colour]
    const draw_side = (tab, items) => glide(`[data-fold="${tab}"] .item[aria-pressed="true"]`, () => draw($(`[data-fold="${tab}"] ul`), items.map(([key, label, count, css]) => `<li><button class="item" type="button" data-key="${esc(key)}" aria-pressed="${key === chosen[tab].key}">
        <span class="dot ${css || ""}"></span>${esc(label)}${count == null ? "" : `<b>${count}</b>`}</button></li>`).join("")));

    const has = (row, words) => !words || Object.values(row).join(" ").toLowerCase().includes(words.toLowerCase());

    // ---------------------------------------------------------------- Company status
    let companies = null, companies_time = "";
    const STATES = { open: ["ok", "Up"], closed: ["problem", "Not up"], several: ["problem", "Up more than once"], unknown: ["info", "Not known"] };

    const load_companies = () => load("companies", async () => {
        try {
            companies = await call("companies");
        } catch (error) {
            $(".tally").innerHTML = '<span class="dot"></span><span>Tally not checked</span>';
            companies_time = "";
            throw error;
        }
        companies_time = now();
        const open = companies.linked.filter(row => row.state === "open").length;
        $(".tally").innerHTML = companies.error ? '<span class="dot problem"></span><span>Tally did not answer</span>'
            : `<span class="dot ok"></span><span>Tally connected, ${open} of ${companies.linked.length} companies up</span>`;
        show_overview();
        return show_companies;
    });

    function show_companies() {
        const c = companies, list = names => names.map(name => `<div>${esc(name)}</div>`).join(""), up = c.linked.filter(row => row.state === "open").length;
        $('[data-fold="companies"] ul').innerHTML = c.linked.map(row =>
            `<li class="item"><span class="dot ${STATES[row.state][0]}"></span>${esc(row.erpnext[0] || row.tally)}<b>${STATES[row.state][1]}</b></li>`).join("");
        put("companies", (c.error ? `<div class="line">${notice(`<span class="text_problem">Tally did not answer.</span> ${esc(c.error)}`)}</div>` : "") +
            stats([["Tally", c.error ? "No answer" : "Connected", `Checked ${companies_time}`, c.error ? "text_problem" : ""], ["Up", up, `of ${c.linked.length} linked companies`],
                ["Not up", c.linked.length - up, "Open them in Tally to sync"], ["Waiting to be sent", c.waiting, "Sent every 10 minutes"]]) +
            block("linked", "Linked companies", c.linked.length, "", "", table([["ERPNext company", "name"], ["Company in Tally"], ["Status"]], c.linked.map(row =>
                [list(row.erpnext) || '<span class="small">Not in ERPNext</span>', list(row.open.length ? row.open : [row.tally]), badge(...STATES[row.state])]))) +
            (c.other_open.length ? block("other", "Up in Tally, not linked to ERPNext", c.other_open.length, "", "", `<div class="names">${list(c.other_open)}</div>`) : "") +
            (c.not_linked.length ? block("unlinked", "In ERPNext, not linked to Tally", c.not_linked.length, "", "Nothing of these is sent to Tally", `<div class="names">${list(c.not_linked)}</div>`) : ""));
    }

    // ---------------------------------------------------------------- Reconciliation
    let compared = null, compared_time = "";
    const LEVELS = [["problem", "Needs checking", "ERPNext and Tally do not agree"], ["info", "For your information", "No error, but good to know"], ["ok", "In order", "ERPNext and Tally agree"]];
    const SENT = { not_sent: "Not sent", unknown: "Sent, amount not known" };
    const type_of = row => row.mapped ? row.type : /credit/i.test(row.type) ? "Credit Note" : "Sales Invoice";
    const value = (amount, below, bad) => (amount == null ? "" : `<div class="amount${bad ? " bad" : ""}">${money(amount)}</div>`) + `<div class="small">${below}</div>`;

    const load_reconcile = () => load("reconcile", async () => {
        compared = await call("reconcile", Object.fromEntries(new FormData($("#reconcile form"))));
        compared_time = now();
        return show_reconcile;
    });

    function show_reconcile() {
        const state = chosen.reconcile, ready = compared?.ok, all = compared?.rows || [], rows = all.filter(row => type_of(row) === state.type);
        const found = group_by(rows, row => row.status);
        if (!found.has(state.key)) state.key = "";
        draw_types("reconcile", [...new Set(["Sales Invoice", "Credit Note", ...(compared?.types || []), state.type])].map(type => {
            const mine = all.filter(row => type_of(row) === type), bad = mine.filter(row => row.level === "problem").length;
            return [type, !ready ? "" : bad ? `${bad} of ${mine.length} to check` : mine.length ? `${mine.length}, all fine` : "None", bad];
        }));
        draw_side("reconcile", [["", "All", ready ? rows.length : null], ...[...found].map(([status, list]) => [status, status, list.length, list[0].level])]);
        $("#reconcile .when").textContent = ready ? `${compared.tally_company}, compared ${compared_time}` : "";
        if (!compared) return;
        if (!ready) return put("reconcile", notice(`<span class="text_problem">Not compared.</span> ${esc(compared.error)}`));
        if (!rows.length) return put("reconcile", notice(`No ${type_info(state.type)[0].toLowerCase()} in ERPNext or Tally on these dates.`));

        const sum = list => [money(list.reduce((total, row) => total + row[1], 0)), list.length];
        const [erp, erp_count] = sum(rows.filter(row => row.erp_state === "Submitted" && row.erp_amount != null).map(row => [0, row.erp_amount]));
        const [sent, sent_count] = sum(rows.filter(row => row.sent != null && row.tally_state !== "Cancelled").map(row => [0, row.sent]));
        const [tally, tally_count] = sum(rows.filter(row => row.tally_amount != null).map(row => [0, row.tally_amount]));
        const bad = rows.filter(row => row.level === "problem").length;
        put("reconcile", stats([["ERPNext has", erp, `${erp_count} submitted in this company`], ["Sent", sent, `${sent_count} sent, not cancelled`], ["Tally has", tally, many(tally_count, "active voucher")],
            ["To check", bad, `of ${many(rows.length, "document")}`, bad ? "text_problem" : ""]]) +
            `<div class="tools"><input type="search" placeholder="Search number, customer or amount" aria-label="Search" value="${esc(state.search)}"><span class="count" aria-live="polite"></span><button class="btn" type="button" data-do="csv_reconcile">Export</button></div><div class="list"></div>`);
        list_reconcile();
    }

    const reconcile_rows = () => {
        const state = chosen.reconcile;
        return compared.rows.filter(row => type_of(row) === state.type && (!state.key || row.status === state.key) && has(row, state.search));
    };

    function list_reconcile() {
        const state = chosen.reconcile, all = compared.rows.filter(row => type_of(row) === state.type), rows = reconcile_rows();
        $("#reconcile .count").textContent = rows.length === all.length ? many(all.length, "document") : `${rows.length} of ${many(all.length, "document")}`;
        $("#reconcile .list").innerHTML = LEVELS.map(([level, title, note]) => {
            const mine = rows.filter(row => row.level === level);
            return !mine.length ? "" : block("reconcile " + level, title, mine.length, level, note, table(
                [["Date", "nowrap"], ["Number"], ["Party"], ["ERPNext has", "num"], ["Sent", "num"], ["Tally has", "num"], ["Result"]],
                mine.map(row => [
                    `${day(row.date)}<div class="small">${clock(row.time) || (row.mapped ? "" : "No time in Tally")}</div>`,
                    `<div class="name">${row.name ? link(state.type, row.name) : esc(row.tally_number || "No number")}</div>${row.name ? "" : '<div class="small">Tally voucher</div>'}`,
                    esc(row.party),
                    value(row.erp_amount, row.erp_state || "Not there"),
                    value(row.sent, row.sent_state === "sent" ? `<span class="nowrap">${when(row.sent_at)}</span><br>${esc(row.sent_by)}` : SENT[row.sent_state]),
                    value(row.tally_amount, (esc(row.tally_state) || "Not there") + (row.voucher_id ? `<br><span class="nowrap">Voucher ID ${esc(row.voucher_id)}</span>` : ""), row.status === "Amount differs"),
                    badge(row.level, row.status) + (row.note ? `<div class="small">${esc(row.note)}</div>` : "")
                        + (row.status === "Missing in Tally" && !row.mapped && about.may_resend ? `<button class="btn link" type="button" data-do="allow" data-name="${esc(row.name)}">Allow sending again</button>` : "")
                        + (row.mapped && row.log && about.manager && ["Missing in Tally", "Check in Tally"].includes(row.status) ? `<button class="btn link" type="button" data-do="force" data-name="${esc(row.name)}" data-log="${esc(row.log)}">Not in Tally: send again</button>` : "")
                        + (row.mapped && row.status === "Failed" ? `<button class="btn link" type="button" data-do="send" data-type="${esc(row.type)}" data-name="${esc(row.name)}" data-log="${esc(row.log)}">Send again</button>` : ""),
                ])));
        }).join("") || notice("Nothing matches your search.");
    }

    // ---------------------------------------------------------------- History
    let history_data = null;
    const ACTIONS = { created: ["Created", "ok"], altered: ["Altered", ""], cancelled: ["Cancelled", ""], deleted: ["Deleted", ""], failed: ["Failed", "problem"], waiting: ["Waiting", "info"], note: ["Note", "info"], earlier: ["Earlier tries", ""] };
    const action_text = row => row.was ? `${ACTIONS[row.was][0]} earlier` : ACTIONS[row.action][0];
    const act = row => badge(ACTIONS[row.action][1], action_text(row));
    const is_invoice = type => type === "Sales Invoice" || type === "Credit Note";
    const latest = rows => rows.find(row => row.action !== "note") || rows[0]; // rows come newest first
    // A failed or waiting try is over once a later one ended differently: it is no longer Failed or Waiting, only history
    function mark_earlier(rows) {
        group_by(rows, row => row.doctype + "/" + row.name).forEach(mine => {
            const now = latest(mine).action;
            mine.forEach(row => { if (["failed", "waiting"].includes(row.action) && row.action !== now) { row.was = row.action; row.action = "earlier"; } });
        });
        return rows;
    }

    const load_history = () => load("history", async () => {
        history_data = await call("history", { ...Object.fromEntries(new FormData($("#history form"))), document_type: chosen.history.type });
        mark_earlier(history_data.rows);
        return show_history;
    });

    function show_history() {
        const state = chosen.history, rows = history_data?.rows || [], types = history_data?.types || {}, docs = group_by(rows, row => row.name);
        const failing = map => [...map.values()].filter(list => latest(list).action === "failed").length;
        draw_types("history", [...new Set([...Object.keys(TYPES), ...Object.keys(types).sort(), state.type])].map(type => {
            const { documents = 0, failed: bad = 0 } = types[type] || {};
            return [type, !history_data ? "" : !documents ? "None" : bad ? `${bad} of ${documents} failed` : `${documents}, all fine`, bad];
        }));
        const count = action => rows.filter(row => row.action === action).length;
        draw_side("history", [["", "All", history_data?.rows && rows.length], ...Object.entries(ACTIONS).map(([key, [label, css]]) => [key, key === "note" ? "Notes" : label, history_data?.rows && count(key), css])]);
        if (!history_data?.rows) { if (history_data) $("#history .result").classList.add("busy"); return; }
        $("#history .when").textContent = history_data.kept_days ? `Activity is kept for ${history_data.kept_days} days` : "";
        if (!rows.length) return put("history", notice(`Nothing happened to ${type_info(state.type)[0].toLowerCase()} on these dates.`));

        const bad = failing(docs), names = [...new Set(rows.map(row => row.company).filter(Boolean))].sort();
        if (!names.includes(state.company)) state.company = "";
        put("history", stats([[type_info(state.type)[0], docs.size, "with activity on these dates"], ["Activities", rows.length, `${count("created")} created, ${count("altered")} altered`],
            ["Failed now", bad, bad ? "The last try did not work" : "Every last try worked", bad ? "text_problem" : ""], ["Last activity", clock(rows[0].time.slice(11)), `${day(rows[0].time)}, ${esc(rows[0].user)}`]]) +
            (history_data.total > rows.length ? `<p class="line">Only the newest ${rows.length} of ${history_data.total} activities are loaded. Choose fewer days to see the rest.</p>` : "") +
            `<div class="tools"><div class="switch" role="group" aria-label="Group by">${[["document", "By document"], ["date", "By date"]].map(([key, label]) =>
                `<button type="button" data-view="${key}" aria-pressed="${key === state.view}">${label}</button>`).join("")}</div>
            <input type="search" placeholder="Search name, user or message" aria-label="Search" value="${esc(state.search)}">
            ${names.length > 1 ? `<select aria-label="Company in Tally"><option value="">All companies</option>${names.map(name => `<option ${name === state.company ? "selected" : ""}>${esc(name)}</option>`).join("")}</select>` : ""}
            <span class="count" aria-live="polite"></span><button class="btn" type="button" data-do="csv_history">Export</button></div><div class="list"></div>`);
        list_history();
    }

    // The message of a line, with the voucher and the amounts below it
    const details = row => {
        const [first, ...rest] = row.message.split("\n").filter(Boolean);
        const more = [...rest.map(line => line.replace(/^Configured values: /, "Sent: ")), row.erp_company && `ERPNext company: ${row.erp_company}`].filter(Boolean);
        return `<div>${esc(first)}</div>` + (more.length ? `<div class="more small">${more.map(line => `<div>${esc(line)}</div>`).join("")}</div>` : "");
    };
    // The story of a document, step by step in time order: what happened in ERPNext, every try that failed, and what Tally did.
    // ERPNext's own cancel is not a log entry; its first try follows at once, so that gives the time and the person.
    const STEPS = { created: ["Created in Tally", "ok"], altered: ["Altered in Tally", "ok"], cancelled: ["Cancelled in Tally", "ok"], deleted: ["Deleted in Tally", ""], failed: ["Failed - error", "problem"], waiting: ["Waiting - error", "info"], note: ["Note", "info"] };
    function steps_of(rows) {
        const steps = [];
        let cancelled = false, before = "";
        [...rows].reverse().forEach(row => {
            const did = row.was || row.action, [label, css] = STEPS[did];
            const cancel = row.how === "Cancelled in ERPNext" || did === "cancelled" && row.how !== "Deleted in ERPNext";
            if (cancel && !cancelled) { steps.push({ row, css: "", label: "Cancelled in ERPNext", how: "", erp: true }); cancelled = true; }
            steps.push({ row, css, label, how: before === "waiting" ? "Automatic retry" : cancel ? "" : row.how });
            before = did;
        });
        return steps;
    }
    const no_company = '<span class="small">Not recorded</span>';

    const history_rows = () => {
        const state = chosen.history;
        return history_data.rows.filter(row => (!state.key || row.action === state.key) && (!state.company || row.company === state.company) && has(row, state.search));
    };

    function list_history() {
        const state = chosen.history, all = history_data.rows, rows = history_rows();
        $("#history .count").textContent = rows.length === all.length ? many(all.length, "activity", "activities") : `${rows.length} of ${many(all.length, "activity", "activities")}`;
        const box = $("#history .list"), invoice = is_invoice(state.type) || all.some(row => row.party || row.amount != null);
        if (!rows.length) { box.innerHTML = notice("Nothing matches your choice."); return; }
        if (state.view === "date") {
            const today = iso(new Date()), yesterday = iso(new Date(Date.now() - 864e5));
            box.innerHTML = [...group_by(rows, row => row.time.slice(0, 10))].map(([date, mine]) => block("date " + date, date === today ? "Today" : date === yesterday ? "Yesterday" : day(date), mine.length, "",
                date === today || date === yesterday ? day(date) : "", table(
                    [["Time", "nowrap"], ["Action"], [invoice ? "Number" : "Name"], ...(invoice ? [["Party"]] : []), ["Company in Tally"], ...(invoice ? [["Amount sent", "num"]] : []), ["Who"], ["Details", "message"]],
                    mine.map(row => [clock(row.time.slice(11)), `${act(row)}<div class="small">${esc(row.how)}</div>`, `<div class="name">${row.action === "deleted" ? esc(row.name) : link(state.type, row.name)}</div>`,
                        ...(invoice ? [esc(row.party)] : []), esc(row.company) || no_company, ...(invoice ? [row.amount == null ? "" : `<div class="amount">${money(row.amount)}</div>`] : []), esc(row.user), `<div class="small">${esc(row.message.split("\n")[0])}</div>`])))).join("");
            return;
        }
        // By document: failed ones first, each with its story
        const everything = group_by(all, row => row.name), docs = [...group_by(rows, row => row.name)].map(([name, mine]) => ({ name, mine, last: latest(everything.get(name)), whole: everything.get(name) }));
        const parts = [["failed", "Failed", "problem", "The last try did not work"], ["fine", "Up to date", "ok", "The last try worked"], ["gone", "Cancelled or deleted", "", ""]];
        const part_of = doc => doc.last.action === "failed" ? "failed" : ["cancelled", "deleted"].includes(doc.last.action) ? "gone" : "fine";
        box.innerHTML = parts.map(([part, title, css, note]) => {
            const mine = docs.filter(doc => part_of(doc) === part);
            return !mine.length ? "" : block("history " + part, title, mine.length, css, note,
                `<div class="doc_titles"><span class="no">S.No.</span><span>${invoice ? "Number and party" : "Name"}</span><span>Company in Tally</span><span>Last action</span><span class="num">${invoice ? "Amount sent" : ""}</span><span></span></div>` +
                mine.map((doc, n) => {
                    const party = doc.whole.find(row => row.party)?.party, sent = doc.whole.find(row => row.amount != null)?.amount, places = [...new Set(doc.whole.map(row => row.company).filter(Boolean))];
                    return `<div class="doc"><div class="doc_row"><div class="no">${n + 1}</div>
                        <div><div class="name">${doc.last.action === "deleted" ? esc(doc.name) : link(state.type, doc.name)}</div>${party ? `<div class="small">${esc(party)}</div>` : ""}</div>
                        <div>${places.map(esc).join("<br>") || no_company}</div>
                        <div>${act(doc.last)}<div class="small">${when(doc.last.time)}, ${esc(doc.last.user)}</div></div>
                        <div class="num${sent == null ? " empty" : ""}">${sent == null ? "" : `<div class="amount">${money(sent)}</div>`}</div>
                        <button class="toggle" type="button" aria-expanded="false" aria-label="${esc(doc.name)}: ${many(steps_of(doc.whole).length, "step")}">${many(steps_of(doc.whole).length, "step")}${ARROW}</button></div>
                        <div class="fold"><div><ul class="story">${steps_of(doc.whole).map(({ row, css, label, how, erp }) => `<li><div>${badge(css, label)}<div class="small">${esc(how)}</div></div>
                            <div>${when(row.time)}<div class="small">${esc(row.user)}</div></div><div>${erp ? `<div>${esc(row.erp_company)}</div>` : `<div>${esc(row.company)}${row.amount == null ? "" : ` <span class="amount">${money(row.amount)}</span>`}</div><div class="small">${details(row)}</div>${about.manager ? `<button class="btn link" type="button" data-do="details" data-log="${esc(row.log)}" data-name="${esc(row.name)}">Technical details</button>` : ""}`}</div></li>`).join("")}${
                                doc.last.action === "failed" && ["Customer", "Item"].includes(state.type) ? `<li><div class="does"><button class="btn" type="button" data-do="send" data-type="${esc(state.type)}" data-name="${esc(doc.name)}">Send again</button></div></li>` : ""}</ul></div></div></div>`;
                }).join(""));
        }).join("");
    }

    // ---------------------------------------------------------------- Overview
    let attention = null, today_rows = null, all_tasks = false;
    const TASKS = { check: ["info", "Check in Tally"], failed: ["problem", "Failed"], blocked: ["problem", "Not possible"], waiting: ["info", "Waiting"] };

    const load_overview = () => load("overview", async () => {
        const date = iso(new Date());
        [attention, today_rows] = await Promise.all([call("attention").then(reply => reply.rows), call("history", { from_date: date, to_date: date })]);
        mark_earlier(today_rows.rows);
        return () => { show_overview(); show_attention(); };
    });

    const task_button = task => {
        const button = (label, what = "send") => `<button class="btn" type="button" data-do="${what}" data-type="${esc(task.doctype)}" data-name="${esc(task.name)}" data-log="${esc(task.log)}">${label}</button>`;
        return { retry: () => button("Send again"), log: () => button("Send again"), now: () => button("Send now"), look: () => button("Look in Tally"), force: () => about.manager ? button("Not in Tally: send again", "force") : "" }[task.action]?.() || "";
    };

    function show_overview() {
        if (!attention) return;
        const mine = attention.filter(task => task.state !== "waiting").length, c = companies, up = c ? c.linked.filter(row => row.state === "open").length : 0;
        const sent = today_rows.rows.filter(row => row.action === "created" && is_invoice(row.doctype)), worth = sent.reduce((sum, row) => sum + (row.doctype === "Credit Note" ? -1 : 1) * (row.amount || 0), 0);
        const some = all_tasks ? attention : attention.slice(0, 8), latest_rows = today_rows.rows.slice(0, 8);
        put("overview", (about.live ? "" : `<div class="banner"><div><strong>Live sync is paused.</strong> Nothing goes to Tally. What you save now is sent when it is on again.</div>${about.manager ? '<button class="btn" type="button" data-do="resume">Switch on</button>' : ""}</div>`) +
            stats([["Tally", !c ? "Checking..." : c.error ? "No answer" : "Connected", companies_time ? `Checked ${companies_time}` : "&nbsp;", c?.error ? "text_problem" : ""],
                ["Companies up", c ? `${up} of ${c.linked.length}` : "...", c && up < c.linked.length ? "Open the others in Tally to sync" : "Linked companies"],
                ["Needs attention", mine, attention.length > mine ? `${attention.length - mine} more waiting for Tally` : mine ? "Not in Tally yet" : "Nothing open", mine ? "text_problem" : ""],
                ["Sent today", many(sent.length, "voucher"), sent.length ? `Worth ${money(worth)}, credit notes taken off` : "Invoices and credit notes"]]) +
            block("attention", "Needs attention", attention.length, mine ? "problem" : attention.length ? "info" : "ok", "", attention.length ? some.map(task => `<div class="task">
                <div>${badge(...TASKS[task.state])}<div class="small">${when(task.time)}</div></div>
                <div><div class="name" style="white-space:normal">${link(task.doctype, task.name)}</div><div class="small">${esc(task.doctype)}${task.party ? `, ${esc(task.party)}` : ""}</div></div>
                <div class="small">${esc(task.message.split("\n")[0])}</div>
                <div class="does">${task_button(task)}<a class="btn" href="${address(task.doctype, task.name)}">Open</a></div></div>`).join("") +
                (attention.length > some.length ? `<div class="foot"><button class="btn link" type="button" data-do="all_tasks">Show all ${attention.length}</button></div>` : "")
                : '<div class="calm"><svg viewBox="0 0 24 24"><path d="M5 12.500l4.500 4.500L19 7.500"/></svg><div><strong>All clear</strong><div class="small">Nothing failed and nothing is waiting. Invoices not sent yet are under <a href="#reconcile">Reconciliation</a>.</div></div></div>') +
            block("latest", "Today", today_rows.total, "", "", latest_rows.length ? table([["Time", "nowrap"], ["Action"], ["Document"], ["Party"], ["Company in Tally"], ["Amount sent", "num"], ["Who"]], latest_rows.map(row => [
                clock(row.time.slice(11)), act(row), `<div class="name">${row.action === "deleted" ? esc(row.name) : link(row.doctype, row.name)}</div><div class="small">${esc(row.doctype)}</div>`, esc(row.party), esc(row.company) || no_company,
                row.amount == null ? "" : `<div class="amount">${money(row.amount)}</div>`, esc(row.user)])) + '<div class="foot"><a class="btn link" href="#history">Open activity</a></div>' : '<div class="calm"><div class="small">Nothing was sent today yet.</div></div>'));
    }

    // ---------------------------------------------------------------- Actions
    const DO = {
        close_panel,
        refresh: () => Promise.all([load_overview(), load_companies()]),
        all_tasks: () => { all_tasks = true; show_overview(); },
        resume: async () => { await api("save_settings", { values: { enabled: 1 } }); about.live = 1; toast("Live sync is on"); show_overview(); },
        send: async button => {
            const { type, name, log } = button.dataset, reply = await api("send_again", { doctype: type, name, log: log || "" });
            toast(reply.message, !["Success", "Skipped"].includes(reply.status));
            await after_send();
        },
        force: async button => {
            if (!await ask("Is it really not in Tally?", `Look for ${button.dataset.name} in Tally first. If it is there and you send it again, it will be in the books twice.`, "It is not there, send it", true)) return;
            const reply = await api("retry", { name: button.dataset.log, force: 1 });
            toast(reply.message, !["Success", "Skipped"].includes(reply.status));
            await after_send();
        },
        allow: async button => {
            const name = button.dataset.name;
            if (!await ask(`Allow ${name} to be sent again?`, "Tally is asked first. If the voucher really is not there, the Sync button of this document works again.", "Allow")) return;
            await api("allow_resync", { invoice: name });
            toast(`${name} can be sent again. Open it and press Sync.`);
            await load_reconcile();
        },
        details: async button => {
            const text = await api("activity_detail", { name: button.dataset.log });
            panel(button.dataset.name, text ? `<p class="muted">What was sent to Tally and what it answered.</p><pre>${pretty_xml(text)}</pre>` : '<div class="notice">No technical details are kept for this line.</div>');
        },
        csv_reconcile: () => save_csv(`Reconciliation ${compared.tally_company}.csv`, ["Invoice date", "Number", "Type", "Customer", "ERPNext state", "ERPNext amount", "Sent amount", "Sent at", "Sent by", "Tally state", "Tally amount", "Tally voucher ID", "Result", "Note"],
            reconcile_rows().map(row => [row.date, row.name || row.tally_number, type_of(row), row.party, row.erp_state, row.erp_amount, row.sent, row.sent_at, row.sent_by, row.tally_state, row.tally_amount, row.voucher_id, row.status, row.note])),
        csv_history: () => save_csv(`Tally activity ${type_info(chosen.history.type)[0]}.csv`, ["Time", "Action", "Document type", "Document", "Party", "Company in Tally", "ERPNext company", "Amount sent", "Voucher ID", "Who", "How", "Message"],
            history_rows().map(row => [row.time, action_text(row), row.doctype, row.name, row.party, row.company, row.erp_company, row.amount, row.voucher_id, row.user, row.how, row.message])),
    };
    const after_send = () => Promise.all([current === "history" && load_history(), current === "reconcile" && load_reconcile(), current === "overview" ? load_overview() : check_failures()]);
    document.addEventListener("click", async event => {
        const button = event.target.closest("[data-do]");
        if (!button || button.disabled) return;
        const block_it = button.matches("button.btn");
        if (block_it) button.disabled = true;
        try { await DO[button.dataset.do](button); } catch (error) { toast(error.message, true); } finally { if (block_it && button.isConnected) button.disabled = false; }
    });
    addEventListener("keydown", event => { if (event.key === "Escape" && !$("dialog[open]")) close_panel(); });

    // ---------------------------------------------------------------- Bell: the failed documents
    let failures = null; // [{ doctype, name, party, message, time }], newest first
    const bell = $(".bell"), alert_box = $(".alert_box");

    // Alerts the user cleared with the dustbin, kept in this browser: another reason, or a failure after it worked, shows again
    const BIN = '<svg viewBox="0 0 24 24"><path d="M5 7h14M10 7V4.500h4V7M7 7l1 13h8l1-13M10.500 11v5.500M13.500 11v5.500"/></svg>';
    const CLEARED = "syncgenie_cleared_alerts", alert_key = row => [row.doctype, row.name, row.message].join("|");
    const read_cleared = () => { try { return JSON.parse(localStorage.getItem(CLEARED)) || []; } catch (error) { return cleared_here; } };
    const keep_cleared = keys => { cleared_here = keys; try { localStorage.setItem(CLEARED, JSON.stringify(keys)); } catch (error) { /* kept until the page closes */ } };
    let cleared_here = [], every_failure = [];

    function show_failures(list) {
        every_failure = list;
        const keys = new Set(list.map(alert_key)), cleared = read_cleared().filter(key => keys.has(key)); // solved ones are forgotten
        keep_cleared(cleared);
        list = list.filter(row => !cleared.includes(alert_key(row)));
        const known = new Set((failures || []).map(row => row.doctype + row.name)), is_new = list.some(row => !known.has(row.doctype + row.name));
        failures = list;
        $(".alerts").hidden = false;
        $("b", bell).hidden = !list.length;
        $("b", bell).textContent = list.length > 99 ? "99+" : list.length;
        bell.setAttribute("aria-label", list.length ? `${many(list.length, "failed document")}. Show them` : "No failed documents");
        if (is_new) { bell.classList.remove("ring"); void bell.offsetWidth; bell.classList.add("ring"); }
        const top = $(".alert_list", alert_box)?.scrollTop || 0;
        alert_box.innerHTML = `<div class="alert_head"><strong>Not in Tally</strong>${list.length ? `<span class="badge problem">${list.length}</span><button class="alert_text" type="button" data-clear="">Clear all</button>` : ""}</div><div class="alert_list">` + (!list.length ? `<div class="alert_none">${cleared.length ? "No new alerts." : "Nothing failed."}</div>` :
            [...group_by(list, row => row.doctype)].map(([type, mine]) => `<h3>${esc(type_info(type)[0])} (${mine.length})</h3><ul>${mine.map(row => `<li>
                <div><div class="name" style="white-space:normal">${link(type, row.name)}</div><div class="small">${row.party ? esc(row.party) + ", " : ""}${when(row.time)}</div></div>
                <div class="alert_does">${task_button(row)}<button class="bin" type="button" data-clear="${esc(alert_key(row))}" aria-label="Clear the alert of ${esc(row.name)}" title="Clear this alert">${BIN}</button></div>
                <div class="small">${esc(row.message.split("\n")[0])}</div></li>`).join("")}</ul>`).join("")) + "</div>" + (cleared.length ? `<div class="alert_back"><button class="alert_text" type="button" data-bring_back>Show ${many(cleared.length, "cleared alert")}</button></div>` : "") + (list.length ? '<div class="foot"><a class="btn link" href="#overview">Open Overview</a></div>' : "");
        if ($(".alert_list", alert_box)) $(".alert_list", alert_box).scrollTop = top;
    }
    alert_box.addEventListener("click", async event => {
        const button = event.target.closest("[data-clear], [data-bring_back]");
        if (!button) return;
        const key = button.dataset.clear, going = key === undefined ? [] : key ? [button.closest("li")] : $$("li", alert_box);
        await Promise.all(going.map(line => line.animate({ opacity: 0, transform: "translateX(40px)" }, { duration: 200, easing: "ease-in", fill: "forwards" }).finished));
        keep_cleared(key === undefined ? [] : key ? [...read_cleared(), key] : every_failure.map(alert_key));
        show_failures(every_failure);
        alert_box.focus({ preventScroll: true });
    });
    const open_bell = open => { alert_box.classList.toggle("open", open); bell.setAttribute("aria-expanded", open); };
    bell.addEventListener("click", () => { const open = !alert_box.classList.contains("open"); open_bell(open); if (open) { alert_box.focus({ preventScroll: true }); check_failures(); } });
    document.addEventListener("pointerdown", event => { if (!event.target.closest(".alerts, dialog")) open_bell(false); });
    addEventListener("keydown", event => { if (event.key === "Escape" && alert_box.classList.contains("open") && !$("dialog[open]")) { open_bell(false); bell.focus(); } });
    setInterval(() => { if (!document.hidden && failures) check_failures(); }, 120000); // looks again every 2 minutes

    async function check_failures() {
        try { attention = (await call("attention")).rows; show_attention(); } catch (error) { /* the bell keeps what it had; the page itself shows the error */ }
    }
    function show_attention() {
        const mine = attention.filter(task => task.state !== "waiting");
        $("#to_do").hidden = !mine.length;
        $("#to_do").textContent = mine.length;
        show_failures(mine);
    }
    alert_box.addEventListener("click", event => { if (event.target.closest("a")) open_bell(false); });

    // New content comes from the side of the box that was clicked
    const side_of = (tab, type) => {
        const keys = $$(`#${tab} .type`).map(button => button.dataset.key), step = keys.indexOf(type) - keys.indexOf(chosen[tab].type);
        return step > 0 ? "right" : step < 0 ? "left" : "";
    };

    // ---------------------------------------------------------------- Page
    const opened = {}, SHOW = { reconcile: show_reconcile, history: show_history }, LIST = { reconcile: list_reconcile, history: list_history };
    const DASHBOARD = ["overview", "reconcile", "history", "companies"];
    let current = "";
    const fold = (tab, open) => {
        const part = $(`[data-fold="${tab}"]`);
        if (!part) return;
        part.classList.toggle("open", open);
        $(`[data-tab="${tab}"]`).setAttribute("aria-expanded", open);
    };
    const drawer = open => {
        document.body.classList.toggle("side_open", open);
        if (open) $(".group").focus(); else if ($(".side").contains(document.activeElement) && matchMedia("(max-width: 860px)").matches) $(".menu").focus();
    };
    // The address holds the page and the document type: #history/Customer
    const remember = () => history.replaceState(null, "", "#" + current + (chosen[current] ? "/" + encodeURIComponent(chosen[current].type) : ""));

    function mark(tab) {
        glide('.group[aria-current="page"]', () => $$(".group").forEach(button => {
            if (button.dataset.tab === tab) button.setAttribute("aria-current", "page"); else button.removeAttribute("aria-current");
            fold(button.dataset.tab, button.dataset.tab === tab);
        }));
        const page = DASHBOARD.includes(tab) ? tab : "setup";
        $$(".page").forEach(part => { part.hidden = part.id !== page; }); // showing it plays the fade again
    }

    function open_tab(tab) {
        if (tab === current) return;
        current = tab;
        mark(tab);
        scrollTo(0, 0);
        if (!DASHBOARD.includes(tab)) return;
        remember();
        if (opened[tab] && tab !== "overview") return;
        opened[tab] = true;
        if (tab === "overview") load_overview();
        if (tab === "history") load_history();
        if (tab === "reconcile" && companies) load_reconcile();
    }

    // Every address change comes here, also the browser's Back button
    function route() {
        const [tab, type] = location.hash.slice(1).split("/"), wanted = decodeURIComponent(type || "");
        close_panel();
        if (window.TallySetup && !about.ready) return TallySetup.wizard();
        if (window.TallySetup && TallySetup.has(tab)) { open_tab(tab); return TallySetup.open(tab, wanted); }
        window.TallySetup?.leave();
        if (tab === "history" && wanted && wanted !== chosen.history.type) { choose_type("history", wanted); }
        if (tab === "reconcile" && wanted && wanted !== chosen.reconcile.type) { choose_type("reconcile", wanted); }
        open_tab(DASHBOARD.includes(tab) ? tab : "overview");
    }
    function choose_type(tab, type) {
        turn = side_of(tab, type);
        Object.assign(chosen[tab], { type, key: "", search: "", company: "" });
        if (tab === "history" && history_data) history_data = { ...history_data, rows: null }; // these were of the other type
        SHOW[tab]();
        if (tab === "history" && opened.history) load_history();
    }

    // Mobile only: the closed filter bar says what is chosen
    function filter_text(tab) {
        const form = $(`#${tab} form`), of = name => form.elements[name]?.value || "";
        $(`#${tab} .filter_button span`).textContent = [of("company"), of("from_date") === of("to_date") ? day(of("from_date")) : `${day(of("from_date"))} to ${day(of("to_date"))}`].filter(Boolean).join(", ");
    }
    const open_filters = (tab, open) => {
        $(`#${tab} .filters`).classList.toggle("open", open);
        $(`#${tab} .filter_button`).setAttribute("aria-expanded", open);
    };

    $(".side").addEventListener("click", event => {
        const group = event.target.closest("[data-tab]"), item = event.target.closest("[data-key]");
        if (group) {
            const tab = group.dataset.tab;
            if (tab === current && $(`[data-fold="${tab}"]`)) fold(tab, group.getAttribute("aria-expanded") !== "true");
            else { location.hash = tab + (chosen[tab] ? "/" + encodeURIComponent(chosen[tab].type) : ""); if (!$(`[data-fold="${tab}"]`)) drawer(false); }
        } else if (item) {
            const tab = item.closest("[data-fold]").dataset.fold;
            chosen[tab].key = item.dataset.key;
            open_tab(tab);
            SHOW[tab]();
            drawer(false);
            scrollTo(0, 0);
        }
    });
    $(".menu").addEventListener("click", () => drawer(true));
    $(".shade").addEventListener("click", () => drawer(false));
    addEventListener("keydown", event => { if (event.key === "Escape" && document.body.classList.contains("side_open")) drawer(false); });

    $("main").addEventListener("click", event => {
        const head = event.target.closest(".block_head"), row = event.target.closest(".doc_row"), view = event.target.closest("[data-view]"), type = event.target.closest(".type");
        if (type) {
            if (type.dataset.key === chosen[current].type) return;
            choose_type(current, type.dataset.key);
            remember();
        } else if (view) {
            chosen.history.view = view.dataset.view;
            turn = view.dataset.view === "date" ? "right" : "left";
            glide('.switch [aria-pressed="true"]', () => $$("[data-view]").forEach(button => button.setAttribute("aria-pressed", button === view)));
            list_history();
        } else if (head) {
            const open = head.getAttribute("aria-expanded") !== "true";
            head.setAttribute("aria-expanded", open);
            head.nextElementSibling.classList.toggle("open", open);
            if (open) closed.delete(head.dataset.block); else closed.add(head.dataset.block);
        } else if (row && !event.target.closest("a, [data-do]") && !String(getSelection())) {
            const button = $(".toggle", row), open = button.getAttribute("aria-expanded") !== "true";
            button.setAttribute("aria-expanded", open);
            row.nextElementSibling.classList.toggle("open", open);
        }
    });
    $("main").addEventListener("input", event => {
        if (event.target.closest(".tools") && event.target.type === "search") { chosen[current].search = event.target.value.trim(); if (current !== "history" || history_data?.rows) LIST[current](); }
    });
    $("main").addEventListener("change", event => {
        if (event.target.matches(".tools select")) { chosen.history.company = event.target.value; list_history(); }
    });
    for (const [tab, work] of [["reconcile", load_reconcile], ["history", load_history]]) {
        const form = $(`#${tab} form`), { from_date, to_date } = form.elements;
        form.addEventListener("submit", event => { event.preventDefault(); filter_text(tab); open_filters(tab, false); work(); });
        form.addEventListener("change", () => to_date.setCustomValidity(from_date.value > to_date.value ? "To date must be on or after From date." : ""));
        $(`#${tab} .filter_button`).addEventListener("click", () => open_filters(tab, !$(`#${tab} .filters`).classList.contains("open")));
    }
    $("#companies .primary").addEventListener("click", load_companies);

    $("#site").textContent = SITE;
    document.title = `SyncGenie – Live Accounting Integration - ${SITE}`;
    $$('[name="from_date"], [name="to_date"]').forEach(box => { box.value = iso(new Date()); }); // every filter starts on today
    filter_text("history");

    // What setup.js uses
    window.Tally = { $, $$, esc, api, toast, ask, panel, close_panel, pretty_xml, when, day, clock, mark, badge, ARROW, about: () => about, restart: () => start() };

    async function start() {
        document.body.classList.remove("wizard");
        try {
            about = await api("start");
        } catch (error) {
            open_tab("overview");
            put("overview", failed(error));
            return;
        }
        if (!about.ready) {
            if (window.TallySetup) return route();
            mark("overview");
            put("overview", notice("SyncGenie is not set up yet. Ask your SyncGenie Manager to finish the setup."));
            $(".tally").innerHTML = '<span class="dot"></span><span>Not set up yet</span>';
            return;
        }
        current = "";
        show_history();
        show_reconcile();
        $("#reconcile .result").innerHTML = bones;
        route();
        if (current !== "overview") load_overview(); // for the count in the menu
        await load_companies();
        if (!companies) { $("#reconcile .result").innerHTML = $("#companies .result").innerHTML; return; }
        const linked = companies.linked.flatMap(row => row.erpnext.map(name => ({ name, open: row.state === "open" })));
        linked.sort((a, b) => b.open - a.open);
        $("#reconcile select").innerHTML = linked.map(({ name, open }) =>
            `<option value="${esc(name)}">${esc(name)}${open || companies.error ? "" : " (not up in Tally)"}</option>`).join("");
        filter_text("reconcile");
        if (!linked.length) put("reconcile", notice("No ERPNext company is linked to Tally."));
        else if (opened.reconcile) load_reconcile();
    }
    addEventListener("hashchange", event => { if (!window.TallySetup || TallySetup.may_leave(event)) route(); });
    start();
})();
