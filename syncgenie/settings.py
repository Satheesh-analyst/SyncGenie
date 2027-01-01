"""Settings from the "SyncGenie Settings" screen."""

import frappe
from frappe import _
from frappe.utils import cint

SETTINGS = "SyncGenie Settings"
BILL = "SyncGenie Payment"
SOURCES = ("Demo", "Automategenie")  # who may open a plan: the demo purchase, later the billing service. Not a payment noted down by hand in 3.0
# What each plan opens. sales: customers, suppliers, items, sales invoices, credit notes, live on submit.
# addons: cancel, delete and change values, every other doctype, customizing and the bank
ALLOWS = {"economy": ("sales",), "premium": ("sales", "addons")}


def get():
    return frappe.get_cached_doc(SETTINGS)


def plan():
    """economy, premium, or "" when no plan was chosen."""
    rows = frappe.get_all(BILL, filters={"source": ["in", SOURCES], "ended_on": ["is", "not set"]}, fields=["plan"], order_by="creation desc", limit=1)
    return rows[0]["plan"] if rows and rows[0]["plan"] in ALLOWS else ""


def allows(part):
    return part in ALLOWS.get(plan(), ())


def need(part):
    """Stops the request when the plan does not include this part."""
    mine = plan()
    if part not in ALLOWS.get(mine, ()):
        frappe.throw(_("This is part of the Premium plan. Open Subscription in SyncGenie to change the plan.") if mine
                     else _("Choose a plan first: open Subscription in SyncGenie."), title=_("Not in your plan"))


BY_KEY = "Connection key"


def by_key():
    """True when Tally is reached through the connector and its key, False for a direct address."""
    return (get().connect_by or BY_KEY) == BY_KEY


def connected():
    """Is a way to Tally set up? Says nothing about whether Tally answers now."""
    if not by_key():
        return bool(get().tally_url)
    from syncgenie import connector

    return connector.has_key()


def addon(name):
    """invoice_cancel, invoice_delete or invoice_edit: switched on, and part of the plan."""
    return bool(cint(get().get(name)) and allows("addons"))


def live():
    """True when documents may go to Tally: live sync is on, and there is a plan."""
    return bool(cint(get().enabled) and plan())


def need_live():
    need("sales")
    if not cint(get().enabled):
        frappe.throw(_("Live sync is paused. Switch it on first."))


def linked_companies():
    """{ERPNext company: start of the Tally company name} for the companies that are switched on."""
    return {r.company: r.tally_company.strip() for r in get().get("companies") or []
            if cint(r.enabled) and (r.tally_company or "").strip()}


def item_companies():
    """ERPNext companies whose Tally books get every new item (used when items_everywhere is on)."""
    linked = linked_companies()
    return [r.company for r in get().get("companies") or [] if cint(r.new_items) and r.company in linked]


def ledger_map():
    return {r.account: r.tally_ledger.strip() for r in get().get("ledger_map") or [] if (r.tally_ledger or "").strip()}


def legacy(key):
    """Values for tally/live_sync.py (transport, and the Sales Invoice Sync dialog). None = not set here."""
    s = get()
    if key == "tally_company_match":
        # Never fall back to a guess: with nothing linked, every company is refused.
        return linked_companies() or {"(none linked yet)": "(none linked yet)"}
    if key == "tally_company_exact":
        return 1
    if key == "tally_item_companies":  # 0 = the company of the item. Not None: that would read the earlier app's value in site_config
        return item_companies() if cint(s.items_everywhere) else 0
    if key == "tally_return_values":
        return cint(s.return_from_tally)
    if key == "tally_customer_rule":
        rule = s.customer_companies or ""
        return "deal" if "CRM Deal" in rule else "lead" if "Lead" in rule else "all"
    if key == "tally_ledger_map":
        return ledger_map() or None
    if key == "tally_ledger_format":
        return "legacy" if s.ledger_format == "Older" else "new"
    if key == "tally_rename_items":
        return cint(s.rename_items)
    if key == "tally_connected":
        return int(connected())
    if key == "tally_by_key":
        return int(by_key())
    if key.startswith("tally_invoice_"):  # tally_invoice_cancel / _delete / _edit
        return int(addon(key[len("tally_"):]))
    if key == "tally_supplier_approved_states":
        return [x.strip() for x in (s.supplier_approved_state or "").split(",") if x.strip()]
    if key.startswith("tally_sync_"):  # tally_sync_customers / _suppliers / _items / _invoices
        return int(bool(cint(s.get(key[len("tally_"):])) and live()))
    field = {"tally_url": "tally_url", "tally_timeout": "timeout", "tally_round_off_ledger": "round_off_ledger",
             "tally_discount_ledger": "discount_ledger", "tally_godown": "godown", "tally_sales_voucher_type": "sales_voucher_type",
             "tally_credit_note_voucher_type": "credit_note_voucher_type", "tally_customer_group": "customer_group", "tally_supplier_group": "supplier_group"}.get(key)
    return (s.get(field) or None) if field else None
