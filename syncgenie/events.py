"""Customers, items, sales invoices and credit notes: hooks.py sends their events here, tally/live_sync.py does the work.
Every other document type goes through engine.py and its SyncGenie Mapping."""

import frappe
from frappe import _
from frappe.utils import cint

from syncgenie import settings
from syncgenie.tally import live_sync as tally

QUIET = ("in_install", "in_migrate", "in_patch", "in_uninstall", "in_setup_wizard")
PAUSED = "Saved while live sync was paused. It goes to Tally when live sync is on again."


def quiet():
    return any(frappe.flags.get(f) for f in QUIET)


def on_document(doc, method=None):
    if quiet():
        return
    try:
        s, plan = settings.get(), settings.plan()
    except Exception:
        return  # the app is being installed or removed: never block a save
    feature = tally.FEATURE.get(doc.doctype)
    if not s.tally_url or not feature or not cint(s.get(f"sync_{feature}")):
        return
    if cint(s.enabled) and plan:
        return tally.handle(doc, method)
    if not plan and method == "on_trash":  # without a plan nobody is kept from deleting in their own ERPNext
        if tally.voucher_memory(doc.name):
            frappe.msgprint(_("SyncGenie has no plan now, so the voucher of {0} stays in Tally. Delete it there by hand.").format(doc.name), alert=True, indicator="orange")
        return
    _while_paused(doc, method)


def on_rename(doc, method=None, old=None, new=None, merge=False):
    if not quiet():
        tally.handle_rename(doc, method, old, new, merge)


def _while_paused(doc, method):
    """Nothing goes to Tally now, but nothing is lost either."""
    if doc.doctype == "Sales Invoice":
        memory = tally.voucher_memory(doc.name)
        if not memory or memory.get("missing"):
            return
        if method == "on_trash":
            frappe.throw(_("{0} is in Tally, and live sync is paused. Switch live sync on in SyncGenie first. Nothing was deleted.").format(doc.name),
                         title=_("Live sync is paused"))
        if method == "on_cancel" and not memory.get("cancelled"):
            tally._cache().hset(tally._CANCEL_KEY, doc.name, frappe.session.user)
            frappe.msgprint(_("Live sync is paused. {0} will be cancelled in Tally when it is on again.").format(doc.name), alert=True, indicator="orange")
        return
    if doc.doctype in ("Customer", "Item"):
        names = [] if doc.get("disabled") else [(doc.doctype, doc.name)]
    elif doc.doctype == "Bank Account":
        names = [("Customer", doc.party)] if doc.get("party_type") == "Customer" and doc.get("party") else []
    else:
        names = [("Customer", link.link_name) for link in doc.get("links") or [] if link.link_doctype == "Customer" and link.link_name]
    for doctype, name in names:
        tally.set_status(doctype, name, "Failed", PAUSED)
