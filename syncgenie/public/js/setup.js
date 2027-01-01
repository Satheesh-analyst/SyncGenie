/* SyncGenie: the setup screens (connection, doctypes, customize, companies, ledgers, settings, system check, guide). Managers only. */
(() => {
  "use strict";
  const { $, $$, esc, api, toast, ask } = new Proxy({}, { get: (_, key) => (...args) => window.Tally[key](...args) }); // dashboard.js is loaded after this file

  let D = null;           // setup data
  let M = null;           // mapping being edited
  let dirty = false;
  const act = {}, change = {};
  const cat = k => D.catalogue.find(t => t.key === k);
  const sw = (a, on, label, extra = "") => `<input type="checkbox" role="switch" class="sw" data-ch="${a}" ${on ? "checked" : ""} aria-label="${esc(label)}" ${extra}>`;
  const PLAN = '<span class="tag plan">Premium</span>';
  const SEND = { Save: "On save", Submit: "On submit", Manual: "Button only" };
  const BUILT_IN = [
    ["sync_customers", "Customers", "Ledger with the customer's name, the customer ID as alias, and all addresses, phone numbers, bank accounts and GST details", "On save", '<circle cx="12" cy="8" r="3.600"/><path d="M4.800 20c.6-4 3.400-6 7.200-6s6.600 2 7.200 6"/>', "customers"],
    ["sync_suppliers", "Suppliers", "Ledger with the supplier's name, the supplier ID as alias, and all addresses, phone numbers, bank accounts and GST details", "On save", '<path d="M3 7h11v10H3zM14 10h4l3 3v4h-7"/><circle cx="7.500" cy="18" r="1.800"/><circle cx="17" cy="18" r="1.800"/>', "suppliers"],
    ["sync_items", "Items", "New items only: stock item with its unit, stock group and HSN code", "On creation", '<path d="M12 3l8 4.300v9.400L12 21l-8-4.300V7.300zM4 7.300l8 4.400 8-4.400M12 11.700V21"/>', "items"],
    ["sync_invoices", "Sales invoices and credit notes", "Each one becomes a voucher with its items, taxes and round off, without any extra step", "On submit", '<path d="M6 3h12v18l-3-2-3 2-3-2-3 2zM9 8h6M9 12h6"/>', "invoices"]];

  /* ---------------------------------------------------------------- frame */
  let at = ""; // the address on the screen: only another one starts at the top
  const STALE = {}; // an answer that came after the user went on to another page: it is not shown
  const page = (id, html) => {
    const now = location.hash.slice(1).replace("documents/new", "customize").replace("documents", "doctypes").split("/")[0]; // also the addresses of earlier versions
    if (now !== id && !(id === "doctypes" && now === "customize")) throw STALE;
    const top = at === location.hash ? scrollY : 0;
    at = location.hash;
    window.Tally.swap($("#setup"), html);
    scrollTo(0, top);
  };
  const head = (t, p, right = "") => `<div class="title"><div><h2>${t}</h2><p>${p}</p></div><div class="row">${right}</div></div>`;
  const reload = async () => { D = await api("bootstrap"); };
  const SCREENS = { doctypes: arg => !arg ? doctypes() : BUILT_PAGES[arg] ? builtInPage(arg) : editor(arg), customize: arg => arg === "new" ? chooser() : customize(), connection: () => connection(), links: () => companies(), ledgers: () => ledgers(), settings: () => settings(), check: () => systemCheck(), guide: arg => guide(arg) };

  let skip = false;
  window.TallySetup = {
    has: tab => Object.hasOwn(SCREENS, tab),
    async open(tab, arg) {
      M = null; dirty = false;
      try { if (!D) await reload(); await SCREENS[tab](arg); } catch (e) { if (e !== STALE && location.hash.startsWith("#" + tab)) page(tab, `<div class="note bad">${esc(e.message)}</div>`); }
    },
    places() { // what the search finds besides the pages
      const gear = '<circle cx="12" cy="12" r="3"/><path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.600 5.600l2.100 2.100M16.300 16.300l2.100 2.100M18.400 5.600l-2.100 2.100M7.700 16.300l-2.100 2.100"/>';
      const at = (to, where, list) => list.forEach(([title, words]) => window.Tally.places.push([title, where, to, words || "", gear]));
      at("#doctypes/customers", "Doctypes > Customers", [["Customers", "ledger party"], ["A new customer goes to", "lead crm deal company"], ["Group for customers", "sundry debtors"]]);
      at("#doctypes/suppliers", "Doctypes > Suppliers", [["Suppliers", "ledger party vendor"], ["Group for suppliers", "sundry creditors"], ["Only approved suppliers", "workflow state"]]);
      at("#doctypes/items", "Doctypes > Items", [["Items", "stock product"], ["Create new items in several companies", ""], ["Rename items in Tally too", ""]]);
      at("#doctypes/invoices", "Doctypes > Sales invoices", [["Sales invoices and credit notes", "submit sync"], ["Cancel in Tally too", "add-on"], ["Delete in Tally too", "add-on"], ["Change values before sending", "add-on popup"], ["Credit note starts with the values in Tally", "return"], ["Voucher types", "sales credit note"]]);
      at("#customize/new", "Customize", [["Add a new doctype", "custom mapping fields"]]);
      at("#connection", "Setup > Connection", [["Connection key", "connector token"], ["ERP server and companies", "site version"], ["Tally address", "url port 9000 ip"], ["Download Tailscale", "vpn install network"], ["Where Tally runs", "cloud local"]]);
      at("#settings", "Setup > Settings", [["Live sync on or off", "pause"], ["Wait for Tally (seconds)", "timeout"], ["Tally version", "older"], ["Round off ledger", ""], ["Default godown", "warehouse"], ["Discount ledger", ""], ["Try again every 10 minutes", "retry failed"], ["Keep activity (days)", "history log"]]);
    },
    leave() { M = null; dirty = false; at = ""; },
    may_leave(event) {
      if (skip) { skip = false; return false; }
      if (!dirty) return true;
      const to = location.hash; skip = true; location.hash = new URL(event.oldURL).hash;
      ask("Leave without saving?", "Your changes on this page are not saved yet.", "Leave", true).then(yes => { if (yes) { dirty = false; location.hash = to; } });
      return false;
    },
  };
  window.addEventListener("beforeunload", e => { if (dirty) e.preventDefault(); });

  /* ---------------------------------------------------------------- where Tally runs */
  const place = () => TallyGuide.places.find(p => p.key === D.settings.tally_place) || TallyGuide.places[1];
  const placeCards = () => `<div class="places" role="radiogroup" aria-label="Where does your Tally run?">${TallyGuide.places.map(p => `<label class="place"><input type="radio" name="place" value="${esc(p.key)}" data-ch="place" ${D.settings.tally_place === p.key ? "checked" : ""}><span><strong>${esc(p.title)}</strong><span class="small">${esc(p.text)}</span></span></label>`).join("")}</div>`;
  const myParts = () => TallyGuide.parts.filter(p => (!p.way || p.way === (byKey() ? "key" : "direct")) && (byKey() || !p.only || p.only.includes(place().key)));
  change.place = async el => { D.settings.tally_place = el.value; await api("save_settings", { values: { tally_place: el.value } }); location.hash.startsWith("#guide") ? guide() : await connection(); };
  /* ---------------------------------------------------------------- connection */
  let T = null;           // last connection check
  async function checkTally() {
    T = await api("test_connection");
    if (T.ok) for (const c of D.companies) if (!c.tally_company && T.suggestions[c.company]) Object.assign(c, { tally_company: T.suggestions[c.company], enabled: 1 });
    return T.ok;
  }
  const icon = path => `<span class="icon"><svg viewBox="0 0 24 24">${path}</svg></span>`;
  const builtIn = () => BUILT_IN.map(([key, title, text, on, path]) => `<div class="li">${icon(path)}<div class="grow"><div class="t">${title}</div><div class="small">${text}</div></div><span class="tag">${on}</span>${sw("core", D.settings[key], `Send ${title}`, `data-key="${key}"`)}</div>`).join("");
  const customerRule = () => `<label class="f"><span>A new customer goes to</span><select data-ch="coreRule">${["All linked companies", "The company of the customer's Lead", "The company of the customer's CRM Deal"].map(o => `<option ${D.settings.customer_companies === o ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>
    <small id="rule_note">${ruleNote()}</small></label>`;
  const ruleNote = () => {
    const rule = D.settings.customer_companies || "";
    if (rule.includes("CRM Deal")) return D.deal_field ? `Read from the field "${esc(D.deal_field)}" of CRM Deal. A customer without a deal, or whose deal has no company, is not sent.` : "CRM Deal has no Company field on this site yet, so no customer would be sent. Add a Link field to Company in CRM Deal with Customize Form.";
    return rule.includes("Lead") ? "A customer without a Lead, or whose Lead has no company, is not sent." : "Every linked company gets each new customer.";
  };
  const supplierState = () => {
    const now = (D.settings.supplier_approved_state || "").split(",").map(x => x.trim()).filter(Boolean), list = [...new Set([...(D.supplier_states || []), ...now])];
    return list.length ? `<fieldset class="ticks"><legend>Send a supplier only in these approval states</legend>${list.map(x => `<label><input type="checkbox" data-ch="supState" value="${esc(x)}" ${now.includes(x) ? "checked" : ""}> ${esc(x)}</label>`).join("")}<small>From the Supplier workflow of this site. Nothing ticked: every supplier is sent when it is saved.</small></fieldset>` : "";
  };
  change.supState = async el => { const value = $$("[data-ch=supState]").filter(x => x.checked).map(x => x.value).join(", "); await api("save_settings", { values: { supplier_approved_state: value } }); D.settings.supplier_approved_state = value; toast("Saved"); };
  // The add-ons, the same three for every voucher
  const ADDONS = [["cancel_in_tally", "invoice_cancel", "Cancel", "Cancel in Tally too", "Cancelled in ERPNext: its voucher is cancelled in Tally. Off: the voucher stays, and Reconciliation shows it."],
    ["delete_in_tally", "invoice_delete", "Delete", "Delete in Tally too", "Deleted in ERPNext: its voucher is removed from Tally. Off: the voucher stays."],
    ["edit_values", "invoice_edit", "Change values", "Change values before sending", "Nothing is sent on submit. The Sync button opens a popup, where the figures for Tally can be changed first."]];
  const addonCard = row => `<section class="card" data-part="basic"><header><h2>Add-ons</h2>${PLAN}</header>${window.Tally.allows("addons") ? ADDONS.map(row).join("") : '<div class="li"><div class="grow small">Cancel in Tally, delete in Tally, and change values before sending are part of Premium.</div><a class="btn" href="#subscription">See the plans</a></div>'}</section>`;
  const addonTags = on => ADDONS.filter(on).map(x => `<span class="tag plan">${x[2]}</span>`).join("");
  const renameRule = () => `<div class="li"><div class="grow"><div class="t">Rename items in Tally too</div><div class="small">When an item gets a new name in ERPNext, its stock item is renamed. Off: Tally gets a second stock item.</div></div>${sw("core", D.settings.rename_items, "Rename items in Tally too", 'data-key="rename_items"')}</div>`;
  // Which companies get a new item
  const itemRule = () => {
    const linked = D.companies.filter(c => c.enabled && c.tally_company);
    if (linked.length < 2 && !D.settings.items_everywhere) return "";
    return `<div class="li"><div class="grow"><div class="t">Create new items in several companies</div><div class="small">On: every company ticked here gets each new item. Off: only the company of the item.</div></div>${sw("itemsMany", D.settings.items_everywhere, "Create new items in several companies")}</div>
      <fieldset class="ticks" id="item_cos" ${D.settings.items_everywhere ? "" : "hidden"}><legend>New items go to</legend>${linked.map(c => `<label><input type="checkbox" data-ch="itemCo" data-co="${esc(c.company)}" ${c.new_items ? "checked" : ""}> ${esc(c.company)}</label>`).join("")}
        <small>A company that is closed in Tally gets the item after you open it.</small></fieldset>`;
  };
  const returnRule = () => `<div class="li"><div class="grow"><div class="t">Credit note starts with the values in Tally</div><div class="small">When a whole invoice is returned, its credit note gets the quantity, rate, taxes and round off that the invoice has in Tally now. Off: the ERPNext values.</div></div>${sw("core", D.settings.return_from_tally, "Credit note starts with the values in Tally", 'data-key="return_from_tally"')}</div>`;
  change.core = async el => {
    D.settings[el.dataset.key] = el.checked ? 1 : 0;
    try { await api("save_settings", { values: { [el.dataset.key]: el.checked ? 1 : 0 } }); toast(el.checked ? "Switched on" : "Switched off"); } catch (e) { D.settings[el.dataset.key] = el.checked ? 0 : 1; el.checked = !el.checked; throw e; }
    if (el.dataset.key === "invoice_edit" && $("#when")) $("#when").textContent = whenOf("invoices", "On submit");
  };
  change.itemsMany = async el => {
    const on = el.checked ? 1 : 0, before = D.companies.map(c => c.new_items);
    if (on && !D.companies.some(c => c.enabled && c.tally_company && c.new_items)) D.companies.forEach(c => { c.new_items = 1; });
    D.settings.items_everywhere = on;
    try { await api("save_settings", { values: { items_everywhere: on }, companies: D.companies }); toast(on ? "Switched on" : "Switched off"); }
    catch (e) { D.settings.items_everywhere = on ? 0 : 1; D.companies.forEach((c, i) => { c.new_items = before[i]; }); el.checked = !on; throw e; }
    $("#item_cos").hidden = !on;
    for (const box of $("#item_cos").querySelectorAll("input")) box.checked = !!D.companies.find(c => c.company === box.dataset.co).new_items;
  };
  change.itemCo = async el => {
    const c = D.companies.find(x => x.company === el.dataset.co);
    c.new_items = el.checked ? 1 : 0;
    if (!D.companies.some(x => x.enabled && x.tally_company && x.new_items)) { c.new_items = 1; el.checked = true; return toast("Keep at least one company ticked, or switch this off.", true); }
    try { await api("save_settings", { companies: D.companies }); toast("Saved"); } catch (e) { c.new_items = el.checked ? 0 : 1; el.checked = !el.checked; throw e; }
  };
  change.coreRule = async el => { D.settings.customer_companies = el.value; await api("save_settings", { values: { customer_companies: el.value } }); $("#rule_note").innerHTML = ruleNote(); toast("Saved"); };
  const mapRow = m => `<div class="li"><a class="go" href="#doctypes/${encodeURIComponent(m.name)}">${icon(window.Tally.icon(m.document_type))}<span class="grow"><span class="t">${esc(m.title)}</span>
      <span class="muted small" style="display:block">${esc(m.document_type)} to ${esc(m.target_label)}. ${m.edit_values ? "With the Sync button" : SEND[m.send_on]}</span></span></a>${addonTags(x => m[x[0]])}
      ${m.tested ? "" : '<span class="tag warn" title="Tried with a simulated Tally only. Test it on a sample company first.">Beta</span>'}
      ${sw("toggle", m.enabled, `Sync ${m.title}`, `data-name="${esc(m.name)}"`)}<a href="#doctypes/${encodeURIComponent(m.name)}" class="muted" aria-label="Settings of ${esc(m.title)}">${window.Tally.ARROW}</a></div>`;
  change.toggle = async el => {
    try { D.mappings = await api("toggle_mapping", { name: el.dataset.name, enabled: el.checked ? 1 : 0 }); toast(el.checked ? "Switched on" : "Switched off"); }
    catch (e) { el.checked = !el.checked; throw e; }
    if (el.checked && await alsoSuppliers(D.mappings.find(m => m.name === el.dataset.name)?.document_type)) await SCREENS[location.hash.startsWith("#customize") ? "customize" : "doctypes"]();
  };
  // Purchases need their supplier in Tally
  async function alsoSuppliers(doctype) {
    if (D.settings.sync_suppliers || !["Purchase Invoice", "Purchase Order", "Purchase Receipt"].includes(doctype)) return false;
    if (!await ask("Switch on Suppliers too?", `A ${doctype.toLowerCase()} can go to Tally only when its supplier is there. With Suppliers on, SyncGenie creates it.`, "Switch on")) return false;
    await api("save_settings", { values: { sync_suppliers: 1 } });
    D.settings.sync_suppliers = 1;
    return true;
  }

  /* ---------------------------------------------------------------- document types */
  const own = () => D.mappings.filter(m => !D.templates.some(t => t.key === m.template));
  async function doctypes() {
    await reload();
    const groups = ["Accounting", "Stock", "Orders"], mine = own(), missing = t => !D.mappings.some(m => m.template === t.key);
    const readyRow = t => `<div class="li"><span class="go">${icon(window.Tally.icon(t.document_type))}<span class="grow"><span class="t">${esc(t.title)}</span><span class="muted small" style="display:block">${esc(t.document_type)} to ${esc(cat(t.target).label)}. Not added yet</span></span></span><button class="btn" data-act="addOne" data-key="${esc(t.key)}">Add</button></div>`;
    page("doctypes", head("Doctypes", "What goes to Tally by itself when it is saved or submitted. Open one for its settings and add-ons.", window.Tally.allows("addons") ? `<a class="btn pri" href="#customize/new">Add a doctype</a>` : "") +
      `<section class="card"><header><h2>Built in</h2><span class="muted small">Ready to use, nothing to map</span></header>${BUILT_IN.map(([key, title, , on, path, to]) => `<div class="li"><a class="go" href="#doctypes/${to}">${icon(path)}<span class="grow"><span class="t">${title}</span><span class="muted small" style="display:block">${BUILT_PAGES[to].short}. ${to === "invoices" && D.settings.invoice_edit ? "With the Sync button" : on}</span></span></a>${to === "invoices" ? addonTags(x => D.settings[x[1]]) : ""}${sw("core", D.settings[key], `Send ${title}`, `data-key="${key}"`)}<a href="#doctypes/${to}" class="muted" aria-label="Settings of ${title}">${window.Tally.ARROW}</a></div>`).join("")}</section>
      ${mine.length && window.Tally.allows("addons") ? `<section class="card"><header><h2>Customised by you</h2><a href="#customize">Customize</a></header>${mine.map(mapRow).join("")}</section>` : ""}
      ${!window.Tally.allows("addons") ? `<section class="card"><div class="li"><div class="grow"><div class="t">Add-on doctypes</div><div class="small">Purchases, payments, journals, stock, orders and your own doctypes are part of Premium.</div></div><a class="btn" href="#subscription">See the plans</a></div></section>` : groups.map(g => { const r = D.mappings.filter(m => m.group === g && !mine.includes(m)), more = D.templates.filter(t => missing(t) && cat(t.target).group === g); return r.length + more.length ? `<section class="card"><header><h2>${g}</h2><span class="muted small">Ready-made. Beta: try each one on a sample company first</span></header>${r.map(mapRow).join("")}${more.map(readyRow).join("")}</section>` : ""; }).join("")}`);
  }
  act.addOne = async el => { await api("quick_setup", { template: el.dataset.key }); await reload(); toast("Added, switched off. Check it, then switch it on."); location.hash = "#doctypes/" + encodeURIComponent(D.mappings.find(m => m.template === el.dataset.key).name); };

  /* ---------------------------------------------------------------- the built-in ones, each with its own page */
  const input = (k, l, h = "", type = "text") => `<label class="f"><span>${l}</span><input type="${type}" data-ch="set" data-key="${k}" value="${esc(D.settings[k])}">${h ? `<small>${h}</small>` : ""}</label>`;
  const BUILT_PAGES = {
    customers: { type: "Customer", short: "Each customer becomes a ledger", advanced: () => `<div class="pad grid2">${customerRule()}${input("customer_group", "Group for customers", "The Tally group of new customer ledgers.")}</div>` },
    suppliers: { type: "Supplier", short: "Each supplier becomes a ledger", advanced: () => supplierState() + `<div class="pad grid2">${input("supplier_group", "Group for suppliers", "The Tally group of new supplier ledgers. A ledger with the supplier's name that is already in this group is used.")}</div>` },
    items: { type: "Item", short: "Each new item becomes a stock item", advanced: () => itemRule() + renameRule() },
    invoices: { type: "Sales Invoice", short: "Each one becomes a voucher", addons: () => addonCard(([, key, , title, text]) => `<div class="li"><div class="grow"><div class="t">${title}</div><div class="small">${text}</div></div>${sw("core", D.settings[key], title, `data-key="${key}"`)}</div>`), advanced: () => returnRule() + `<div class="pad grid2" style="border-top:1px solid var(--line)">${input("sales_voucher_type", "Voucher type for sales invoices")}${input("credit_note_voucher_type", "Voucher type for credit notes")}</div>` },
  };
  const whenOf = (key, on) => key === "invoices" && D.settings.invoice_edit ? "With the Sync button, after the popup" : on;
  async function builtInPage(key) {
    await reload();
    const [setting, title, text, on] = BUILT_IN.find(b => b[5] === key), mine = BUILT_PAGES[key], saves = key !== "items";
    window.Tally.crumbs([title]);
    page("doctypes", head(title, mine.short + ".", `<a class="btn" href="#history/${encodeURIComponent(mine.type)}">See activity</a>`) +
      `<section class="card"><header><h2>Basic</h2></header><div class="li"><div class="grow"><div class="t">Send to Tally</div><div class="small">${text}</div></div>${sw("core", D.settings[setting], `Send ${title}`, `data-key="${setting}"`)}</div>
        <div class="li"><span class="grow">When</span><span class="muted" id="when">${whenOf(key, on)}</span></div></section>${mine.addons ? mine.addons() : ""}
      <section class="card"><header><h2>Advanced</h2></header>${mine.advanced()}</section>` + (saves ? '<div class="savebar"><span class="grow"></span><button class="btn pri" data-act="setSave">Save</button></div>' : ""));
  }

  /* ---------------------------------------------------------------- customize */
  async function customize() {
    await reload();
    const mine = own(), ready = D.mappings.filter(m => !mine.includes(m));
    page("customize", head("Customize", "Send any other ERPNext doctype to Tally, also one you made yourself, or change how a ready-made one is mapped.", `${PLAN}<a class="btn pri" href="#customize/new">Add a new doctype</a>`) +
      `<section class="card"><header><h2>Added by you</h2></header>${mine.length ? mine.map(mapRow).join("") : '<div class="empty_card">Nothing yet. Add a doctype, choose what it becomes in Tally, then drag its fields across.</div>'}</section>
      ${ready.length ? `<section class="card"><header><h2>Change a ready-made one</h2><span class="muted small">Its fields, conditions and timing</span></header>${ready.map(mapRow).join("")}</section>` : ""}`);
  }

  let P = null;           // new mapping: chosen doctype and target
  async function chooser() {
    P = { all: await api("doctypes"), dt: "", target: "", q: "" };
    window.Tally.crumbs(["Add a new doctype"]);
    page("customize", head("Add a new doctype", "Pick an ERPNext doctype and what it becomes in Tally.", PLAN) + `<div class="pick">
      <section class="card"><header><h2>ERPNext doctype</h2></header><div style="padding:12px 12px 4px"><input type="search" id="p-q" placeholder="Search ${P.all.length} document types" aria-label="Search document types"></div><div class="list" id="p-dt"></div></section>
      <section class="card"><header><h2>Tally record</h2></header><div class="list" id="p-tg"></div></section></div>
      <div class="savebar"><span class="grow muted" id="p-sum"></span><a class="btn" href="#customize">Cancel</a><button class="btn pri" data-act="pickGo" id="p-go">Map fields</button></div>`);
    $("#p-q").oninput = e => { P.q = e.target.value.toLowerCase(); drawPick(); };
    drawPick(); $("#p-q").focus();
  }
  function drawPick() {
    const rows = P.all.filter(d => d.name.toLowerCase().includes(P.q));
    $("#p-dt").innerHTML = rows.slice(0, 200).map(d => `<button class="opt ${P.dt === d.name ? "on" : ""}" data-act="pickDt" data-name="${esc(d.name)}"><span>${esc(d.name)}</span><span class="tag">${d.custom ? "Custom" : esc(d.module)}</span></button>`).join("") || '<div class="empty_card">No document type matches.</div>';
    $("#p-tg").innerHTML = ["Accounting", "Stock", "Orders"].map(g => `<div class="grp">${g}</div>` + D.catalogue.filter(t => t.group === g).map(t => `<button class="opt ${P.target === t.key ? "on" : ""}" data-act="pickTg" data-name="${t.key}"><span>${esc(t.label)}</span>${t.tested ? "" : '<span class="tag">Beta</span>'}</button>`).join("")).join("");
    $("#p-sum").textContent = P.dt && P.target ? `${P.dt} to ${cat(P.target).label}` : "";
    $("#p-go").disabled = !(P.dt && P.target);
  }
  act.pickDt = el => { P.dt = el.dataset.name; const t = D.templates.find(x => x.document_type === P.dt); if (t) P.target = t.target; drawPick(); };
  act.pickTg = el => { P.target = el.dataset.name; drawPick(); };
  act.pickGo = async () => { M = await api("auto_map", { doctype: P.dt, target: P.target }); await openEditor(true); toast(M.fields_map.length ? `${M.fields_map.length} fields mapped for you. Check them, then save.` : "No matching fields found. Drag them across."); };

  /* ---------------------------------------------------------------- drag-and-drop mapper */
  let F, opened, sel, shown;     // field groups, expanded links {path: fields}, field picked by click
  async function editor(name) {
    M = await api("get_mapping", { name });
    await openEditor(false);
  }
  async function openEditor(isNew) {
    F = await api("doctype_fields", { doctype: M.document_type }); opened = {}; shown = new Set([""]); sel = null; dirty = !!isNew;
    M.map = Object.fromEntries(M.fields_map.map(r => [r.target_field, r]));
    M.cond = JSON.parse(M.conditions || "[]");
    await loadUsedLinks();
    const t = cat(M.target);
    window.Tally.crumbs([M.title]);
    tab = isNew ? "fields" : "basic";
    page("doctypes", head(`<span>${esc(M.document_type)}</span> <span class="muted" style="font-weight:400">to</span> ${esc(t.label)}`, "Basic settings first. Under Field mapping, drag a field onto a Tally field, or click one and then the other.",
      `${t.tested ? "" : '<span class="tag warn">Beta: try it on a sample company first</span>'}<button class="btn" data-act="autoFill">Map automatically</button><button class="btn" data-act="preview">Preview</button>`) +
      `<div class="tabs" role="group" aria-label="Part">${[["basic", "Basic"], ["fields", "Field mapping"], ["conditions", "Conditions"]].map(([k, l]) => `<button type="button" data-act="part" data-key="${k}" aria-pressed="${k === tab}">${l}</button>`).join("")}</div><div class="mapper on_${tab}"><section class="card src" aria-label="ERPNext fields"><div style="padding:12px 12px 6px"><input type="search" id="q" placeholder="Search fields" aria-label="Search fields"></div><div class="list" id="src"></div></section>
       <div id="dst"></div></div>
       <div class="savebar"><span class="grow small muted" id="state"></span>${M.name ? '<button class="btn danger" data-act="del">Delete</button>' : ""}<label class="row"><span>Sync</span>${sw("mEnabled", M.enabled, "Sync this document type")}</label><button class="btn pri" data-act="save">Save</button></div>`);
    $("#q").oninput = drawSrc;
    drawSrc(); drawDst();
  }
  let tab = "basic";
  act.part = el => { tab = el.dataset.key; $(".mapper").className = `mapper on_${tab}`; $$(".tabs button").forEach(b => b.setAttribute("aria-pressed", b === el)); scrollTo(0, 0); };
  const allFields = () => [...F.flatMap(g => g.fields.map(f => ({ ...f, group: g }))), ...Object.values(opened).flatMap(o => o.fields.map(f => ({ ...f, group: o.group, via: o.label })))];
  function labelOf(path) {
    const f = allFields().find(x => x.path === path);
    if (f) return (f.group.table ? f.group.label + ": " : "") + (f.via ? f.via + " > " : "") + f.label;
    return path;
  }
  const tableOf = path => (F.find(g => g.table && path.startsWith(g.table + ".")) || { table: "" }).table;

  function drawSrc() {
    const q = $("#q").value.trim().toLowerCase(), used = new Set(Object.values(M.map).map(r => r.source));
    const hit = f => !q || f.label.toLowerCase().includes(q) || f.path.toLowerCase().includes(q);
    const chip = f => {
      const o = opened[f.path], kids = o && o.open ? o.fields.filter(x => x.path !== f.path + ".name").map(chip).join("") : "";
      if (!hit(f) && !kids) return "";
      const main = f.only_open ? `<button class="chip" style="cursor:pointer" data-act="openLink" data-path="${esc(f.path)}"><span class="n">${esc(f.label)}</span></button>` :
        `<button class="chip ${sel === f.path ? "sel" : ""} ${used.has(f.path) ? "used" : ""}" data-act="pickField" data-path="${esc(f.path)}" title="${esc(f.path)}" aria-pressed="${sel === f.path}"><span class="grip" aria-hidden="true">⠿</span><span class="n">${esc(f.label)}</span><small>${used.has(f.path) ? "Used" : esc(f.type)}</small></button>`;
      return f.link ? `<div class="exp">${main}<button class="open" data-act="openLink" data-path="${esc(f.path)}" aria-expanded="${!!(o && o.open)}" aria-label="Fields of ${esc(f.label)}" title="Fields of ${esc(f.link)}">${o && o.open ? "−" : "+"}</button></div>${kids ? `<div class="kids">${kids}</div>` : ""}` : main;
    };
    for (const p of used) if (p) shown.add(tableOf(p));
    const groups = [...F].sort((a, b) => (b.table === "") - (a.table === "") || shown.has(b.table) - shown.has(a.table));
    $("#src").innerHTML = groups.map(g => {
      const h = g.fields.map(chip).join(""), open = q || shown.has(g.table);
      return h ? `<button class="grp" data-act="showTable" data-table="${esc(g.table)}" aria-expanded="${!!open}">${open ? "▾" : "▸"} ${esc(g.label)}${g.table ? ' <span class="muted" style="font-weight:400">lines</span>' : ""}</button>${open ? h : ""}` : "";
    }).join("") || '<div class="empty_card">No field matches.</div>';
  }
  act.showTable = el => { const t = el.dataset.table; shown.has(t) ? shown.delete(t) : shown.add(t); drawSrc(); };
  act.openLink = async el => {
    const path = el.dataset.path, f = allFields().find(x => x.path === path);
    if (opened[path]) opened[path].open = !opened[path].open;
    else await loadLink(f, true);
    drawSrc(); drawDst();
  };
  async function loadLink(f, open) {
    const g = await api("doctype_fields", { doctype: f.link, prefix: f.path + "." });
    opened[f.path] = { open, label: f.label, group: f.group, fields: g[0].fields };
  }
  async function loadUsedLinks() { // so mapped linked fields show their names
    for (const r of Object.values(M.map)) {
      const parts = (r.source || "").split(".");
      for (let n = 1; n < parts.length; n++) {
        const path = parts.slice(0, n).join("."), f = allFields().find(x => x.path === path);
        if (f && f.link && !opened[path]) await loadLink(f, false);
      }
    }
  }

  function drawDst() {
    const t = cat(M.target), sub = F.length;
    const opt = (k, v, l) => `<option value="${v}" ${M[k] === v ? "selected" : ""}>${l}</option>`;
    const slot = (s, f) => {
      const key = `${s.key}.${f.key}`, r = M.map[key];
      const can = sel && !fits(sel, s);
      const inner = !r ? `<button class="drop ${can ? "can" : ""}" data-act="place" data-key="${key}"><span class="v">${can ? "Place here" : esc(f.hint || "Drop a field")}</span></button><button class="btn link small" data-act="fixed" data-key="${key}">Fixed value</button>` :
        `<div class="drop full ${can ? "can" : ""}" data-act="place" data-key="${key}">${r.source_type === "Fixed" ? `<span class="tag">Fixed</span><input type="text" data-ch="fixedVal" data-key="${key}" value="${esc(r.fixed_value)}" aria-label="Fixed value for ${esc(f.label)}">` :
          `<span class="v" title="${esc(r.source)}">${esc(labelOf(r.source))}</span><select data-ch="transform" data-key="${key}" aria-label="Change ${esc(f.label)}">${["", "Absolute", "Negative", "Uppercase", "Plain text"].map(x => `<option value="${x}" ${(r.transform || "") === x ? "selected" : ""}>${x || "As is"}</option>`).join("")}</select>`}
          <button class="ico" data-act="clear" data-key="${key}" aria-label="Remove ${esc(f.label)}">✕</button></div>`;
      return `<div class="slot"><div class="lab">${esc(f.label)}${f.required ? ' <span class="req" title="Tally needs this">*</span>' : ""}</div><div class="row" style="flex-wrap:nowrap">${inner}</div></div>`;
    };
    $("#dst").innerHTML = t.sections.map(s => `<section class="card" data-sec="${s.key}"><header><h2>${esc(s.label)}</h2>${s.table ? '<span class="muted small">One for each row of a table</span>' : ""}</header><div style="padding:8px 0">${s.fields.map(f => slot(s, f)).join("")}</div></section>`).join("") + `
      <section class="card" data-part="basic"><header><h2>When and how</h2></header><div class="pad grid2">
        <label class="f"><span>Name</span><input type="text" data-ch="opt" data-key="title" value="${esc(M.title)}"></label>
        <label class="f"><span>Send</span><select data-ch="opt" data-key="send_on">${opt("send_on", "Save", "When saved")}${opt("send_on", "Submit", "When submitted")}${opt("send_on", "Manual", "Only with the Sync button")}</select></label>
        <label class="f"><span>Company</span><select data-ch="opt" data-key="company_mode">${opt("company_mode", "From the document", "From the document")}${opt("company_mode", "All linked companies", "All linked companies")}</select></label></div>
        ${[["update_existing", "Update it in Tally when it changes"], ["create_missing", "Create missing customers, suppliers and items first"]].map(([k, l]) => `<div class="li"><span class="grow">${l}</span>${sw("flag", M[k], l, `data-key="${k}"`)}</div>`).join("")}</section>
      ${t.kind === "voucher" ? addonCard(([k, , , title, text]) => `<div class="li"><div class="grow"><div class="t">${title}</div><div class="small">${text}</div></div>${sw("flag", M[k], title, `data-key="${k}"`)}</div>`) : ""}
      <section class="card" data-part="conditions"><header><h2>Only send when</h2><button class="btn link" data-act="condAdd">Add condition</button></header>${M.cond.map((c, i) => `<div class="li" style="flex-wrap:wrap">
        <select style="flex:2 1 150px;width:auto" data-ch="cond" data-i="${i}" data-key="field" aria-label="Field">${F[0].fields.filter(f => !f.only_open).map(f => `<option value="${esc(f.path)}" ${f.path === c.field ? "selected" : ""}>${esc(f.label)}</option>`).join("")}</select>
        <select style="flex:1 1 110px;width:auto" data-ch="cond" data-i="${i}" data-key="op" aria-label="Test">${[["=", "is"], ["!=", "is not"], [">", "is more than"], ["<", "is less than"], ["set", "is filled in"], ["not set", "is empty"]].map(([v, l]) => `<option value="${esc(v)}" ${v === c.op ? "selected" : ""}>${l}</option>`).join("")}</select>
        ${/set/.test(c.op) ? "" : `<input type="text" style="flex:1 1 110px;width:auto" data-ch="cond" data-i="${i}" data-key="value" value="${esc(c.value)}" aria-label="Value">`}<button class="ico" data-act="condDel" data-i="${i}" aria-label="Remove condition">✕</button></div>`).join("") || '<div class="li muted">Every document is sent.</div>'}</section>`;
    drawState();
  }
  function missing() {
    return cat(M.target).sections.flatMap(s => {
      const used = s.fields.some(f => M.map[`${s.key}.${f.key}`]);
      return s.table && !used ? [] : s.fields.filter(f => f.required && !M.map[`${s.key}.${f.key}`]).map(f => f.label);
    });
  }
  function drawState() { const m = missing(); $("#state").textContent = m.length ? `Still needed: ${m.join(", ")}` : dirty ? "Changes not saved" : ""; }
  const touch = () => { dirty = true; };

  // Why a field cannot go into a section, or "" when it can
  function fits(path, s) {
    const table = tableOf(path);
    if (!s.table) return table ? `${s.label} takes one value per document, so line fields do not fit.` : "";
    if (!table) return `${s.label} needs a field from a table, such as the item lines.`;
    const other = s.fields.map(f => M.map[`${s.key}.${f.key}`]).find(r => r && r.source_type !== "Fixed" && tableOf(r.source) !== table);
    return other ? `${s.label} already uses another table. Remove those fields first.` : "";
  }
  function put(path, key) {
    const s = cat(M.target).sections.find(x => x.key === key.split(".")[0]), why = fits(path, s);
    if (why) return toast(why, true);
    M.map[key] = { target_field: key, source_type: "Field", source: path, fixed_value: "", transform: "" };
    sel = null; touch(); drawSrc(); drawDst();
  }
  act.pickField = el => { sel = sel === el.dataset.path ? null : el.dataset.path; drawSrc(); drawDst(); };
  act.place = el => { if (sel) put(sel, el.dataset.key); };
  act.fixed = el => { const k = el.dataset.key; M.map[k] = { target_field: k, source_type: "Fixed", source: "", fixed_value: "", transform: "" }; touch(); drawDst(); $(`input[data-key="${k}"]`).focus(); };
  act.clear = el => { delete M.map[el.dataset.key]; touch(); drawSrc(); drawDst(); };
  change.fixedVal = el => { M.map[el.dataset.key].fixed_value = el.value; touch(); drawState(); };
  change.transform = el => { M.map[el.dataset.key].transform = el.value; touch(); drawState(); };
  change.opt = el => { M[el.dataset.key] = el.value; touch(); drawState(); };
  change.flag = el => { M[el.dataset.key] = el.checked ? 1 : 0; touch(); drawState(); };
  change.mEnabled = el => { M.enabled = el.checked ? 1 : 0; touch(); drawState(); };
  act.condAdd = () => { M.cond.push({ field: F[0].fields.find(f => !f.only_open).path, op: "=", value: "" }); touch(); drawDst(); };
  act.condDel = el => { M.cond.splice(+el.dataset.i, 1); touch(); drawDst(); };
  change.cond = el => { M.cond[+el.dataset.i][el.dataset.key] = el.value; touch(); el.dataset.key === "op" ? drawDst() : drawState(); };

  // Pointer events rather than HTML drag and drop: the same code serves mouse, pen and touch in every browser.
  let drag = null, swallow = false;
  const slotAt = (x, y) => document.elementFromPoint(x, y)?.closest?.("#dst .drop");
  function hover() {
    const d = slotAt(drag.mx, drag.my);
    $$(".drop.over").forEach(x => x !== d && x.classList.remove("over"));
    d?.classList.add("over");
  }
  function autoScroll() { // near the top or bottom edge the page moves by itself
    if (!drag) return;
    const edge = drag.my < 70 ? drag.my - 70 : drag.my > innerHeight - 120 ? drag.my - innerHeight + 120 : 0;
    if (edge) { scrollBy(0, edge / 5); hover(); }
    requestAnimationFrame(autoScroll);
  }
  function endDrag(e) {
    const d = drag; drag = null;
    if (!d?.ghost) return;
    swallow = true; setTimeout(() => { swallow = false; }); d.ghost.remove(); document.body.classList.remove("dragging");
    const slot = e && slotAt(e.clientX, e.clientY);
    if (slot) put(d.path, slot.dataset.key);
    if (M && $("#dst")) { drawSrc(); drawDst(); }
  }
  document.addEventListener("pointerdown", e => {
    swallow = false;
    const c = e.target.closest?.(".chip[data-act=pickField]");
    if (!c || e.button || (e.pointerType === "touch" && !e.target.closest(".grip"))) return;
    drag = { path: c.dataset.path, chip: c, x: e.clientX, y: e.clientY, id: e.pointerId };
  });
  document.addEventListener("pointermove", e => {
    if (!drag || e.pointerId !== drag.id) return;
    drag.mx = e.clientX; drag.my = e.clientY;
    if (!drag.ghost) {
      if (Math.hypot(drag.mx - drag.x, drag.my - drag.y) < 5) return;
      drag.ghost = document.createElement("div");
      drag.ghost.className = "ghost"; drag.ghost.textContent = $(".n", drag.chip).textContent;
      document.body.append(drag.ghost); document.body.classList.add("dragging"); drag.chip.classList.add("drag");
      for (const s of cat(M.target).sections) if (!fits(drag.path, s)) $$(`[data-sec="${s.key}"] .drop`).forEach(d => d.classList.add("can"));
      autoScroll();
    }
    drag.ghost.style.transform = `translate(${drag.mx + 12}px,${drag.my + 8}px)`;
    hover();
  });
  document.addEventListener("pointerup", e => { if (drag && e.pointerId === drag.id) endDrag(e); });
  document.addEventListener("pointercancel", () => endDrag());
  document.addEventListener("keydown", e => { if (e.key === "Escape") endDrag(); });

  const payload = () => ({ ...Object.fromEntries(["name", "title", "enabled", "document_type", "target", "send_on", "update_existing", "create_missing", "cancel_in_tally", "delete_in_tally", "edit_values", "company_mode", "template"].map(k => [k, M[k]])), conditions: M.cond, fields_map: Object.values(M.map) });
  act.autoFill = async () => {
    const a = await api("auto_map", { doctype: M.document_type, target: M.target });
    let n = 0;
    for (const r of a.fields_map) {
      if (M.map[r.target_field]) continue;
      if (r.source_type === "Field" && fits(r.source, cat(M.target).sections.find(s => s.key === r.target_field.split(".")[0]))) continue;
      M.map[r.target_field] = r; n++;
    }
    if (n) touch();
    drawSrc(); drawDst(); toast(n ? `${n} empty fields filled` : "Nothing more to fill");
  };
  act.save = async () => {
    const isNew = !M.name, r = await api("save_mapping", { data: payload() });
    dirty = false; toast("Saved"); await reload();
    if (isNew) return location.hash = `#doctypes/${encodeURIComponent(r.name)}`;
    M.enabled = r.enabled; drawState();
    if (r.enabled) await alsoSuppliers(r.document_type);
  };
  act.del = async () => { if (!await ask("Delete this mapping?", `"${M.title}" will be removed. Nothing changes in Tally.`, "Delete", true)) return; await api("delete_mapping", { name: M.name }); dirty = false; toast("Deleted"); location.hash = "#doctypes"; };

  /* ---------------------------------------------------------------- preview */
  act.preview = async () => {
    const docs = await api("sample_docs", { doctype: M.document_type });
    window.Tally.panel("Preview", `<p class="muted">See what one document becomes. Nothing is sent.</p>
      <div class="row" style="margin:14px 0"><input type="text" class="grow" style="width:auto" id="pv" list="pvl" value="${esc(docs[0] || "")}" placeholder="${esc(M.document_type)} ID" aria-label="Document"><datalist id="pvl">${docs.map(d => `<option value="${esc(d)}">`).join("")}</datalist><button class="btn pri" data-act="pvGo">Show</button></div><div id="pvo"></div>`);
    if (docs.length) await act.pvGo(); else $("#pvo").innerHTML = `<div class="empty_card">No ${esc(M.document_type)} to preview yet.</div>`;
  };
  act.pvGo = async () => {
    const r = await api("preview", { data: payload(), docname: $("#pv").value.trim() }), t = cat(M.target);
    const num = v => typeof v === "number" ? v.toLocaleString("en-IN", { maximumFractionDigits: 4 }) : v;
    const v = r.values || {};
    $("#pvo").innerHTML = (r.applies ? "" : '<div class="note">The conditions do not match this document, so it would not be sent.</div>') + (r.ok ? "" : `<div class="note bad">${esc(r.message)}</div>`) +
      t.sections.map(s => {
        if (s.table) {
          const rows = v[s.key] || [], cols = s.fields.filter(f => rows.some(x => x[f.key] != null && x[f.key] !== ""));
          return rows.length ? `<section class="card"><header><h2>${esc(s.label)}</h2></header><div class="scroll"><table><thead><tr>${cols.map(f => `<th>${esc(f.label)}</th>`).join("")}</tr></thead><tbody>${rows.map(x => `<tr>${cols.map(f => `<td>${esc(num(x[f.key]))}</td>`).join("")}</tr>`).join("")}</tbody></table></div></section>` : "";
        }
        const fs = s.fields.filter(f => v[f.key] != null);
        return fs.length ? `<section class="card"><header><h2>${esc(s.label)}</h2></header><table>${fs.map(f => `<tr><td class="muted">${esc(f.label)}</td><td>${esc(num(v[f.key]))}</td></tr>`).join("")}</table></section>` : "";
      }).join("") + (r.xml ? `<details style="margin-top:16px"><summary>XML for Tally</summary><pre>${window.Tally.pretty_xml(r.xml)}</pre></details>` : "");
  };

  /* ---------------------------------------------------------------- companies */
  // The same rule as the server: "ABC PVT LTD" also means "ABC PVT LTD - FY 2027-28"
  const starts = (full, base) => { const [f, b] = [full, base].map(x => x.trim().replace(/\s+/g, " ").toLowerCase()); return b && f.startsWith(b) && !/[\p{L}\p{N}]/u.test(f[b.length] || ""); };
  const OTHER = "__other__";
  function companyField(c, i) {
    const label = `aria-label="Tally company for ${esc(c.company)}"`, choices = T?.ok ? T.choices : [];
    if (c.typing) return `<input type="text" class="co" data-ch="coName" data-i="${i}" value="${esc(c.tally_company)}" placeholder="Name as in Tally, without the year" ${label}>`;
    const mine = choices.find(x => x.value === c.tally_company), now = c.tally_company && choices.find(x => starts(x.label, c.tally_company));
    return `<select class="co" data-ch="coPick" data-i="${i}" ${label}><option value="">Not linked</option>
      ${c.tally_company && !mine ? `<option value="${esc(c.tally_company)}" selected>${esc(now ? now.label : `${c.tally_company} (not open in Tally now)`)}</option>` : ""}
      ${choices.filter(x => x !== now || mine).map(x => `<option value="${esc(x.value)}" ${x === mine ? "selected" : ""}>${esc(x.label)}</option>`).join("")}
      <option value="${OTHER}">Type another name...</option></select>`;
  }
  const openNote = () => `<div class="li"><div class="grow small">${T?.ok ? T.open.length ? `Open in Tally now: ${T.open.length}. Is one missing? Open it in Tally, then refresh.` : "No company is open in Tally. Open your companies there, then refresh." : esc(T?.message || "Tally was not asked yet.")}</div><button class="btn" type="button" data-act="coRefresh">Refresh list</button></div>`;
  const companyRows = () => openNote() + (D.companies.length ? D.companies.map((c, i) => `<div class="li"><div class="grow" style="flex:1 1 210px"><div class="t">${esc(c.company)}</div><div class="small">${esc(c.abbr)}</div></div>
      ${companyField(c, i)}${sw("coOn", c.enabled, `Sync ${c.company}`, `data-i="${i}" ${c.tally_company ? "" : "disabled"}`)}</div>`).join("") : '<div class="empty_card">This site has no company yet. Create one in ERPNext first.</div>');
  const drawCompanies = () => { $("#co_rows").innerHTML = companyRows(); };
  function setCompany(c, name) { c.tally_company = name; c.enabled = name ? 1 : 0; dirty = true; }
  change.coPick = el => {
    const c = D.companies[el.dataset.i];
    if (el.value === OTHER) { c.typing = 1; drawCompanies(); $(`input.co[data-i="${el.dataset.i}"]`).focus(); return; }
    setCompany(c, el.value); drawCompanies(); $(`select.co[data-i="${el.dataset.i}"]`).focus();
  };
  change.coName = el => { const c = D.companies[el.dataset.i]; c.typing = 0; setCompany(c, el.value.trim()); drawCompanies(); };
  act.coRefresh = async () => { T = await api("test_connection"); drawCompanies(); if (!T.ok) toast(T.message, true); };
  change.coOn = el => { D.companies[el.dataset.i].enabled = el.checked ? 1 : 0; dirty = true; };
  async function companies() {
    await reload();
    page("links", head("Link companies", "The companies of this ERPNext site, and the Tally company for each one. A company that is not linked sends nothing.") + `<div class="card" id="co_rows">${companyRows()}</div>
      <div class="savebar"><span class="grow"></span><button class="btn pri" data-act="coSave">Save</button></div>`);
    had = linked();
    if (T?.ok && had) return;
    if (had) T = await api("test_connection"); else await checkTally(); // nothing is linked yet: companies with the same name are filled in, and saved with Save only
    if ($("#co_rows")) drawCompanies();
  }
  let had = false; // a company was linked before this page was opened
  const linked = () => D.companies.some(c => c.enabled && c.tally_company);
  act.coSave = async () => {
    const first = !had && linked();
    // The first link does not start the sync by itself: the user looks at what is sent, then switches it on
    await api("save_settings", { companies: D.companies, ...(first ? { values: { enabled: 0 } } : {}) });
    had = linked(); dirty = false; toast("Saved"); await fresh();
    if (first) $("#co_rows").insertAdjacentHTML("beforebegin", `<div class="note ok">Your companies are linked. Nothing is sent yet. Look at <a href="#doctypes">what is sent</a> first, then switch on <a href="#settings">Live sync</a>.</div>`);
  };
  const fresh = async () => { Object.assign(window.Tally.about(), await api("start")); await window.Tally.refresh(); }; // connected or linked now: the other pages know it too

  /* ---------------------------------------------------------------- ledgers */
  let L = null;
  async function ledgers(company, check) {
    await (company ? 0 : reload());
    const list = D.companies.filter(c => c.enabled && c.tally_company);
    if (!list.length) return page("ledgers", head("Ledgers", "Which Tally ledger each ERPNext account goes to.") + '<div class="card empty_card">Link a company first. <a href="#links">Open Companies</a></div>');
    company ||= list[0].company;
    L = { company, edits: {}, only: false, q: "", ...(await api("ledgers", { company, check: check ? 1 : 0 })) };
    page("ledgers", head("Ledgers", "ERPNext names are used as they are, unless you type another name.", `<select style="width:auto" data-ch="lCo" aria-label="Company">${list.map(c => `<option ${c.company === company ? "selected" : ""}>${esc(c.company)}</option>`).join("")}</select><button class="btn" data-act="lCheck">Check in Tally</button>`) +
      (L.message ? `<div class="note bad">${esc(L.message)}</div>` : "") + `<div class="row" style="margin-bottom:12px"><input type="search" class="grow" style="width:auto" id="lq" placeholder="Search accounts" aria-label="Search accounts">${check && !L.message ? `<label class="row">${sw("lOnly", false, "Only missing")}<span>Only missing in Tally</span></label>` : ""}</div>
      <div class="card scroll" id="lt"></div><datalist id="ln">${L.names.map(n => `<option value="${esc(n)}">`).join("")}</datalist>
      <div class="savebar"><span class="grow"></span><button class="btn pri" data-act="lSave">Save</button></div>`);
    $("#lq").oninput = e => { L.q = e.target.value.toLowerCase(); drawLedgers(); };
    drawLedgers();
  }
  function drawLedgers() {
    const rows = L.rows.filter(r => (!L.only || r.found === false) && (r.account + r.ledger).toLowerCase().includes(L.q));
    $("#lt").innerHTML = rows.length ? `<table><thead><tr><th>ERPNext account</th><th>Type</th><th style="width:42%">Tally ledger</th><th></th></tr></thead><tbody>${rows.map(r => `<tr><td>${esc(r.account)}</td><td class="muted small">${esc(r.type)}</td><td><input type="text" list="ln" data-ch="lName" data-account="${esc(r.account)}" value="${esc(L.edits[r.account] ?? r.ledger)}" aria-label="Tally ledger for ${esc(r.account)}"></td><td>${r.found == null ? "" : r.found ? '<span class="tag ok">In Tally</span>' : '<span class="tag bad">Missing</span>'}</td></tr>`).join("")}</tbody></table>` : '<div class="empty_card">No account to show.</div>';
  }
  change.lName = el => { L.edits[el.dataset.account] = el.value; dirty = true; };
  change.lOnly = el => { L.only = el.checked; drawLedgers(); };
  const leave = async () => !dirty || ask("Leave without saving?", "Your changes on this page are not saved yet.", "Leave", true);
  change.lCo = async el => { if (!await leave()) { el.value = L.company; return; } dirty = false; await ledgers(el.value); };
  act.lCheck = async () => { if (!await leave()) return; dirty = false; await ledgers(L.company, 1); };
  act.lSave = async () => { await api("save_settings", { ledger_map: L.edits }); dirty = false; toast("Saved"); await ledgers(L.company, L.rows.some(r => r.found != null)); };

  /* ---------------------------------------------------------------- settings */
  async function settings() {
    await reload();
    const s = D.settings, inp = input;
    page("settings", head("Settings", "Live sync, names in Tally, and what happens when sending fails. The way to Tally is under Connection, what is sent is under Doctypes.", `<label class="row"><span>Live sync</span>${sw("live", s.enabled, "Live sync")}</label><button class="btn" data-act="setCheck">Save and check connection</button>`) + `<div id="conn"></div>
      <section class="card"><header><h2>Connection</h2></header><div class="pad grid2"><div class="f"><span class="t" style="font-weight:600">Tally is reached</span><div style="margin-top:6px">${byKey() ? "With the connection key" : `At ${esc(s.tally_url || "no address yet")}`}. <a href="#connection">Change</a></div></div>${inp("timeout", "Wait for Tally (seconds)", "", "number")}
        <label class="f"><span>Tally version</span><select data-ch="set" data-key="ledger_format">${["TallyPrime 3 or later", "Older"].map(o => `<option ${s.ledger_format === o ? "selected" : ""}>${o}</option>`).join("")}</select></label></div></section>
      <section class="card"><header><h2>Names in Tally</h2></header><div class="pad grid2">${inp("round_off_ledger", "Round off ledger")}${inp("godown", "Default godown")}${inp("discount_ledger", "Discount ledger", "Used by the ready-made and customised doctypes only.")}</div></section>
      <section class="card"><header><h2>When sending fails, and activity</h2></header>
        <div class="li"><span class="grow">Try again every 10 minutes</span>${sw("setFlag", s.auto_retry, "Try again every 10 minutes", 'data-key="auto_retry"')}</div>
        <div class="pad grid2" style="border-top:1px solid var(--line)">${inp("max_attempts", "Stop after this many tries", "", "number")}${inp("keep_logs_days", "Keep technical details (days)", "", "number")}${inp("keep_history_days", "Keep activity (days)", "0 keeps it for good", "number")}</div></section>
      <div class="savebar"><span class="grow"></span><button class="btn pri" data-act="setSave">Save</button></div>`);
  }
  change.live = async el => {
    if (!el.checked && !await ask("Pause live sync?", "Nothing goes to Tally until you switch it on again. What is saved meanwhile is sent then.", "Pause", true)) { el.checked = true; return; }
    await api("save_settings", { values: { enabled: el.checked ? 1 : 0 } }); D.settings.enabled = el.checked ? 1 : 0; window.Tally.about().live = D.settings.enabled; toast(!el.checked ? "Live sync is paused" : window.Tally.about().plan ? "Live sync is on" : "Live sync is on. It starts when you choose a plan.");
  };
  change.set = el => { D.settings[el.dataset.key] = el.type === "number" ? +el.value : el.value; dirty = true; };
  change.setFlag = el => { D.settings[el.dataset.key] = el.checked ? 1 : 0; dirty = true; };
  act.setSave = async () => { await api("save_settings", { values: D.settings }); dirty = false; toast("Saved"); fresh(); };
  act.setCheck = async () => { await act.setSave(); location.hash = "check"; };

  /* ---------------------------------------------------------------- connection: the console */
  let side = "tally", fresh_key = "", watch = 0;
  const DOWNLOAD = "https://tailscale.com/download/", CONNECTOR = "/assets/syncgenie/connector/syncgenie_connector.ps1";
  const KEY = { none: ["", "No key yet"], new: ["warn", "Not used yet"], on: ["ok", "Connector is running"], off: ["bad", "Connector is not running"] };
  const site = () => D.server?.site || location.origin;
  const keyBox = () => {
    const k = D.connector || { state: "none" }, [css, text] = KEY[k.state];
    return `<div class="li"><div class="grow"><div class="t">${k.state === "none" ? "No connection key" : `Key ending in ${esc(k.hint)}`} <span class="tag ${css}">${text}</span></div>
        <div class="small">${k.state === "none" ? "Make one key for the computer where TallyPrime runs." : `${k.computer ? `Used on ${esc(k.computer)}. ` : ""}Made on ${window.Tally.when(k.made)} by ${esc(k.by)}.${k.last_seen ? ` Last seen ${window.Tally.when(k.last_seen)}.` : ""}`}</div></div>
        ${k.state === "none" ? '<button class="btn pri" data-act="keyNew">Make a key</button>' : '<button class="btn" data-act="keyNew">New key</button><button class="btn danger" data-act="keyDelete">Delete key</button>'}</div>
      ${fresh_key ? `<div class="pad" style="border-top:1px solid var(--line)"><div class="note" style="margin:0"><strong>Copy the key now. It is shown only this once.</strong><div class="cmd"><code>${esc(fresh_key)}</code><button class="btn" type="button" data-act="copy">Copy</button></div>Treat it like a password: whoever has it can take the place of your Tally computer.</div></div>` : ""}
      ${k.state === "none" || k.state === "on" && !fresh_key ? "" : `<div class="pad" style="border-top:1px solid var(--line)"><strong>On the computer with TallyPrime</strong><ol class="how">
        <li>Download the connector there: <a href="${CONNECTOR}" download>syncgenie_connector.ps1</a></li>
        <li>Open <strong>PowerShell</strong> (not as administrator) and run: <div class="cmd"><code>powershell -ExecutionPolicy Bypass -File "$env:USERPROFILE\\Downloads\\syncgenie_connector.ps1" -Setup -Site ${esc(site())}</code><button class="btn" type="button" data-act="copy">Copy</button></div></li>
        <li>Paste the key when it asks, and press Enter. The connector runs from then on, and starts when that user signs in to Windows.</li></ol></div>`}`;
  };
  // While the key waits for its computer, look every few seconds whether the connector has come
  function watchKey() {
    clearTimeout(watch);
    watch = setTimeout(async () => {
      if (!$("#key_box") || document.hidden) return $("#key_box") && watchKey();
      const before = D.connector.state;
      try { D.connector = await window.Tally.server("connector.status"); } catch (e) { return; }
      if (D.connector.state !== before && $("#key_box")) { if (D.connector.state === "on") { fresh_key = ""; toast("The connector is running"); fresh(); } $("#key_box").innerHTML = keyBox(); }
      if ($("#key_box") && D.connector.state !== "none") watchKey();
    }, 4000);
  }
  act.keyNew = async () => {
    if (D.connector.state !== "none" && !await ask("Make a new key?", "The key you have now stops working at once. The connector has to be set up again with the new one.", "Make a new key", true)) return;
    const r = await window.Tally.server("connector.create_key");
    fresh_key = r.key; D.connector = r.status; $("#key_box").innerHTML = keyBox(); watchKey(); fresh();
  };
  act.keyDelete = async () => {
    if (!await ask("Delete the key?", "The connector cannot reach this site any more, and nothing goes to Tally until you make a new key.", "Delete", true)) return;
    D.connector = await window.Tally.server("connector.revoke_key"); fresh_key = ""; $("#key_box").innerHTML = keyBox(); toast("Deleted"); fresh();
  };
  const byKey = () => (D.settings.connect_by || "Connection key") === "Connection key";
  const WAYS = [["Connection key", "With a connection key", "A small program on the Tally computer connects to this site with your key. No Tailscale, no open port and no fixed address. Best for most."],
    ["Direct address", "With a direct address", "This server opens the address of the Tally computer. Both must be in one private network, for example with Tailscale."]];
  change.way = async el => {
    if (D.companies.some(c => c.enabled && c.tally_company) && (el.value === "Connection key" ? D.settings.tally_url && D.connector.state !== "on" : D.connector.state === "on") &&
        !await ask(el.value === "Connection key" ? "Change to the connection key?" : "Change to a direct address?", "From now on documents wait, until the new way to Tally works. Nothing is lost: then they are sent.", "Change")) return connection();
    D.settings.connect_by = el.value; await api("save_settings", { values: { connect_by: el.value } }); connection(); fresh(); };
  const serverCard = () => {
    const on = D.companies.filter(c => c.enabled && c.tally_company).length, v = D.server || {};
    return `<section class="card"><header><h2>ERP server</h2><span class="muted small">This ERPNext site, and its companies</span></header><div class="pad"><dl class="facts"><dt>Site</dt><dd>${esc(site())}</dd>${v.erpnext ? `<dt>ERPNext</dt><dd>${esc(v.erpnext)}</dd>` : ""}${v.frappe ? `<dt>Frappe</dt><dd>${esc(v.frappe)}</dd>` : ""}<dt>Companies</dt><dd>${D.companies.length}, ${on} linked to Tally</dd></dl></div>
      ${D.companies.map(c => `<div class="li"><div class="grow"><div class="t">${esc(c.company)}</div><div class="small">${c.tally_company ? `In Tally: ${esc(c.tally_company)}` : "Sends nothing"}</div></div><span class="tag ${c.enabled && c.tally_company ? "ok" : ""}">${!c.tally_company ? "Not linked" : c.enabled ? "Linked" : "Switched off"}</span></div>`).join("")}
      <div class="li"><span class="grow"></span><a class="btn" href="#links">Link companies</a></div></section>`;
  };
  async function connection() {
    if (!D.server) await reload();
    const near = place().key === "Same network", key = byKey();
    page("connection", head("Connection", "Connect this ERPNext site with your TallyPrime.", '<a class="btn" href="#guide">All steps in detail</a>') +
      `<section class="card"><header><h2>1. Tally connection</h2></header><div class="pad"><div class="places" role="radiogroup" aria-label="How to connect">${WAYS.map(([v, t, x]) => `<label class="place"><input type="radio" name="way" value="${v}" data-ch="way" ${(key ? WAYS[0][0] : WAYS[1][0]) === v ? "checked" : ""}><span><strong>${t}</strong><span class="small">${x}</span></span></label>`).join("")}</div></div></section>
      ${key ? `<section class="card"><header><h2>2. Connection key</h2></header><div id="key_box">${keyBox()}</div></section>` : `
      <section class="card"><header><h2>2. Where does your Tally run?</h2></header><div class="pad">${placeCards()}</div></section>
      ${near ? '<div class="note section">Both are in the same network, so Tailscale is not needed. Use the network address of the Tally computer.</div>' : `<section class="card"><header><h2>3. Install Tailscale on both computers</h2><span class="muted small">A private network between ERPNext and Tally</span></header>
        <div class="pad"><div class="tabs" role="group" aria-label="Computer">${[["tally", "Tally computer (Windows)"], ["server", "ERPNext server (Linux)"]].map(([k, l]) => `<button type="button" data-act="side" data-key="${k}" aria-pressed="${k === side}">${l}</button>`).join("")}</div><div id="side_box">${sideBox()}</div></div></section>`}
      <section class="card"><header><h2>${near ? 3 : 4}. Connect</h2></header><div class="pad"><label class="f"><span>Tally address</span><div class="row"><input type="text" class="grow" id="c-url" value="${esc(D.settings.tally_url || "http://")}" placeholder="${esc(place().hint)}"><button class="btn pri" data-act="connect">Save and connect</button></div><small>${esc(place().address)}</small></label></div></section>`}
      <div class="console section"><div><strong>Console</strong><button class="btn" data-act="conCheck">Check connection</button><button class="btn" data-act="conCompanies">Find companies</button>${key ? "" : '<button class="btn" data-act="conServer">Server address</button>'}</div>
        <div class="screen" id="screen" role="log" tabindex="0" aria-label="Console"><div>Press a button. Each check goes from this site to your Tally, and changes nothing.</div></div></div>
      ${serverCard()}
      <div class="note section">${rich(TallyGuide.warnings[0])}</div>`);
    if (key) watchKey();
  }
  const sideBox = () => {
    const p = TallyGuide.parts.find(x => x.key === (side === "tally" ? "pc" : "server"));
    return (side === "tally" ? `<div class="row" style="margin-bottom:12px"><a class="btn pri" href="${DOWNLOAD}windows" target="_blank" rel="noopener">Download Tailscale for Windows</a><span class="muted small">Opens tailscale.com. Download it on the computer where Tally runs.</span></div>` : "") + partBody({ ...p, form: false });
  };
  act.side = el => { side = el.dataset.key; $$(".tabs button").forEach(b => b.setAttribute("aria-pressed", b === el)); $("#side_box").innerHTML = sideBox(); };
  const say = (text, css = "") => { const s = $("#screen"); if (!s) return; s.insertAdjacentHTML("beforeend", `<div class="${css}">${text}</div>`); s.scrollTop = s.scrollHeight; };
  const told = async (what, work) => { $("#screen").innerHTML = ""; say(`&gt; ${esc(what)}`, "cmdline"); try { await work(); } catch (e) { say(esc(e.message), "bad"); } };
  act.conCheck = () => told("Check connection", async () => {
    const lines = (await api("check_everything")).connection;
    for (const l of lines) say(`${esc(l.title)}: ${esc(l.message)}${l.guide && l.state !== "ok" ? ` <button type="button" data-act="helpPart" data-part="${l.guide}">Show me how</button>` : ""}`, l.state === "skip" ? "" : l.state);
    say(lines.some(l => l.state === "bad") ? "Not connected yet. Solve the first problem above, then check again." : 'Connected. Next: <button type="button" data-act="toLinks">link your companies</button>');
  });
  act.conCompanies = () => told("Find companies", async () => {
    T = await api("test_connection");
    if (!T.ok) return say(esc(T.message), "bad");
    T.open.forEach(n => say(esc(n), "ok"));
    say(T.open.length ? `${T.open.length} open in Tally.` : "Tally answers, but no company is open in it.", T.open.length ? "" : "warn");
  });
  act.conServer = () => told("Server address", async () => { await reload(); D.server_ip ? say(`This ERPNext server is in Tailscale. Its address is ${esc(D.server_ip)}`, "ok") : say("This server has no Tailscale address. Follow the steps for the ERPNext server, or use the same network.", "warn"); });
  act.toLinks = () => { location.hash = "links"; };
  act.connect = async () => { const url = $("#c-url").value.trim(); await api("save_settings", { values: { tally_url: url } }); D.settings.tally_url = url; toast("Address saved"); fresh(); $("#screen").scrollIntoView({ block: "center", behavior: "smooth" }); await act.conCheck(); };

  /* ---------------------------------------------------------------- system check */
  const SIGN = { ok: ["ok", '<path d="M5 12.500l4.500 4.500L19 7.500"/>', "In order"], bad: ["bad", '<path d="M7 7l10 10M17 7L7 17"/>', "Problem"], warn: ["warn", '<path d="M12 7v6M12 16.500v.500"/>', "Look at this"], skip: ["", '<path d="M7 12h10"/>', "Not checked"] };
  const checkRows = lines => lines.map(l => `<div class="li"><span class="sign ${SIGN[l.state][0]}" role="img" aria-label="${SIGN[l.state][2]}"><svg viewBox="0 0 24 24">${SIGN[l.state][1]}</svg></span>
      <div class="grow"><div class="t">${esc(l.title)}</div><div class="small">${esc(l.message)}</div></div>${l.guide && l.state !== "ok" ? `<button class="btn" type="button" data-act="helpPart" data-part="${l.guide}">Show me how</button>` : ""}</div>`).join("");
  async function systemCheck() {
    const top = head("System check", "Is the app complete on this server, and can it reach Tally? Nothing is changed.", '<button class="btn pri" data-act="checkAgain">Check again</button>');
    page("check", top + '<div class="notice"><div class="bone"></div><div class="bone"></div><div class="bone"></div></div>');
    const r = await api("check_everything"), all = [...r.connection, ...r.app], bad = all.filter(l => l.state === "bad").length, warn = all.filter(l => l.state === "warn").length;
    if (location.hash !== "#check") return;
    page("check", top + `<div class="note ${bad ? "bad" : warn ? "" : "ok"}">${bad ? `${bad} ${bad === 1 ? "problem" : "problems"} to solve. Start with the first one.` : warn ? "It works. Look at the points marked below." : "Everything is in order."}</div>
      <section class="card"><header><h2>The way to Tally</h2></header>${checkRows(r.connection)}</section>
      <section class="card"><header><h2>The app on this server</h2></header>${checkRows(r.app)}</section>`);
  }
  act.checkAgain = () => systemCheck();

  /* ---------------------------------------------------------------- setup guide */
  const DONE = "syncgenie_guide_done";
  const doneParts = () => { try { return JSON.parse(localStorage.getItem(DONE)) || []; } catch (e) { return []; } };
  const rich = t => esc(t).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/\[(.+?)\]\((https:[^)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
  const command = c => { const ip = place().key === "Same network" ? "" : D?.server_ip, text = c.replace("{server_ip}", ip || "SERVER_ADDRESS"); return `<div class="cmd"><code>${esc(text)}</code><button class="btn" type="button" data-act="copy">Copy</button></div>${c.includes("{server_ip}") && !ip ? '<div class="small">Replace SERVER_ADDRESS with the address of the ERPNext server.</div>' : ""}`; };
  const partBody = p => `<ol class="how">${p.steps.map(s => `<li>${rich(s.text)}${s.cmd ? command(s.cmd) : ""}</li>`).join("")}</ol>${p.key === "server" && D?.server_ip ? `<div class="note ok">This server is connected to Tailscale. Its address is ${esc(D.server_ip)}.</div>` : ""}
      ${p.form ? `<div class="row"><input type="text" class="grow" id="g-url" value="${esc(D?.settings.tally_url || "http://")}" aria-label="Tally address"><button class="btn pri" type="button" data-act="guideCheck">Save and check</button></div>` : ""}${(p.notes || []).map(n => `<div class="note" style="margin:12px 0 0">${rich(n)}</div>`).join("")}`;
  function guide(open) {
    const done = doneParts(), parts = myParts();
    page("guide", head("Setup guide", TallyGuide.intro, '<button class="btn" data-act="printGuide">Print or save as PDF</button>')
      + `<section class="card" style="margin-bottom:16px"><header><h2>${byKey() ? "Connect with a key" : "Where does your Tally run?"}</h2><a href="#connection">Connect another way</a></header><div class="pad">${byKey() ? "<p>A small program on the Tally computer connects to this site with your key.</p>" : placeCards()}${TallyGuide.warnings.slice(0, byKey() || place().key === "Same network" ? 1 : 2).map(n => `<div class="note" style="margin:12px 0 0">${rich(n)}</div>`).join("")}</div></section>` + parts.map((p, n) =>
      `<details class="card part" id="part-${p.key}" ${open ? (open === p.key ? "open" : "") : n === parts.findIndex(x => !done.includes(x.key)) ? "open" : ""}><summary><span class="part_no">${n + 1}</span><span class="grow"><span class="t">${esc(p.title)}</span><span class="small">${esc(p.who)}</span></span></summary>
        <div class="pad">${partBody(p)}<label class="row done"><input type="checkbox" data-ch="partDone" data-key="${p.key}" ${done.includes(p.key) ? "checked" : ""}> Done</label></div></details>`).join(""));
    if (open) $(`#part-${CSS.escape(open)}`)?.scrollIntoView({ block: "start" });
  }
  change.partDone = el => { const keys = new Set(doneParts()); if (el.checked) keys.add(el.dataset.key); else keys.delete(el.dataset.key); try { localStorage.setItem(DONE, JSON.stringify([...keys])); } catch (e) { /* only a tick */ } };
  act.copy = async el => {
    const text = el.previousElementSibling.textContent;
    try { await navigator.clipboard.writeText(text); toast("Copied"); }
    catch (e) { getSelection().selectAllChildren(el.previousElementSibling); toast("Selected. Press Ctrl+C to copy."); } // without https the browser does not copy by itself
  };
  act.printGuide = () => { const parts = $$(".part"), shut = parts.filter(p => !p.open); shut.forEach(p => { p.open = true; }); addEventListener("afterprint", () => shut.forEach(p => { p.open = false; }), { once: true }); print(); };
  act.guideCheck = async () => { await api("save_settings", { values: { tally_url: $("#g-url").value.trim() } }); location.hash = "check"; };
  act.helpPart = el => {
    if (el.dataset.part === "choose") { location.hash = "guide"; return; }
    if (el.dataset.part === "connector") { location.hash = "connection"; return; }
    const p = TallyGuide.parts.find(x => x.key === el.dataset.part);
    location.hash = "guide/" + p.key;
  };

  /* ---------------------------------------------------------------- events */
  async function run(fn, el) {
    const busy = el?.matches?.("button.btn") ? el : null;
    if (busy) busy.disabled = true;
    try { await fn(el); } catch (e) { if (e !== STALE) toast(e.message, true); } finally { if (busy?.isConnected) busy.disabled = false; }
  }
  document.addEventListener("click", e => { if (swallow) { swallow = false; return; } const el = e.target.closest("[data-act]"); if (el && !e.target.closest("input,select") && !el.disabled) run(act[el.dataset.act], el); });
  document.addEventListener("change", e => { const el = e.target.closest("[data-ch]"); if (el) run(change[el.dataset.ch], el); });
  document.addEventListener("input", e => { if (M && e.target.closest("[data-ch]")) dirty = true; });

})();
