/* SyncGenie: subscription, billing and about. The plans and the demo purchase are in billing.py, what a plan opens is in settings.py. */
(() => {
  "use strict";
  const { $, esc, server, toast, ask, day, badge, stats, table, many, extra, about, DO, plan_changed } = window.Tally;
  const box = $("#extra"), TICK = '<svg viewBox="0 0 24 24"><path d="M5 12.500l4.500 4.500L19 7.500"/></svg>';
  const title = (name, text, right = "") => `<div class="title"><div><h2>${name}</h2><p>${text}</p></div><div class="row">${right}</div></div>`;
  let B = null;
  const month = key => new Date(+key.slice(0, 4), +key.slice(5) - 1).toLocaleString("en-IN", { month: "short" });
  const DEMO = '<span class="tag warn" title="No money moves">Demo</span>', rupees = n => "₹" + n.toLocaleString("en-IN");
  const plan_of = key => B.plans.find(p => p.key === key);

  extra.subscription = async () => {
    B = await server("billing.overview");
    const now = plan_of(B.plan), at = B.plans.indexOf(now);
    return title("Subscription", "Choose what SyncGenie does for you. The menu shows what your plan includes.", '<a class="btn" href="#billing">Billing</a>') +
      '<div class="note">This is a demo purchase: no money moves, and no card or bank details are asked. The plan opens at once.</div>' +
      `<section class="card"><div class="li"><div class="grow"><div class="t">${now ? `You are on ${esc(now.title)}` : "No plan yet"}</div><div class="small">${!now ? "Overview and Setup are open. Nothing goes to Tally until you choose a plan." : B.included ? "Included, without a bill: SyncGenie was in use here before there were plans." : `Since ${day(B.since)}. Renews on ${day(B.next_bill)}.`}</div></div>${now ? '<button class="btn" type="button" data-do="plan_cancel">Cancel plan</button>' : ""}</div></section>
      <div class="two plans">${B.plans.map((p, n) => `<section class="card plan${p === now ? " mine" : ""}" aria-labelledby="plan_${p.key}"><header><h2 id="plan_${p.key}">${esc(p.title)}</h2>${p === now ? badge("ok", "Your plan") : ""}</header><div class="pad"><div class="price"><strong>${rupees(p.price)}</strong> a month</div><p class="muted">${esc(p.text)}</p>
        <ul>${n ? `<li class="plus">${TICK}<span>Everything in ${esc(B.plans[n - 1].title)}, and:</span></li>` : ""}${p.modules.map(([name, text, page]) => `<li>${TICK}<span>${at >= n ? `<a href="#${esc(page)}">${esc(name)}</a>` : `<b>${esc(name)}</b>`}<span class="small">${esc(text)}</span></span></li>`).join("")}</ul></div>
        <div class="buy">${p === now ? '<span class="muted">This is your plan now.</span>' : `<button class="btn pri" type="button" data-do="plan_buy" data-key="${p.key}">${at < 0 ? "Choose" : n > at ? "Upgrade to" : "Change to"} ${esc(p.title)}</button>`}</div></section>`).join("")}</div>`;
  };

  // The demo checkout: what, how much, how to pay. It never asks for a card number, a UPI ID or a password.
  DO.plan_buy = async button => {
    const p = plan_of(button.dataset.key), now = plan_of(B.plan), down = now && B.plans.indexOf(now) > B.plans.indexOf(p), box = Object.assign(document.createElement("dialog"), { className: "pay" });
    box.setAttribute("aria-labelledby", "pay_title");
    box.innerHTML = `<form><h2 id="pay_title">${esc(p.title)} plan ${DEMO}</h2>
      <dl class="sum"><dt>${esc(p.title)}, one month</dt><dd>${rupees(p.price)}</dd><dt>Renews every month until you cancel</dt><dd></dd><dt class="total">To pay now</dt><dd class="total">${rupees(p.price)}</dd></dl>
      ${down ? '<div class="note">Add-on doctypes, Customize and Bank close. What you set up there is kept, and is back when you return to Premium.</div>' : ""}
      <fieldset><legend>Pay with</legend>${B.methods.map((m, n) => `<label class="place"><input type="radio" name="method" value="${m.key}" ${n ? "" : "checked"}><span><strong>${esc(m.title)}</strong></span></label>`).join("")}</fieldset>
      <p class="small">Demo payment. No money moves, and you do not enter any payment details.</p><p class="text_problem" role="alert"></p>
      <div class="row"><button class="btn" type="button" value="close">Not now</button><button class="btn pri" type="submit">Pay ${rupees(p.price)} (demo)</button></div></form>`;
    const close = () => box.close();
    box.addEventListener("click", e => { if (e.target.closest('[value="close"]')) close(); });
    box.addEventListener("close", () => box.remove());
    $("form", box).addEventListener("submit", async e => {
      e.preventDefault();
      const pay = $('[type="submit"]', box); pay.disabled = true; pay.textContent = "One moment...";
      try {
        await server("billing.buy", { plan: p.key, method: new FormData(e.target).get("method") });
        await plan_changed();
        window.Tally.route();
        box.innerHTML = `<h2 id="pay_title">You are on ${esc(p.title)}</h2><p>${about().ready ? "The menu shows what is open now." : "Next, connect Tally and link your companies under Setup, when it suits you."}</p>
          <div class="row"><button class="btn${about().ready ? " pri" : ""}" type="button" value="close">Done</button>${about().ready ? "" : '<a class="btn pri" href="#connection" value="close">Open Setup</a>'}</div>`;
        $(".btn.pri", box).focus();
        $("a.btn", box)?.addEventListener("click", close);
      } catch (error) { if (pay.isConnected) { pay.disabled = false; pay.textContent = `Pay ${rupees(p.price)} (demo)`; $('[role="alert"]', box).textContent = error.message; } else toast(error.message, true); }
    });
    document.body.append(box);
    box.showModal();
  };
  DO.plan_cancel = async () => {
    if (!await ask("Cancel your plan?", "It ends now. Nothing more goes to Tally, and only Overview, Setup, Subscription and Billing stay open. Your settings and activity are kept.", "Cancel plan", true, "Keep plan")) return;
    await server("billing.cancel");
    await plan_changed();
    window.Tally.route();
    toast("Your plan has ended");
  };

  // Twelve months as bars, with the amount of a month below them
  function bars(name, key, show, right) {
    const top = Math.max(...B.months.map(m => m[key]));
    return `<section class="card"><header><h2>${name}</h2>${right}</header>` + (top ? `<div class="bars" role="group" aria-label="${name}, last 12 months">${B.months.map((m, n) => { const text = `${month(m.month)} ${m.month.slice(0, 4)}: ${show(m[key])}`, high = m[key] === top && B.months.findLastIndex(x => x[key] === top) === n;
      return `<button type="button" data-tip="${text}" aria-label="${text}">${high ? `<span class="small">${Math.round(top).toLocaleString("en-IN")}</span>` : ""}<i style="height:${m[key] / top * 66}%"></i><span class="small">${month(m.month)}</span></button>`; }).join("")}</div><div class="bars_tip small" aria-live="polite">Point at a month to see its figure.</div></section>` : '<div class="empty_card">Nothing in the last 12 months.</div></section>');
  }
  extra.billing = async () => {
    B = await server("billing.overview");
    const u = B.usage, year = B.months.reduce((t, m) => t + m.amount, 0), last = B.bills[0], now = plan_of(B.plan);
    return title("Billing", "Your bills and your use. SyncGenie keeps them up to date by itself.", '<a class="btn" href="#subscription">Subscription</a>') +
      '<div class="note">The bills come from demo purchases: no money was taken. What was sent to Tally is counted on this site and is real.</div>' +
      stats([["Your plan", now ? esc(now.title) : "None", now ? B.included ? "Included, without a bill" : `${rupees(now.price)} a month` : '<a href="#subscription">Choose a plan</a>'], [`Last bill ${DEMO}`, last ? rupees(last.amount) : "None", last ? `${day(last.date)}, ${esc(last.status.toLowerCase())}` : "No purchase yet"],
        [`Next bill ${DEMO}`, B.next_bill ? day(B.next_bill) : "None", B.next_bill ? "Made automatically" : "Nothing to renew"], ["Sent this month", u.sent, "New records in Tally"]]) +
      `<div class="two">${bars("Spending by month", "amount", rupees, DEMO)}${bars("Sent to Tally by month", "sent", n => many(n, "record"), "")}</div>
      <section class="card section"><header><h2>Bills</h2>${DEMO}${year ? `<span class="muted small">${rupees(year)} in the last 12 months</span>` : ""}</header><div>${last ? table([["Bill"], ["Date", "nowrap"], ["Plan"], ["Paid with"], ["Amount", "num"], ["Status"]], B.bills.map(b => [esc(b.number), day(b.date), esc(b.plan), esc(b.method), `<div class="amount">${rupees(b.amount)}</div>`, badge("ok", esc(b.status))])) : '<div class="empty_card">No bills yet.</div>'}</div></section>` +
      (u.types.length ? `<section class="card section"><header><h2>Sent this month, by doctype</h2></header><div>${table([["Doctype"], ["New in Tally", "num"]], u.types.map(([t, n]) => [esc(t), String(n)]))}</div></section>` : "");
  };
  const tip = e => { const b = e.target.closest?.("[data-tip]"); if (b) $(".bars_tip", b.closest(".card")).textContent = b.dataset.tip; };
  box.addEventListener("pointerover", tip); box.addEventListener("focusin", tip); box.addEventListener("click", tip);

  extra.about = async () => title("About SyncGenie", "Real-Time Accounting. Zero Manual Effort.") +
    `<div class="two"><section class="card"><div class="pad"><div class="row" style="gap:16px;margin-bottom:16px"><img src="/assets/syncgenie/images/icon.svg" alt="" width="60" height="60"><div><strong style="font-size:18px">SyncGenie</strong><div class="muted">Live Accounting Integration</div></div></div>
      <p>SyncGenie sends customers, suppliers, items, invoices and any other doctype you choose from ERPNext to TallyPrime, live, and shows whether both books agree.</p></div></section>
      <section class="card"><header><h2>This installation</h2></header><div class="pad"><dl class="facts"><dt>Version</dt><dd>${esc(about().version)}</dd><dt>Site</dt><dd>${esc(document.body.dataset.site)}</dd><dt>Copyright</dt><dd>2026 Automategenie</dd><dt>Source code</dt><dd><a href="https://github.com/Satheesh-analyst/SyncGenie" target="_blank" rel="noopener">GitHub</a></dd></dl></div></section>
      <section class="card"><header><h2>Your data</h2></header><div class="pad"><p>Only your own server and your own Tally computer are involved. SyncGenie sends no accounting data to Automategenie or anybody else.</p></div></section>
      <section class="card"><header><h2>Automategenie</h2></header><div class="pad"><p>SyncGenie is made by Automategenie.</p></div></section></div>`;
})();
