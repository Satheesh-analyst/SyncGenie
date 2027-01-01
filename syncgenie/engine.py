"""Sends any other ERPNext document to Tally, the way its SyncGenie Mapping says.
Customers, suppliers, items, sales invoices and credit notes are built in: events.py and tally/live_sync.py.

on_event (every save, submit and cancel)  ->  background job run()  ->  sync() for each linked company.
One SyncGenie Log per document and company holds the latest result, so a voucher is never created twice.

Every mapping sends on submit (or save). Add-ons, switched on for each mapping: change the values before sending (then nothing is sent
on submit, but from the Sync button), cancel in Tally, delete in Tally."""

import json
import math
import time

import frappe
from frappe.utils import add_days, cint, flt, getdate, now_datetime, strip_html, today

from syncgenie import activity, settings
from syncgenie.tally import live_sync as tally
from syncgenie.tally import supplier as suppliers
from syncgenie.tally.live_sync import TallyError
from syncgenie.targets import TARGETS, target_fields

ACTIVE = "tally_sync_active_mappings"
CORE = ("Customer", "Supplier", "Item", "Sales Invoice")
HEARTBEAT = "tally_sync_heartbeat"
ADDRESS = "@address"  # virtual link: the primary address of a Customer, Supplier, ...
# Worked-out values, offered next to the real fields when the DocType has what they need
VIRTUAL = {"@total": ("Final total (rounded)", "base_grand_total"), "@round_off": ("Round off to the final total", "base_grand_total"),
           "@tax": ("Tax amount (plus or minus)", "base_tax_amount"), "@party_amount": ("Party amount with deductions", "base_total_allocated_amount"),
           "@party_or_account": ("Party, or the account if there is no party", "party_type")}
STRIP = ("Account", "Warehouse", "Cost Center")  # their ERPNext names end with " - ABBR"
QUIET = ("in_install", "in_migrate", "in_patch", "in_uninstall", "in_setup_wizard")


# ================================================================ EVENTS

def active_mappings():
    """The mappings that are switched on, when the plan includes them."""
    found = _switched_on()
    return found if found and settings.allows("addons") else {}


def _switched_on():
    """{doctype: [{name, send_on, cancel_in_tally, ...}]} (cached). Asked on every save of every document, so the plan is not looked at here."""
    def load():
        found = {}
        for m in frappe.get_all("SyncGenie Mapping", filters={"enabled": 1}, fields=["name", "document_type", "send_on", "cancel_in_tally", "delete_in_tally", "edit_values", "target"]):
            found.setdefault(m["document_type"], []).append(dict(m))
        return found
    return frappe.cache.get_value(ACTIVE, load) or {}


def clear_cache():
    frappe.cache.delete_value(ACTIVE)


def on_event(doc, method=None):
    if any(frappe.flags.get(f) for f in QUIET):
        return
    try:
        mappings = _switched_on()
        if not mappings or not (doc.doctype in mappings or doc.doctype == "Address") or not settings.allows("addons"):
            return
        if method == "after_delete":
            return _on_delete(doc)
        if not settings.live():
            return
    except Exception:
        return  # app is being installed or removed: never block a save
    if doc.doctype == "Address" and method == "on_update":
        for link in doc.get("links") or []:
            for m in mappings.get(link.link_doctype, []):
                if m["send_on"] == "Save" and TARGETS[m["target"]]["kind"] == "master":
                    enqueue(m["name"], link.link_doctype, link.link_name)
    for m in mappings.get(doc.doctype, []):
        if method == "on_cancel":
            if TARGETS[m["target"]]["kind"] == "voucher":
                enqueue(m["name"], doc.doctype, doc.name, cancel=1)  # with the add-on off it only writes that the voucher stays
        elif method == "on_submit" and m["send_on"] == "Submit" and not cint(m["edit_values"]) or method == "on_update" and m["send_on"] == "Save" and cint(doc.docstatus) == 0:
            enqueue(m["name"], doc.doctype, doc.name)


def _on_delete(doc):
    """after_delete, inside the same database transaction: an error here undoes the delete in ERPNext, so nothing is committed here."""
    for r in frappe.get_all("SyncGenie Log", filters={"reference_doctype": doc.doctype, "reference_name": doc.name}, pluck="name"):
        log = frappe.get_doc("SyncGenie Log", r)
        if log.status == "Failed" and not log.voucher_id or not frappe.db.exists("SyncGenie Mapping", log.mapping):
            frappe.db.delete("SyncGenie Log", {"name": r})  # never reached Tally: nothing to remember
            continue
        mapping = frappe.get_doc("SyncGenie Mapping", log.mapping)
        if TARGETS[mapping.target]["kind"] != "voucher":
            continue
        if not cint(mapping.delete_in_tally) or not cint(mapping.enabled):
            if log.status != "Cancelled":
                _history("note", mapping, doc, log.company, log.tally_company, "Deleted in ERPNext only. Its voucher stays in Tally, because Delete in Tally is switched off.",
                         later=True, how="Deleted in ERPNext", voucher_id=log.voucher_id)
            continue
        _delete_in_tally(mapping, doc, log)
        frappe.db.delete("SyncGenie Log", {"name": r})  # the next document with this number can be sent


class NotDeleted(frappe.ValidationError):
    pass


def _delete_in_tally(mapping, doc, log):
    key = f"{doc.doctype}::{doc.name}::{log.company}"
    locked = _lock(key, 5)
    try:
        if not settings.live():
            raise TallyError("Live sync is paused. Switch it on in SyncGenie first.")
        if not locked:
            raise TallyError("It is being sent right now. Try again in a minute.")
        target = tally_company(log.company)
        found = find_voucher(mapping, doc, log, target)
        xml = text = None
        if found:
            xml, text = tally.act_on_voucher(target, found, "Delete", doc.name, getdate(_voucher_date(mapping, doc, log.company)))
        _history("deleted", mapping, doc, log.company, target, f"Voucher deleted in {target}." if found else f"Its voucher was not found in {target}: already deleted there?",
                 later=True, how="Deleted in ERPNext", voucher_id=log.voucher_id, details=tally._details("", xml, text).strip())
    except Exception as e:
        message = str(e) or type(e).__name__
        _history("failed", mapping, doc, log.company, log.tally_company, f"Not deleted: {message}", later=True, how="Deleted in ERPNext",
                 details=tally._details("", getattr(e, "xml", None), getattr(e, "response", None)).strip())
        frappe.throw(f"{frappe.utils.escape_html(message)}<br><br>{frappe.utils.escape_html(doc.name)} was <b>not</b> deleted in ERPNext. Try again when this is solved.",
                     NotDeleted, title="Tally did not delete it")
    finally:
        if locked:
            tally._unlock(key)


def on_rename(doc, method=None, old=None, new=None, merge=False):
    if any(frappe.flags.get(f) for f in QUIET) or merge or not old or not new:
        return
    if doc.doctype not in _switched_on():
        return
    for m in active_mappings().get(doc.doctype, []):
        if TARGETS[m["target"]]["kind"] == "master" and m["send_on"] == "Save" and settings.live():
            enqueue(m["name"], doc.doctype, new, old_name=old)


def enqueue(mapping, doctype, name, **kw):
    frappe.enqueue("syncgenie.engine.run", queue="short", enqueue_after_commit=True, mapping=mapping, doctype=doctype, name=name, auto=1, **kw)


# ================================================================ READING THE DOCUMENT

def _primary_address(doc):
    name = doc.get(f"{doc.doctype.lower()}_primary_address")
    if not name:
        found = frappe.get_all("Dynamic Link", filters={"link_doctype": doc.doctype, "link_name": doc.name, "parenttype": "Address"}, pluck="parent", limit=1)
        name = found[0] if found else None
    return frappe.get_cached_doc("Address", name) if name else None


class Reader:
    """Reads "customer_name", "customer.gstin", "items.item_code", "items.item_code.gst_hsn_code" or "@address.city"."""

    def __init__(self, doc, company, parties=None):
        self.doc, self.company, self.links, self.ledgers = doc, company, {}, None
        self.parties = parties or {}  # {("Customer" or "Supplier", ID): name of its ledger in this Tally company}

    def table_of(self, path):
        df = frappe.get_meta(self.doc.doctype).get_field(path.split(".")[0])
        return df.fieldname if df and df.fieldtype in ("Table", "Table MultiSelect") else None

    def value(self, path, row=None):
        parts, current = path.split("."), self.doc
        if row is not None and self.table_of(path):
            parts, current = parts[1:], row
        elif self.table_of(path):
            raise TallyError(f"'{path}' is a table field, so it can only be used for Tally lines.")
        for n, part in enumerate(parts):
            last = n == len(parts) - 1
            if part in VIRTUAL:
                return self.virtual(part, current)
            if part == ADDRESS:
                current, target = _primary_address(self.doc), "Address"
            else:
                df = frappe.get_meta(current.doctype).get_field(part)
                value = current.name if part == "name" else current.get(part)
                target = current.doctype if part == "name" else (df.options if df and df.fieldtype == "Link" else
                                                                 current.get(df.options) if df and df.fieldtype == "Dynamic Link" else None)
                if last:
                    return self.finish(value, target)
                current = frappe.get_cached_doc(target, value) if target and value else None
            if current is None:
                return None
        return None

    def finish(self, value, target):
        if value in (None, "") or not target:
            return value
        shown = value
        if target == "Account":
            shown = self.ledger(value)
        elif target in ("Customer", "Supplier"):
            shown = self.parties.get((target, value), value)
        elif target == "Item Group" and not frappe.db.get_value("Item Group", value, "parent_item_group"):
            return ""  # ERPNext's top group is Tally's Primary
        elif target in STRIP:
            abbr = frappe.get_cached_value("Company", self.company, "abbr") if self.company else None
            if abbr and str(value).endswith(f" - {abbr}"):
                shown = value[: -len(f" - {abbr}")]
        self.links[str(shown).strip().lower()] = (target, value)
        return shown

    def virtual(self, part, d):
        if part == "@party_or_account":
            return self.finish(d.get("party"), d.get("party_type")) if d.get("party") else self.finish(d.get("account"), "Account")
        if part == "@party_amount":
            rate = d.get("source_exchange_rate") if d.get("payment_type") == "Receive" else d.get("target_exchange_rate")
            return flt(flt(d.get("base_total_allocated_amount")) + flt(d.get("unallocated_amount")) * (flt(rate) or 1), 2)
        if part == "@tax":
            amount = 0 if d.get("category") == "Valuation" else flt(d.get("base_tax_amount"), 2)
            return -amount if d.get("add_deduct_tax") == "Deduct" else amount
        grand, rounded = flt(d.get("base_grand_total"), 2), flt(d.get("base_rounded_total"), 2)
        rounding = flt(d.get("base_rounding_adjustment"), 2)
        if not rounded:  # rounding is off on the document: Tally still gets a full rupee, 50 paise and above going up
            rounded = (int(round(abs(grand) * 100)) + 50) // 100 * (1 if grand >= 0 else -1)
            rounding = flt(rounded - grand, 2)
        return rounded if part == "@total" else rounding

    def ledger(self, account):
        if self.ledgers is None:
            self.ledgers = settings.ledger_map()
        return self.ledgers.get(account) or tally.ledger_for_account(account, self.company)


def _transform(value, how):
    if how == "Absolute":
        return abs(flt(value))
    if how == "Negative":
        return -flt(value)
    if how == "Uppercase":
        return str(value or "").upper()
    if how == "Plain text":
        return strip_html(str(value or "")).strip()
    return value


def read_values(mapping, doc, company, parties=None):
    """The Tally record's values for this document. Returns (values, reader)."""
    reader, fields, values = Reader(doc, company, parties), target_fields(mapping.target), {}
    rows_map = {r.target_field: r for r in mapping.fields_map if r.target_field in fields and (r.source or r.source_type == "Fixed")}

    def read(r, row=None):
        value = r.fixed_value if r.source_type == "Fixed" else reader.value(r.source, row)
        value = _transform(value, r.transform)
        return value.strip() if isinstance(value, str) else value

    missing = []
    for section in TARGETS[mapping.target]["sections"]:
        mapped = {f["key"]: rows_map.get(f"{section['key']}.{f['key']}") for f in section["fields"]}
        used = {k: r for k, r in mapped.items() if r}
        if section["table"]:
            tables = {t for t in (reader.table_of(r.source) for r in used.values() if r.source_type != "Fixed") if t}
            if len(tables) > 1:
                raise TallyError(f"'{section['label']}' uses fields from more than one table ({', '.join(sorted(tables))}). Use one.")
            if not used:
                continue
            if not tables:
                raise TallyError(f"'{section['label']}' needs fields from one of the document's tables.")
            lines = []
            for row in doc.get(tables.pop()) or []:
                line = {k: read(r, row) for k, r in used.items()}
                if any(f["kind"] == "number" and f["key"] == "amount" and flt(line.get("amount"), 2) == 0 for f in section["fields"]) and section["key"] in ("ledgers", "bills"):
                    continue
                missing += [f"{f['label']} (row {row.idx})" for f in section["fields"] if f["required"] and line.get(f["key"]) in (None, "")]
                lines.append(line)
            values[section["key"]] = lines
        else:
            line = {k: read(r) for k, r in used.items()}
            missing += [f["label"] for f in section["fields"] if f["required"] and line.get(f["key"]) in (None, "")]
            values.update({k: v for k, v in line.items() if v not in (None, "")})
    if missing:
        raise TallyError(f"Empty in {doc.doctype} {doc.name} but needed by Tally: {', '.join(dict.fromkeys(missing))}.")
    return values, reader


def value_form(mapping, doc, company):
    """For the popup "Change values": the voucher's figures, each number with a box. Returns negative totals (returns) as positive."""
    values, _reader = read_values(mapping, doc, company)
    sign, sections = _sign(values), []
    for s in TARGETS[mapping.target]["sections"]:
        rows = values.get(s["key"]) or [] if s["table"] else [values]
        fields = [f for f in s["fields"] if f["key"] != "rate" and any(r.get(f["key"]) not in (None, "") for r in rows)]
        if rows and fields:
            sections.append({"key": s["key"], "label": s["label"], "table": s["table"], "fields": [{"key": f["key"], "label": f["label"], "number": int(f["kind"] == "number")} for f in fields],
                             "rows": [{f["key"]: sign * flt(r.get(f["key"]), 3) if f["kind"] == "number" else str(r.get(f["key"]) or "") for f in fields} for r in rows]})
    return {"company": company, "sections": sections}


def _sign(values):
    return -1 if flt(values.get("total")) < 0 else 1


def change_values(mapping, values, edited):
    """Put the popup's numbers in. Only the numbers of fields that the mapping fills can change, and no line can be added or left out."""
    sign = _sign(values)
    for s in TARGETS[mapping.target]["sections"]:
        rows, new = values.get(s["key"]) or [] if s["table"] else [values], edited.get(s["key"]) or []
        if s["key"] in edited and len(rows) != len(new):
            raise TallyError("This document was changed after the popup was opened. Open it again.")
        numbers = {f["key"] for f in s["fields"] if f["kind"] == "number"}
        for row, change in zip(rows, new):
            for key, value in change.items():
                if key not in numbers or key not in row:
                    raise TallyError(f"The field {key} cannot be changed here.")
                value = float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else math.nan
                if not math.isfinite(value) or abs(value) > 1e12:
                    raise TallyError(f"The value of {key} is not a number.")
                row[key] = sign * value
            if "amount" in change and row.get("rate"):
                row["rate"] = None  # worked out again from the amount
    return values


def edited_total(edited):
    edited = json.loads(edited) if isinstance(edited, str) else edited or {}
    main = (edited.get("main") or [{}])[0]
    return abs(flt(main.get("total"), 2)) or abs(flt(sum(flt(r.get("debit")) for r in edited.get("lines") or []), 2)) or None


def matches(mapping, doc):
    """True when the document meets every condition of the mapping."""
    reader = Reader(doc, doc.get("company"))
    for c in json.loads(mapping.conditions or "[]"):
        have, op, want = reader.value(c["field"]), c.get("op") or "=", c.get("value")
        if op in ("set", "not set"):
            ok = (have not in (None, "", 0)) == (op == "set")
        elif op in (">", "<"):
            ok = flt(have) > flt(want) if op == ">" else flt(have) < flt(want)
        else:
            have = 0 if have is None and str(want) == "0" else have  # an empty tick box
            same = flt(have) == flt(want) if isinstance(have, (int, float)) else str(have or "").strip().lower() == str(want or "").strip().lower()
            ok = same == (op == "=")
        if not ok:
            return False
    return True


# ================================================================ COMPANIES

def companies_for(mapping, doc):
    """ERPNext companies whose Tally books this document goes to."""
    linked = settings.linked_companies()
    if mapping.company_mode == "All linked companies":
        return list(linked)
    if doc.get("company"):
        return [doc.company]
    found = []
    for table in ("accounts", "item_defaults"):  # Customer / Supplier, Item
        found += [r.company for r in doc.get(table) or [] if r.get("company")]
    if not found:
        found = [frappe.defaults.get_user_default("Company", user=doc.get("owner")) or frappe.defaults.get_global_default("company")]
    return [c for c in dict.fromkeys(found) if c]


def tally_company(company, open_now=None):
    linked = settings.linked_companies()
    if company not in linked:
        raise tally._company_error(f"ERPNext company '{company or '(none)'}' is not linked to a Tally company. Nothing was sent. Link it in SyncGenie > Link companies.")
    return tally.resolve_open(linked[company], open_now if open_now is not None else tally.list_open_companies())


# ================================================================ SENDING

def context(mapping, doc, action="Create"):
    s, spec = settings.get(), TARGETS[mapping.target]
    kind = f"{doc.doctype}-{mapping.target}"
    return {"action": action, "vtype": spec.get("vtype"), "remote_id": f"ERPNext-{frappe.local.site}-{kind}-{doc.name}",
            "doc_label": f"{doc.doctype} {doc.name}", "godown": s.godown or "", "round_off_ledger": s.round_off_ledger or "Round Off",
            "discount_ledger": s.discount_ledger or "Discount Allowed", "legacy": s.ledger_format == "Older"}


def run(mapping, doctype, name, cancel=0, force=0, old_name=None, auto=0, edited=None):
    """Background job (auto=1), and the Sync button. Returns [{company, status, message}]. Results are in the activity, never in a popup."""
    if not frappe.db.exists("SyncGenie Mapping", mapping) or not frappe.db.exists(doctype, name) or not settings.allows("addons"):
        return []
    m, doc = frappe.get_doc("SyncGenie Mapping", mapping), frappe.get_doc(doctype, name)
    if doc.get("disabled") or not cancel and not matches(m, doc):
        return []
    companies = companies_for(m, doc) or [None]
    if auto:  # a company that is not linked does not use Tally: that is no error
        companies = [c for c in companies if c in settings.linked_companies()]
    if cancel and not cint(m.cancel_in_tally):
        return [_stays(m, doc, company) for company in companies]
    return [sync(m, doc, company, cancel=cancel, force=force, old_name=old_name, edited=edited) for company in companies]


def _stays(mapping, doc, company):
    """Cancelled in ERPNext while the add-on Cancel is off."""
    for r in frappe.get_all("SyncGenie Log", filters={"reference_doctype": doc.doctype, "reference_name": doc.name, "mapping": mapping.name, "company": company}, fields=["name", "status", "voucher_id", "tally_company"]):
        if r.status == "Failed" and not r.voucher_id:
            frappe.delete_doc("SyncGenie Log", r.name, ignore_permissions=True, force=True)  # it never reached Tally, and will not
        elif r.status != "Cancelled":
            _history("note", mapping, doc, company, r.tally_company, "Cancelled in ERPNext only. Its voucher stays in Tally, because Cancel in Tally is switched off.",
                     how="Cancelled in ERPNext", voucher_id=r.voucher_id)
    return {"company": company, "status": "Skipped", "message": "Cancel in Tally is switched off for this doctype."}


def find_voucher(mapping, doc, log, target):
    """This document's voucher in Tally, or None. The Master ID alone is not trusted: type and number (or our own remote ID, or at
    least the date) have to match too, so that another voucher is never cancelled or deleted."""
    values = read_values(mapping, doc, log.company)[0]
    day, vtype = getdate(values["date"]), TARGETS[mapping.target]["vtype"].casefold()
    remote, number, known = context(mapping, doc)["remote_id"], str(values.get("number") or doc.name).casefold(), str(log.voucher_id or "")
    named = lambda v: v["type"].casefold() == vtype and (v["remote_id"] == remote or v["number"].casefold() == number)
    today_ = tally._day_vouchers(target, day, day)
    found = [v for v in today_ if (v["id"] == known and v["type"].casefold() == vtype if known else named(v))]
    if not found and known.isdigit():  # its date was changed in Tally
        other = tally._day_vouchers(target, getdate(f"{day.year - 1}-01-01"), getdate(f"{day.year + 1}-12-31"), master_id=known)
        found = [v for v in other if named(v)]
        if other and not found:
            raise TallyError(f"Voucher id {known} in '{target}' is not {doc.name} any more ({other[0]['type']} {other[0]['number']}). Nothing was changed. Correct it in Tally by hand.")
    if len(found) > 1:
        raise TallyError(f"'{target}' has {len(found)} vouchers for {doc.name}. Nothing was changed. Correct them in Tally by hand.")
    return found[0] if found else None


def get_log(mapping, doc, company):
    found = frappe.get_all("SyncGenie Log", filters={"reference_doctype": doc.doctype, "reference_name": doc.name, "mapping": mapping.name, "company": company}, pluck="name", limit=1)
    if found:
        return frappe.get_doc("SyncGenie Log", found[0])
    return frappe.get_doc({"doctype": "SyncGenie Log", "reference_doctype": doc.doctype, "reference_name": doc.name, "mapping": mapping.name,
                           "company": company, "status": "Queued", "attempts": 0}).insert(ignore_permissions=True, ignore_links=True)


def _save(log, **values):
    log.update(values)
    log.save(ignore_permissions=True)
    frappe.db.commit()


def _lock(key, seconds=30):
    for _ in range(seconds * 2):
        if tally._lock(key):
            return True
        time.sleep(0.5)
    return False


def sync(mapping, doc, company, cancel=0, force=0, old_name=None, chain=(), edited=None):
    """One document into one Tally company. edited: the popup's values; None = those of the last try, if there were any."""
    voucher = TARGETS[mapping.target]["kind"] == "voucher"
    key = f"{doc.doctype}::{doc.name}::{company}"
    if not _lock(key):
        return {"company": company, "status": "Failed", "message": "This document is being sent right now. Try again in a moment."}
    log, sending = None, False
    try:
        log = get_log(mapping, doc, company)
        frappe.db.commit()
        if voucher and not cancel:
            if cint(doc.docstatus) == 2:
                return {"company": company, "status": "Skipped", "message": "The document is cancelled."}
            if frappe.get_meta(doc.doctype).is_submittable and cint(doc.docstatus) != 1:
                return {"company": company, "status": "Skipped", "message": "Submit the document first."}
            if log.status in ("Check Tally", "Sending") and not force:
                return {"company": company, "status": "Check Tally", "message": log.message or "The last try may have reached Tally. Check there first."}
            if log.status == "Success" and not force and not cint(mapping.update_existing):
                return {"company": company, "status": "Skipped", "message": "Already in Tally."}
        if cancel and voucher and log.status in ("Queued", "Failed") and not log.voucher_id:
            frappe.delete_doc("SyncGenie Log", log.name, ignore_permissions=True, force=True)  # nothing to send any more
            frappe.db.commit()
            return {"company": company, "status": "Skipped", "message": "It was never sent to Tally."}
        if cancel and log.status == "Cancelled":
            return {"company": company, "status": "Skipped", "message": "It is cancelled in Tally already."}
        if voucher and edited is not None:
            log.edited = json.dumps(edited) if edited else ""
        changed = json.loads(log.edited or "{}") if voucher and cint(mapping.edit_values) else {}

        _save(log, attempts=cint(log.attempts) + 1, last_attempt=now_datetime(), can_retry=0)
        target = tally_company(company)
        log.tally_company = target
        if voucher and cancel:
            found, request, response = find_voucher(mapping, doc, log, target), None, None
            if found and not found["cancelled"]:
                request, response = tally.act_on_voucher(target, found, "Cancel", doc.name, getdate(_voucher_date(mapping, doc, company)))
            done = f"Voucher cancelled in {target}." if found else f"Its voucher was not found in {target}, so there was nothing to cancel."
            _history("cancelled" if found else "note", mapping, doc, company, target, done, how="Cancelled in ERPNext", voucher_id=found["id"] if found else log.voucher_id,
                     details=tally._details("", request, response).strip())
            _save(log, status="Cancelled", action="Cancel", message=done, voucher_id=found["id"] if found else log.voucher_id, request=request or log.request, response=response or log.response)
        elif voucher:
            action = "Alter" if log.status == "Success" and not force else "Create"
            xml, needed, reader = render(mapping, doc, company, action, edited=changed)
            parties = make_ready(needed, reader, mapping, company, target, chain)
            if parties:
                xml = render(mapping, doc, company, action, parties, changed)[0]
            _save(log, status="Sending", action=action, message="Sent, waiting for Tally's reply.")
            sending = True
            request = tally.import_envelope(target, "Vouchers", xml)
            log.request = request
            response = tally.post(request)
            sending = False
            result = tally.parse_import_response(response)
            if not result["ok"]:
                raise TallyError(result["error"], request, response)
            done = {"Create": "Voucher created", "Alter": "Voucher updated"}[action]
            total = edited_total(changed)
            _history({"Create": "created", "Alter": "altered"}[action], mapping, doc, company, target, f"{done} in {target}{', with the values changed in the popup' if changed else ''}.",
                     **({"amount": total} if total else {}), **({"how": "Sync button"} if cint(mapping.edit_values) else {}), voucher_id=str(result.get("lastvchid") or "") or log.voucher_id, details=tally._details("", request, response).strip())
            _save(log, status="Success", message=f"{done} in {target}.", voucher_id=str(result.get("lastvchid") or "") or log.voucher_id, response=response)
        else:
            if cancel:
                return {"company": company, "status": "Skipped", "message": "Masters are not cancelled in Tally."}
            done, request, response = push_master(mapping, doc, company, target, chain, old_name)
            if request:
                _history("altered" if done == "Updated" else "created", mapping, doc, company, target, f"{done} in {target}.", details=tally._details("", request, response).strip())
            _save(log, status="Success", action=done, message=f"{done} in {target}.", request=request or log.request, response=response or log.response)
        return {"company": company, "status": log.status, "message": log.message, "voucher_id": log.voucher_id}
    except Exception as e:
        known = isinstance(e, TallyError)
        unsure = sending and (getattr(e, "maybe_sent", False) or not known)  # Tally may have saved the voucher before the reply was lost
        message = str(e) or type(e).__name__
        if unsure:
            message += " The voucher may already be in Tally. Check there before sending it again."
        if not known:
            frappe.db.rollback()
            frappe.log_error(title=f"SyncGenie: {doc.doctype} {doc.name}"[:140], message=frappe.get_traceback())
        if log:
            log.reload() if not known else None
            if message[:1000] != (log.message or ""):  # a retry with the same error is not news
                _history("failed", mapping, doc, company, log.tally_company, message, details=tally._details("", getattr(e, "xml", None), getattr(e, "response", None)).strip())
            _save(log, status="Check Tally" if unsure else "Failed", message=message[:1000], can_retry=0 if unsure else 1,
                  request=getattr(e, "xml", None) or log.request, response=getattr(e, "response", None) or "")
        return {"company": company, "status": "Check Tally" if unsure else "Failed", "message": message, "fatal": getattr(e, "fatal", False)}
    finally:
        tally._unlock(key)


def _voucher_date(mapping, doc, company):
    return read_values(mapping, doc, company)[0]["date"]


def _history(action, mapping, doc, company, target, message, **more):
    party = next((doc.get(f) for f in ("customer_name", "supplier_name", "party_name", "customer", "supplier", "party") if doc.get(f)), None)
    amount = next((flt(doc.get(f), 2) for f in ("base_rounded_total", "base_grand_total", "base_paid_amount", "total_debit", "total_amount") if flt(doc.get(f))), None)
    entry = {"amount": abs(amount) if amount and action == "created" and TARGETS[mapping.target]["kind"] == "voucher" else None,
             "how": frappe.flags.get("tally_button") or {"Save": "Saved in ERPNext", "Submit": "Submitted in ERPNext"}.get(mapping.send_on, "Sync button"), **more}
    activity.add(action=action, document_type=doc.doctype, document=doc.name, party=party, company=company, tally_company=target, message=message[:2000], **entry)


def render(mapping, doc, company, action="Create", parties=None, edited=None):
    values, reader = read_values(mapping, doc, company, parties)
    if edited:
        values = change_values(mapping, values, edited)
    spec = TARGETS[mapping.target]
    xml, needed = spec["build"](spec, values, context(mapping, doc, action))
    if spec["kind"] == "voucher":
        needed = {**needed, "VoucherType": {spec["vtype"]}}
    return xml, needed, reader


def push_master(mapping, doc, company, target, chain=(), old_name=None):
    spec = TARGETS[mapping.target]
    values, reader = read_values(mapping, doc, company)
    name, have = str(values["name"]), tally.fetch_names(spec["type"], target)
    if old_name and old_name.lower() in have and name.lower() not in have:
        body = f'<{spec["root"]} NAME="{tally.esc(old_name)}" ACTION="Alter"><NAME.LIST TYPE="String"><NAME>{tally.esc(name)}</NAME></NAME.LIST></{spec["root"]}>'
        result, xml, text = tally.import_masters(body, target)
        if not result["ok"]:
            raise TallyError(f"Renaming '{old_name}' failed: {result['error']}", xml, text)
        have.add(name.lower())
    exists = name.lower() in have
    if exists and (chain or not cint(mapping.update_existing)):
        return "Already there", None, None
    body, needed = spec["build"](spec, values, context(mapping, doc, "Alter" if exists else "Create"))
    make_ready(needed, reader, mapping, company, target, chain + ((doc.doctype, doc.name),))
    result, xml, text = tally.import_masters(body, target)
    if not result["ok"]:
        raise TallyError(result["error"], xml, text)
    if name.lower() not in tally.fetch_names(spec["type"], target):
        raise TallyError(f"Tally replied OK but '{name}' is not in '{target}'.", xml, text)
    return "Updated" if exists else "Created", xml, text


LABEL = {"Ledger": "ledger", "StockItem": "stock item", "Unit": "unit", "StockGroup": "stock group", "Godown": "godown", "VoucherType": "voucher type",
         "Group": "group", "CostCentre": "cost centre"}


def make_ready(needed, reader, mapping, company, target, chain):
    """Everything the record points to must exist in Tally. Creates what it can, then names what is missing.
    Returns {(doctype, ID): ledger name} for the customers and suppliers whose ledger has another name than their ID."""
    missing, parties, whys = [], {}, []
    for tally_type, names in needed.items():
        ids = {str(n): reader.links[str(n).lower()] for n in names if n and reader.links.get(str(n).lower(), ("",))[0] in ("Customer", "Supplier")} if tally_type == "Ledger" else {}
        have = tally.fetch_ledgers(target) if ids else tally.fetch_names(tally_type, target)
        for name, (kind, party) in sorted(ids.items()):
            look = lambda: tally.customer_ledger(party, have) if kind == "Customer" else suppliers.find_ledger(frappe.get_doc("Supplier", party), have)[0]
            ledger = look()
            if not ledger and cint(mapping.create_missing):
                doc = frappe.get_doc(kind, party)
                if kind == "Customer":
                    tally.upsert_customer_ledger(doc, target)
                elif not tally.enabled("suppliers"):
                    whys.append(f"Supplier '{party}' is not in Tally: switch on Suppliers under Doctypes in SyncGenie, or create this ledger in Tally.")
                elif suppliers.not_approved(doc):
                    whys.append(suppliers.not_approved(doc))
                else:
                    suppliers.upsert(doc, target)
                have = tally.fetch_ledgers(target)
                ledger = look()
            if not ledger:
                missing.append(f"ledger '{name}'")
            elif ledger != party:
                parties[kind, party] = ledger
        for name in sorted(str(n) for n in names if n and str(n) not in ids and str(n).lower() not in have):
            if cint(mapping.create_missing) and _create_missing(tally_type, name, reader, company, target, chain):
                continue
            missing.append(f"{LABEL.get(tally_type, tally_type)} '{name}'")
    if missing:
        todo = "Create it in Tally, or change the name in SyncGenie."
        accounts = [reader.links[str(n).lower()][1] for n in needed.get("Ledger", ()) if n and reader.links.get(str(n).lower(), ("",))[0] == "Account" and f"ledger '{n}'" in missing]
        if accounts:
            todo = f"Open Ledgers in SyncGenie and choose the Tally ledger for the ERPNext account '{accounts[0]}', or create it in Tally."
            if any(frappe.get_cached_value("Account", a, "account_type") == "Stock Received But Not Billed" for a in accounts):
                todo += " ERPNext books bought stock items on this account; in Tally it is usually your purchase ledger."
        todo = whys[0] if whys else todo
        raise TallyError(f"Missing in Tally company '{target}': {', '.join(missing)}. {todo}")
    return parties


def _create_missing(tally_type, name, reader, company, target, chain):
    doctype, docname = reader.links.get(name.lower(), (None, None))
    if (tally_type, doctype) == ("StockItem", "Item"):  # built in: the same record as on save
        tally.create_item(frappe.get_doc(doctype, docname), target)
        return docname.lower() == name.lower()
    if doctype and (doctype, docname) not in chain and len(chain) < 5:
        for m in active_mappings().get(doctype, []):
            if TARGETS[m["target"]].get("type") == tally_type:
                linked_map, linked_doc = frappe.get_doc("SyncGenie Mapping", m["name"]), frappe.get_doc(doctype, docname)
                if matches(linked_map, linked_doc):
                    result = sync(linked_map, linked_doc, company, chain=chain + ((reader.doc.doctype, reader.doc.name),))
                    if result["status"] != "Success":
                        raise TallyError(f"{doctype} '{docname}' could not be created in Tally: {result['message']}")
                    return True
    if tally_type == "Unit":
        body = [tally._unit_xml(name)]
    elif tally_type == "StockGroup":
        body = []
        if doctype == "Item Group":
            tally._stock_group_for(docname, tally.fetch_names("StockGroup", target), body, [])
        body = body or [f'<STOCKGROUP NAME="{tally.esc(name)}" ACTION="Create"><NAME.LIST TYPE="String"><NAME>{tally.esc(name)}</NAME></NAME.LIST><PARENT></PARENT></STOCKGROUP>']
    else:
        return False
    result, xml, text = tally.import_masters("".join(body), target)
    if not result["ok"]:
        raise TallyError(f"Creating {LABEL[tally_type]} '{name}' failed: {result['error']}", xml, text)
    return True


# ================================================================ SCHEDULED

def retry_failed():
    """Every 10 minutes: send failed documents again, oldest first. Stops while Tally is not reachable."""
    s = settings.get()
    tally._cache().hset(HEARTBEAT, "retry", str(now_datetime())[:19])  # shown on the System check page
    if not settings.connected() or not settings.live():
        return
    frappe.flags.tally_retry = 1
    try:
        _retry(s)
    finally:
        frappe.flags.tally_retry = 0


def _retry(s):
    if tally.enabled("invoices"):  # always: the user was told that these go by themselves
        tally.check_lost_replies()
        tally.retry_cancels()
    for doctype, feature in (("Customer", "customers"), ("Supplier", "suppliers"), ("Item", "items")):
        for name in tally.failed_names(doctype) if tally.enabled(feature) and cint(s.auto_retry) else []:
            if not frappe.db.exists(doctype, name):
                tally.set_status(doctype, name, "Synced")  # deleted in ERPNext
            elif tally._run(doctype, name, retry=True).get("fatal"):
                return  # Tally is not reachable: next round
    if tally.enabled("invoices"):
        tally.retry_pending_invoices()  # after the customers they may be waiting for
    if not cint(s.auto_retry) or not settings.allows("addons"):
        return
    rows = frappe.get_all("SyncGenie Log", filters={"status": "Failed", "can_retry": 1, "attempts": ["<", cint(s.max_attempts) or 50]},
                          fields=["name", "mapping", "reference_doctype", "reference_name", "company"], order_by="last_attempt asc", limit=100)
    for r in rows:
        if not frappe.db.exists("SyncGenie Mapping", {"name": r["mapping"], "enabled": 1}) or not frappe.db.exists(r["reference_doctype"], r["reference_name"]):
            frappe.db.set_value("SyncGenie Log", r["name"], "can_retry", 0)
            continue
        result = again(r["mapping"], frappe.get_doc(r["reference_doctype"], r["reference_name"]), r["company"])
        if result.get("fatal"):
            break


def again(mapping, doc, company, force=0):
    """The same step once more: a cancelled document is cancelled in Tally, any other one is sent."""
    m = frappe.get_doc("SyncGenie Mapping", mapping)
    if cint(doc.docstatus) == 2 and TARGETS[m.target]["kind"] == "voucher":
        return sync(m, doc, company, cancel=1) if cint(m.cancel_in_tally) else _stays(m, doc, company)
    return sync(m, doc, company, force=force)


def clear_old_logs():
    """Keep the result for good (it stops duplicates) but drop the bulky request and reply."""
    activity.clear_old(cint(settings.get().keep_history_days))
    days = cint(settings.get().keep_logs_days)
    if days:
        frappe.db.set_value("SyncGenie Log", {"status": "Success", "last_attempt": ["<", add_days(today(), -days)], "request": ["!=", ""]},
                            {"request": "", "response": ""}, update_modified=False)
        frappe.db.set_value(activity.DOCTYPE, {"time": ["<", add_days(today(), -days)], "details": ["!=", ""]}, {"details": ""}, update_modified=False)
