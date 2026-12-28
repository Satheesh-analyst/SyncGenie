"""Subscription and billing screens: the modules of each plan, what this site used, and its bills.

The use is counted by the app itself; nobody types anything. No billing service is connected yet, so the bills are demo
figures and marked as such. Nothing is locked and nothing is charged: every module works on every plan."""

import frappe
from frappe.utils import add_days, flt, getdate, today

from syncgenie import settings
from syncgenie.activity import DOCTYPE as ACTIVITY

ROLES = ("System Manager", "SyncGenie Manager")
BILL = "SyncGenie Payment"
ISSUER = "Automategenie"  # only bills written by the billing service count, not payments that a user noted down in version 3.0

# Change names, modules and prices here only. price = None: "Price on request". A module: name, text, page.
PLANS = [
    {"key": "base", "title": "Base", "price": None, "text": "The daily work between ERPNext and Tally.", "modules": [
        ["Customers", "Ledger with addresses, contacts, bank accounts and GST details", "doctypes/customers"],
        ["Items", "Stock item with its unit, group and HSN code", "doctypes/items"],
        ["Sales invoices and credit notes", "Checked in the Sync popup, then sent", "doctypes/invoices"],
        ["Activity and alerts", "Every sync with its errors, and automatic retry", "history"],
        ["Document reconciliation", "ERPNext, sent and Tally side by side", "reconcile"],
        ["Connection and system check", "Office or cloud, with a step by step guide", "connection"]]},
    {"key": "high", "title": "High", "price": None, "text": "For the whole accounts department.", "modules": [
        ["Suppliers, purchases and returns", "Purchase invoices and debit notes", "doctypes"],
        ["Payments and journal entries", "Receipts, payments, bank transfers and journals", "doctypes"],
        ["Bank reconciliation", "A bank account in ERPNext against its ledger in Tally", "bank"],
        ["Credit notes from Tally values", "Start with what the invoice holds in Tally now", "doctypes/invoices"],
        ["Items in several companies", "One new item, created in every company you tick", "doctypes/items"]]},
    {"key": "premium", "title": "Premium", "price": None, "text": "For your own processes.", "modules": [
        ["Customize", "Add any doctype, also your own, and map its fields", "customize"],
        ["Conditions", "Send a document only when your rule is met", "customize"],
        ["Stock and orders", "Stock entries, delivery notes, receipts and orders", "doctypes"],
        ["Bank statement matching", "Upload Excel or CSV and match every line", "bank/statement"]]},
]
DEMO_AMOUNT = 1000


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

    bills = _bills()
    demo = not bills
    if demo:
        bills = _demo_bills(months)
    amounts = dict.fromkeys(months, 0)
    for b in bills:
        if b["date"][:7] in amounts:
            amounts[b["date"][:7]] = flt(amounts[b["date"][:7]] + b["amount"], 2)
    return {"plans": PLANS, "plan": bills[0]["plan"], "bills": bills, "demo": demo, "next_bill": f"{after}-01" if demo else bills[0]["till"],
            "months": [{"month": k, "amount": amounts[k], "sent": n} for k, n in zip(months, sent)],
            "usage": {"sent": sent[-1], "types": sorted(types.items(), key=lambda x: -x[1]), "companies": len(settings.linked_companies()),
                      "doctypes": 3 + frappe.db.count("SyncGenie Mapping", {"enabled": 1})}}


def _bills():
    """The bills of the billing service, newest first. Nothing writes them yet."""
    rows = frappe.get_all(BILL, filters={"source": ISSUER}, fields=["paid_on", "amount", "plan", "invoice_no", "valid_till"], order_by="paid_on desc", limit_page_length=0)
    return [{"number": r.invoice_no or "", "date": str(r.paid_on), "plan": r.plan or "", "amount": flt(r.amount, 2), "till": str(r.valid_till or ""), "status": "Paid"} for r in rows]


def _demo_bills(months):
    """One bill for each of the last six months, the newest still open."""
    ends = [str(add_days(f"{k}-01", -1))[:10] for k in months[1:]]
    rows = [{"number": f"DEMO-{k}", "date": f"{k}-01", "plan": PLANS[-1]["title"], "amount": DEMO_AMOUNT, "till": end, "status": "Paid"} for k, end in zip(months, [*ends, ""])][-6:]
    rows[-1]["status"] = "Due"
    return rows[::-1]
