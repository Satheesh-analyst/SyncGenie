/* SyncGenie: bank reconciliation. #bank compares a bank account in ERPNext with its ledger in Tally;
   #bank/statement matches the lines of a bank statement with both. It only reads. */
(() => {
  "use strict";
  const { $, esc, server, toast, money, day, badge, block, stats, table, notice, link, bones, failed, save_csv, crumbs, extra, about, iso, many, DO } = window.Tally;
  const box = $("#extra"), today = iso(new Date());
  const S = { company: "", accounts: {}, account: "", from: today, to: today, key: "", search: "", books: null, file: null, matched: null, seen: "all" };
  const amount = v => v == null ? "" : `<div class="amount">${money(v)}</div>`;
  const entry = (e, names) => !e ? '<span class="small">Not there</span>' : names(e);
  const erp_cell = e => entry(e, x => `<div class="name">${link(x.doctype, x.name)}</div><div class="small">${esc(x.doctype)}${x.reference ? `, ${esc(x.reference)}` : ""}</div>`);
  const tally_cell = v => entry(v, x => `<div class="name">${esc(x.number || "No number")}</div><div class="small">${esc(x.type)}, voucher ID ${esc(x.id)}</div>`);
  const way = v => v >= 0 ? "Money in" : "Money out";

  async function load_accounts() {
    const mine = about().companies;
    if (!S.company) S.company = mine[0] || "";
    if (S.company && !S.accounts[S.company]) S.accounts[S.company] = await server("tally.bank.accounts", { company: S.company });
    const list = S.accounts[S.company] || [];
    if (!list.some(a => a.account === S.account)) S.account = list[0]?.account || "";
    return list;
  }

  function where(list, dates) {
    const pick = (name, label, options, now) => `<label class="wide">${label} <select data-bank="${name}">${options.map(([value, text]) => `<option value="${esc(value)}" ${value === now ? "selected" : ""}>${esc(text)}</option>`).join("")}</select></label>`;
    return `<div class="filters open"><div class="filter_body"><form id="bank_form">${pick("company", "Company", about().companies.map(c => [c, c]), S.company)}${pick("account", "Bank account", list.map(a => [a.account, a.account]), S.account)}
      ${dates ? `<label>From <input type="date" name="from" value="${S.from}" required></label><label>To <input type="date" name="to" value="${S.to}" required></label><button class="primary">Compare</button>` : ""}</form></div></div>`;
  }

  extra.bank = async ([part]) => {
    const statement = part === "statement";
    if (statement) crumbs(["Bank statement"]);
    if (!about().companies.length) return notice("Link a company to Tally first. Then its bank accounts can be compared.");
    const list = await load_accounts();
    return `<div class="title"><div><h2>Bank reconciliation</h2><p>${statement ? "Upload the statement of your bank, and see which lines are missing in ERPNext or Tally." : "Receipts, payments and transfers of one bank account, in ERPNext and in Tally."}</p></div></div>
      <nav class="tabs" aria-label="Bank reconciliation"><a href="#bank" ${statement ? "" : 'aria-current="page"'}>ERPNext and Tally</a><a href="#bank/statement" ${statement ? 'aria-current="page"' : ""}>Bank statement</a></nav>
      ${where(list, !statement)}<div id="bank_result">${!list.length ? notice("This company has no bank or cash account in ERPNext.") : statement ? statement_html() : S.books ? books_html() : notice("Choose the dates and press Compare. Tally is asked live.")}</div>`;
  };
  const result = html => { const at = $("#bank_result"); if (at) { at.inert = false; at.innerHTML = `<div class="show">${html}</div>`; } };
  const working = () => { const at = $("#bank_result"), old = at?.firstElementChild; if (at) at.inert = true; setTimeout(() => { if (old?.isConnected) result(bones); }, 300); }; // a quick answer needs no grey bars
  const again = async () => { const at = location.hash.split("/")[1]; box.innerHTML = `<div>${await extra.bank([at])}</div>`; };

  /* ---------------------------------------------------------------- ERPNext and Tally */
  let run = 0;
  async function compare() {
    const mine = ++run;
    S.books = null; S.key = ""; S.search = "";
    working();
    let html;
    try { S.books = await server("tally.bank.books", { company: S.company, account: S.account, from_date: S.from, to_date: S.to }); html = books_html(); } catch (e) { html = failed(e); }
    if (mine === run && !location.hash.includes("statement")) result(html);
  }
  const shown = () => S.books.rows.filter(r => (!S.key || r.status === S.key) && (!S.search || JSON.stringify([r.erp, r.tally]).toLowerCase().includes(S.search)));
  function books_html() {
    const b = S.books;
    if (!b.ok) return notice(`<span class="text_problem">Not compared.</span> ${esc(b.error)}`);
    const wrong = b.rows.filter(r => r.level === "problem").length, gap = b.tally_balance == null ? null : b.erp_balance - b.tally_balance, kinds = [...new Set(b.rows.map(r => r.status))];
    return stats([["Balance in ERPNext", money(b.erp_balance), `On ${day(S.to)}`], ["Balance in Tally", b.tally_balance == null ? "Not known" : money(b.tally_balance), `${esc(b.ledger)}, ${esc(b.tally_company)}`],
      ["Difference", gap == null ? "Not known" : money(gap), gap == null ? "&nbsp;" : Math.abs(gap) < .005 ? "Both agree" : "ERPNext minus Tally. It can come from earlier dates", gap && Math.abs(gap) >= .005 ? "text_problem" : ""],
      ["To check", wrong, `of ${many(b.rows.length, "entry", "entries")}`, wrong ? "text_problem" : ""]]) +
      (!b.rows.length ? notice("No receipts, payments or transfers on these dates.") : `<div class="chips" role="group" aria-label="Result">${[["", "All"], ...kinds.map(k => [k, k])].map(([k, l]) => `<button class="pick_chip" type="button" data-status="${esc(k)}" aria-pressed="${k === S.key}">${esc(l)} <b>${k ? b.rows.filter(r => r.status === k).length : b.rows.length}</b></button>`).join("")}</div>
      <div class="tools"><input type="search" id="bank_search" placeholder="Search number, party or reference" aria-label="Search" value="${esc(S.search)}"><button class="btn" type="button" style="margin-left:auto" data-do="csv_bank">Export</button></div><div id="bank_list">${books_list()}</div>`);
  }
  const PARTS = [["problem", "Needs checking"], ["info", "For your information"], ["ok", "In order"]];
  function books_list() {
    const rows = shown();
    return PARTS.map(([level, title]) => { const mine = rows.filter(r => r.level === level); return mine.length ? block("bank " + level, title, mine.length, level, "", table(
      [["Date", "nowrap"], ["In ERPNext"], ["In Tally"], ["Party"], ["ERPNext has", "num"], ["Tally has", "num"], ["Result"]], mine.map(r => [`${day(r.date)}${r.erp && r.tally && r.erp.date !== r.tally.date ? `<div class="small">Tally: ${day(r.tally.date)}</div>` : ""}`, erp_cell(r.erp), tally_cell(r.tally), esc(r.erp?.party || r.tally?.party),
        r.erp ? amount(r.erp.amount) + `<div class="small">${way(r.erp.amount)}</div>` : "", r.tally ? amount(r.tally.amount) + `<div class="small">${way(r.tally.amount)}</div>` : "", badge(level, r.status) + (r.note ? `<div class="small">${esc(r.note)}</div>` : "")]))) : ""; }).join("") || notice("Nothing matches your search.");
  }
  DO.csv_bank = () => save_csv(`Bank ${S.books.ledger}.csv`, ["Date", "Result", "ERPNext document", "ERPNext type", "Reference", "Party", "ERPNext amount", "Tally voucher", "Tally type", "Tally amount", "Note"],
    shown().map(r => [r.date, r.status, r.erp?.name, r.erp?.doctype, r.erp?.reference, r.erp?.party || r.tally?.party, r.erp?.amount, r.tally?.number, r.tally?.type, r.tally?.amount, r.note]));

  /* ---------------------------------------------------------------- bank statement */
  const FIELDS = [["date", "Date"], ["text", "Description"], ["reference", "Reference or cheque number"], ["out", "Money out (withdrawal)"], ["in", "Money in (deposit)"], ["amount", "Amount, when one column has both"], ["balance", "Balance"]];
  function statement_html() {
    const upload = `<label class="upload"><input type="file" id="bank_file" accept=".xlsx,.xls,.csv,.txt"><svg viewBox="0 0 24 24"><path d="M12 16V5M8 9l4-4 4 4M5 16v3h14v-3"/></svg><strong>${S.file ? "Choose another statement" : "Choose the bank statement"}</strong><span class="small">Excel or CSV, up to 5 MB and 3 months. It is used for this comparison only and is not kept.</span></label>`;
    if (!S.file) return upload;
    const f = S.file;
    return `<section class="card"><header><h2>${esc(f.name)}</h2><span class="muted small">${many(f.rows.length, "line")}. Check the columns, then match.</span><button class="btn" type="button" data-do="bank_other">Choose another file</button></header>
      <div class="pad grid2">${FIELDS.map(([key, label]) => `<label class="f"><span>${label}</span><select data-column="${key}"><option value="">Not in the file</option>${f.columns.map((c, n) => `<option value="${n}" ${f.guess[key] === n ? "selected" : ""}>${esc(c)}</option>`).join("")}</select></label>`).join("")}</div>
      <div class="foot row"><button class="btn pri" type="button" data-do="bank_match">Match the statement</button><span class="muted small">Dates are read day first, for example 05/04/2026 is 5 April.</span></div></section><div class="section" id="bank_matched">${S.matched ? matched_html() : ""}</div>`;
  }
  async function read_file(file) {
    if (!file) return;
    if (file.size > 5 * 1024 * 1024) return toast("The file is larger than 5 MB.", true);
    working();
    try {
      const url = await new Promise((yes, no) => { const r = new FileReader(); r.onload = () => yes(r.result); r.onerror = () => no(new Error("The file could not be read.")); r.readAsDataURL(file); });
      S.file = { name: file.name, ...await server("tally.bank.read_statement", { filename: file.name, content: url.slice(url.indexOf(",") + 1) }) };
      S.matched = null;
    } catch (e) { toast(e.message, true); }
    if (location.hash.includes("statement")) result(statement_html());
  }
  DO.bank_other = () => { S.file = S.matched = null; result(statement_html()); };
  DO.bank_match = async () => {
    const columns = Object.fromEntries(Object.entries(S.file.guess).filter(([, v]) => v !== "")), at = $("#bank_matched");
    if (columns.date == null) return toast("Choose the column with the date.", true);
    if (columns.amount == null && (columns.in == null || columns.out == null)) return toast("Choose the money in and money out columns, or the one amount column.", true);
    at.innerHTML = bones;
    try { S.matched = await server("tally.bank.match_statement", { company: S.company, account: S.account, rows: S.file.rows, columns }); S.seen = "all"; at.innerHTML = `<div class="show">${matched_html()}</div>`; }
    catch (e) { S.matched = null; at.innerHTML = failed(e); }
  };
  function matched_html() {
    const m = S.matched, open = m.rows.filter(r => r.level !== "ok"), sum = rows => rows.reduce((t, r) => t + r.amount, 0), rows = S.seen === "open" ? open : m.rows;
    const left = (key, title, note, list, cell) => list.length ? block(key, title, list.length, "info", note, table([["Date", "nowrap"], ["Entry"], ["Party"], ["Amount", "num"]], list.map(e => [day(e.date), cell(e), esc(e.party), amount(e.amount)]))) : "";
    return (m.tally_error ? `<div class="note bad">Compared with ERPNext only. ${esc(m.tally_error)}</div>` : "") +
      stats([["Lines", m.rows.length, `${day(m.from_date)} to ${day(m.to_date)}`], ["Matched", m.rows.length - open.length, m.tally_error ? "Found in ERPNext" : "Found in ERPNext and Tally"], ["To check", open.length, open.length ? "Missing somewhere" : "Everything was found", open.length ? "text_problem" : ""],
        ["Money in and out", money(sum(m.rows.filter(r => r.amount > 0))), `${money(-sum(m.rows.filter(r => r.amount < 0)))} out`]]) +
      (m.skipped ? `<p class="line">${many(m.skipped, "line")} without a date or amount left out, such as totals.</p>` : "") +
      `<div class="tools"><div class="switch" role="group" aria-label="Lines">${[["all", "All lines"], ["open", "To check"]].map(([k, l]) => `<button type="button" data-seen="${k}" aria-pressed="${S.seen === k}">${l}</button>`).join("")}</div><button class="btn" type="button" style="margin-left:auto" data-do="csv_statement">Export</button></div>` +
      (rows.length ? block("statement", "Statement lines", rows.length, "", "", table([["Date", "nowrap"], ["Description", "message"], ["Amount", "num"], ["In ERPNext"], ["In Tally"], ["Result"]], rows.map(r => [day(r.date), `${esc(r.text)}${r.reference ? `<div class="small">${esc(r.reference)}</div>` : ""}`, amount(r.amount) + `<div class="small">${way(r.amount)}</div>`, erp_cell(r.erp), m.tally_error ? '<span class="small">Not checked</span>' : tally_cell(r.tally), badge(r.level, r.status)]))) : notice("Every line was found.")) +
      left("only_erp", "In ERPNext, not on the statement", "Not cleared by the bank yet?", m.only_erp, erp_cell) + left("only_tally", "In Tally, not on the statement", "Not cleared by the bank yet?", m.only_tally, tally_cell);
  }
  DO.csv_statement = () => save_csv("Bank statement matched.csv", ["Date", "Description", "Reference", "Amount", "Result", "ERPNext document", "Tally voucher"], S.matched.rows.map(r => [r.date, r.text, r.reference, r.amount, r.status, r.erp?.name, r.tally?.number]));

  /* ---------------------------------------------------------------- events */
  box.addEventListener("submit", e => { if (e.target.id !== "bank_form") return; e.preventDefault(); if (S.account && e.target.elements.from) compare(); });
  box.addEventListener("change", async e => {
    const el = e.target;
    if (el.dataset.bank) {
      S[el.dataset.bank] = el.value; S.books = S.matched = null; run++;
      try { await again(); } catch (error) { toast(error.message, true); }
    } else if (el.name === "from" && el.form?.id === "bank_form") { S.from = el.value; el.form.elements.to.setCustomValidity(S.from > S.to ? "To date must be on or after From date." : ""); }
    else if (el.name === "to" && el.form?.id === "bank_form") { S.to = el.value; el.setCustomValidity(S.from > S.to ? "To date must be on or after From date." : ""); }
    else if (el.id === "bank_file") read_file(el.files[0]);
    else if (el.dataset.column) S.file.guess[el.dataset.column] = el.value === "" ? "" : +el.value;
  });
  box.addEventListener("input", e => { if (e.target.id === "bank_search") { S.search = e.target.value.trim().toLowerCase(); $("#bank_list").innerHTML = books_list(); } });
  box.addEventListener("click", e => {
    const status = e.target.closest("[data-status]"), seen = e.target.closest("[data-seen]");
    if (status) { S.key = status.dataset.status; $("#bank_result").innerHTML = books_html(); }
    if (seen) { S.seen = seen.dataset.seen; $("#bank_matched").innerHTML = matched_html(); }
  });
  for (const [name, on] of [["dragover", 1], ["dragleave", 0], ["drop", 0]]) box.addEventListener(name, e => {
    const at = e.target.closest?.(".upload");
    if (!at) return;
    e.preventDefault(); at.classList.toggle("over", !!on);
    if (name === "drop") read_file(e.dataTransfer.files[0]);
  });
})();
