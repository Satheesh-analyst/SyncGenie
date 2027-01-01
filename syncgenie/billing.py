"""Subscription and billing: the plans, the demo purchase, the bills, and what this site used.

DEMO: no payment service is connected. "Buy" opens the plan at once, no money moves, and no card or bank details are asked or stored.
What a plan opens is in settings.py (ALLOWS) and is checked on the server for every request. A real payment service would write the same
SyncGenie Payment records with source "Automategenie", after it has checked the payment."""

import frappe
from frappe import _
from frappe.utils import add_months, flt, getdate, now_datetime, today

from syncgenie import settings
from syncgenie.activity import DOCTYPE as ACTIVITY

ROLES = ("System Manager", "SyncGenie Manager")
BILL = settings.BILL
METHODS = {"upi": "UPI", "card": "Card", "netbanking": "Net banking"}

# Names, prices (rupees a month) and texts. A module: name, text, page.
PLANS = [
    {"key": "economy", "title": "Economy", "price": 1999, "text": "Live sync on submit, without extra steps.", "modules": [
        ["Sales invoices", "In Tally as soon as they are submitted", "doctypes/invoices"],
        ["Credit notes", "With the values the invoice has in Tally", "doctypes/invoices"],
        ["Customers, suppliers and items", "With addresses, GST and bank details, on save", "doctypes"],
        ["Document reconciliation", "ERPNext, sent and Tally side by side", "reconcile"],
        ["Activity and alerts", "Every sync with its errors, and automatic retry", "history"]]},
    {"key": "premium", "title": "Premium", "price": 4999, "text": "Add-ons and every other doctype, your way.", "modules": [
        ["Cancel, delete, change values", "Add-ons you switch on for each doctype", "doctypes"],
        ["Add-on doctypes", "Purchases, payments, journals, stock and orders, live on submit", "doctypes"],
        ["Customize", "Add any doctype, also your own, and map its fields", "customize"],
        ["Conditions", "Send a document only when your rule is met", "customize"],
        ["Bank reconciliation", "ERPNext, Tally and your bank statement", "bank"]]},
]


def _end_now():
    """Ends what is open."""
    rows = frappe.get_all(BILL, filters={"source": ["in", settings.SOURCES], "ended_on": ["is", "not set"]}, fields=["name", "source"], limit_page_length=0)
    if any(r["source"] != "Demo" for r in rows):
        frappe.throw(_("This plan was not bought in the demo. Ask Automategenie to change it."))
    for r in rows:
        frappe.db.set_value(BILL, r["name"], "ended_on", now_datetime())


@frappe.whitelist(methods=["POST"])
def buy(plan, method):
    """The demo purchase: takes no money. The plan is open from now on, month after month, until it is changed or cancelled."""
    frappe.only_for(ROLES)
    chosen = next((p for p in PLANS if p["key"] == plan), None)
    if not chosen or method not in METHODS:
        frappe.throw(_("Choose a plan and a way to pay."))
    if settings.plan() == plan:
        frappe.throw(_("You are on the {0} plan already.").format(chosen["title"]))
    _end_now()
    frappe.get_doc({"doctype": BILL, "paid_on": today(), "amount": chosen["price"], "plan": plan, "source": "Demo", "note": METHODS[method]}).insert(ignore_permissions=True)
    return {"plan": plan}


@frappe.whitelist(methods=["POST"])
def cancel():
    """Ends the plan now. Nothing is deleted: settings, activity and mappings are there again with the next plan."""
    frappe.only_for(ROLES)
    _end_now()
    return {"plan": ""}


@frappe.whitelist()
def overview():
    frappe.only_for(ROLES)
    day = getdate(today())
    months, y, m = [], day.year, day.month
    for _n in range(12):
        months.insert(0, f"{y}-{m:02d}")
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    after = f"{day.year + day.month // 12}-{day.month % 12 + 1:02d}"
    starts = [f"{k}-01 00:00:00" for k in [*months, after]]
    sent = [frappe.db.count(ACTIVITY, [["action", "=", "created"], ["time", ">=", a], ["time", "<", b]]) for a, b in zip(starts, starts[1:])]
    types = {}
    for doctype in frappe.get_all(ACTIVITY, filters={"action": "created", "time": [">=", starts[-2]]}, pluck="document_type", limit_page_length=0):
        types[doctype] = types.get(doctype, 0) + 1

    bills, now = _bills(day)
    amounts = dict.fromkeys(months, 0)
    for b in bills:
        if b["date"][:7] in amounts:
            amounts[b["date"][:7]] = flt(amounts[b["date"][:7]] + b["amount"], 2)
    addons = frappe.db.count("SyncGenie Mapping", {"enabled": 1})
    return {"plans": PLANS, "methods": [{"key": k, "title": v} for k, v in METHODS.items()], "bills": bills, "demo": True, **now,
            "months": [{"month": k, "amount": amounts[k], "sent": n} for k, n in zip(months, sent)],
            "usage": {"sent": sent[-1], "types": sorted(types.items(), key=lambda x: -x[1]), "companies": len(settings.linked_companies()), "addons": addons}}


def _bills(day):
    """A plan is billed on the day it is bought and every month after that, until it ends. Worked out from the purchases, newest first."""
    rows = frappe.get_all(BILL, filters={"source": ["in", settings.SOURCES]}, fields=["plan", "amount", "paid_on", "ended_on", "note", "source"], order_by="creation asc", limit_page_length=0)
    titles, bills, now = {p["key"]: p["title"] for p in PLANS}, [], {"plan": "", "since": "", "next_bill": "", "included": 0}
    for r in rows:
        start, end, n = getdate(r.paid_on), getdate(r.ended_on) if r.ended_on else None, 0
        while n == 0 or getdate(add_months(start, n)) <= day and (not end or getdate(add_months(start, n)) < end):
            if flt(r.amount):
                bills.append({"number": f"{'DEMO' if r.source == 'Demo' else 'SG'}-{len(bills) + 1:04d}", "date": str(add_months(start, n))[:10], "plan": titles.get(r.plan, r.plan or ""),
                              "amount": flt(r.amount, 2), "till": str(add_months(start, n + 1))[:10], "method": r.note or "", "status": "Paid"})
            n += 1
        if not end and r.plan in settings.ALLOWS:
            now = {"plan": r.plan, "since": str(start), "next_bill": str(add_months(start, n))[:10] if flt(r.amount) else "", "included": int(not flt(r.amount))}
    return bills[::-1], now
