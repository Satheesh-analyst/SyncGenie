"""Settings from the "SyncGenie Settings" screen."""

import frappe
from frappe.utils import cint

SETTINGS = "SyncGenie Settings"


def get():
    return frappe.get_cached_doc(SETTINGS)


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
        return "lead" if (s.customer_companies or "").startswith("The company") else "all"
    if key == "tally_ledger_map":
        return ledger_map() or None
    if key == "tally_ledger_format":
        return "legacy" if s.ledger_format == "Older" else "new"
    if key == "tally_rename_items":
        return cint(s.rename_items)
    if key.startswith("tally_sync_"):  # tally_sync_customers / _items / _invoices
        return cint(cint(s.enabled) and cint(s.get(key[len("tally_"):])))
    field = {"tally_url": "tally_url", "tally_timeout": "timeout", "tally_round_off_ledger": "round_off_ledger",
             "tally_discount_ledger": "discount_ledger", "tally_godown": "godown", "tally_sales_voucher_type": "sales_voucher_type",
             "tally_credit_note_voucher_type": "credit_note_voucher_type", "tally_customer_group": "customer_group"}.get(key)
    return (s.get(field) or None) if field else None
