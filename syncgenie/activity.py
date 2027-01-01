"""The history: one "SyncGenie Activity" for everything the sync did, kept for as long as the settings say."""

import json
import re

import frappe
from frappe.utils import flt, now_datetime

DOCTYPE = "SyncGenie Activity"


def parse_title(title):
    """{action, document_type, document, tally_company, how} from a sync title, or None when it is not ours."""
    m = re.match(r"Tally sync success(?: \(resync allowed\))?: (Customer|Supplier|Item|Sales Invoice) (.+) -> (.*?)(?: \(([^()]*)\)?)?$", title)
    if m:
        did = m.group(4) or ""
        action = next((a for a in ("cancelled", "altered", "renamed", "created") if a in did), "created")
        how = ("Saved in ERPNext" if m.group(1) != "Sales Invoice" else "Cancelled in ERPNext" if action == "cancelled"
               else "Sync button" if "Sync button" in did else "Submitted in ERPNext")
        return {"action": "altered" if action == "renamed" else action, "document_type": m.group(1), "document": m.group(2), "tally_company": m.group(3), "how": how}
    m = re.match(r"Tally voucher (deleted|cancelled): (.+) -> (.*)$", title)
    if m:
        return {"action": m.group(1), "document_type": "Sales Invoice", "document": m.group(2), "tally_company": m.group(3), "how": "Deleted in ERPNext"}
    m = re.match(r"Tally sync (failed|pending|note): (Customer|Supplier|Item|Sales Invoice|Cancel|Delete) (.+)$", title)
    if m:
        what = m.group(2)
        name, _, company = m.group(3).partition(" - details not stored in ") if m.group(1) == "note" else (m.group(3), "", "")
        return {"action": {"pending": "waiting"}.get(m.group(1), m.group(1)),
                "document_type": "Sales Invoice" if what in ("Cancel", "Delete") else what, "document": name, "tally_company": company,
                "how": {"Cancel": "Cancelled in ERPNext", "Delete": "Deleted in ERPNext", "Sales Invoice": "Sync button"}.get(what, "Saved in ERPNext")}
    return None


def parse_text(entry, text):
    """The rest of an entry, from the text the sync wrote: message, details, amount, voucher id, party, user."""
    parts = re.split(r"\n+(?=----|Payload:|Traceback)", text or "", maxsplit=1)
    message, details = parts[0].strip(), parts[1] if len(parts) > 1 else ""
    out = {"message": message[:2000], "details": details}
    if entry["action"] == "created":
        total = re.search(r"; total (-?[\d.]+)", message)
        out["amount"] = flt(total.group(1), 2) if total else None
    number = re.search(r"voucher id (\d+)|its voucher \(id (\d+)\)", message)
    if number:
        out["voucher_id"] = number.group(1) or number.group(2)
    by = re.search(r"was deleted in ERPNext by (.+?); its voucher", message)
    if by:
        out["user"] = by.group(1)
    party = re.search(r"^Payload: .*?\"customer\": (\"(?:[^\"\\]|\\.)*\")", details, re.M)
    if party:
        out["party"] = json.loads(party.group(1))
    if entry["document_type"] == "Sales Invoice" and message.startswith("Credit Note"):
        out["document_type"] = "Credit Note"
    return out


def write(title, text, later=False, **known):
    """Called by tally/live_sync.py with the title and text it logs. later: written by a background job, so that it
    stays even when ERPNext undoes the current change (a delete that Tally refused)."""
    entry = parse_title(title)
    if not entry:
        frappe.log_error(title=title[:140], message=text)
        return
    entry.update(parse_text(entry, text))
    if "Traceback" in (entry.get("details") or "") and not known.get("source"):
        frappe.log_error(title=title[:140], message=text)  # a bug, not a Tally message: also for the developer
    add(later=later, **{**entry, **known})


def add(later=False, **entry):
    entry.setdefault("user", frappe.flags.get("tally_user") or frappe.session.user)
    entry.setdefault("time", now_datetime())
    if frappe.flags.get("tally_retry"):
        entry["how"] = "Automatic retry"
    elif frappe.flags.get("tally_how") and entry["document_type"] in ("Sales Invoice", "Credit Note"):
        entry["how"] = frappe.flags.tally_how
    if entry["document_type"] in ("Sales Invoice", "Credit Note"):
        d = frappe.db.get_value("Sales Invoice", entry["document"], ["company", "customer", "customer_name", "is_return"], as_dict=True)
        if d:
            entry["company"] = d.company
            entry["party"] = d.customer_name or d.customer
            entry["document_type"] = "Credit Note" if d.is_return else "Sales Invoice"
    if not entry.get("company") and entry.get("tally_company"):
        entry["company"] = _erpnext_company(entry["tally_company"])
    if later:
        frappe.enqueue("syncgenie.activity.insert", queue="short", enqueue_after_commit=False, entry={**entry, "time": str(entry["time"])})
    else:
        insert(entry)


def insert(entry):
    frappe.get_doc({"doctype": DOCTYPE, **entry}).insert(ignore_permissions=True)


def _erpnext_company(tally_company):
    from syncgenie import settings
    from syncgenie.tally.live_sync import _name_matches

    found = [c for c, start in settings.linked_companies().items() if _name_matches(tally_company, start)]
    return found[0] if len(found) == 1 else None


def bring_over_error_log():
    """Upgrade from the version that kept its history in the Error Log and its memory in the cache. Safe to run again."""
    from syncgenie.memory import STORE
    from syncgenie.tally import live_sync as tally

    topics = [tally._DONE_KEY, tally._VOUCHER_KEY, tally._CANCEL_KEY, tally._PENDING_KEY] + [f"{tally._FAILED_KEY}::{d}" for d in ("Customer", "Item", "Sales Invoice")]
    for topic in topics:
        try:
            old = frappe.cache.hgetall(topic) or {}
        except Exception:
            old = {}
        for entry, value in old.items():
            entry = tally._text(entry)
            if STORE.hget(topic, entry) is None:
                STORE.hset(topic, entry, tally._text(value))

    have = set(frappe.get_all(DOCTYPE, filters={"source": ["!=", ""]}, pluck="source", limit_page_length=0))
    count = 0
    for log in frappe.get_all("Error Log", filters={"method": ["like", "Tally %"]}, pluck="name", order_by="creation asc", limit_page_length=0):
        if log in have:
            continue
        row = frappe.db.get_value("Error Log", log, ["method", "error", "owner", "creation"], as_dict=True)
        entry = parse_title(row.method or "")
        if not entry:
            continue
        entry.update({"user": row.owner, "time": row.creation}, **parse_text(entry, row.error))
        add(source=log, **entry)
        count += 1
        if entry["document_type"] not in ("Sales Invoice", "Credit Note") or not row.method.startswith(tally._SUCCESS_TITLE):
            continue
        # This invoice is in Tally: remember it for good
        name = entry["document"]
        memory = json.loads(STORE.hget(tally._VOUCHER_KEY, name) or "{}")
        memory.setdefault("company", entry["tally_company"])
        if entry.get("voucher_id"):
            memory.setdefault("voucher_id", entry["voucher_id"])
        if entry["action"] == "cancelled":
            memory["cancelled"] = True
        if entry.get("amount") is not None:
            memory.update(sent=entry["amount"], sent_at=str(row.creation)[:19], sent_by=row.owner)
        STORE.hset(tally._VOUCHER_KEY, name, json.dumps(memory))
        if STORE.hget(tally._DONE_KEY, name) is None:
            STORE.hset(tally._DONE_KEY, name, str(memory.get("voucher_id") or "sent"))
    return count


def bring_over_notes():
    """The earlier app wrote "Synced to Tally: <company>, voucher ID <n>" on each invoice. It stays longer than the Error Log."""
    import html

    from syncgenie.memory import STORE
    from syncgenie.tally import live_sync as tally

    filters = {"reference_doctype": "Sales Invoice", "comment_type": "Info", "content": ["like", "Synced to Tally: %"]}
    for note in frappe.get_all("Comment", filters=filters, fields=["reference_name", "content"], limit_page_length=0):
        found, name = re.match(r"Synced to Tally: (.*), voucher ID (\S*)$", html.unescape(note.content or "")), note.reference_name
        if found and STORE.hget(tally._DONE_KEY, name) is None:
            STORE.hset(tally._DONE_KEY, name, found.group(2) or "sent")
            if STORE.hget(tally._VOUCHER_KEY, name) is None:
                STORE.hset(tally._VOUCHER_KEY, name, json.dumps({"company": found.group(1), "voucher_id": found.group(2)}))


def clear_old(days):
    from frappe.utils import add_days, today

    if days:
        frappe.db.delete(DOCTYPE, {"time": ["<", add_days(today(), -days)]})
