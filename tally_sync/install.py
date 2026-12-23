"""Install and upgrade."""

import json

import frappe

from tally_sync.settings import SETTINGS


def before_model_sync():
    """An app folder made by hand may lack its Module Def; the DocTypes need it."""
    if not frappe.db.exists("Module Def", "Tally Sync"):
        frappe.get_doc({"doctype": "Module Def", "module_name": "Tally Sync", "app_name": "tally_sync"}).insert(ignore_permissions=True)


def after_install():
    """New site, or upgrade from the version that kept its settings in site_config.json. Safe to run again."""
    if not frappe.db.exists("Role", "Tally Manager"):
        frappe.get_doc({"doctype": "Role", "role_name": "Tally Manager", "desk_access": 1}).insert(ignore_permissions=True)
    s = frappe.get_doc(SETTINGS)
    if not s.tally_url:
        _first_settings(s)
    from tally_sync.activity import bring_over_error_log

    bring_over_error_log()
    switch_off_old_popup()


def _first_settings(s):
    s.enabled = 1
    s.tally_url = frappe.conf.get("tally_url")
    if s.tally_url:  # upgrade: this version always used the Lead
        s.customer_companies = "The company of the customer's Lead"
    match = frappe.conf.get("tally_company_match") or {}
    match = json.loads(match) if isinstance(match, str) else match
    for start, tally_company in match.items():
        for company in frappe.get_all("Company", filters={"name": ["like", f"{start}%"]}, pluck="name"):
            s.append("companies", {"company": company, "tally_company": tally_company, "enabled": 1})
    ledgers = frappe.conf.get("tally_ledger_map") or {}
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
