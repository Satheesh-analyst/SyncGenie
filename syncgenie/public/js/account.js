/* SyncGenie: subscription, billing and about. Nothing is locked by a plan yet: the plans are in billing.py. */
(() => {
  "use strict";
  const { $, esc, server, money, day, badge, stats, table, many, extra, about } = window.Tally;
  const box = $("#extra"), TICK = '<svg viewBox="0 0 24 24"><path d="M5 12.500l4.500 4.500L19 7.500"/></svg>';
  const title = (name, text, right = "") => `<div class="title"><div><h2>${name}</h2><p>${text}</p></div><div class="row">${right}</div></div>`;
  let B = null;
  const month = key => new Date(+key.slice(0, 4), +key.slice(5) - 1).toLocaleString("en-IN", { month: "short" });
  const DEMO = '<span class="tag warn" title="Sample figures. Nothing is charged.">Demo</span>';

  extra.subscription = async () => {
    B = await server("billing.overview");
    const u = B.usage, count = B.plans.reduce((n, p) => n + p.modules.length, 0);
    return title("Subscription", "The modules of SyncGenie, and the plan each one belongs to.", '<a class="btn" href="#billing">Billing</a>') +
      '<div class="note">No module is locked: all of them work now, whichever plan you are on.</div>' +
      stats([[`Your plan ${B.demo ? DEMO : ""}`, esc(B.plan), "With all its modules"], ["Modules", count, `In ${B.plans.length} plans`], ["Doctypes in use", u.doctypes, "Built in and added"], ["Linked companies", u.companies, "Between ERPNext and Tally"]]) +
      `<div class="two plans">${B.plans.map((p, n) => `<section class="card plan${p.title === B.plan ? " mine" : ""}"><header><h2>${esc(p.title)}</h2>${p.title === B.plan ? badge("ok", "Your plan") : ""}</header><div class="pad"><strong>${p.price == null ? "Price on request" : esc(p.price)}</strong><p class="muted">${esc(p.text)}</p>
        <ul>${n ? `<li class="plus">${TICK}<span>Everything in ${esc(B.plans[n - 1].title)}, and:</span></li>` : ""}${p.modules.map(([name, text, page]) => `<li>${TICK}<span><a href="#${esc(page)}">${esc(name)}</a><span class="small">${esc(text)}</span></span></li>`).join("")}</ul></div></section>`).join("")}</div>`;
  };

  // Twelve months as bars, with the amount of a month below them
  function bars(name, key, show, right) {
    const top = Math.max(...B.months.map(m => m[key]));
    return `<section class="card"><header><h2>${name}</h2>${right}</header>` + (top ? `<div class="bars" role="group" aria-label="${name}, last 12 months">${B.months.map((m, n) => { const text = `${month(m.month)} ${m.month.slice(0, 4)}: ${show(m[key])}`, high = m[key] === top && B.months.findLastIndex(x => x[key] === top) === n;
      return `<button type="button" data-tip="${text}" aria-label="${text}">${high ? `<span class="small">${Math.round(top).toLocaleString("en-IN")}</span>` : ""}<i style="height:${m[key] / top * 66}%"></i><span class="small">${month(m.month)}</span></button>`; }).join("")}</div><div class="bars_tip small" aria-live="polite">Point at a month to see its figure.</div></section>` : '<div class="empty_card">Nothing in the last 12 months.</div></section>');
  }
  extra.billing = async () => {
    B = await server("billing.overview");
    const u = B.usage, year = B.months.reduce((t, m) => t + m.amount, 0), last = B.bills[0], tag = B.demo ? DEMO : "";
    return title("Billing", "Your use and your bills. SyncGenie keeps them up to date by itself.", '<a class="btn" href="#subscription">See the plans</a>') +
      (B.demo ? '<div class="note">The bills are demo figures, to show how this page looks. Nothing is charged. What was sent to Tally is counted on this site and is real.</div>' : "") +
      stats([[`Last bill ${tag}`, money(last.amount), `${day(last.date)}, ${esc(last.status.toLowerCase())}`], [`Last 12 months ${tag}`, money(year), `${esc(B.plan)} plan`], [`Next bill ${tag}`, B.next_bill ? day(B.next_bill) : "Not set", "Made automatically"], ["Sent this month", u.sent, "New records in Tally"]]) +
      `<div class="two">${bars("Spending by month", "amount", money, tag)}${bars("Sent to Tally by month", "sent", n => many(n, "record"), "")}</div>
      <section class="card section"><header><h2>Bills</h2>${tag}</header><div>${table([["Bill"], ["Date", "nowrap"], ["Plan"], ["Amount", "num"], ["Status"]], B.bills.map(b => [esc(b.number), day(b.date), esc(b.plan), `<div class="amount">${money(b.amount)}</div>`, badge(b.status === "Paid" ? "ok" : "info", esc(b.status))]))}</div></section>` +
      (u.types.length ? `<section class="card section"><header><h2>Sent this month, by doctype</h2></header><div>${table([["Doctype"], ["New in Tally", "num"]], u.types.map(([t, n]) => [`<a href="#history/${encodeURIComponent(t)}">${esc(t)}</a>`, String(n)]))}</div></section>` : "");
  };
  const tip = e => { const b = e.target.closest?.("[data-tip]"); if (b) $(".bars_tip", b.closest(".card")).textContent = b.dataset.tip; };
  box.addEventListener("pointerover", tip); box.addEventListener("focusin", tip); box.addEventListener("click", tip);

  extra.about = async () => title("About SyncGenie", "Real-Time Accounting. Zero Manual Effort.") +
    `<div class="two"><section class="card"><div class="pad"><div class="row" style="gap:16px;margin-bottom:16px"><img src="/assets/syncgenie/images/icon.svg" alt="" width="60" height="60"><div><strong style="font-size:18px">SyncGenie</strong><div class="muted">Live Accounting Integration</div></div></div>
      <p>SyncGenie sends customers, items, invoices and any other doctype you choose from ERPNext to TallyPrime, live, and shows whether both books agree.</p></div></section>
      <section class="card"><header><h2>This installation</h2></header><div class="pad"><dl class="facts"><dt>Version</dt><dd>${esc(about().version)}</dd><dt>Site</dt><dd>${esc(document.body.dataset.site)}</dd><dt>Copyright</dt><dd>2026 Automategenie</dd><dt>Source code</dt><dd><a href="https://github.com/Satheesh-analyst/SyncGenie" target="_blank" rel="noopener">GitHub</a></dd></dl></div></section>
      <section class="card"><header><h2>Your data</h2></header><div class="pad"><p>Your server talks to your Tally directly, over your own network. SyncGenie sends no accounting data to Automategenie or anybody else.</p></div></section>
      <section class="card"><header><h2>Automategenie</h2></header><div class="pad"><p>SyncGenie is made by Automategenie.</p></div></section></div>`;
})();
