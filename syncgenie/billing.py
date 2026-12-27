"""Subscription screens: the plans, what this site uses, and the subscription payments that were noted down.

Nothing is locked: every feature works on every plan. Prices and enforcement can be added here later."""

import frappe
from frappe import _
from frappe.utils import flt, getdate, today

from syncgenie import settings
from syncgenie.activity import DOCTYPE as ACTIVITY

PAYMENT = "SyncGenie Payment"
ROLES = ("System Manager", "SyncGenie Manager")

# price = None: "Price on request". Change names, texts and prices here only.
PLANS = [
    {"key": "standard", "title": "Standard", "price": None, "text": "The daily work between ERPNext and Tally.",
     "features": ["Customers, items, sales invoices and credit notes", "Document reconciliation", "Activity, alerts and automatic retry", "Setup guide and system check"]},
    {"key": "advanced", "title": "Advanced", "price": None, "text": "For more document types and closer control.",
     "features": ["Everything in Standard", "Add your own doctypes and map their fields", "Change values in the Sync popup before sending", "Credit notes that start with the values in Tally",
                  "New items in several companies", "Bank reconciliation and statement upload"]},
]


@frappe.whitelist()
def overview():
    frappe.only_for(ROLES)
    year = getdate(today())
    months = []
    y, m = year.year, year.month
    for _n in range(12):
        months.insert(0, f"{y}-{m:02d}")
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    payments = frappe.get_all(PAYMENT, fields=["name", "paid_on", "amount", "plan", "invoice_no", "valid_till", "note"], order_by="paid_on desc", limit_page_length=0)
    spent = {k: 0 for k in months}
    for p in payments:
        key = str(p.paid_on)[:7]
        if key in spent:
            spent[key] = flt(spent[key] + flt(p.amount), 2)
    start = str(year)[:8] + "01"
    sent = {}
    for r in frappe.get_all(ACTIVITY, filters={"action": "created", "time": [">=", f"{start} 00:00:00"]}, fields=["document_type"], limit_page_length=0):
        sent[r.document_type] = sent.get(r.document_type, 0) + 1
    ends = max((str(p.valid_till) for p in payments if p.valid_till), default="")
    return {"plans": PLANS, "payments": payments, "months": [{"month": k, "amount": v} for k, v in spent.items()], "total": flt(sum(flt(p.amount) for p in payments), 2),
            "valid_till": ends, "days_left": (getdate(ends) - year).days if ends else None,
            "usage": {"sent": sum(sent.values()), "types": sorted(sent.items(), key=lambda x: -x[1]), "companies": len(settings.linked_companies()),
                      "doctypes": 3 + frappe.db.count("SyncGenie Mapping", {"enabled": 1})}}


@frappe.whitelist(methods=["POST"])
def add_payment(paid_on, amount, plan="", invoice_no="", valid_till="", note=""):
    """Notes down a subscription payment. No money moves."""
    frappe.only_for(ROLES)
    if flt(amount) <= 0:
        frappe.throw(_("Enter the amount that was paid."))
    if valid_till and getdate(valid_till) < getdate(paid_on):
        frappe.throw(_("Valid until must be after the payment date."))
    if plan and plan not in [p["title"] for p in PLANS]:
        frappe.throw(_("Choose one of the plans."))
    frappe.get_doc({"doctype": PAYMENT, "paid_on": str(getdate(paid_on)), "amount": flt(amount, 2), "plan": plan, "invoice_no": (invoice_no or "").strip()[:140],
                    "valid_till": str(getdate(valid_till)) if valid_till else None, "note": (note or "").strip()[:140]}).insert()
    return overview()


@frappe.whitelist(methods=["POST"])
def delete_payment(name):
    frappe.only_for(ROLES)
    frappe.delete_doc(PAYMENT, name)
    return overview()
