"""Data for the dashboard: company status, reconciliation, history and what needs attention.

Reads only: nothing is changed in ERPNext or Tally.

API: /api/method/syncgenie.tally.dashboard.get_data?action=companies | reconcile | history | attention
"""

import json
import re
import xml.etree.ElementTree as ET

import frappe
from frappe.utils import cint, flt, getdate

from syncgenie import engine, settings
from syncgenie.activity import DOCTYPE as ACTIVITY
from syncgenie.events import PAUSED
from syncgenie.tally import live_sync
from syncgenie.targets import TARGETS

PAGE_ROLES = ("System Manager", "SyncGenie Manager", "Accounts Manager", "Accounts User")
HISTORY_LIMIT = 1000
CORE_TYPES = ("Sales Invoice", "Credit Note", "Customer", "Supplier", "Item")


def _page_dates(from_date, to_date, max_days):
    start, end = getdate(from_date), getdate(to_date)
    if start > end:
        frappe.throw("From date is after To date.")
    if (end - start).days > max_days:
        frappe.throw(f"Choose at most {max_days} days.")
    return start, end


@frappe.whitelist()
def get_data(action, company=None, from_date=None, to_date=None, show="", search="", document_type="", name=""):
    """The one API of the dashboard. action = companies | reconcile | history | attention | document | search.

    companies: no other values.  reconcile: company, from_date, to_date.
    history: from_date, to_date, and if wanted show (created, altered, cancelled, deleted, failed, waiting, note),
    search and document_type.  attention: no other values.
    document: document_type and name, its whole story.  search: search.
    """
    frappe.only_for(PAGE_ROLES)
    if action == "companies":
        return _page_companies()
    if action == "attention":
        return _page_attention() if settings.allows("sales") else {"rows": []}
    settings.need("sales")
    if action == "document":
        return _page_document(document_type, name)
    if action == "search":
        return _page_search(search)
    if action not in ("reconcile", "history"):
        frappe.throw("Unknown action. Use companies, reconcile, history or attention.")
    if not from_date or not to_date:
        frappe.throw("Choose the from and to dates.")
    if action == "history":
        return _page_history(from_date, to_date, show, search, document_type)
    if not company:
        frappe.throw("Choose a company.")
    return _page_reconcile(company, from_date, to_date)


def _page_companies():
    """Which companies are open in Tally now, and which ERPNext companies they belong to."""
    companies = frappe.get_list("Company", pluck="name", order_by="name asc", limit_page_length=0)
    error, open_now = None, []
    try:
        open_now = [c.strip() for c in live_sync.list_open_companies()]
    except Exception as e:
        error = str(e)
    linked, used, matched = [], set(), set()
    for company, target in settings.linked_companies().items():
        mine = [c for c in companies if c == company]
        if not mine:
            continue  # not this user's company
        found = [c for c in open_now if live_sync._name_matches(c, target)]
        exact = [c for c in found if " ".join(c.split()).casefold() == " ".join(target.split()).casefold()]
        matched.update(mine)
        used.update(found)
        state = "unknown" if error else "closed" if not found else "open" if len(found) == 1 or len(exact) == 1 else "several"
        linked.append({"erpnext": mine, "tally": target, "open": exact if len(exact) == 1 else found, "state": state})
    waiting = len(live_sync._cache().hkeys(live_sync._PENDING_KEY)) + len(live_sync._cache().hkeys(live_sync._CANCEL_KEY))
    return {"error": error, "linked": linked, "other_open": [c for c in open_now if c not in used],
            "not_linked": [c for c in companies if c not in matched], "waiting": waiting}


def _vouchers(company, start, end, master_id=None):
    """Vouchers of a company between two dates (only the one with this Master ID, if given). Reads only."""
    only = (
        "<FILTERS>TSThisVoucher</FILTERS></COLLECTION>"
        f'<SYSTEM TYPE="Formulae" NAME="TSThisVoucher">$MasterID = {int(master_id)}</SYSTEM>'
        if master_id else "</COLLECTION>"
    )
    xml = (
        "<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST>"
        "<TYPE>Collection</TYPE><ID>TSVouchers</ID></HEADER><BODY><DESC>"
        f"<STATICVARIABLES><SVCURRENTCOMPANY>{live_sync.esc(company)}</SVCURRENTCOMPANY>"
        f'<SVFROMDATE TYPE="Date">{start:%Y%m%d}</SVFROMDATE><SVTODATE TYPE="Date">{end:%Y%m%d}</SVTODATE>'
        "<SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT></STATICVARIABLES>"
        '<TDL><TDLMESSAGE><COLLECTION NAME="TSVouchers" ISMODIFY="No"><TYPE>Voucher</TYPE>'
        "<FETCH>MasterID, Date, VoucherNumber, Reference, VoucherTypeName, IsCancelled, PartyLedgerName, Amount</FETCH>"
        f"{only}</TDLMESSAGE></TDL></DESC></BODY></ENVELOPE>"
    )
    text = live_sync.post(xml)
    if "<LINEERROR>" in text:
        raise live_sync.TallyError(f"Tally could not list its vouchers: {live_sync.parse_import_response(text).get('error')}", xml, text)
    try:
        collection = ET.fromstring(live_sync._clean(text)).find(".//COLLECTION")
    except ET.ParseError:
        collection = None
    if collection is None:
        raise live_sync.TallyError("Tally did not return its vouchers.", xml, text)
    read = lambda el, tag: (el.findtext(tag) or "").strip()
    return [
        {"id": read(el, "MASTERID"), "date": read(el, "DATE"), "number": read(el, "VOUCHERNUMBER"),
         "reference": read(el, "REFERENCE"), "type": read(el, "VOUCHERTYPENAME") or el.get("VCHTYPE") or "",
         "remote_id": el.get("REMOTEID") or "", "cancelled": read(el, "ISCANCELLED") == "Yes",
         "party": read(el, "PARTYLEDGERNAME"), "amount": abs(flt(read(el, "AMOUNT"), 2)) if read(el, "AMOUNT") else None}
        for el in collection.iter("VOUCHER")
    ]


def _voucher_memories(names):
    """live_sync.voucher_memory() for many invoices with few queries."""
    store = live_sync._cache()
    known = {row.entry: {} for row in store.rows(live_sync._DONE_KEY, names)}
    for row in store.rows(live_sync._VOUCHER_KEY, names):
        known[row.entry] = json.loads(row.value or "{}")
    return known


def _page_reconcile(company, from_date, to_date):
    """Compare submitted and cancelled Sales Invoices / credit notes with the vouchers in Tally, live."""
    start, end = _page_dates(from_date, to_date, 92)
    if not frappe.has_permission("Company", "read", doc=company):
        frappe.throw("You have no access to this company.")
    docs = frappe.get_list(
        "Sales Invoice",
        filters={"company": company, "docstatus": ["in", [1, 2]], "posting_date": ["between", [str(start), str(end)]]},
        fields=["name", "customer", "customer_name", "posting_date", "posting_time", "docstatus", "is_return", "return_against",
                "base_rounded_total", "base_grand_total"],
        order_by="posting_date desc", limit_page_length=0,
    )
    try:
        tally_company = live_sync.resolve_open(live_sync.get_company(company), live_sync.list_open_companies())
        types = {live_sync.conf("tally_sales_voucher_type").casefold(), live_sync.conf("tally_credit_note_voucher_type").casefold()}
        everything = _vouchers(tally_company, start, end)
    except live_sync.TallyError as e:
        return {"ok": False, "error": str(e)}
    memories = _voucher_memories({d.name for d in docs})
    waiting = set(live_sync._cache().hkeys(live_sync._PENDING_KEY)) | set(live_sync._cache().hkeys(live_sync._CANCEL_KEY))

    by_id, by_name = {v["id"]: v for v in everything if v["id"]}, {}
    site = f"ERPNext-{frappe.local.site}-SINV-"
    credit_type = live_sync.conf("tally_credit_note_voucher_type").casefold()
    for v in everything:
        if v["type"].casefold() not in types:
            continue
        names = {v["number"].casefold()}
        if v["type"].casefold() != credit_type:
            names.add(v["reference"].casefold())
        if v["remote_id"].startswith(site):
            names.add(v["remote_id"][len(site):].casefold())
        for n in names - {""}:
            by_name.setdefault(n, []).append(v)

    rows, used, looked = [], set(), 0

    def add(level, status, note="", d=None, v=None, erp_amount=None, memory=None, erp_state=""):
        memory = memory or {}
        rows.append({
            "level": level, "status": status, "note": note,
            "name": d.name if d else "", "type": ("Credit Note" if d.is_return else "Sales Invoice") if d else (v["type"] if v else ""),
            "date": str(d.posting_date) if d else _iso_day(v["date"]),
            "time": str(d.posting_time or "") if d else "",  # a Tally voucher has a date only
            "party": (d.customer_name or d.customer) if d else v["party"],
            "erp_state": ("Cancelled" if d.docstatus == 2 else "Submitted") if d else erp_state, "erp_amount": erp_amount,
            "sent": memory.get("sent"), "sent_at": memory.get("sent_at") or "", "sent_by": memory.get("sent_by") or "",
            # no sent amount: "unknown" = it was sent, but the log with the amount is cleared already
            "sent_state": "sent" if memory.get("sent") is not None else "unknown" if memory or (v and v["remote_id"].startswith(site)) else "not_sent",
            "tally_state": ("Cancelled" if v["cancelled"] else "Active") if v else "", "tally_amount": v["amount"] if v and not v["cancelled"] else None,
            "tally_number": v["number"] if v else "", "voucher_id": v["id"] if v else "",
        })

    for d in docs:
        memory = memories.get(d.name)
        named = [v for v in by_name.get(d.name.casefold(), []) if (v["type"].casefold() == credit_type) == bool(d.is_return)]
        # The voucher is found by the invoice number. The Master ID helps only when Tally gave it another number.
        voucher = next((v for v in named if not v["cancelled"]), None) or (named[0] if named else None)
        if not voucher:
            voucher = by_id.get(str((memory or {}).get("voucher_id") or ""))
            if voucher and not (voucher["cancelled"] or (d.is_return and voucher["reference"].casefold() == (d.return_against or "-").casefold())):
                voucher = None  # this id belongs to another voucher now
        erp = abs(flt(d.base_rounded_total, 2) or flt(d.base_grand_total, 2))
        sent = (memory or {}).get("sent")
        for v in named:
            used.add(id(v))
        if voucher:
            used.add(id(voucher))
            live = [v for v in named if not v["cancelled"]]
            tally = voucher["amount"]
            same = lambda a, b: abs(a - b) < 0.005
            base = {"d": d, "v": voucher, "erp_amount": erp, "memory": memory}
            if len(live) > 1:
                add("problem", "Twice in Tally", f"{len(live)} active vouchers have this number.", **base)
            elif d.docstatus == 2:
                if voucher["cancelled"]:
                    add("ok", "Cancelled in both", **base)
                elif d.name in waiting:
                    add("info", "Waiting for Tally", "Will be cancelled by the 10-minute job.", **base)
                else:
                    add("problem", "Still active in Tally", "Cancelled in ERPNext only.", **base)
            elif voucher["cancelled"]:
                add("problem", "Cancelled only in Tally", "Still submitted in ERPNext.", **base)
            elif tally is None:
                add("info", "Amount not given", "Tally did not return the amount of this voucher.", **base)
            elif sent is not None and not same(tally, sent):
                add("problem", "Amount differs", f"Tally has {_more_or_less(tally - sent)} than was sent"
                    + (", the same as ERPNext." if same(tally, erp) else "."), **base)
            elif not same(tally, erp):
                if sent is None:
                    add("problem", "Amount differs", f"Tally has {_more_or_less(tally - erp)} than ERPNext.", **base)
                else:
                    add("info", "Changed before sending", f"Sent with {_more_or_less(sent - erp)} than ERPNext, from the Sync popup.", **base)
            else:
                add("ok", "Match", **base)
            continue
        base = {"d": d, "erp_amount": erp, "memory": memory}
        if d.name in waiting:
            add("info", "Waiting for Tally", "Sent by the 10-minute job when Tally is available.", **base)
        elif memory is None:
            if d.docstatus == 1:
                add("info", "Not synced", "It was not sent yet. Open it and press Sync.", **base)
        else:
            moved = None
            if memory.get("voucher_id") and looked < 20:  # was its date changed in Tally?
                looked += 1
                year = getdate(f"{start.year - 1}-01-01"), getdate(f"{end.year + 1}-12-31")
                moved = next((v for v in _vouchers(tally_company, *year, master_id=memory["voucher_id"])
                              if d.name.casefold() in (v["number"].casefold(), v["reference"].casefold())), None)
            if moved:
                add("problem", "Date differs", f"In Tally it is dated {getdate(_iso_day(moved['date'])).strftime('%d-%m-%Y')}.", v=moved, **base)
            elif d.docstatus == 2:
                add("ok", "Cancelled, not in Tally", "The voucher is not in Tally any more.", **base)
            else:
                add("problem", "Missing in Tally", "It was sent, but its voucher is not there now.", **base)

    mapped = _mapped_rows(company, start, end, everything)
    left = [v for v in everything if v["type"].casefold() in types and id(v) not in used]
    names = {n for v in left for n in (v["number"], v["reference"] if v["type"].casefold() != credit_type else "",
                                       v["remote_id"][len(site):] if v["remote_id"].startswith(site) else "") if n}
    exists, deleted = {}, set()
    if names:
        exists = {r.name.casefold(): r for r in frappe.get_all("Sales Invoice", filters={"name": ["in", list(names)]},
                                                             fields=["name", "docstatus", "posting_date", "company", "base_rounded_total", "base_grand_total"], limit_page_length=0)}
        deleted = {n.casefold() for n in frappe.get_all("Deleted Document", filters={"deleted_doctype": "Sales Invoice", "deleted_name": ["in", list(names)]},
                                                        pluck="deleted_name", limit_page_length=0)}
    sent_before = {n.casefold(): m for n, m in _voucher_memories(names).items()} if names else {}
    for v in left:
        own = [n.casefold() for n in (v["number"], v["reference"] if v["type"].casefold() != credit_type else "") if n]
        doc = next((exists[n] for n in own if n in exists), None)
        gone = next((n for n in own if n in deleted), None)
        memory = next((sent_before[n] for n in own if n in sent_before), None)
        if doc:
            why = ("it is a draft in ERPNext" if doc.docstatus == 0 else f"it belongs to {doc.company} in ERPNext" if doc.company != company
                   else f"in ERPNext it is dated {getdate(doc.posting_date).strftime('%d-%m-%Y')}")
            add("info" if v["cancelled"] else "problem", "Differs from ERPNext", f"{doc.name}: {why}.", v=v, memory=memory,
                erp_state={0: "Draft", 1: "Submitted"}.get(doc.docstatus, "Cancelled"),
                erp_amount=abs(flt(doc.base_rounded_total, 2) or flt(doc.base_grand_total, 2)) if doc.company == company else None)
        elif gone:
            add("ok" if v["cancelled"] else "problem", "Deleted in ERPNext, cancelled in Tally" if v["cancelled"] else "Deleted only in ERPNext",
                "" if v["cancelled"] else "Its voucher is still active in Tally.", v=v, memory=memory, erp_state="Deleted")
        else:
            add("info", "Only in Tally", "No Sales Invoice with this number: entered in Tally by hand?", v=v, memory=memory)

    order = {"problem": 0, "info": 1, "ok": 2}
    rows += mapped["rows"]
    rows.sort(key=lambda r: r["date"], reverse=True)
    rows.sort(key=lambda r: order[r["level"]])
    people = _full_names(r["sent_by"] for r in rows)
    for r in rows:
        r["sent_by"] = people.get(r["sent_by"], r["sent_by"])
    return {"ok": True, "tally_company": tally_company, "rows": rows, "types": mapped["types"], "totals": _totals(rows)}


def _totals(rows):
    """Value matching by document type: what ERPNext has, what Tally has, and the difference. Cancelled ones count as nothing on that side."""
    found = {}
    for r in rows:
        kind = r["type"] if r.get("mapped") else "Credit Note" if "credit" in r["type"].casefold() else "Sales Invoice"  # a voucher that only Tally has
        t = found.setdefault(kind, {"type": kind, "documents": 0, "match": 0, "problems": 0, "erp": 0.0, "tally": 0.0})
        t["documents"] += 1
        t["match"] += r["level"] == "ok"
        t["problems"] += r["level"] == "problem"
        t["erp"] += flt(r["erp_amount"]) if r["erp_state"] == "Submitted" else 0
        t["tally"] += flt(r["tally_amount"])
    return [{**t, "erp": flt(t["erp"], 2), "tally": flt(t["tally"], 2), "difference": flt(t["tally"] - t["erp"], 2)} for t in found.values()]


def _mapped_rows(company, start, end, everything):
    """The same comparison for the documents that go to Tally through a mapping: purchase invoices, payments and so on.
    Vouchers that only Tally has are not listed here: these types are often entered there by hand."""
    rows, types = [], []
    for doctype, mappings in engine.active_mappings().items():
        meta = frappe.get_meta(doctype)
        vouchers = [m for m in mappings if TARGETS[m["target"]]["kind"] == "voucher"]
        if not vouchers or not meta.is_submittable or not meta.has_field("company") or not frappe.has_permission(doctype, "read"):
            continue
        types.append(doctype)
        full = [frappe.get_cached_doc("SyncGenie Mapping", m["name"]) for m in vouchers]
        date = next((r.source for r in full[0].fields_map if r.target_field == "main.date" and meta.has_field(r.source or "")), None)
        if not date:
            continue
        have = [f for f in ("supplier_name", "customer_name", "party_name", "supplier", "customer", "party", "base_rounded_total", "base_grand_total", "base_paid_amount", "total_debit") if meta.has_field(f)]
        docs = frappe.get_list(doctype, filters={"company": company, "docstatus": ["in", [1, 2]], date: ["between", [str(start), str(end)]]}, fields=["name", "docstatus", date, *have], limit_page_length=0)
        logs, names = {}, [d.name for d in docs]
        for i in range(0, len(names), 200):
            for l in frappe.get_all("SyncGenie Log", filters={"reference_doctype": doctype, "reference_name": ["in", names[i:i + 200]], "company": company}, limit_page_length=0,
                                    fields=["name", "reference_name", "mapping", "status", "message", "voucher_id", "last_attempt", "owner", "edited"]):
                logs[l.reference_name] = l
        for d in docs:
            log = logs.get(d.name)
            mapping = next((m for m in full if (m.name == log.mapping if log else engine.matches(m, frappe.get_doc(doctype, d.name)))), None)
            if not mapping:
                continue  # its conditions leave this document out
            vtype = TARGETS[mapping.target]["vtype"].casefold()
            same_type = [v for v in everything if v["type"].casefold() == vtype]
            voucher = next((v for v in same_type if v["number"].casefold() == d.name.casefold() and not v["cancelled"]), None) \
                or next((v for v in same_type if log and log.voucher_id and v["id"] == str(log.voucher_id)), None) \
                or next((v for v in same_type if v["number"].casefold() == d.name.casefold()), None)
            amount = next((abs(flt(d.get(f), 2)) for f in ("base_rounded_total", "base_paid_amount", "total_debit") if flt(d.get(f))), None)
            if amount is None and flt(d.get("base_grand_total")):
                amount = float(int(abs(flt(d.base_grand_total)) + 0.5))  # it is sent as a full rupee
            changed = engine.edited_total(log.edited) if log and cint(mapping.edit_values) else None  # the figure typed in the popup
            sent, note = bool(log and log.status in ("Success", "Cancelled")), ""
            if d.docstatus == 2:
                if voucher and not voucher["cancelled"]:
                    level, status, note = "problem", "Still active in Tally", "Cancelled in ERPNext only."
                elif voucher or sent:
                    level, status = "ok", "Cancelled in both" if voucher else "Cancelled, not in Tally"
                else:
                    continue
            elif voucher and voucher["cancelled"]:
                level, status, note = "problem", "Cancelled only in Tally", "Still submitted in ERPNext."
            elif voucher and changed and amount is not None and voucher["amount"] is not None and abs(voucher["amount"] - changed) < 0.005 <= abs(changed - amount):
                level, status, note = "info", "Changed before sending", f"Sent with {_more_or_less(changed - amount)} than ERPNext, from the Sync popup."
            elif voucher:
                differs = amount is not None and voucher["amount"] is not None and abs(voucher["amount"] - amount) >= 0.005
                level, status = ("problem", "Amount differs") if differs else ("ok", "Match")
                note = f"Tally has {_more_or_less(voucher['amount'] - amount)} than ERPNext." if differs else ""
            elif sent:
                level, status, note = "problem", "Missing in Tally", "It was sent, but its voucher is not there now."
            elif log:
                level, status, note = "problem", "Check in Tally" if log.status in ("Check Tally", "Sending") else "Failed", (log.message or "")[:300]
            else:
                level, status, note = "info", "Not synced", "Open it and press Sync."
            rows.append({"level": level, "status": status, "note": note, "name": d.name, "type": doctype, "mapped": 1, "date": str(d.get(date)), "time": "",
                         "party": next((d.get(f) for f in have[:6] if d.get(f)), "") or "", "erp_state": "Cancelled" if d.docstatus == 2 else "Submitted", "erp_amount": amount,
                         "sent": (changed or amount) if sent else None, "sent_at": str(log.last_attempt or "")[:19] if sent else "", "sent_by": log.owner if sent else "", "sent_state": "sent" if sent else "not_sent",
                         "tally_state": ("Cancelled" if voucher["cancelled"] else "Active") if voucher else "", "tally_amount": voucher["amount"] if voucher and not voucher["cancelled"] else None,
                         "tally_number": voucher["number"] if voucher else "", "voucher_id": voucher["id"] if voucher else "", "log": log.name if log else ""})
    return {"rows": rows, "types": types}


def _more_or_less(difference):
    return f"{abs(difference):.2f} {'more' if difference > 0 else 'less'}"


def _full_names(users):
    users = {u for u in users if u}
    return {u.name: u.full_name or u.name for u in frappe.get_all(
        "User", filters={"name": ["in", list(users)]}, fields=["name", "full_name"], limit_page_length=0)} if users else {}


def _iso_day(text):
    return f"{text[:4]}-{text[4:6]}-{text[6:8]}" if re.fullmatch(r"\d{8}", text or "") else text or ""


def _my_companies():
    """None = every company; else only these (the user has restrictions on Company)."""
    mine = set(frappe.get_list("Company", pluck="name", limit_page_length=0))
    return None if mine >= set(frappe.get_all("Company", pluck="name", limit_page_length=0)) else mine


def _page_history(from_date, to_date, show="", search="", document_type=""):
    """What the sync did, newest first. types = how each document type is doing in the whole period;
    rows = the newest HISTORY_LIMIT, of one document type if given."""
    start, end = _page_dates(from_date, to_date, 366)
    mine, search = _my_companies(), (search or "").strip().casefold()
    light = frappe.get_all(ACTIVITY, filters={"time": ["between", [f"{start} 00:00:00", f"{end} 23:59:59.999999"]]},
                           fields=["name", "action", "document_type", "document", "party", "company", "tally_company", "user"],
                           order_by="time desc, creation desc", limit_page_length=0)
    if mine is not None:
        light = [r for r in light if r.company in mine or r.user == frappe.session.user]
    light = _of_plan(light)
    credit = {r.document for r in light if r.document_type == "Credit Note"}
    counts, types, seen, wanted = {}, {t: {"documents": 0, "failed": 0} for t in (*CORE_TYPES, *engine.active_mappings())}, {}, []
    for r in light:
        if r.document_type == "Sales Invoice" and r.document in credit:
            r.document_type = "Credit Note"
        key, kind = (r.document_type, r.document), types.setdefault(r.document_type, {"documents": 0, "failed": 0})
        if key not in seen:
            kind["documents"] += 1
        if not seen.get(key) and r.action != "note":  # its newest real activity
            kind["failed"] += r.action == "failed"
            seen[key] = True
        seen.setdefault(key, False)
        if document_type and r.document_type != document_type or search and search not in f"{r.document} {r.party} {r.tally_company} {r.document_type} {r.user}".casefold():
            continue
        counts[r.action] = counts.get(r.action, 0) + 1
        if not show or r.action == show:
            wanted.append(r.name)
    total, wanted, found = len(wanted), wanted[:HISTORY_LIMIT], {}
    for i in range(0, len(wanted), 200):
        for r in frappe.get_all(ACTIVITY, filters={"name": ["in", wanted[i:i + 200]]}, limit_page_length=0,
                                fields=["name", "time", "action", "document_type", "document", "party", "how", "user", "company", "tally_company", "amount", "voucher_id", "message"]):
            found[r.name] = r
    rows = _story([found[n] for n in wanted if n in found], credit)
    return {"counts": counts, "types": types, "rows": rows, "total": total, "kept_days": cint(settings.get().keep_history_days) or None}


def _story(rows, credit=()):
    people = _full_names(r.user for r in rows)
    return [{"action": r.action, "doctype": "Credit Note" if r.document_type == "Sales Invoice" and r.document in credit else r.document_type, "name": r.document,
             "company": r.tally_company or "", "how": r.how or "", "log": r.name, "time": str(r.time)[:19], "user": people.get(r.user, r.user or ""), "party": r.party or "",
             "amount": r.amount or None, "message": r.message or "", "voucher_id": r.voucher_id or "", "erp_company": r.company or ""} for r in rows]


STORY = ["name", "time", "action", "document_type", "document", "party", "how", "user", "company", "tally_company", "amount", "voucher_id", "message"]


def _page_document(document_type, name):
    """Everything that ever happened to one document, newest first."""
    mine = _my_companies()
    if document_type not in CORE_TYPES:
        settings.need("addons")
    kinds = ["Sales Invoice", "Credit Note"] if document_type in ("Sales Invoice", "Credit Note") else [document_type]
    rows = frappe.get_all(ACTIVITY, filters={"document": name, "document_type": ["in", kinds]}, fields=STORY, order_by="time desc, creation desc", limit_page_length=0)
    if mine is not None:
        rows = [r for r in rows if r.company in mine or r.user == frappe.session.user]
    task = next((r for r in _page_attention()["rows"] if r["name"] == name and r["doctype"] in kinds), None)
    return {"rows": _story(rows, {name} if document_type == "Credit Note" else ()), "task": task}


def _of_plan(rows):
    """Economy shows sales only. The older activity of other doctypes is kept, and is back with Premium."""
    return rows if settings.allows("addons") else [r for r in rows if r.document_type in CORE_TYPES]


def _page_search(text):
    """Documents the sync knows, by number or party. The newest 12."""
    text = " ".join((text or "").split())
    if len(text) < 2:
        return {"rows": []}
    mine, found, like = _my_companies(), {}, f"%{text.replace('%', '').replace('_', chr(92) + '_')}%"
    for field in ("document", "party"):
        for r in _of_plan(frappe.get_all(ACTIVITY, filters={field: ["like", like]}, fields=["document_type", "document", "party", "company", "action", "time", "user"], order_by="time desc", limit_page_length=200)):
            if (mine is None or r.company in mine or r.user == frappe.session.user) and (r.document_type, r.document) not in found:
                found[r.document_type, r.document] = {"doctype": r.document_type, "name": r.document, "party": r.party or "", "action": r.action, "time": str(r.time)[:19]}
    return {"rows": sorted(found.values(), key=lambda r: r["time"], reverse=True)[:12]}


NEEDS_A_PERSON = ("Missing in Tally", "Customer '", "Voucher type", "More than one open")


def _page_attention():
    """Everything that is not in Tally yet and should be: failed, waiting, and to be checked by a person."""
    store, rows, mine = live_sync._cache(), [], _my_companies()

    def add(state, doctype, name, message, time, why="", log="", **more):
        rows.append({"state": state, "doctype": doctype, "name": name, "message": message or "", "time": str(time)[:19], "action": why, "log": log, "party": "", "company": "", **more})

    edit = settings.addon("invoice_edit")
    unsure = {r.entry for r in store.rows(live_sync._UNSURE_KEY)}
    pending, cancels = store.rows(live_sync._PENDING_KEY), store.rows(live_sync._CANCEL_KEY)
    waiting = {r.entry for r in pending + cancels}
    failed = [r for r in store.rows(f"{live_sync._FAILED_KEY}::Sales Invoice") if r.entry not in waiting]
    reasons = {r.entry: r.value for r in store.rows(f"{live_sync._FAILED_KEY}::Sales Invoice")}
    names = list({r.entry for r in failed + pending + cancels})
    invoices = {}
    for i in range(0, len(names), 200):
        for d in frappe.get_all("Sales Invoice", filters={"name": ["in", names[i:i + 200]]}, fields=["name", "customer", "customer_name", "company", "is_return", "docstatus"], limit_page_length=0):
            invoices[d.name] = d

    def invoice(state, r, message, why):
        d = invoices.get(r.entry)
        if d and (mine is None or d.company in mine):
            add(state, "Credit Note" if d.is_return else "Sales Invoice", d.name, message, r.modified, why, party=d.customer_name or d.customer, company=d.company)

    for r in failed:
        if r.entry in invoices and invoices[r.entry].docstatus == 1:
            lost = r.entry in unsure
            invoice("check" if lost else "failed", r, "Tally did not answer, so it may already be there. Press Look in Tally." if lost else r.value, "look" if lost else "open" if edit else "retry")
    for r in pending:
        why = reasons.get(r.entry) or "Tally was not available."
        person = r.entry not in unsure and why.startswith(NEEDS_A_PERSON)  # it stays in the queue, but somebody has to solve this first
        lost = "Tally did not answer. It is looked for in Tally first, and sent again only if it is not there."
        invoice("failed" if person else "waiting", r, lost if r.entry in unsure else why, "now")
    for r in cancels:
        invoice("waiting", r, "Cancelled in ERPNext. Will be cancelled in Tally as soon as Tally is available.", "now")
    for doctype in ("Customer", "Supplier", "Item"):
        for topic, state in ((live_sync._FAILED_KEY, "failed"), (live_sync._BLOCKED_KEY, "blocked")):
            for r in store.rows(f"{topic}::{doctype}"):
                if frappe.db.exists(doctype, r.entry):
                    add("waiting" if r.value == PAUSED else state, doctype, r.entry, r.value, r.modified, "retry")
    for r in [] if not settings.allows("addons") else frappe.get_all("SyncGenie Log", filters={"status": ["in", ["Failed", "Check Tally", "Sending"]]}, limit_page_length=0,
                            fields=["name", "reference_doctype", "reference_name", "status", "message", "last_attempt", "company"]):
        if mine is None or r.company in mine:
            lost = r.status != "Failed"
            add("check" if lost else "failed", r.reference_doctype, r.reference_name, r.message, r.last_attempt, "force" if lost else "log", log=r.name, company=r.company)
    order = {"check": 0, "failed": 1, "blocked": 2, "waiting": 3}
    rows.sort(key=lambda r: r["time"], reverse=True)
    rows.sort(key=lambda r: order[r["state"]])
    return {"rows": rows}
