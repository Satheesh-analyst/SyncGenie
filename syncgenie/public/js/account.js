/* SyncGenie: subscription, billing and about. Nothing is locked by a plan yet: the plans are in billing.py. */
(() => {
  "use strict";
  const { $, esc, server, toast, ask, money, day, iso, badge, stats, table, many, extra, about, DO } = window.Tally;
  const box = $("#extra"), TICK = '<svg viewBox="0 0 24 24"><path d="M5 12.500l4.500 4.500L19 7.500"/></svg>';
  const title = (name, text, right = "") => `<div class="title"><div><h2>${name}</h2><p>${text}</p></div><div class="row">${right}</div></div>`;
  let B = null;
  const month = key => new Date(+key.slice(0, 4), +key.slice(5) - 1).toLocaleString("en-IN", { month: "short" });
  const validity = () => B.valid_till ? [day(B.valid_till), B.days_left < 0 ? `Ended ${many(-B.days_left, "day")} ago` : B.days_left ? `${many(B.days_left, "day")} left` : "Ends today", B.days_left < 0 ? "text_problem" : ""] : ["Not set", "Taken from the payments you note down"];

  extra.subscription = async () => {
    B = await server("billing.overview");
    const u = B.usage, [till, below, css] = validity(), now = B.payments[0]?.plan;
    return title("Subscription", "The plans, and what this site uses.", '<a class="btn" href="#billing">Billing</a>') +
      '<div class="note">Nothing is locked: every feature works now, whichever plan you are on.</div>' +
      stats([["Valid until", till, below, css], ["Doctypes in use", u.doctypes, "Built in and added"], ["Linked companies", u.companies, "Between ERPNext and Tally"], ["Sent this month", u.sent, "New records in Tally"]]) +
      `<div class="two">${B.plans.map(p => `<section class="card plan"><header><h2>${esc(p.title)}</h2>${now === p.title ? badge("ok", "Your plan") : ""}</header><div class="pad"><strong>${p.price == null ? "Price on request" : esc(p.price)}</strong><p class="muted">${esc(p.text)}</p><ul>${p.features.map(f => `<li>${TICK}<span>${esc(f)}</span></li>`).join("")}</ul></div></section>`).join("")}</div>` +
      (u.types.length ? `<section class="card section"><header><h2>Sent this month, by doctype</h2></header><div>${table([["Doctype"], ["New in Tally", "num"]], u.types.map(([t, n]) => [`<a href="#history/${encodeURIComponent(t)}">${esc(t)}</a>`, String(n)]))}</div></section>` : "");
  };

  extra.billing = async () => { B = await server("billing.overview"); return billing_html(); };
  function billing_html() {
    const year = B.months.reduce((t, m) => t + m.amount, 0), top = Math.max(...B.months.map(m => m.amount)), [till, below, css] = validity();
    return title("Billing", "What you spent on the SyncGenie subscription.", '<button class="btn pri" type="button" data-do="pay_add">Note a payment</button>') +
      '<div class="note">These figures come from the payments you note down here. SyncGenie does not charge anything or take payments.</div>' +
      stats([["Last 12 months", money(year), "Spent"], ["In total", money(B.total), many(B.payments.length, "payment")], ["Last payment", B.payments.length ? money(B.payments[0].amount) : "None", B.payments.length ? day(B.payments[0].paid_on) : "&nbsp;"], ["Valid until", till, below, css]]) +
      (top ? `<section class="card"><header><h2>Spending by month</h2></header><div class="bars" role="group" aria-label="Spending in the last 12 months">${B.months.map(m => `<button type="button" data-tip="${month(m.month)} ${m.month.slice(0, 4)}: ${money(m.amount)}" aria-label="${month(m.month)} ${m.month.slice(0, 4)}: ${money(m.amount)}">${m.amount === top ? `<span class="small">${Math.round(top).toLocaleString("en-IN")}</span>` : ""}<i style="height:${m.amount / top * 72}%"></i><span class="small">${month(m.month)}</span></button>`).join("")}</div><div class="bars_tip small" aria-live="polite">Point at a month to see its amount.</div></section>` : "") +
      `<section class="card section"><header><h2>Payments</h2></header><div>${B.payments.length ? table([["Paid on", "nowrap"], ["Amount", "num"], ["Plan"], ["Invoice number"], ["Valid until", "nowrap"], ["Note"], [""]], B.payments.map(p => [day(p.paid_on), `<div class="amount">${money(p.amount)}</div>`, esc(p.plan), esc(p.invoice_no), p.valid_till ? day(p.valid_till) : "", esc(p.note), `<button class="btn link" type="button" data-do="pay_delete" data-name="${esc(p.name)}">Delete</button>`])) : '<div class="empty_card">No payment is noted yet.</div>'}</div></section>`;
  }
  const redraw = () => { box.innerHTML = `<div class="show">${billing_html()}</div>`; };
  const tip = e => { const b = e.target.closest?.("[data-tip]"); if (b) $(".bars_tip", box).textContent = b.dataset.tip; };
  box.addEventListener("pointerover", tip); box.addEventListener("focusin", tip); box.addEventListener("click", tip);

  DO.pay_add = () => {
    const d = document.createElement("dialog"), today = iso(new Date());
    d.innerHTML = `<h2>Note a payment</h2><p class="muted">This only keeps a record. No money is moved.</p><form><div class="grid2" style="margin-top:16px;gap:14px">
      <label class="f"><span>Paid on</span><input type="date" name="paid_on" value="${today}" max="${today}" required></label><label class="f"><span>Amount</span><input type="number" name="amount" min="0.01" step="0.01" required></label>
      <label class="f"><span>Plan</span><select name="plan"><option value="">Not set</option>${B.plans.map(p => `<option>${esc(p.title)}</option>`).join("")}</select></label><label class="f"><span>Valid until</span><input type="date" name="valid_till"></label>
      <label class="f"><span>Invoice number</span><input type="text" name="invoice_no" maxlength="140"></label><label class="f"><span>Note</span><input type="text" name="note" maxlength="140"></label></div>
      <div class="row"><button class="btn" type="button" data-close>Cancel</button><button class="btn pri">Save</button></div></form>`;
    $("[data-close]", d).onclick = () => d.close();
    $("form", d).onsubmit = async e => {
      e.preventDefault();
      const save = $(".pri", d); save.disabled = true;
      try { B = await server("billing.add_payment", Object.fromEntries(new FormData(e.target))); d.close(); redraw(); toast("Payment noted"); } catch (error) { toast(error.message, true); save.disabled = false; }
    };
    d.onclose = () => d.remove();
    document.body.append(d); d.showModal();
  };
  DO.pay_delete = async el => {
    if (!await ask("Delete this payment?", "The record is removed from SyncGenie for good. Nothing else changes.", "Delete", true)) return;
    B = await server("billing.delete_payment", { name: el.dataset.name }); redraw(); toast("Deleted");
  };

  extra.about = async () => title("About SyncGenie", "Real-Time Accounting. Zero Manual Effort.") +
    `<div class="two"><section class="card"><div class="pad"><div class="row" style="gap:16px;margin-bottom:16px"><img src="/assets/syncgenie/images/icon.svg" alt="" width="60" height="60"><div><strong style="font-size:18px">SyncGenie</strong><div class="muted">Live Accounting Integration</div></div></div>
      <p>SyncGenie sends customers, items, invoices and any other doctype you choose from ERPNext to TallyPrime, live, and shows whether both books agree.</p></div></section>
      <section class="card"><header><h2>This installation</h2></header><div class="pad"><dl class="facts"><dt>Version</dt><dd>${esc(about().version)}</dd><dt>Site</dt><dd>${esc(document.body.dataset.site)}</dd><dt>Copyright</dt><dd>2026 Automategenie</dd><dt>Source code</dt><dd><a href="https://github.com/Satheesh-analyst/SyncGenie" target="_blank" rel="noopener">GitHub</a></dd></dl></div></section>
      <section class="card"><header><h2>Your data</h2></header><div class="pad"><p>Your server talks to your Tally directly, over your own network. SyncGenie sends no accounting data to Automategenie or anybody else.</p></div></section>
      <section class="card"><header><h2>Automategenie</h2></header><div class="pad"><p>SyncGenie is made by Automategenie.</p></div></section></div>`;
})();
