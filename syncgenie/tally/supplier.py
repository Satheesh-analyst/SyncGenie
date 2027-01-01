"""Supplier  ->  Ledger under Sundry Creditors (create, alter, rename), with the same details as a customer.

Name = Supplier Name, alias = supplier ID. Companies: the supplier's Allowed Companies if it is restricted to some, else every
linked company. With "Only suppliers in this approval state" filled in, a supplier is sent when its Workflow reaches that state.
A ledger that is already in Tally with exactly the Supplier Name under the supplier group is taken over (it gets the ID as alias and
the details); under another group it is left as it is, and no second one is created."""

import json
import re
import time

import frappe
from frappe.utils import cint

from syncgenie.tally import live_sync as tally
from syncgenie.tally.live_sync import TallyError, conf

_LEFT_KEY = "tally_sync_supplier_left"  # supplier -> the companies that still miss it, so a retry asks only those


class AsCustomer:
    """A Supplier with the field names of a Customer, for the functions that build a customer's ledger."""

    tally_party = "Supplier"
    _fields = {"customer_name": "supplier_name", "customer_primary_address": "supplier_primary_address",
               "customer_primary_contact": "supplier_primary_contact", "lead_name": None}

    def __init__(self, doc):
        self.doc, self.name, self.doctype = doc, doc.name, "Supplier"

    def get(self, field, default=None):
        field = self._fields.get(field, field)
        value = self.doc.get(field) if field else None
        return default if value is None else value


def _plain(text):
    return " ".join(str(text or "").split()).casefold()


def not_approved(doc):
    """Why this supplier is not sent yet, or ""."""
    wanted = conf("tally_supplier_approved_states") or []
    if not wanted:
        return ""
    field = frappe.db.get_value("Workflow", {"document_type": "Supplier", "is_active": 1}, "workflow_state_field")
    if not field:
        return "SyncGenie waits for an approval state, but Supplier has no active Workflow. Empty that setting under Doctypes > Suppliers, or switch the Workflow on."
    state = doc.get(field)
    return "" if _plain(state) in map(_plain, wanted) else f"Supplier '{doc.name}' is not approved yet (state: {state or 'none'})."


def targets(doc):
    own = [r.get("company") for r in doc.get("allowed_companies") or [] if r.get("company")] if cint(doc.get("restrict_to_companies")) else []
    if own:
        return tally.matched_companies([c for c in own if tally.linked_company(c)])
    return list(dict.fromkeys(tally._match_map().values()))


@tally._in_turn
def push_supplier(supplier, old=None, retry=False):
    """Create or alter this supplier's ledger in its Tally companies. Safe to run again. old = its ID before a rename.
    retry = only the companies that failed the last time."""
    key, mine = f"Supplier::{supplier}", False
    for _ in range(120):  # up to 30 seconds
        mine = tally._lock(key)
        if mine:
            break
        time.sleep(0.25)
    try:
        frappe.db.commit()  # see what was saved while waiting
        return _push(supplier, old, retry)
    finally:
        if mine:
            tally._unlock(key)


def _push(supplier, old, retry):
    doc = frappe.get_doc("Supplier", supplier)
    waits = not_approved(doc)
    if doc.get("disabled") or waits:
        tally.set_status("Supplier", supplier, "Synced")  # nothing to retry: the approval is a new save
        return {"ok": True, "skipped": waits or "supplier is disabled"}
    previous, store = tally.last_error("Supplier", supplier), tally._cache()
    try:
        wanted = targets(doc)
        if not wanted:
            tally.set_status("Supplier", supplier, "Synced")
            return {"ok": True, "skipped": "none of its Allowed Companies is linked to Tally"}
        open_now = tally.list_open_companies()
        left = json.loads(tally._text(store.hget(_LEFT_KEY, supplier)) or "[]") if retry else []
        wanted = [t for t in wanted if t in left] or wanted
    except Exception as e:
        tally.set_status("Supplier", supplier, "Failed", str(e))
        tally.log_failure(f"Tally sync failed: Supplier {supplier}", e, previous, "Supplier", supplier)
        return {"ok": False, "error": str(e), "fatal": getattr(e, "fatal", False)}

    results, errors, left = {}, [], []
    for target in wanted:
        company = target
        try:
            company = tally.resolve_open(target, open_now)
            results[company] = upsert(doc, company, old)
        except Exception as e:
            results[company] = f"failed: {e}"
            errors.append(e)
            left.append(target)
    if not errors:
        tally.set_status("Supplier", supplier, "Synced")
        store.hdel(_LEFT_KEY, supplier)
        return {"ok": True, "companies": results}
    message = "; ".join(f"{c}: {r[len('failed: '):]}" for c, r in results.items() if r.startswith("failed"))
    tally.set_status("Supplier", supplier, "Failed", message)
    store.hset(_LEFT_KEY, supplier, json.dumps(left))
    first = errors[0] if isinstance(errors[0], TallyError) else None
    error = TallyError(message, getattr(first, "xml", None), getattr(first, "response", None)) if first else errors[0]
    tally.log_failure(f"Tally sync failed: Supplier {supplier}", error, previous, "Supplier", supplier)
    return {"ok": False, "companies": results, "error": message, "fatal": len(errors) == len(wanted) and all(getattr(e, "fatal", False) for e in errors)}


def _belongs_to_other(names, supplier):
    """Does one of these ledger names carry the ID of another supplier, or of a customer?"""
    return any(n.lower() != supplier.lower() and (frappe.db.exists("Supplier", n) or frappe.db.exists("Customer", n)) for n in names)


def find_ledger(doc, ledgers, old=None):
    """(name in Tally, found by its ID as alias?) of this supplier's ledger in fetch_ledgers(), or (None, False). Without the alias:
    a ledger named after the ID, or typed in Tally by hand with the Supplier Name."""
    ids = [i.lower() for i in (doc.name, old) if i]
    title = " ".join((doc.get("supplier_name") or "").split()) or doc.name
    for names in ledgers.values():
        if any(n.lower() in ids for n in names[1:]):
            return names[0], True
    for name in tally._unique([doc.name, old or doc.name, title]):
        names = ledgers.get(name.lower())
        if names and not _belongs_to_other(names[1:], doc.name):
            return names[0], False
    return None, False


def upsert(doc, company, old=None):
    ledgers = tally.fetch_ledgers(company)
    title = " ".join((doc.get("supplier_name") or "").split()) or doc.name
    current, sure = find_ledger(doc, ledgers, old)
    if current and not sure:
        parent = next((r["parent"] for r in tally.fetch_objects("Ledger", ["Parent"], company) if r["name"].lower() == current.lower()), "")
        if re.sub(r"\s+", "", parent).casefold() != re.sub(r"\s+", "", conf("tally_supplier_group")).casefold():
            tally._log(f"Tally sync note: Supplier {doc.name} - details not stored in {company}",
                       f"Ledger '{current}' is already in '{company}', under '{parent}'. It was not changed, and no second one was created.")
            return "already there"

    own = ledgers.get((current or "").lower(), [])
    taken = {n.lower() for names in ledgers.values() if names is not own for n in names}
    name = title if title.lower() not in taken else current or doc.name
    if name.lower() in taken or doc.name.lower() in taken:
        raise TallyError(f"The ledger '{name}' in Tally belongs to another customer or supplier. Nothing was created or changed. Rename one of the two.")
    aliases = [n for n in own[1:] if not old or n.lower() != old.lower()]
    party = AsCustomer(doc)
    body = tally.customer_ledger_xml(party, alter=bool(current), names=tally._unique([name, doc.name, *aliases]), current=current)
    result, xml, text = tally.alter_ledger(body, company, current) if current else tally.import_masters(body, company)
    if not result["ok"]:
        raise TallyError(result["error"], xml, text)
    # Read it back: only call it a success if the ledger is really in that Tally company.
    if doc.name.lower() not in [n.lower() for n in tally.fetch_ledgers(company).get(name.lower(), [])]:
        raise TallyError(f"Tally replied OK but ledger '{name}' of supplier '{doc.name}' is not in company '{company}'.", xml, text)
    action = "created" if result.get("created") else "altered" if result.get("altered") or current else "created"
    tally.log_sync("Supplier", doc.name, company, "Success", action,
                   f"Ledger '{name}'{'' if name.lower() == doc.name.lower() else f' (alias {doc.name!r})'} {action} in '{company}' and verified in Tally.", xml, text)
    tally._check_details(party, company, name)
    return action


def rename_supplier(old, new, merge=False):
    """The ledger follows the new ID (or Supplier Name). Two merged suppliers are never merged in Tally."""
    if merge:
        tally._log(f"Tally sync note: Supplier {new}", f"Supplier '{old}' was merged into '{new}' in ERPNext. Tally still has both ledgers: merge them there by hand.")
        return push_supplier(new)
    return push_supplier(new, old=old)
