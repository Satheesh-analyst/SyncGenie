"""Install and upgrade."""

import json

import frappe
from frappe.utils import today

from syncgenie import settings
from syncgenie.settings import SETTINGS


def after_install():
    """New site, or a site that used the earlier app "tally_sync". Safe to run again."""
    if not frappe.db.exists("Role", "SyncGenie Manager"):
        frappe.get_doc({"doctype": "Role", "role_name": "SyncGenie Manager", "desk_access": 1}).insert(ignore_permissions=True)
    s = frappe.get_doc(SETTINGS)
    if not s.tally_url:
        _first_settings(s)
    if not earlier_app():
        move_over()


def new_switches():
    """Upgrade to 2.3: a site that already has settings does not get the default of a new switch by itself."""
    if frappe.db.get_singles_dict(SETTINGS).get("return_from_tally") is None:
        frappe.db.set_single_value(SETTINGS, "return_from_tally", 1)


def keep_running():
    """Upgrade to 3.2, the first version with plans: a site that already sends to Tally goes on as before, on Premium and without a bill."""
    if settings.get().tally_url and settings.linked_companies() and not settings.plan():
        frappe.get_doc({"doctype": settings.BILL, "paid_on": today(), "amount": 0, "plan": "premium", "source": "Demo",
                        "note": "Included: SyncGenie was in use here before there were plans"}).insert(ignore_permissions=True)


def earlier_app():
    """Both apps listen to the same documents. While the earlier one is installed, this one stays paused, or everything goes to Tally twice."""
    return "tally_sync" in frappe.get_installed_apps()


def move_over():
    """Once: history, the invoices already in Tally and those still waiting come over from the earlier app; its Sync button goes."""
    from syncgenie.activity import bring_over_error_log, bring_over_notes
    from syncgenie.memory import STORE

    if STORE.hget("syncgenie_moved", "done"):
        return
    bring_over_error_log()
    bring_over_notes()
    switch_off_old_popup()
    STORE.hset("syncgenie_moved", "done", "1")


def _earlier(key):
    """A setting of the earlier app: site_config, else the values written in its file."""
    if frappe.conf.get(key):
        return frappe.conf.get(key)
    try:
        from tally_sync.tally import live_sync

        return live_sync.DEFAULTS.get(key)
    except (ImportError, AttributeError):
        return None


def _first_settings(s):
    s.enabled = 0 if earlier_app() else 1
    s.tally_url = frappe.conf.get("tally_url")
    if s.tally_url:  # the earlier app always used the Lead
        s.customer_companies = "The company of the customer's Lead"
    match = (_earlier("tally_company_match") if s.tally_url else None) or {}
    match = json.loads(match) if isinstance(match, str) else match
    several = (_earlier("tally_item_companies") if s.tally_url else None) or []
    several = json.loads(several) if isinstance(several, str) else several
    for start, tally_company in match.items():
        for company in frappe.get_all("Company", filters={"name": ["like", f"{start}%"]}, pluck="name"):
            s.append("companies", {"company": company, "tally_company": tally_company, "enabled": 1, "new_items": int(not several or start in several)})
    s.items_everywhere = int(any(c.new_items for c in s.get("companies") or [])) if several else 0
    ledgers = (_earlier("tally_ledger_map") if s.tally_url else None) or {}
    ledgers = json.loads(ledgers) if isinstance(ledgers, str) else ledgers
    for account, ledger in ledgers.items():
        if frappe.db.exists("Account", account):
            s.append("ledger_map", {"account": account, "tally_ledger": ledger})
    s.save(ignore_permissions=True)


def switch_off_old_popup():
    """The Sync popup is part of the app now. A Client Script with the earlier one would show a second button."""
    for script in frappe.get_all("Client Script", filters={"dt": "Sales Invoice", "enabled": 1}, fields=["name", "script"]):
        if "push_configured_invoice" in (script.script or ""):
            frappe.db.set_value("Client Script", script.name, "enabled", 0)
            frappe.clear_cache(doctype="Sales Invoice")
