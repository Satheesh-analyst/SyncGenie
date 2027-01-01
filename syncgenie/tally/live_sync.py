"""Connection to TallyPrime, and the sync of the core documents:

    Customer (with addresses, contacts, bank accounts)  ->  Ledger under Sundry Debtors, on save
    Supplier (the same details)                         ->  Ledger under Sundry Creditors, on save: supplier.py
    Item                                                ->  Stock Item with its unit and stock group, when it is new
    Sales Invoice, Credit Note                          ->  Voucher, on submit, with ERPNext's own figures
  Add-ons, each with its own switch:
    Change values                                       ->  not on submit, but from the Sync button's popup
    Cancel, Delete                                      ->  cancelled / deleted in Tally too

events.py calls handle(doc). Settings come from the SyncGenie Settings screen (conf), what must never be
forgotten is kept by memory.py, and the history is written by activity.py. engine.py uses this file's connection
to Tally for every other document type."""

import datetime
import functools
import html
import json
import re
import threading
import time
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

import frappe
import requests
from frappe.utils import cint, escape_html, flt, getdate, now_datetime


# ================================================================ SETTINGS + TALLY CONNECTION

DEFAULTS = {
    "tally_round_off_ledger": "Round Off",
    "tally_godown": "Main Location",
    "tally_sales_voucher_type": "Sales",
    "tally_credit_note_voucher_type": "Credit Note",
    "tally_customer_group": "Sundry Debtors",
    "tally_ledger_format": "new",
    "tally_timeout": 30,
    "tally_sync_customers": 1,
    "tally_sync_suppliers": 1,
    "tally_supplier_group": "Sundry Creditors",
    "tally_sync_items": 1,
    "tally_sync_invoices": 1,
    # ERPNext company -> Tally company, matched on the start of the name, so "ABC TRADERS" finds
    # "ABC TRADERS PVT LTD - FY 2026-27" and next year's company too. Set in SyncGenie > Link companies.
    "tally_company_match": {},
    # Add-ons of sales invoices and credit notes. edit = 1: not sent on submit, but from the popup of the Sync button
    "tally_invoice_cancel": 0,
    "tally_invoice_delete": 0,
    "tally_invoice_edit": 0,
    "tally_rename_items": 1,
    # The popup of a credit note starts with the figures its sales invoice holds in Tally
    "tally_return_values": 1,
    # Which Tally companies get a customer: "lead" = the company of the customer's Lead, "deal" = of its CRM Deal, "all" = every linked company
    "tally_customer_rule": "lead",
}


class TallyError(Exception):
    """A problem worth showing to the user. fatal=True means Tally itself is unusable
    right now (unreachable, company not open), so retry loops should stop early."""

    def __init__(self, message, xml=None, response=None, fatal=False):
        super().__init__(message)
        self.xml = xml
        self.response = response
        self.fatal = fatal


def app_setting(key):
    try:
        from syncgenie.settings import legacy
        return legacy(key)
    except ImportError:
        return None


def conf(key):
    value = app_setting(key)  # the SyncGenie app's screen, then site_config, then DEFAULTS
    if value is None:
        value = frappe.conf.get(key)
    return DEFAULTS.get(key) if value is None else value


def get_url():
    url = conf("tally_url")
    if not url:
        raise TallyError(
            "The Tally address is not set. Set it in SyncGenie > Setup > Connection.",
            fatal=True,
        )
    return url.rstrip("/")


def enabled(feature):
    """feature: customers / suppliers / items / invoices. Also off when no way to Tally is set up."""
    return bool(conf("tally_connected")) and bool(int(conf(f"tally_sync_{feature}") or 0))


def _company_map():
    mapping = conf("tally_companies") or {}
    if isinstance(mapping, str):
        mapping = json.loads(mapping)
    return mapping


def _match_map():
    mapping = conf("tally_company_match") or {}
    return json.loads(mapping) if isinstance(mapping, str) else mapping


def _name_matches(full, base):
    """full is base, or base followed by other text. 'ABC Traderss' does not match 'ABC Traders'."""
    full, base = (" ".join((n or "").split()).casefold() for n in (full, base))
    return bool(base) and full.startswith(base) and not full[len(base):len(base) + 1].isalnum()


def _company_error(message):
    error = TallyError(message)
    error.company_error = True  # shown to the user as a pop-up
    return error


def _waits(error, person=False):
    """This invoice can go later without a new Sync: it stays in the queue. person = somebody has to do something in Tally."""
    error.waits, error.person = True, person
    return error


def match_target(erp_company):
    """The configured Tally name for an ERPNext company; refuses companies that are not configured."""
    if conf("tally_company_exact"):  # full ERPNext names, from the settings screen: "ABC Traders" is not "ABC Traders Exports"
        found = [key for key in _match_map() if key == erp_company]
    else:
        found = [key for key in _match_map() if _name_matches(erp_company, key)]
    if not found:
        raise _company_error(
            f"ERPNext company '{erp_company or '(none)'}' is not linked to a Tally company. Nothing was created in Tally. "
            f"Linked companies: {', '.join(_match_map())}."
        )
    return _match_map()[max(found, key=len)]


def resolve_open(target, open_companies):
    """The real name of the open Tally company for a target; raises if it is not open."""
    if not _match_map():
        if target.lower() not in {c.strip().lower() for c in open_companies}:
            raise TallyError(f"company '{target}' is not open in Tally", fatal=True)
        return target
    matches = [c.strip() for c in open_companies if _name_matches(c, target)]
    if not matches:
        raise _waits(_company_error(
            f"Company '{target}' is not up in Tally. Nothing was created. Open it in Tally and try again. "
            f"Open now: {', '.join(open_companies) or 'none'}."
        ))
    exact = [c for c in matches if " ".join(c.split()).casefold() == " ".join(target.split()).casefold()]
    if len(exact) == 1:
        return exact[0]  # "Testing Company" wins over "Testing Company Old"
    if len(matches) > 1:
        raise _waits(_company_error(
            f"More than one open Tally company matches '{target}': {', '.join(matches)}. Nothing was created. "
            "Close the ones you do not want in Tally and try again."
        ), person=True)
    return matches[0]


def get_company(erp_company=None):
    """Tally company for an ERPNext company: tally_company_match, else tally_companies, else tally_company."""
    if _match_map():
        return resolve_open(match_target(erp_company), list_open_companies())
    mapping = _company_map()
    if isinstance(mapping, dict) and erp_company and mapping.get(erp_company):
        return mapping[erp_company]
    single = conf("tally_company")
    if single:
        return single
    if mapping:
        raise TallyError(f"ERPNext company '{erp_company}' is not mapped in tally_companies.")
    raise TallyError(
        "No Tally company is linked. Link one on the Link companies page of SyncGenie.",
        fatal=True,
    )


def matched_companies(erp_companies):
    """Tally companies for these ERPNext companies. Only companies listed in
    tally_companies are matched; anything else is ignored. With no tally_companies,
    the single tally_company is used. With tally_company_match, each one must be configured."""
    if _match_map():
        return list(dict.fromkeys(match_target(c) for c in erp_companies))
    mapping = _company_map()
    if isinstance(mapping, dict) and mapping:
        return list(dict.fromkeys(mapping[c] for c in erp_companies if c and mapping.get(c)))
    single = conf("tally_company")
    return [single] if single else []


def tally_companies():
    """Every Tally company that shared masters (customers, items) go to."""
    mapping = _company_map()
    if isinstance(mapping, dict) and mapping:
        return list(dict.fromkeys(mapping.values()))
    if isinstance(mapping, list) and mapping:
        return list(dict.fromkeys(mapping))
    return [get_company()]


def ledger_map():
    mapping = conf("tally_ledger_map") or {}
    if isinstance(mapping, str):
        mapping = json.loads(mapping)
    return mapping


def ledger_for_account(account, erp_company):
    """ERPNext account -> Tally ledger name: tally_ledger_map first, else drop the ' - ABBR' suffix."""
    if not account:
        return account
    mapping = ledger_map()
    if account in mapping:
        return mapping[account]
    abbr = frappe.get_cached_value("Company", erp_company, "abbr")
    suffix = f" - {abbr}" if abbr else None
    if suffix and account.endswith(suffix):
        return account[: -len(suffix)]
    return account


def esc(value):
    return escape(str(value if value is not None else ""), {'"': "&quot;"})


def fmt_amount(value):
    return f"{flt(value, 2):.2f}"


def fmt_number(value):
    text = f"{flt(value, 6):.6f}".rstrip("0").rstrip(".")
    return text or "0"


def import_envelope(company, report, body):
    return (
        "<ENVELOPE><HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER>"
        "<BODY><IMPORTDATA><REQUESTDESC>"
        f"<REPORTNAME>{report}</REPORTNAME>"
        f"<STATICVARIABLES><SVCURRENTCOMPANY>{esc(company)}</SVCURRENTCOMPANY></STATICVARIABLES>"
        "</REQUESTDESC><REQUESTDATA>"
        f'<TALLYMESSAGE xmlns:UDF="TallyUDF">{body}</TALLYMESSAGE>'
        "</REQUESTDATA></IMPORTDATA></BODY></ENVELOPE>"
    )


def _clean(text):
    """Tally sometimes returns control characters that are not valid XML."""
    text = re.sub(
        r"&#(\d+);",
        lambda m: "" if int(m.group(1)) < 32 and int(m.group(1)) not in (9, 10, 13) else m.group(0),
        text,
    )
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)


def post(xml):
    """The only way to Tally: through the connector and its key, or straight to the address."""
    if cint(conf("tally_by_key")):
        from syncgenie.connector import send

        return send(xml, getattr(_turn, "timeout", None) or int(conf("tally_timeout")))
    url = get_url()
    try:
        response = requests.post(
            url,
            data=xml.encode("utf-8"),
            headers={"Content-Type": "text/xml; charset=utf-8"},
            timeout=getattr(_turn, "timeout", None) or int(conf("tally_timeout")),
        )
    except requests.exceptions.Timeout as e:
        error = TallyError(
            f"Tally at {url} did not answer in time. Is Tally busy, or is the PC or network down?", fatal=True
        )
        error.maybe_sent = not isinstance(e, requests.exceptions.ConnectTimeout)  # it may have reached Tally before the timeout
        raise error
    except requests.exceptions.ConnectionError as e:
        error = TallyError(
            f"Cannot reach Tally at {url}. Check: the Tally PC is on, the network or VPN is connected, and Tally is open with server on port 9000.",
            fatal=True,
        )
        # no connection at all = nothing was sent; a connection that broke later = Tally may have the document
        error.maybe_sent = not re.search("NewConnectionError|Failed to (establish|resolve)|NameResolutionError", str(e))
        raise error
    return response.content.decode("utf-8", errors="replace")


def parse_import_response(text):
    def num(tag):
        match = re.search(rf"<{tag}>\s*(-?\d+)\s*</{tag}>", text)
        return int(match.group(1)) if match else 0

    result = {
        key.lower(): num(key)
        for key in ("CREATED", "ALTERED", "DELETED", "CANCELLED", "IGNORED", "ERRORS", "EXCEPTIONS", "LASTVCHID")
    }
    line_errors = [html.unescape(e.strip()) for e in re.findall(r"<LINEERROR>(.*?)</LINEERROR>", text, re.S)]
    result["line_errors"] = line_errors
    changed = result["created"] + result["altered"] + result["cancelled"] + result["deleted"]
    result["ok"] = not line_errors and result["errors"] == 0 and result["exceptions"] == 0 and changed > 0

    if not result["ok"]:
        if line_errors:
            result["error"] = "; ".join(line_errors)
        elif result["exceptions"]:
            result["error"] = (
                "Tally rejected it with an exception but gave no reason. Common causes: the date is outside "
                "the company's books, the voucher number already exists, or GST details Tally expects are missing."
            )
        elif result["errors"]:
            result["error"] = "Tally reported an error but gave no reason."
        else:
            result["error"] = "Tally did not create anything. Response: " + text[:300]
    return result


def import_masters(body, company):
    xml = import_envelope(company, "All Masters", body)
    text = post(xml)
    return parse_import_response(text), xml, text


def _only_ignored(result):
    return result["ignored"] > 0 and not (result["errors"] or result["exceptions"] or result["line_errors"])


def alter_ledger(body, company, ledger):
    """Update a ledger that is in Tally. When Tally's own import setting is "Ignore duplicates", it skips every update
    without an error. Then the update is sent once more with "Modify with new data", for this request only, and only for a
    ledger without an opening balance: Tally does not document what that setting does to one."""
    result, xml, text = import_masters(body, company)
    if result["ok"] or not _only_ignored(result):
        return result, xml, text
    setting = ('In Tally: Alt+O (Import) > Masters, "Behaviour of import if master already exists" must not be "Ignore duplicates".')
    if _has_opening_balance(ledger, company):
        result["error"] = (f"Tally ignored the update of ledger '{ledger}'. The ledger is there, but without the new details. It has an "
                           f"opening balance, so the update was not forced. {setting}")
        return result, xml, text
    xml = import_envelope(company, "All Masters", body).replace(
        "</SVCURRENTCOMPANY>", "</SVCURRENTCOMPANY><IMPORTDUPS>@@DUPMODIFY</IMPORTDUPS>", 1)
    text = post(xml)
    result = parse_import_response(text)
    if not result["ok"] and _only_ignored(result):
        result["error"] = f"Tally ignored the update of ledger '{ledger}'. The ledger is there, but without the new details. {setting}"
    return result, xml, text


def _has_opening_balance(ledger, company):
    """Asked in two ways. Not readable = True, to be safe."""
    try:
        rows = fetch_objects("Ledger", ["OpeningBalance"], company)
        found = [r["openingbalance"] for r in rows if r["name"].lower() == ledger.lower()]
        if not found:
            return True
        found += re.findall(r"<OPENINGBALANCE[^>]*>([^<]*)</OPENINGBALANCE>", _read_ledger(ledger, company))
        return any(re.search(r"[1-9]", value) for value in found)
    except Exception:
        return True


def list_open_companies():
    """Names of the companies currently open (loaded) in Tally."""
    xml = (
        "<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST>"
        "<TYPE>Collection</TYPE><ID>List of Companies</ID></HEADER>"
        "<BODY><DESC><STATICVARIABLES><SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>"
        "</STATICVARIABLES></DESC></BODY></ENVELOPE>"
    )
    text = post(xml)
    root = ET.fromstring(_clean(text))
    return [el.get("NAME") or (el.findtext("NAME") or "") for el in root.iter("COMPANY") if el.get("NAME") or el.findtext("NAME")]


def fetch_objects(tally_type, fields=(), company=None):
    """List objects of one type (Ledger, StockItem, Unit, StockGroup, Godown, VoucherType) in a company."""
    company = company or get_company()
    fetch = ", ".join(["Name", *fields])
    xml = (
        "<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST>"
        "<TYPE>Collection</TYPE><ID>TCConnectorList</ID></HEADER><BODY><DESC>"
        f"<STATICVARIABLES><SVCURRENTCOMPANY>{esc(company)}</SVCURRENTCOMPANY>"
        "<SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT></STATICVARIABLES>"
        '<TDL><TDLMESSAGE><COLLECTION NAME="TCConnectorList" ISMODIFY="No">'
        f"<TYPE>{tally_type}</TYPE><FETCH>{fetch}</FETCH>"
        "</COLLECTION></TDLMESSAGE></TDL></DESC></BODY></ENVELOPE>"
    )
    text = post(xml)
    if "<LINEERROR>" in text:
        raise TallyError(f"Tally could not list {tally_type}: {parse_import_response(text).get('error')}", xml, text)
    root = ET.fromstring(_clean(text))
    collection = root.find(".//COLLECTION")
    rows = []
    if collection is None:
        return rows
    for el in collection:
        name = (el.get("NAME") or el.findtext("NAME") or "").strip()
        if not name:
            continue
        row = {"name": name}
        for field in fields:
            row[field.lower()] = (el.findtext(field.upper()) or "").strip()
        rows.append(row)
    return rows


def fetch_names(tally_type, company=None):
    """Lower-cased names (Tally names are case-insensitive)."""
    return {row["name"].lower() for row in fetch_objects(tally_type, company=company)}


_FAILED_KEY = "tally_sync_failed"
_BLOCKED_KEY = "tally_sync_blocked"


def _cache():
    """Memory that has to last is in the database (memory.py); locks are in the cache."""
    try:
        from syncgenie.memory import STORE
        return STORE
    except ImportError:
        c = frappe.cache
        return c() if callable(c) and not hasattr(c, "hset") else c


def _log(title, message, later=False, reference_doctype=None, reference_name=None):
    """History entry. later: stays even when ERPNext undoes the current change."""
    try:
        from syncgenie.activity import write
    except ImportError:
        frappe.log_error(title=title[:140], message=message, **({"defer_insert": True} if later else {}),
                         **({"reference_doctype": reference_doctype, "reference_name": reference_name} if reference_name else {}))
        return
    write(title, message, later)


def _text(value):
    return value.decode() if isinstance(value, bytes) else value


def set_status(doctype, name, status, error="", voucher_id=None):
    """Remember failed documents (for the retry job) and forget them once synced."""
    try:
        if status == "Failed":
            _cache().hset(f"{_FAILED_KEY}::{doctype}", name, (error or "")[:2000])
            _cache().hdel(f"{_BLOCKED_KEY}::{doctype}", name)
        elif status in ("Synced", "Blocked"):  # Blocked: only a change in ERPNext helps, so it is not retried
            _cache().hdel(f"{_FAILED_KEY}::{doctype}", name)
            if status == "Blocked":
                _cache().hset(f"{_BLOCKED_KEY}::{doctype}", name, (error or "")[:2000])
            else:
                _cache().hdel(f"{_BLOCKED_KEY}::{doctype}", name)
    except Exception:
        pass


def last_error(doctype, name):
    try:
        return _text(_cache().hget(f"{_FAILED_KEY}::{doctype}", name))
    except Exception:
        return None


def failed_names(doctype, limit=50):
    """Documents whose last push failed and that the retry job should try again."""
    try:
        keys = _cache().hkeys(f"{_FAILED_KEY}::{doctype}") or []
    except Exception:
        return []
    return [_text(k) for k in keys][:limit]


def _details(message, xml=None, response=None):
    parts = [message]
    if xml:
        parts += ["", "---- XML sent to Tally ----", xml]
    if response:
        parts += ["", "---- Tally's reply ----", response]
    return "\n".join(parts)


def log_sync(reference_doctype, reference_name, company, status, action="", message="", xml=None, response=None):
    """Error Log entry for a successful push (failures are logged by log_failure)."""
    if status != "Success":
        return
    try:
        _log(
            title=f"Tally sync success: {reference_doctype} {reference_name} -> {company} ({action})",
            message=_details(message, xml, response),
            reference_doctype=reference_doctype,
            reference_name=reference_name,
        )
        frappe.db.commit()
    except Exception:
        pass


def log_failure(title, error, previous_error=None, reference_doctype=None, reference_name=None):
    """Error Log entry with the XML sent and Tally's reply. Skips repeats of the same error."""
    message = str(error)
    if previous_error and previous_error.strip() == message.strip():
        return
    details = _details(message, getattr(error, "xml", None), getattr(error, "response", None))
    if not isinstance(error, TallyError):
        details += "\n\n" + frappe.get_traceback()
    kwargs = {"reference_doctype": reference_doctype, "reference_name": reference_name} if reference_name else {}
    _log(title=title, message=details, **kwargs)
    frappe.db.commit()

# ================================================================ ENTRY POINT: every hook calls handle()

FEATURE = {"Customer": "customers", "Supplier": "suppliers", "Address": "customers", "Contact": "customers", "Bank Account": "customers", "Item": "items", "Sales Invoice": "invoices"}


_DONE_KEY = "tally_sync_done::Sales Invoice"


def parties(doc):
    """[(doctype, name)] of the customers and suppliers that an Address, Contact or Bank Account belongs to."""
    if doc.doctype == "Bank Account":
        found = [(doc.get("party_type"), doc.get("party"))]
    else:
        found = [(link.link_doctype, link.link_name) for link in doc.get("links") or []]
    return [(kind, name) for kind, name in dict.fromkeys(found) if kind in ("Customer", "Supplier") and name]


def handle(doc, method=None):
    """The one hook for every document type."""
    doctype = doc.doctype
    if doctype in ("Address", "Contact", "Bank Account"):
        for kind, name in parties(doc):
            if enabled(FEATURE[kind]):
                _enqueue(kind, name, doc.get("modified"))
        return
    if doctype not in FEATURE or not enabled(FEATURE[doctype]):
        return
    if doctype == "Sales Invoice":
        work = {"on_submit": _on_submit, "on_cancel": _on_cancel, "on_trash": _on_trash, "after_delete": _after_delete}.get(method)
        return work(doc) if work else None
    if doc.get("disabled"):
        return
    if doctype == "Item":
        if method != "after_insert" and not (getattr(doc, "flags", None) or {}).get("in_insert"):
            return  # only a new item goes to Tally; a later save changes nothing there
        _name_is_new(doc.name)
    _enqueue(doctype, doc.name, doc.get("modified"))


def handle_rename(doc, method=None, old=None, new=None, merge=False):
    """after_rename hook (Customer, Supplier, Item): rename it in Tally so its balance or stock follows."""
    job = {"Item": f"{__name__}.rename_item", "Customer": f"{__name__}.rename_customer", "Supplier": "syncgenie.tally.supplier.rename_supplier"}.get(doc.doctype)
    if not job or not enabled(FEATURE[doc.doctype]) or doc.doctype == "Item" and not conf("tally_rename_items"):
        return
    frappe.enqueue(job, queue="short", enqueue_after_commit=True, old=old, new=new, merge=merge)


_turn = threading.local()


def _begin_turn(seconds):
    """Tally gets one document at a time. Two at once would both create the same new customer, item or unit, and Tally
    refuses the second ("Duplicate entry"). Waits for its turn; True when this call has to end it."""
    if getattr(_turn, "mine", False):
        return False
    until = time.monotonic() + seconds
    while not _lock("one document at a time"):
        if time.monotonic() >= until:
            error = TallyError("Tally is busy with other documents.", fatal=True)
            error.busy = True
            raise error
        time.sleep(0.2)
    _turn.mine = True
    return True


def _end_turn(mine):
    if mine:
        _turn.mine = False
        _unlock("one document at a time")


def _in_turn(push):
    """For background jobs. After two minutes without a turn the job goes on: if it fails, the 10-minute job repeats it."""
    @functools.wraps(push)
    def job(*args, **kwargs):
        mine = False
        try:
            mine = _begin_turn(120)
        except TallyError:
            pass
        try:
            return push(*args, **kwargs)
        finally:
            _end_turn(mine)
    return job


def _enqueue(doctype, name, version=None):
    """version = time of the save: a second address saved while the first is being sent gets its own job."""
    frappe.enqueue(
        f"{__name__}.run",
        queue="short",
        enqueue_after_commit=True,
        job_id=f"tally::{doctype}::{name}::{version or ''}",
        deduplicate=True,
        doctype=doctype,
        name=name,
    )


SETTLE_SECONDS = 4  # a customer, its contact and its address are saved one after the other: wait for all of them
_READ_KEY = "tally_sync_read_at"


def _queued_at():
    """When this job was queued (after the save was committed). None = not a background job."""
    try:
        from rq import get_current_job

        at = get_current_job().enqueued_at
        return (at if at.tzinfo else at.replace(tzinfo=datetime.timezone.utc)).timestamp()
    except Exception:
        return None


def _my_turn_to_send(doctype, name):
    """False when another job has read the document after this save: that one sends this save too. A save is never lost:
    only a reading that began after it counts."""
    queued = _queued_at()
    if queued is None:
        return True
    wait = queued + SETTLE_SECONDS - time.time()
    if wait > 0:
        time.sleep(min(wait, SETTLE_SECONDS))
    key, mine = f"read::{doctype}::{name}", False
    for _ in range(40):
        mine = _lock(key)
        if mine:
            break
        time.sleep(0.05)
    try:
        if float(_text(frappe.cache.hget(_READ_KEY, f"{doctype}::{name}")) or 0) >= queued:
            return False
        frappe.cache.hset(_READ_KEY, f"{doctype}::{name}", str(time.time()))
    except Exception:
        pass
    finally:
        if mine:
            _unlock(key)
    return True


def run(doctype, name):
    """Background job after a save: send one document to Tally. The result is in the activity, never in a popup."""
    if doctype in ("Customer", "Supplier") and not _my_turn_to_send(doctype, name):
        return {"ok": True, "skipped": "already sent together with another save"}
    return _run(doctype, name)


def _run(doctype, name, retry=False):
    if doctype == "Supplier":
        from syncgenie.tally.supplier import push_supplier

        return push_supplier(name, retry=retry)
    return {"Customer": push_customer, "Item": push_item}[doctype](name)

# ================================================================ 1. CUSTOMER  ->  Ledger under Sundry Debtors (create / alter / rename)

GST_TYPES = {
    "Registered Regular": "Regular",
    "Registered Composition": "Composition",
    "Unregistered": "Unregistered/Consumer",
    "Consumer": "Unregistered/Consumer",
    "SEZ": "Regular",
    "Deemed Export": "Regular",
    "Overseas": "Unknown",
    "UIN Holders": "Unknown",
    "Tax Deductor": "Regular",
    "Tax Collector": "Regular",
    "Input Service Distributor": "Regular",
}


def _no_lead_company(message):
    error = _company_error(message)
    error.no_retry = True  # only a change in ERPNext helps: keep it out of the 10-minute retry list
    return error


def deal_field():
    """The field of CRM Deal (Frappe CRM) that holds the ERPNext company, or None. CRM has none of its own, so each site adds one."""
    if not frappe.db.exists("DocType", "CRM Deal"):
        return None
    meta = frappe.get_meta("CRM Deal")
    return next((f for f in ("custom_company", "company") if meta.has_field(f)), None) \
        or next((df.fieldname for df in meta.fields if df.fieldtype == "Link" and df.options == "Company"), None)


def _deal_companies(doc):
    """Companies of the customer's CRM Deals: the deal it was made from (crm_deal / opportunity_name) and every deal
    linked to it later (erpnext_customer)."""
    field = deal_field()
    if not field:
        raise _no_lead_company("CRM Deal has no Company field on this site, so the company of a customer is not known. Add one under Customize Form, "
                               "or choose another rule in SyncGenie > Doctypes > Customers.")
    found = [frappe.db.get_value("CRM Deal", d, field) for d in dict.fromkeys((doc.get("crm_deal"), doc.get("opportunity_name"))) if d]
    if frappe.get_meta("CRM Deal").has_field("erpnext_customer"):
        found += frappe.get_all("CRM Deal", filters={"erpnext_customer": doc.name}, pluck=field)
    return list(dict.fromkeys(c for c in found if c))


def customer_targets(doc):
    """Tally companies of a customer, strictly by the rule on the Customers page: every linked company, or only the Company of the
    customer's Lead, or of its CRM Deals. Without one the customer is not sent. An invoice never creates a customer."""
    if not _match_map():
        return tally_companies()
    rule = conf("tally_customer_rule")
    if rule == "all":
        return list(dict.fromkeys(_match_map().values()))
    if rule == "deal":
        found = _deal_companies(doc)
        if not found:
            raise _no_lead_company(f"Customer '{doc.name}' has no CRM Deal with a Company, so its company is not known. Nothing was created in Tally. "
                                   "Set the Company in the deal, then save the customer again.")
        return matched_companies(found)
    lead = doc.get("lead_name")
    if not lead:
        raise _no_lead_company(f"Customer '{doc.name}' has no Lead, so its company is not known. Nothing was created in Tally.")
    company = frappe.db.get_value("Lead", lead, "company")
    if not company:
        raise _no_lead_company(f"Lead '{lead}' of customer '{doc.name}' has no Company. Nothing was created in Tally. "
                               "Set the Company in the Lead, then save the customer again.")
    return matched_companies([company])


@_in_turn
def push_customer(customer, companies=None):
    """One at a time per customer: with several saves in a row, the last one sent always has the newest details."""
    key, mine = f"Customer::{customer}", False
    for _ in range(120):  # up to 30 seconds
        mine = _lock(key)
        if mine:
            break
        time.sleep(0.25)
    try:
        frappe.db.commit()  # see what was saved while waiting
        return _push_customer(customer, companies)
    finally:
        if mine:
            _unlock(key)


def _push_customer(customer, companies=None):
    """Create or alter this customer's ledger in every Tally company. Safe to run again."""
    doc = frappe.get_doc("Customer", customer)
    if doc.get("disabled"):
        return {"ok": True, "skipped": "customer is disabled"}
    previous = last_error("Customer", customer)
    results = {}
    try:
        targets = companies or customer_targets(doc)
        open_now = list_open_companies()
    except Exception as e:
        set_status("Customer", customer, "Blocked" if getattr(e, "no_retry", False) else "Failed", str(e))
        log_failure(f"Tally sync failed: Customer {customer}", e, previous, "Customer", customer)
        return {"ok": False, "error": str(e), "fatal": getattr(e, "fatal", False),
                "company_error": str(e) if getattr(e, "company_error", False) else None}

    first_error, company_error = None, None
    for company in targets:
        try:
            company = resolve_open(company, open_now)
            results[company] = upsert_customer_ledger(doc, company)
        except Exception as e:
            results[company] = f"failed: {e}"
            first_error = first_error or e
            if getattr(e, "company_error", False):
                company_error = str(e)

    failed = {c: r for c, r in results.items() if r.startswith("failed")}
    if failed:
        message = "; ".join(f"{c}: {r[len('failed: '):]}" for c, r in failed.items())
        set_status("Customer", customer, "Failed", message)
        error = TallyError(message, getattr(first_error, "xml", None), getattr(first_error, "response", None))
        log_failure(f"Tally sync failed: Customer {customer}", error, previous, "Customer", customer)
    else:
        set_status("Customer", customer, "Synced")
        if _cache().hkeys(_PENDING_KEY):
            _start_queue()  # an invoice may be waiting for this customer
    return {"ok": not failed, "companies": results, "company_error": company_error}


def _unique(names):
    """Without repeats (Tally ignores capitals); the first one stays first, because it is the ledger's name."""
    out = {}
    for name in names:
        out.setdefault(name.lower(), name)
    return list(out.values())


def fetch_ledgers(company):
    """{ledger name in lower case: [name, alias, ...]} of a Tally company."""
    text = post(
        "<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST>"
        "<TYPE>Collection</TYPE><ID>TSLedgerNames</ID></HEADER><BODY><DESC>"
        f"<STATICVARIABLES><SVCURRENTCOMPANY>{esc(company)}</SVCURRENTCOMPANY>"
        "<SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT></STATICVARIABLES>"
        '<TDL><TDLMESSAGE><COLLECTION NAME="TSLedgerNames" ISMODIFY="No"><TYPE>Ledger</TYPE>'
        "<FETCH>Name, LanguageName</FETCH></COLLECTION></TDLMESSAGE></TDL></DESC></BODY></ENVELOPE>"
    )
    if "<LINEERROR>" in text:
        raise TallyError(f"Tally could not list the ledgers: {parse_import_response(text).get('error')}", None, text)
    ledgers = {}
    for el in ET.fromstring(_clean(text)).iter("LEDGER"):
        name = (el.get("NAME") or el.findtext("NAME") or "").strip()
        if name:
            others = [(n.text or "").strip() for n in el.findall("LANGUAGENAME.LIST/NAME.LIST/NAME")]
            ledgers[name.lower()] = [name] + [o for o in dict.fromkeys(others) if o and o.lower() != name.lower()]
    return ledgers


def customer_ledger(customer, ledgers):
    """The Tally name of a customer's ledger: the one with the customer's ID as alias, else as name. None = not there."""
    key = customer.lower()
    for names in ledgers.values():
        if key in [n.lower() for n in names[1:]]:
            return names[0]
    names = ledgers.get(key)
    if names and not any(frappe.db.exists("Customer", alias) for alias in names[1:]):
        return names[0]  # an alias that is another customer's ID: that customer's ledger, not this one's
    return None


def ledger_names(doc, ledgers, current=None):
    """[name, alias, ...] for the ledger: Name = Customer Name, alias = customer ID. A ledger that is already there
    (current) gets them too. When the Customer Name belongs to another ledger or customer, the ledger keeps its
    name, and a new one is named by the ID, which is always unique."""
    own = ledgers.get((current or "").lower(), [])
    taken = {n.lower() for names in ledgers.values() if names is not own for n in names}
    name = " ".join((doc.get("customer_name") or "").split()) or doc.name
    if name.lower() != doc.name.lower() and (name.lower() in taken or frappe.db.exists("Customer", name)):
        name = current or doc.name
    if name.lower() in taken:
        raise TallyError(f"The ledger '{name}' in Tally belongs to another customer. "
                         "Nothing was created or changed. Rename one of the two customers.")
    return _unique([name, doc.name, *own[1:]])


def upsert_customer_ledger(doc, company):
    ledgers = fetch_ledgers(company)
    ledger = customer_ledger(doc.name, ledgers)
    exists = bool(ledger)
    names = ledger_names(doc, ledgers, ledger)
    body = customer_ledger_xml(doc, alter=exists, names=names, current=ledger)
    result, xml, text = alter_ledger(body, company, ledger) if exists else import_masters(body, company)
    ledger = names[0]
    if not result["ok"]:
        raise TallyError(result["error"], xml, text)
    # Read it back: only call it a success if the ledger is really in that Tally company.
    if (customer_ledger(doc.name, fetch_ledgers(company)) or "").lower() != ledger.lower():
        raise TallyError(
            f"Tally replied OK but ledger '{ledger}' of customer '{doc.name}' is not in company '{company}'.", xml, text
        )
    # Label from what Tally actually did (a near-simultaneous save can turn a create into an alter).
    action = "created" if result.get("created") else "altered" if result.get("altered") else ("altered" if exists else "created")
    log_sync(
        "Customer", doc.name, company, "Success", action,
        f"Ledger '{ledger}'{'' if ledger.lower() == doc.name.lower() else f' (alias {doc.name!r})'} {action} in '{company}' and verified in Tally.", xml, text,
    )
    _check_details(doc, company, ledger)
    return action


@_in_turn
def rename_customer(old, new, merge=False):
    """Rename the Tally ledger so its balance and vouchers follow the customer."""
    if merge:
        frappe.log_error(
            title=f"Tally: customer '{old}' was merged into '{new}'",
            message="ERPNext merged two customers. Merge or move the ledgers in Tally by hand; "
            "the sync does not merge ledgers.",
        )
        return push_customer(new)
    open_now = list_open_companies()
    try:
        targets = customer_targets(frappe.get_doc("Customer", new))
    except TallyError:
        targets = []  # push_customer below reports why
    # also where it has invoices: an old name left there would get a second ledger with the next invoice
    invoiced = frappe.get_all("Sales Invoice", filters={"customer": new, "docstatus": 1}, pluck="company", distinct=True)
    targets = list(dict.fromkeys(targets + (matched_companies([c for c in invoiced if linked_company(c)]) if _match_map() else [])))
    for company in targets:
        try:
            company = resolve_open(company, open_now)
        except TallyError:
            continue
        ledgers = fetch_ledgers(company)
        ledger = customer_ledger(old, ledgers)
        taken = {n.lower() for names in ledgers.values() for n in names} - {n.lower() for n in ledgers.get((ledger or "").lower(), [])}
        if ledger and new.lower() not in taken:
            # the ID is the ledger's name or its alias: change it where it stands
            names = _unique(new if n.lower() == old.lower() else n for n in ledgers[ledger.lower()])
            body = (
                f'<LEDGER NAME="{esc(ledger)}" ACTION="Alter">'
                f'<NAME.LIST TYPE="String">{"".join(f"<NAME>{esc(n)}</NAME>" for n in names)}</NAME.LIST>'
                "</LEDGER>"
            )
            result, xml, text = alter_ledger(body, company, ledger)
            if not result["ok"]:
                log_failure(f"Tally sync failed: rename {old} -> {new} in {company}", TallyError(result["error"], xml, text), None, "Customer", new)
            else:
                log_sync("Customer", new, company, "Success", "renamed", f"Ledger renamed '{old}' -> '{new}'.", xml, text)
    return push_customer(new)


def _party_type(doc):
    """"Customer", or "Supplier" for a _SupplierAsCustomer."""
    return getattr(doc, "tally_party", None) or "Customer"


def customer_addresses(doc):
    """All addresses of a customer, the primary one first: Customer Primary Address, else the one ticked
    "Preferred Billing Address", else the oldest. Disabled addresses are left out."""
    names = frappe.get_all(
        "Dynamic Link",
        filters={"link_doctype": _party_type(doc), "link_name": doc.name, "parenttype": "Address"},
        pluck="parent",
        order_by="creation asc",
    )
    primary = doc.get("customer_primary_address")
    names = list(dict.fromkeys(([primary] if primary else []) + list(names)))
    found = [a for a in (frappe.get_doc("Address", n) for n in names if frappe.db.exists("Address", n))
             if a.name == primary or not cint(a.get("disabled"))]
    return sorted(found, key=lambda a: (a.name != primary, not cint(a.get("is_primary_address"))))


def _phone(value):
    """("+91", "9876543210") from "+91-98765 43210", "919876543210" or "9876543210"."""
    text = str(value or "").strip()
    split = re.match(r"\+(\d{1,3})[\s-]+(.+)", text)
    digits = re.sub(r"\D", "", split.group(2) if split else text)
    if split:
        return "+" + split.group(1), digits
    if len(digits) == 12 and digits.startswith("91"):
        return "+91", digits[2:]
    return ("+91" if len(digits) == 10 else ""), digits


def customer_contacts(doc):
    """Contact persons of a customer (primary first) and every phone number once: [{name, isd, number, whatsapp}].
    The WhatsApp number is the one of the customer's Lead."""
    names = frappe.get_all(
        "Dynamic Link",
        filters={"link_doctype": _party_type(doc), "link_name": doc.name, "parenttype": "Contact"},
        pluck="parent",
        order_by="creation asc",
    )
    primary = doc.get("customer_primary_contact")
    names = dict.fromkeys(([primary] if primary else []) + list(names))
    people = [frappe.get_doc("Contact", n) for n in names if frappe.db.exists("Contact", n)]
    person = lambda c: c.get("full_name") or c.get("first_name") or c.name

    found = [(person(people[0]) if people else doc.get("customer_name") or doc.name, doc.get("mobile_no"))]
    for c in people:
        found += [(person(c), n) for n in [c.get("mobile_no"), *(row.phone for row in c.get("phone_nos") or []), c.get("phone")]]
    whatsapp = _phone(frappe.db.get_value("Lead", doc.get("lead_name"), "whatsapp_no") if doc.get("lead_name") else None)[1]
    if whatsapp:
        found.append((f"{found[0][0]} WhatsApp", frappe.db.get_value("Lead", doc.get("lead_name"), "whatsapp_no")))
    numbers, used = {}, {}
    for name, value in found:
        isd, number = _phone(value)
        if number and number not in numbers:
            used[name] = used.get(name, 0) + 1
            numbers[number] = {"name": name if used[name] == 1 else f"{name} {used[name]}", "isd": isd, "number": number,
                               "whatsapp": number == whatsapp}
    return people, list(numbers.values())


def customer_banks(doc):
    """The Bank Accounts of a customer or supplier in ERPNext, the default one first."""
    names = frappe.get_all("Bank Account", filters={"party_type": _party_type(doc), "party": doc.name, "disabled": 0},
                           pluck="name", order_by="creation asc")
    banks = []
    for account in (frappe.get_doc("Bank Account", n) for n in names):
        branch = (account.get("branch_code") or "").strip()
        ifsc = branch.upper() if re.fullmatch(r"[A-Za-z]{4}0[A-Za-z0-9]{6}", branch) else ""
        number = (account.get("bank_account_no") or account.get("iban") or "").strip()
        if number:
            banks.append({"bank": account.get("bank"), "number": number, "ifsc": ifsc, "branch": "" if ifsc else branch,
                          "holder": account.get("account_name") or doc.get("customer_name") or doc.name,
                          "default": bool(cint(account.get("is_default")))})
    return sorted(banks, key=lambda b: not b["default"])


def _contacts_xml(numbers):
    return "".join(
        f"<CONTACTDETAILS.LIST>{_tag('NAME', n['name'])}{_tag('PHONENUMBER', n['number'])}{_tag('COUNTRYISDCODE', n['isd'])}"
        f"<ISDEFAULTWHATSAPPNUM>{'Yes' if n['whatsapp'] else 'No'}</ISDEFAULTWHATSAPPNUM></CONTACTDETAILS.LIST>"
        for n in numbers
    )


def _banks_xml(banks):
    return "".join(
        "<PAYMENTDETAILS.LIST>"
        + _tag("IFSCODE", b["ifsc"]) + _tag("BANKNAME", b["bank"]) + _tag("ACCOUNTNUMBER", b["number"])
        + _tag("PAYMENTFAVOURING", b["holder"]) + _tag("TRANSACTIONNAME", "Primary" if i == 0 else f"Bank {i + 1}")
        + f"<SETASDEFAULT>{'Yes' if i == 0 else 'No'}</SETASDEFAULT>"
        + "<DEFAULTTRANSACTIONTYPE>Inter Bank Transfer</DEFAULTTRANSACTIONTYPE>" + _tag("BANKBRANCH", b["branch"])
        + "</PAYMENTDETAILS.LIST>"
        for i, b in enumerate(banks)
    )


def _read_ledger(name, company):
    """A ledger with all its details, as Tally stores it (XML). Reads only."""
    if '"' in name:
        return ""  # cannot be quoted in a Tally formula
    return post(
        "<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST>"
        "<TYPE>Collection</TYPE><ID>TSReadLedger</ID></HEADER><BODY><DESC>"
        f"<STATICVARIABLES><SVCURRENTCOMPANY>{esc(company)}</SVCURRENTCOMPANY>"
        "<SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT></STATICVARIABLES>"
        '<TDL><TDLMESSAGE><COLLECTION NAME="TSReadLedger" ISMODIFY="No"><TYPE>Ledger</TYPE>'
        "<NATIVEMETHOD>*</NATIVEMETHOD><NATIVEMETHOD>*.*</NATIVEMETHOD><FILTERS>TSThisLedger</FILTERS></COLLECTION>"
        f'<SYSTEM TYPE="Formulae" NAME="TSThisLedger">$Name = "{esc(name)}"</SYSTEM>'
        "</TDLMESSAGE></TDL></DESC></BODY></ENVELOPE>"
    )


@frappe.whitelist()
def read_ledger(name, company):
    """What Tally holds for one ledger (its name, or the ID of a customer). company = the start of the Tally company name. Reads only.
    bench --site <site> execute syncgenie.tally.live_sync.read_ledger --args "['<customer>', '<Tally company>']" """
    frappe.only_for("System Manager")
    company = resolve_open(company, list_open_companies())
    return _read_ledger(customer_ledger(name, fetch_ledgers(company)) or name, company)


def _check_details(doc, company, ledger):
    """Tally answers "altered" even when it ignores a detail. Read the ledger back and log what is not in it,
    with Tally's own XML. Only a note: the ledger itself is there, so the sync stays a success."""
    try:
        addresses, (_, numbers), banks = customer_addresses(doc), customer_contacts(doc), customer_banks(doc)
        d = customer_details(doc, addresses)
        wanted = [("PAN", d["pan"]), ("GSTIN", d["gstin"]), ("Email", d["email"]), ("Website", doc.get("website"))]
        wanted += [(f"Address {a.name}", (_address_lines(a) or [""])[0]) for a in addresses]
        wanted += [(f"Phone of {n['name']}", n["number"]) for n in numbers]
        wanted += [(f"Bank account {b['bank'] or ''}".strip(), b["number"]) for b in banks]
        text = _read_ledger(ledger, company)
        if ledger.casefold() not in html.unescape(text).casefold():
            return
        stored = html.unescape(text).casefold()
        ignored = [f"{label}: {value}" for label, value in wanted if value and str(value).strip().casefold() not in stored]
        if ignored:
            _log(
                title=f"Tally sync note: {_party_type(doc)} {doc.name} - details not stored in {company}",
                message=_details("Tally accepted the ledger, but these details are not in it:\n- " + "\n- ".join(ignored),
                                 None, text[:100000]),
                reference_doctype=_party_type(doc), reference_name=doc.name,
            )
            frappe.db.commit()
    except Exception:
        pass  # a check only: never fail a customer that is already in Tally


def _address_lines(address):
    lines = [address.get(f) for f in ("address_line1", "address_line2", "city")] if address else []
    return [l.strip() for l in lines if l and l.strip()]


def _state(address):
    return (address.get("gst_state") or address.get("state") or "").strip() if address else ""


def _gst_type(category):
    return {**GST_TYPES, **(conf("tally_gst_type_map") or {})}.get(category, "") if category else ""


def _address_list(address, tag="ADDRESS"):
    lines = "".join(f"<{tag}>{esc(l)}</{tag}>" for l in _address_lines(address))
    return f'<{tag}.LIST TYPE="String">{lines}</{tag}.LIST>' if lines else ""


def _more_addresses_xml(addresses):
    """Tally's "multiple addresses" of a ledger: every address after the primary one, under its ERPNext name."""
    return "".join(
        "<LEDMULTIADDRESSLIST.LIST>"
        + _tag("ADDRESSNAME", a.name) + _tag("MAILINGNAME", a.name) + _address_list(a)
        + _tag("STATE", _state(a)) + _tag("PLACEOFSUPPLY", _state(a)) + _tag("LEDSTATENAME", _state(a)) + _tag("COUNTRYNAME", a.get("country") or "India") + _tag("PINCODE", a.get("pincode"))
        + _tag("MOBILENUMBER", a.get("phone")) + _tag("EMAIL", a.get("email_id"))
        + _tag("GSTREGISTRATIONTYPE", _gst_type(a.get("gst_category"))) + _tag("PARTYGSTIN", a.get("gstin"))
        + "</LEDMULTIADDRESSLIST.LIST>"
        for a in addresses
    )


def voucher_address_xml(doc):
    """Bill-to and ship-to of an invoice or credit note: only the addresses mentioned on that document, never
    another address of the customer. Without a shipping address, the ship-to is the document's billing address."""
    def chosen(field):
        name = doc.get(field)
        return frappe.get_doc("Address", name) if name and frappe.db.exists("Address", name) else None

    bill = chosen("customer_address")
    ship = chosen("shipping_address_name") or bill
    if not ship:
        return ""
    bill = bill or {}
    name = doc.get("customer_name") or doc.customer
    supply = str(doc.get("place_of_supply") or "")  # "33-Tamil Nadu"
    return "".join([
        _address_list(bill), _address_list(ship, "BASICBUYERADDRESS"),
        _tag("PARTYMAILINGNAME", name), _tag("STATENAME", _state(bill)),
        _tag("COUNTRYOFRESIDENCE", bill and (bill.get("country") or "India")), _tag("PARTYPINCODE", bill.get("pincode")),
        _tag("GSTREGISTRATIONTYPE", _gst_type(doc.get("gst_category") or bill.get("gst_category"))),
        _tag("PARTYGSTIN", doc.get("billing_address_gstin") or bill.get("gstin")),
        _tag("PLACEOFSUPPLY", supply.partition("-")[2].strip() or _state(bill)),
        _tag("CONSIGNEEMAILINGNAME", name), _tag("CONSIGNEESTATENAME", _state(ship)),
        _tag("CONSIGNEECOUNTRYNAME", ship.get("country") or "India"), _tag("CONSIGNEEPINCODE", ship.get("pincode")),
        _tag("CONSIGNEEGSTIN", ship.get("gstin")),
    ])


def customer_details(doc, addresses=None):
    addresses = customer_addresses(doc) if addresses is None else addresses
    address = addresses[0] if addresses else None
    category = doc.get("gst_category") or (address.get("gst_category") if address else None)
    return {
        "mailing_name": doc.get("customer_name") or doc.name,
        "address_lines": _address_lines(address),
        "state": _state(address),
        "country": (address.get("country") if address else None) or "India",
        "pincode": (address.get("pincode") if address else None) or "",
        "gstin": (address.get("gstin") if address else None) or doc.get("gstin") or "",
        "gst_type": _gst_type(category),
        "pan": doc.get("pan") or "",
        "mobile": doc.get("mobile_no") or (address.get("phone") if address else None) or "",
        "email": doc.get("email_id") or (address.get("email_id") if address else None) or "",
    }


def _tag(tag, value):
    return f"<{tag}>{esc(value)}</{tag}>" if value else ""


def customer_ledger_xml(doc, alter=False, names=None, current=None):
    """names = [ledger name, alias, ...]; current = the name the ledger has in Tally now"""
    names = _unique(names or [doc.get("customer_name") or doc.name, doc.name])
    name_list = "".join(f"<NAME>{esc(n)}</NAME>" for n in names)
    addresses = customer_addresses(doc)
    d = customer_details(doc, addresses)
    people, numbers = customer_contacts(doc)
    person = people[0] if people else None
    action = "Alter" if alter else "Create"
    address_list = (
        '<ADDRESS.LIST TYPE="String">' + "".join(f"<ADDRESS>{esc(l)}</ADDRESS>" for l in d["address_lines"]) + "</ADDRESS.LIST>"
        if d["address_lines"]
        else ""
    )
    parts = [
        f'<LEDGER NAME="{esc(current or names[0])}" ACTION="{action}">',
        f'<NAME.LIST TYPE="String">{name_list}</NAME.LIST>',
        "" if alter else f"<PARENT>{esc(conf('tally_supplier_group' if _party_type(doc) == 'Supplier' else 'tally_customer_group'))}</PARENT>",
        "<ISBILLWISEON>Yes</ISBILLWISEON><AFFECTSSTOCK>No</AFFECTSSTOCK>",
        _tag("INCOMETAXNUMBER", d["pan"]),
        _tag("LEDGERMOBILE", d["mobile"]),
        _tag("LEDGERPHONE", person and person.get("phone")),
        _tag("LEDGERCONTACT", person and (person.get("full_name") or person.get("first_name"))),
        _tag("EMAIL", d["email"] or (person and person.get("email_id"))),
        _tag("WEBSITE", doc.get("website")),
    ]
    if conf("tally_ledger_format") == "legacy":
        parts += [
            f'<MAILINGNAME.LIST TYPE="String"><MAILINGNAME>{esc(d["mailing_name"])}</MAILINGNAME></MAILINGNAME.LIST>',
            address_list,
            _tag("LEDSTATENAME", d["state"]),
            _tag("COUNTRYNAME", d["country"]),
            _tag("PINCODE", d["pincode"]),
            _tag("GSTREGISTRATIONTYPE", d["gst_type"]),
            _tag("PARTYGSTIN", d["gstin"]),
        ]
    else:  # TallyPrime 3.0 and later: dated mailing and GST details
        parts += [
            "<LEDMAILINGDETAILS.LIST>",
            address_list,
            "<APPLICABLEFROM>20170401</APPLICABLEFROM>",
            _tag("MAILINGNAME", d["mailing_name"]),
            _tag("STATE", d["state"]),
            _tag("COUNTRY", d["country"]),
            _tag("PINCODE", d["pincode"]),
            "</LEDMAILINGDETAILS.LIST>",
        ]
        if d["gstin"] or d["gst_type"]:
            parts += [
                "<LEDGSTREGDETAILS.LIST>",
                "<APPLICABLEFROM>20170701</APPLICABLEFROM>",
                _tag("GSTREGISTRATIONTYPE", d["gst_type"]),
                _tag("PLACEOFSUPPLY", d["state"]),
                _tag("GSTIN", d["gstin"]),
                "</LEDGSTREGDETAILS.LIST>",
            ]
    parts += [_more_addresses_xml(addresses[1:]), _contacts_xml(numbers), _banks_xml(customer_banks(doc)), "</LEDGER>"]
    return "".join(parts)

customer_payload = customer_ledger_xml

# ================================================================ 2. ITEM  ->  Stock Item (create only)

_ITEM_LEFT_KEY = "tally_sync_item_left"  # item -> the companies that still miss it, so a retry asks only those


def item_erp_companies(doc):
    companies = [row.company for row in (doc.get("item_defaults") or []) if row.get("company")]
    if not companies:
        owner_default = frappe.defaults.get_user_default("Company", user=doc.get("owner"))
        companies = [owner_default or frappe.defaults.get_global_default("company")]
    return [c for c in dict.fromkeys(companies) if c]


def item_tally_companies(doc):
    """The companies ticked under Doctypes > Items when a new item goes to several; else the company of the item."""
    several = conf("tally_item_companies")
    if several is None or several == 0:
        return matched_companies(item_erp_companies(doc))
    if not several:
        raise _company_error("New items go to several companies, but no linked company is ticked. Tick them on the Items page, under Doctypes, of SyncGenie.")
    return matched_companies(several)


@_in_turn
def push_item(item_code):
    """Create the Stock Item in its Tally company, or in every ticked one. Where it is already there, it is not changed.
    A company that is closed does not hold up the others: it gets the item later, from retry_failed."""
    doc = frappe.get_doc("Item", item_code)
    previous = last_error("Item", item_code)
    try:
        targets = item_tally_companies(doc)
        if not targets:
            return {"ok": True, "skipped": "no matching Tally company for this item's company"}
        left = json.loads(_text(_cache().hget(_ITEM_LEFT_KEY, item_code)) or "[]")
        targets = [t for t in targets if t in left] or targets
        open_now = list_open_companies()
    except Exception as e:
        set_status("Item", item_code, "Failed", str(e))
        log_failure(f"Tally sync failed: Item {item_code}", e, previous, "Item", item_code)
        return {"ok": False, "error": str(e), "fatal": getattr(e, "fatal", False),
                "company_error": str(e) if getattr(e, "company_error", False) else None}

    results, errors, left = {}, [], []
    for target in targets:
        company = target
        try:
            company = resolve_open(target, open_now)
            results[company] = create_item(doc, company)
        except Exception as e:
            results[company] = f"failed: {e}"
            errors.append(e)
            left.append(target)

    if errors:
        message = "; ".join(f"{c}: {r[len('failed: '):]}" for c, r in results.items() if r.startswith("failed"))
        set_status("Item", item_code, "Failed", message)
        _cache().hset(_ITEM_LEFT_KEY, item_code, json.dumps(left))
        first = errors[0]
        log_failure(f"Tally sync failed: Item {item_code}",
                    TallyError(message, getattr(first, "xml", None), getattr(first, "response", None)),
                    previous, "Item", item_code)
    else:
        set_status("Item", item_code, "Synced")
        _cache().hdel(_ITEM_LEFT_KEY, item_code)
    fatal = bool(errors) and all(getattr(e, "fatal", False) for e in errors) and len(errors) == len(targets)
    company_error = next((str(e) for e in errors if getattr(e, "company_error", False)), None)
    done = [c for c, r in results.items() if not r.startswith("failed")]
    if company_error and (done or len(left) > 1):
        company_error = (f"In Tally now: {', '.join(done) or 'none'}. Still missing in: {', '.join(left)}. "
                         "It is created there by itself after the company is opened in Tally (checked every 10 minutes).")
    return {"ok": not errors, "companies": results, "fatal": fatal, "company_error": company_error, "done": done}


# Items renamed in ERPNext: new name -> the names it had. A company that was closed at that moment still has the old name;
# its stock item is renamed when the item is needed there, instead of creating a second one.
_RENAMED_KEY = "tally_sync_renamed::Item"


def _old_names(name):
    return json.loads(_text(_cache().hget(_RENAMED_KEY, name)) or "[]")


def _name_is_new(name):
    """A new item got a name that another item had before: that name now belongs to the new item."""
    for key in map(_text, _cache().hkeys(_RENAMED_KEY) or []):
        names = _old_names(key)
        if name in names:
            _cache().hset(_RENAMED_KEY, key, json.dumps([n for n in names if n != name]))


def _rename_stock_item(name, company, have_items):
    """True when this company had the item under an earlier name, which is changed now."""
    old = next((n for n in reversed(_old_names(name)) if n.lower() in have_items), None)
    if not old:
        return False
    result, xml, text = import_masters(f'<STOCKITEM NAME="{esc(old)}" ACTION="Alter"><NAME.LIST TYPE="String"><NAME>{esc(name)}</NAME></NAME.LIST></STOCKITEM>', company)
    if not result["ok"]:
        raise TallyError(f"Renaming stock item '{old}' to '{name}' failed: {result['error']}", xml, text)
    log_sync("Item", name, company, "Success", "renamed", f"Stock item renamed '{old}' -> '{name}' in '{company}'.", xml, text)
    return True


@_in_turn
def rename_item(old, new, merge=False):
    """Rename the stock item in every linked company that is open, so its stock and vouchers stay together."""
    if merge:
        log_failure(f"Tally sync failed: Item {new}", TallyError(f"Item '{old}' was merged into '{new}' in ERPNext. Tally still has both: merge them there by hand."), None, "Item", new)
        return
    _cache().hset(_RENAMED_KEY, new, json.dumps([n for n in _old_names(old) if n != new] + [old]))
    _cache().hdel(_RENAMED_KEY, old)
    frappe.db.commit()
    open_now, waiting = [], []
    try:
        open_now = list_open_companies()
    except TallyError:
        pass  # Tally is off: renamed later, see _RENAMED_KEY
    for target in tally_companies() if not _match_map() else list(dict.fromkeys(_match_map().values())):
        try:
            company = resolve_open(target, open_now)
            have = fetch_names("StockItem", company)
            if new.lower() not in have:
                _rename_stock_item(new, company, have)
        except TallyError:
            waiting.append(target)
    if waiting:
        _log(title=f"Tally sync note: Item {new}", reference_doctype="Item", reference_name=new,
             message=f"Renamed from '{old}'. {', '.join(waiting)} could not be reached: it is renamed there when the item is used next.")
        frappe.db.commit()


def create_item(doc, company):
    """Unit and stock group first (if missing), then the stock item. Verified by reading back."""
    have_items = fetch_names("StockItem", company)
    if doc.name.lower() in have_items:
        return "exists"
    if _rename_stock_item(doc.name, company, have_items):
        return "renamed"

    have_units, have_groups = fetch_names("Unit", company), fetch_names("StockGroup", company)
    units, groups, created, unit = [], [], [], doc.stock_uom
    if unit and unit.lower() not in have_units:
        units.append(_unit_xml(unit))
        created.append(f"Unit '{unit}'")
    parent = _stock_group_for(doc.item_group, have_groups, groups, created)

    for label, parts in (("unit", units), ("stock group", groups)):
        if parts:
            result, xml, text = import_masters("".join(parts), company)
            if label == "unit" and _only_ignored(result):  # Tally has this unit, written in another way
                unit, created = _unit_in_tally(unit, company)[0], [c for c in created if not c.startswith("Unit ")]
            elif not result["ok"]:
                raise TallyError(f"Creating {label} in Tally failed: {result['error']}", xml, text)

    result, xml, text = import_masters(item_payload(doc, parent, unit), company)
    if not result["ok"]:
        raise TallyError(result["error"], xml, text)
    if doc.name.lower() not in fetch_names("StockItem", company):
        raise TallyError(f"Tally replied OK but stock item '{doc.name}' is not in company '{company}'.", xml, text)

    action = "created"
    extra = f" (also created {', '.join(created)})" if created else ""
    log_sync("Item", doc.name, company, "Success", action,
             f"Stock item '{doc.name}' {action} in '{company}' and verified in Tally{extra}.", xml, text)
    return action


def item_payload(doc, parent, unit=None):
    """Stock Item as in Tally's screen:
       Name = Item Code, (alias) = Item Name, Under = Item Group, Units = Stock UOM,
       Maintain in batches = No, GST applicability = Applicable, Type of Supply = Goods/Services,
       HSN/SAC = the item's HSN code (if set; otherwise 'As per Company/Stock Group')."""
    names = [doc.name]
    item_name = (doc.get("item_name") or "").strip()
    if item_name and item_name.lower() != doc.name.lower():
        names.append(item_name)  # shows as (alias) in Tally
    name_list = "".join(f"<NAME>{esc(n)}</NAME>" for n in names)
    hsn = (doc.get("gst_hsn_code") or "").strip()
    supply = "Goods" if doc.get("is_stock_item", 1) else "Services"

    parts = [
        f'<STOCKITEM NAME="{esc(doc.name)}" ACTION="Create">',
        f'<NAME.LIST TYPE="String">{name_list}</NAME.LIST>',
        f"<PARENT>{esc(parent)}</PARENT>",
        f"<BASEUNITS>{esc(unit or doc.stock_uom)}</BASEUNITS>",
        "<ISBATCHWISEON>No</ISBATCHWISEON>",
        "<GSTAPPLICABLE>&#4; Applicable</GSTAPPLICABLE>",
        f"<GSTTYPEOFSUPPLY>{supply}</GSTTYPEOFSUPPLY>",
    ]
    if hsn:
        if conf("tally_ledger_format") == "legacy":
            parts.append(
                "<GSTDETAILS.LIST><APPLICABLEFROM>20170701</APPLICABLEFROM>"
                f"<HSNCODE>{esc(hsn)}</HSNCODE></GSTDETAILS.LIST>"
            )
        else:
            parts.append(
                "<HSNDETAILS.LIST><APPLICABLEFROM>20170701</APPLICABLEFROM>"
                "<SRCOFHSNDETAILS>Specify Details Here</SRCOFHSNDETAILS>"
                f"<HSNCODE>{esc(hsn)}</HSNCODE></HSNDETAILS.LIST>"
            )
    parts.append("</STOCKITEM>")
    return "".join(parts)


def _stock_group_for(item_group, have_groups, groups_xml, created, depth=0):
    """Tally stock group name for an ERPNext item group, creating the parent chain if needed.
    The ERPNext root group maps to Tally's Primary (empty parent)."""
    if not item_group or depth > 25:
        return ""
    parent = frappe.db.get_value("Item Group", item_group, "parent_item_group")
    if not parent:
        return ""
    tally_parent = _stock_group_for(parent, have_groups, groups_xml, created, depth + 1)
    if item_group.lower() not in have_groups:
        groups_xml.append(
            f'<STOCKGROUP NAME="{esc(item_group)}" ACTION="Create">'
            f'<NAME.LIST TYPE="String"><NAME>{esc(item_group)}</NAME></NAME.LIST>'
            f"<PARENT>{esc(tally_parent)}</PARENT>"
            "</STOCKGROUP>"
        )
        have_groups.add(item_group.lower())
        created.append(f"Stock Group '{item_group}'")
    return item_group


def _unit_in_tally(uom, company):
    """(the unit's name in Tally, all units there), after Tally ignored its creation. "Nos." counts as "Nos".
    Not found: the ERPNext name is used, and Tally decides when the item is created."""
    there = [row["name"] for row in fetch_objects("Unit", company=company)]
    plain = lambda name: re.sub(r"[\W_]+", "", name).casefold()
    same = [n for n in there if n.casefold() == uom.casefold()] or [n for n in there if plain(uom) and plain(n) == plain(uom)]
    return (same[0] if len(same) == 1 else uom), there


def _unit_xml(uom):
    whole = cint(frappe.db.get_value("UOM", uom, "must_be_whole_number"))
    decimals = 0 if whole else 3
    return (
        f'<UNIT NAME="{esc(uom)}" ACTION="Create">'
        f"<NAME>{esc(uom)}</NAME><ISSIMPLEUNIT>Yes</ISSIMPLEUNIT>"
        f"<DECIMALPLACES>{decimals}</DECIMALPLACES>"
        "</UNIT>"
    )

# ================================================================ 3. SALES INVOICE  ->  Sales voucher, invoice mode

def _already_sent(name):
    try:
        return bool(_cache().hget(_DONE_KEY, name))
    except Exception:
        return False


def _mark_sent(name, voucher_id):
    _cache().hset(_DONE_KEY, name, str(voucher_id or "sent"))


def submitted_values(doc):
    """(data, lines) of an invoice or credit note with ERPNext's own figures, in company currency: what goes to Tally on submit.
    data has the form of the popup's payload. A credit note that returns a whole invoice gets the values which that invoice holds
    in Tally, so that the two cancel out also when the voucher was changed there."""
    for n, row in enumerate(doc.items, 1):
        if not row.item_code:
            raise TallyError(f"Row {n} has no item. Tally needs a stock item in every row.")
    if doc.get("is_return") and doc.get("return_against"):
        back = _return_values(doc)
        if back.get("exact"):
            items = [{"row_id": row.name, "item_code": row.item_code, **back["rows"][row.name]} for row in doc.items]
            for i in items:
                i["amount"] = flt(i["qty"] * i["rate"], 2)
            subtotal, taxes = flt(sum(i["amount"] for i in items), 2), back["exact"]["taxes"]
            data = {"items": items, "subtotal": subtotal, "apply_taxes": bool(taxes), "taxes": [{"row_id": t.name, "amount": a} for t, a in zip(doc.get("taxes") or [], taxes)],
                    "round_off": back["exact"]["round_off"], "grand_total": flt(subtotal + sum(taxes) + back["exact"]["round_off"], 2)}
            return data, configured_lines(doc, data)
    lines, side = voucher_lines(doc), -1 if doc.get("is_return") else 1
    items = [{"row_id": row.name, "item_code": row.item_code, "qty": side * flt(row.qty), "amount": i["amount"],
              "rate": flt(i["amount"] / (side * flt(row.qty)), 2) if flt(row.qty) else 0} for row, i in zip(doc.items, lines["items"])]
    data = {"items": items, "subtotal": flt(sum(i["amount"] for i in items), 2), "apply_taxes": bool(doc.get("taxes")),
            "taxes": [{"row_id": t.name, "amount": side * _tax_amount(t)} for t in doc.get("taxes") or []], "round_off": lines["rounding"], "grand_total": lines["total"]}
    return data, lines


def _tax_amount(row):
    after = row.get("base_tax_amount_after_discount_amount")
    return flt(row.get("base_tax_amount") if after is None else after, 2)


def voucher_lines(doc):
    """ERPNext's amounts in company currency, checked to balance: items + taxes + round-off = invoice total.
    A credit note holds negative figures in ERPNext; here they are positive, the voucher type says that it is a return."""
    side, items, taxes = -1 if doc.get("is_return") else 1, [], {}
    for row in doc.items:
        qty, amount = side * (flt(row.stock_qty) or flt(row.qty)), side * flt(row.base_net_amount, 2)
        items.append({"item": row.item_code, "qty": qty, "uom": row.stock_uom or row.uom, "amount": amount, "rate": amount / qty if qty else 0,
                      "account": row.income_account, "ledger": ledger_for_account(row.income_account, doc.company)})
    for row in doc.get("taxes") or []:
        amount = side * _tax_amount(row)
        if not amount:
            continue
        ledger = ledger_for_account(row.account_head, doc.company)
        entry = taxes.setdefault(ledger, {"ledger": ledger, "account": row.account_head, "amount": 0.0})
        entry["amount"] = flt(entry["amount"] + amount, 2)

    total = side * flt(doc.get("base_rounded_total") or doc.get("base_grand_total"), 2)
    if total <= 0:
        raise TallyError("The total must be more than zero.")
    rounding = flt(total - sum(i["amount"] for i in items) - sum(t["amount"] for t in taxes.values()), 2)
    expected = side * flt(doc.get("base_rounding_adjustment"), 2) if doc.get("base_rounded_total") else 0
    if abs(rounding - expected) > 0.05 + 0.005 * len(items):  # a paisa here and there is the rounding of the rows
        raise TallyError(f"The invoice does not add up for Tally: items, taxes and rounding differ from its total {total:.2f} by {rounding - expected:.2f}.")
    return {"items": items, "taxes": list(taxes.values()), "rounding": rounding, "round_off_ledger": conf("tally_round_off_ledger"), "total": total}


def required_ledgers(lines):
    """[(tally_ledger, erpnext_account, purpose)] that must already exist in Tally."""
    needed = []
    for item in lines["items"]:
        needed.append((item["ledger"], item["account"], "income ledger (under Sales Accounts)"))
    for tax in lines["taxes"]:
        needed.append((tax["ledger"], tax["account"], "tax ledger (under Duties & Taxes)"))
    if lines["rounding"]:
        needed.append((lines["round_off_ledger"], "rounding adjustment", "round-off ledger (under Indirect Expenses)"))
    unique = {}
    for ledger, account, purpose in needed:
        unique.setdefault(ledger.lower(), (ledger, account, purpose))
    return list(unique.values())


def check_invoice_masters(doc, company, lines):
    """Check that the mapped ledgers and the customer are in Tally. Creates nothing. Returns the party ledger name."""
    have = fetch_ledgers(company)

    missing = [f"'{l}' ({purpose}, from '{a}')" for l, a, purpose in required_ledgers(lines) if l.lower() not in have]
    if missing:
        raise _waits(TallyError(
            f"Missing in Tally company '{company}': " + "; ".join(missing)
            + ". Create them in Tally, or type their Tally names on the Ledgers page of SyncGenie."
        ), person=True)

    vtype = _voucher_type(doc)
    if vtype.lower() not in fetch_names("VoucherType", company):
        raise _waits(TallyError(f"Voucher type '{vtype}' does not exist in Tally company '{company}'."), person=True)

    party = customer_ledger(doc.customer, have)
    if not party:
        error = TallyError(_customer_not_there(doc, company))
        error.no_customer = True
        raise error
    return party


def _customer_not_there(doc, company):
    """What the user reads. Saving the customer creates it only in the company of its Lead, so say what is in the way."""
    text = f"Customer '{doc.customer}' was not found in Tally company '{company}'. "
    if conf("tally_customer_rule") != "lead":
        return text + "Open the customer and save it, so that it is created in Tally. Then press Sync here again."
    if conf("tally_customer_rule") == "deal":
        try:
            of = _deal_companies(frappe.get_doc("Customer", doc.customer))
        except TallyError:
            of = []
        todo = ("Open the customer and save it, so that it is created in Tally." if doc.company in of
                else f"None of its CRM Deals has the company '{doc.company}'. Set it in the deal, then save the customer.")
        return f"{text}{todo} Then press Sync here again."
    lead = frappe.db.get_value("Customer", doc.customer, "lead_name")
    of = frappe.db.get_value("Lead", lead, "company") if lead else None
    if not lead:
        todo = f"It has no Lead. Set a Lead of company '{doc.company}' in the customer and save it."
    elif not of:
        todo = f"Its Lead '{lead}' has no Company. Set '{doc.company}' in the Lead, then save the customer."
    elif of != doc.company:
        todo = f"Its Lead '{lead}' belongs to '{of}', so it is created only there. Create this ledger by hand in Tally, or correct the Lead and save the customer."
    else:
        todo = "Open the customer and save it, so that it is created in Tally."
    return f"{text}{todo} Then press Sync here again."


def _voucher_type(doc):
    return conf("tally_credit_note_voucher_type" if doc.get("is_return") else "tally_sales_voucher_type")


def _ledger_entry(ledger, amount, credit_note=False):
    """A tax or round off line. ISDEEMEDPOSITIVE stays on the voucher's own side (No on a sales invoice,
    Yes on a credit note), also when the amount is negative: on the other side, Tally's invoice screen shows the line without its minus sign
    and adds it to the total instead of taking it off."""
    return (
        "<LEDGERENTRIES.LIST>"
        f"<LEDGERNAME>{esc(ledger)}</LEDGERNAME><ISDEEMEDPOSITIVE>{'Yes' if credit_note else 'No'}</ISDEEMEDPOSITIVE>"
        f"<AMOUNT>{fmt_amount(-amount if credit_note else amount)}</AMOUNT>"
        "</LEDGERENTRIES.LIST>"
    )


def sales_invoice_payload(doc, company, party, lines):
    """Sales voucher, or a Credit Note voucher for a return: the same lines with debit and credit swapped."""
    credit = bool(doc.get("is_return"))
    side, party_flag, line_flag = (-1, "No", "Yes") if credit else (1, "Yes", "No")
    vtype = _voucher_type(doc)
    godown = conf("tally_godown")
    date = getdate(doc.posting_date).strftime("%Y%m%d")
    party_amount = fmt_amount(-side * lines["total"])
    against = doc.get("return_against") if credit else None
    against_date = frappe.db.get_value("Sales Invoice", against, "posting_date") if against else None
    reference = against or doc.name
    reference_date = getdate(against_date).strftime("%Y%m%d") if against_date else date

    party_entry = (
        "<LEDGERENTRIES.LIST>"
        f"<LEDGERNAME>{esc(party)}</LEDGERNAME><ISDEEMEDPOSITIVE>{party_flag}</ISDEEMEDPOSITIVE>"
        f"<ISPARTYLEDGER>Yes</ISPARTYLEDGER><AMOUNT>{party_amount}</AMOUNT>"
        f"<BILLALLOCATIONS.LIST><NAME>{esc(reference)}</NAME><BILLTYPE>{'Agst Ref' if against else 'New Ref'}</BILLTYPE>"
        f"<AMOUNT>{party_amount}</AMOUNT></BILLALLOCATIONS.LIST>"
        "</LEDGERENTRIES.LIST>"
    )

    inventory = []
    for item in lines["items"]:
        qty = f"{fmt_number(item['qty'])} {esc(item['uom'])}"
        amount = fmt_amount(side * item["amount"])
        batch = (
            f"<BATCHALLOCATIONS.LIST><GODOWNNAME>{esc(godown)}</GODOWNNAME><AMOUNT>{amount}</AMOUNT>"
            f"<ACTUALQTY>{qty}</ACTUALQTY><BILLEDQTY>{qty}</BILLEDQTY></BATCHALLOCATIONS.LIST>"
            if godown else ""
        )
        inventory.append(
            "<ALLINVENTORYENTRIES.LIST>"
            f"<STOCKITEMNAME>{esc(item['item'])}</STOCKITEMNAME><ISDEEMEDPOSITIVE>{line_flag}</ISDEEMEDPOSITIVE>"
            f"<RATE>{fmt_number(round(item['rate'], 4))}/{esc(item['uom'])}</RATE>"
            f"<AMOUNT>{amount}</AMOUNT><ACTUALQTY>{qty}</ACTUALQTY><BILLEDQTY>{qty}</BILLEDQTY>"
            f"{batch}"
            "<ACCOUNTINGALLOCATIONS.LIST>"
            f"<LEDGERNAME>{esc(item['ledger'])}</LEDGERNAME><ISDEEMEDPOSITIVE>{line_flag}</ISDEEMEDPOSITIVE>"
            f"<AMOUNT>{amount}</AMOUNT>"
            "</ACCOUNTINGALLOCATIONS.LIST>"
            "</ALLINVENTORYENTRIES.LIST>"
        )

    others = [_ledger_entry(t["ledger"], t["amount"], credit) for t in lines["taxes"]]  # Output Tax CGST / SGST ...
    if lines["rounding"]:
        others.append(_ledger_entry(lines["round_off_ledger"], lines["rounding"], credit))  # Round Off

    original = (  # Tally's "Original Invoice Details" of a credit note
        f"<ORIGINVOICEDETAILS.LIST><DATE>{reference_date}</DATE><REFNUM>{esc(against)}</REFNUM></ORIGINVOICEDETAILS.LIST>"
        if against else ""
    )
    remote_id = f"ERPNext-{frappe.local.site}-SINV-{doc.name}"
    voucher = (
        f'<VOUCHER REMOTEID="{esc(remote_id)}" VCHTYPE="{esc(vtype)}" ACTION="Create" OBJVIEW="Invoice Voucher View">'
        f"<DATE>{date}</DATE><EFFECTIVEDATE>{date}</EFFECTIVEDATE>"
        f"<VOUCHERTYPENAME>{esc(vtype)}</VOUCHERTYPENAME>"
        f"<VOUCHERNUMBER>{esc(doc.name)}</VOUCHERNUMBER>"  # used if the voucher type numbering is Manual
        f"<REFERENCE>{esc(reference)}</REFERENCE><REFERENCEDATE>{reference_date}</REFERENCEDATE>"  # credit note: the original invoice
        f"<PARTYLEDGERNAME>{esc(party)}</PARTYLEDGERNAME><PARTYNAME>{esc(party)}</PARTYNAME>"
        f"<BASICBUYERNAME>{esc(doc.customer_name or party)}</BASICBUYERNAME>"
        f"{voucher_address_xml(doc)}{original}"
        "<PERSISTEDVIEW>Invoice Voucher View</PERSISTEDVIEW><ISINVOICE>Yes</ISINVOICE>"
        f"{party_entry}{''.join(inventory)}{''.join(others)}"
        "</VOUCHER>"
    )
    return import_envelope(company, "Vouchers", voucher)

# ================================================================ 3b. SALES INVOICE on submit, or from the popup of the Sync button

_PENDING_KEY = "tally_sync_pending::Sales Invoice"


_SUCCESS_TITLE = "Tally sync success: Sales Invoice "


@frappe.whitelist(methods=["POST"])
def push_configured_invoice(payload):
    """Called by the "Sync" button of a Sales Invoice or credit note (a Sales Invoice with Is Return) with the dialog's payload:
        {sales_invoice_id, customer, items: [{row_id, item_code, qty, rate, amount}], subtotal,
         apply_taxes, taxes: [{row_id, amount}], round_off, grand_total}
    The invoice's Additional Discount is not sent to Tally.
    Quantities and amounts are positive on a credit note too.
    Only the popup's figures go to Tally: rates, taxes, round off and total can all be edited there. ERPNext gives
    the names only (customer, items, units, ledgers, date, number) and is never changed. The server just checks
    that the popup's figures add up, because Tally refuses a voucher that does not balance.
    Reply (read by the client script):
        ok, tally_voucher_id, tally_company, rounded_total, round_off  |  ok False, error, voucher_attempted
        |  ok True, queued True, queue_id, message  (Tally unreachable: sent automatically later)"""
    try:
        data = json.loads(payload) if isinstance(payload, str) else dict(payload or {})
        name = str(data.get("sales_invoice_id") or "").strip()
    except Exception:
        return {"ok": False, "voucher_attempted": False, "error": "The sync payload is not valid JSON."}
    if not name or not frappe.db.exists("Sales Invoice", name):
        return {"ok": False, "voucher_attempted": False, "error": f"Sales Invoice '{name}' not found."}

    doc = frappe.get_doc("Sales Invoice", name)
    if not frappe.has_permission("Sales Invoice", "submit", doc=doc):
        return {"ok": False, "voucher_attempted": False,
                "error": "You need submit permission on Sales Invoice to sync it to Tally."}
    if not enabled("invoices"):
        return {"ok": False, "voucher_attempted": False,
                "error": "Sending invoices to Tally is switched off in SyncGenie, or no plan is chosen there."}
    if cint(data.get("auto")) or not cint(conf("tally_invoice_edit")):  # without the add-on only ERPNext's own figures
        if data.get("items"):
            return {"ok": False, "voucher_attempted": False, "error": "Changing values is switched off in SyncGenie. Reload the page, then press Sync again."}
        data = {"auto": 1, "how": "Sync button"}
    return _push_configured(doc, data)


# ---------------------------------------------------------------- on submit

def _on_submit(doc):
    """Sales Invoice on_submit: sent right after the submit is saved, unless its values may be changed first."""
    if not cint(conf("tally_invoice_edit")) and linked_company(doc.company):
        frappe.enqueue(f"{__name__}.push_submitted_invoice", queue="short", enqueue_after_commit=True, job_id=f"tally::Sales Invoice::{doc.name}", deduplicate=True, name=doc.name)


def push_submitted_invoice(name):
    """Background job. Never twice: it goes through the same checks as the Sync button. Every problem is in the activity."""
    doc = frappe.get_doc("Sales Invoice", name) if frappe.db.exists("Sales Invoice", name) else None
    if not doc or doc.docstatus != 1 or _synced_before(name) and not (voucher_memory(name) or {}).get("cancelled"):
        return {"ok": True, "skipped": "cancelled, deleted or already in Tally"}
    return _push_configured(doc, {"auto": 1}, from_queue=True)


OLD_POPUP = "This is the old Sync popup. Reload the page. If it stays, switch off the old Sync script under Client Script."


def _push_configured(doc, data, from_queue=False):
    """data: the popup's figures, or {"auto": 1} for ERPNext's own. from_queue: nobody is waiting for the answer."""
    frappe.flags.tally_how = (data.get("how") or "Submitted in ERPNext") if data.get("auto") else None
    try:
        return _push(doc, data, from_queue)
    finally:
        frappe.flags.tally_how = None


def _refused(doc, message, log):
    """Not tried, because something is wrong in the document itself."""
    if log:
        previous = last_error("Sales Invoice", doc.name)
        _pending_remove(doc.name)
        set_status("Sales Invoice", doc.name, "Failed", message)
        log_failure(f"Tally sync failed: Sales Invoice {doc.name}", TallyError(message), previous, "Sales Invoice", doc.name)
    return {"ok": False, "voucher_attempted": False, "error": message}


def _push(doc, data, from_queue):
    name, auto = doc.name, cint(data.get("auto"))
    waiting = {k: v for k, v in data.items() if k in ("auto", "how", "_user")} if auto else data  # the figures are read again when it is its turn
    try:
        if doc.docstatus != 1:
            raise TallyError("Only submitted Sales Invoices and credit notes can be synced.")
        if doc.get("is_return") and not doc.get("return_against"):
            raise TallyError(f"Return Against is empty in {name}, so Tally would get no reference invoice. "
                             "Make the credit note from its Sales Invoice (Create > Return / Credit Note).")
        if "taxes" not in data and not auto:
            raise TallyError(OLD_POPUP)
        if _synced_before(name):
            if (voucher_memory(name) or {}).get("cancelled"):  # ERPNext gave the number of a deleted invoice to this one
                raise TallyError(
                    f"Tally still has a cancelled voucher with the number {name}, from an earlier document that was deleted in ERPNext. "
                    "Delete that voucher in Tally, then choose Allow sending again on the Reconciliation page of SyncGenie."
                )
            raise TallyError(
                f"{name} is already in Tally. To send it again, delete that voucher in Tally first, "
                "then choose Allow sending again on the Reconciliation page of SyncGenie."
            )
        if auto:
            figures, lines = submitted_values(doc)
            data = {"sales_invoice_id": name, "customer": doc.customer_name or doc.customer, **figures}
        else:
            lines = configured_lines(doc, data)  # validates the payload; raises on any mismatch
    except TallyError as e:
        return _refused(doc, str(e), log=auto and "already in Tally" not in str(e))

    if not _lock(name):
        return {"ok": False, "voucher_attempted": False,
                "error": f"{name} is being synced right now. Wait a moment and check Tally."}
    attempted, company, xml, turn = False, None, None, False
    try:
        turn = _begin_turn(120 if from_queue else 25)
        frappe.db.commit()  # see what another sync saved while this one was waiting
        if _already_sent(name):
            raise TallyError(f"{name} is already in Tally.")
        company = get_company(doc.company)
        company = resolve_open(company, list_open_companies())
        found = _after_lost_reply(doc, company)
        if found:
            return found
        party = check_invoice_masters(doc, company, lines)  # ledgers and customer: nothing is created when one is missing
        for code in dict.fromkeys(i["item"] for i in lines["items"]):
            create_item(frappe.get_doc("Item", code), company)  # create if missing
        xml = sales_invoice_payload(doc, company, party, lines)
        attempted = True
        _cache().hset(_UNSURE_KEY, name, json.dumps({"total": lines["total"], "by": frappe.session.user, "values": _values(data)}))
        frappe.db.commit()  # known even if this process stops before Tally answers
        try:
            text = post(xml)
        except TallyError as e:
            attempted = bool(getattr(e, "maybe_sent", False))  # refused connection = nothing reached Tally
            if not attempted:
                _cache().hdel(_UNSURE_KEY, name)
            e.xml = xml
            raise
        result = parse_import_response(text)
        _cache().hdel(_UNSURE_KEY, name)  # Tally answered: created, or refused
        if not result["ok"]:
            raise TallyError(result["error"], xml, text)

        voucher_id = str(result.get("lastvchid") or "")
        _mark_sent(name, voucher_id)
        _remember_voucher(name, company=company, voucher_id=voucher_id, cancelled=False, missing=False, values=_values(data), **_sent_now(lines["total"]))
        frappe.db.commit()
        _pending_remove(name)
        set_status("Sales Invoice", name, "Synced")
        log_sync("Sales Invoice", name, company, "Success", "voucher created on submit" if auto else "voucher created from Sync button",
                 f"{_voucher_type(doc)} voucher created in '{company}' (Tally voucher id {voucher_id}).\n"
                 f"Configured values: {_summary(lines)}\nPayload: {json.dumps(data)}", xml, text)
        return {"ok": True, "tally_voucher_id": voucher_id, "voucher_id": voucher_id, "tally_company": company,
                "voucher_type": _voucher_type(doc), "rounded_total": lines["total"], "round_off": lines["rounding"]}
    except Exception as e:
        message = str(e)
        lost = attempted and getattr(e, "maybe_sent", False)  # sent, but no answer: looked for in Tally before it is sent again
        clash = not attempted and "duplicate entry" in message.lower()  # somebody just created the same customer or item
        queue = lost or clash or not attempted and (getattr(e, "fatal", False) or getattr(e, "waits", False)
                                           or from_queue and getattr(e, "no_customer", False))  # already in the queue: it stays there
        person = getattr(e, "person", False) or getattr(e, "no_customer", False)
        if queue:
            _pending_add(name, waiting)
        previous = last_error("Sales Invoice", name) if from_queue else None  # retries: log each error once
        set_status("Sales Invoice", name, "Failed", message)
        title = f"Tally sync {'pending' if queue and not person else 'failed'}: Sales Invoice {name}"
        trace = "" if isinstance(e, TallyError) else "\n\n" + frappe.get_traceback()
        logged = TallyError(f"{message}\n\nPayload: {json.dumps(data)}{trace}",
                            getattr(e, "xml", None) or xml, getattr(e, "response", None))
        log_failure(title, logged, previous and f"{previous}\n\nPayload: {json.dumps(data)}", "Sales Invoice", name)
        if queue:
            if (lost or clash or getattr(e, "busy", False)) and not from_queue:
                _start_queue()
            return {"ok": True, "queued": True, "queue_id": name, "tally_company": company, "stop": bool(getattr(e, "fatal", False)),
                    "message": f"Tally did not answer after {name} was sent. It is looked for in Tally first, and sent again only if it is not there. Nothing to do." if lost
                               else f"{message.rstrip('.')}. {name} is in the queue: it is sent automatically "
                                    + ("in a few minutes." if clash or getattr(e, "busy", False) else "within 10 minutes of this being solved.")}
        return {"ok": False, "voucher_attempted": attempted, "error": message, "tally_company": company}
    finally:
        _end_turn(turn)
        _unlock(name)


def configured_lines(doc, data):
    """The voucher's lines, from the popup's figures only (in paise). Refused when they do not add up:
       amount = qty x rate, subtotal = all amounts, grand total = subtotal + taxes + round off."""
    if (doc.currency or "") != (frappe.get_cached_value("Company", doc.company, "default_currency") or doc.currency):
        raise TallyError("Foreign-currency invoices cannot be synced from the Sync button yet.")
    customer = str(data.get("customer") or "").strip()
    if customer and customer not in (doc.customer, doc.customer_name):
        raise TallyError(f"Payload customer '{customer}' is not this invoice's customer.")

    rows = {row.name: row for row in doc.items}
    sent = data.get("items") or []
    if not sent:
        raise TallyError("No items in the sync payload.")
    items, seen, subtotal = [], set(), 0
    for n, line in enumerate(sent, 1):
        row = rows.get(line.get("row_id"))
        if not row or line.get("item_code") != row.item_code or row.name in seen:
            raise TallyError(f"Item row {n} ({line.get('item_code')}) does not belong to {doc.name}.")
        seen.add(row.name)
        qty_m, rate_p = _scaled(line.get("qty"), 1000, n, "quantity"), _scaled(line.get("rate"), 100, n, "rate")
        if qty_m <= 0 or qty_m > 1_000_000_000 or rate_p > 100_000_000:
            raise TallyError(f"Check quantity and rate in row {n}.")
        amount = (qty_m * rate_p + 500) // 1000
        if _paise(line.get("amount"), f"amount in row {n}") != amount:
            raise TallyError(f"Amount in row {n} does not match qty x rate.")
        subtotal += amount
        qty = qty_m / 1000
        stock_qty = qty * (flt(row.conversion_factor) or 1)
        items.append({
            "item": row.item_code, "qty": stock_qty, "uom": row.stock_uom or row.uom,
            "amount": amount / 100, "rate": (amount / 100) / stock_qty,
            "account": row.income_account, "ledger": ledger_for_account(row.income_account, doc.company),
        })

    shown = {}
    for tax in (data.get("taxes") or []) if data.get("apply_taxes") else []:
        if tax.get("row_id") in shown:
            raise TallyError("A tax row is in the popup twice. Reload the page and try again.")
        shown[tax.get("row_id")] = tax.get("amount")
    rows = list(doc.get("taxes") or []) if data.get("apply_taxes") else []
    if set(shown) != {row.name for row in rows}:
        raise TallyError("The tax rows in the popup are not this invoice's tax rows. Reload the page and try again.")
    taxes, tax_total = [], 0
    for row in rows:
        amount = _paise(shown[row.name], f"tax '{row.account_head}'")
        tax_total += amount
        if amount:
            taxes.append({"ledger": ledger_for_account(row.account_head, doc.company), "account": row.account_head,
                          "amount": amount / 100})

    round_off, total = _paise(data.get("round_off"), "round off"), _paise(data.get("grand_total"), "grand total")
    if _paise(data.get("subtotal"), "subtotal") != subtotal:
        raise TallyError(f"The subtotal in the popup is not the sum of its items ({subtotal / 100:.2f}).")
    if subtotal + tax_total + round_off != total:
        raise TallyError(f"The popup does not add up: items {subtotal / 100:.2f} + taxes {tax_total / 100:.2f} "
                         f"+ round off {round_off / 100:.2f} is not {total / 100:.2f}.")
    if total <= 0:
        raise TallyError("The total must be more than zero.")

    _apply_ledger_names(data, items + taxes)
    return {
        "items": items,
        "taxes": taxes,
        "rounding": round_off / 100,
        "round_off_ledger": conf("tally_round_off_ledger"),
        "total": total / 100,
    }


_UNSURE_KEY = "tally_sync_unsure::Sales Invoice"  # sent, but Tally's reply never came


def _sent_now(total, by=None):
    return {"sent": total, "sent_at": str(now_datetime())[:19], "sent_by": by or frappe.flags.get("tally_user") or frappe.session.user}


def _after_lost_reply(doc, company):
    """The last try had no answer: look in Tally first. If the voucher is there, it is remembered and not sent again."""
    unsure = _text(_cache().hget(_UNSURE_KEY, doc.name))
    if not unsure:
        return None
    voucher = _find_voucher(doc, company, {})
    if not voucher:
        return None  # it never arrived: send it now
    unsure = json.loads(unsure)
    _mark_sent(doc.name, voucher["id"])
    _remember_voucher(doc.name, company=company, voucher_id=voucher["id"], cancelled=voucher["cancelled"], missing=False, values=unsure.get("values"),
                      **_sent_now(unsure.get("total"), unsure.get("by")))
    _cache().hdel(_UNSURE_KEY, doc.name)
    _pending_remove(doc.name)
    set_status("Sales Invoice", doc.name, "Synced")
    frappe.db.commit()
    log_sync("Sales Invoice", doc.name, company, "Success", "voucher created from Sync button",
             f"{_voucher_type(doc)} voucher found in '{company}' (Tally voucher id {voucher['id']}): the earlier try had reached Tally, "
             f"so it was not sent again; total {unsure.get('total')}")
    return {"ok": True, "recovered": True, "tally_voucher_id": voucher["id"], "voucher_id": voucher["id"], "tally_company": company,
            "voucher_type": _voucher_type(doc), "rounded_total": unsure.get("total"), "round_off": 0}


def check_lost_replies():
    """Scheduler: invoices whose reply was lost. Found in Tally: remembered. Not found: the user presses Sync again."""
    for name in _cache().hkeys(_UNSURE_KEY):
        if not frappe.db.exists("Sales Invoice", name):
            _cache().hdel(_UNSURE_KEY, name)
            continue
        if not _lock(name):
            continue
        try:
            doc = frappe.get_doc("Sales Invoice", name)
            _after_lost_reply(doc, resolve_open(get_company(doc.company), list_open_companies()))
        except TallyError:
            pass  # Tally is not available: next round
        finally:
            _unlock(name)


@frappe.whitelist()
def linked_company(company):
    """Tally name an ERPNext company is linked to, or "" when it is not. Shown in the Sync popup; Tally is not contacted."""
    try:
        return match_target(company) if _match_map() else (_company_map() or {}).get(company) or conf("tally_company") or ""
    except TallyError:
        return ""


def _apply_ledger_names(data, lines):
    """Ledger names set in the Client Script: {"ERPNext account": "Tally ledger"}. These win over tally_ledger_map."""
    names = data.get("tally_ledgers") or {}
    if not isinstance(names, dict) or not all(isinstance(v, str) and v.strip() for v in names.values()):
        raise TallyError("tally_ledgers in the Client Script must be {\"ERPNext account\": \"Tally ledger\"}.")
    for line in lines:
        line["ledger"] = names.get(line["account"], line["ledger"]).strip()


def _scaled(value, factor, n, label):
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise TallyError(f"Check {label} in row {n}.")
    scaled = int(number * factor + (0.5 if number >= 0 else -0.5))
    if number < 0 or abs(number * factor - scaled) > 1e-6:
        raise TallyError(f"Check {label} in row {n}.")
    return scaled


def _paise(value, label):
    try:
        number = float(value)
        return int(number * 100 + (0.5 if number >= 0 else -0.5))
    except (TypeError, ValueError, OverflowError):
        raise TallyError(f"The {label} in the popup is missing or not a number.")


def _summary(lines):
    items = ", ".join(f"{i['item']} {i['qty']:g} {i['uom']} = {i['amount']:.2f}" for i in lines["items"])
    taxes = ", ".join(f"{t['ledger']} {t['amount']:.2f}" for t in lines["taxes"]) or "no GST"
    return f"{items}; {taxes}; round off {lines['rounding']:.2f}; total {lines['total']:.2f}"


def _synced_before(name):
    """Already sent: remembered in the cache, or a success entry in the Error Log (survives restarts)."""
    if _already_sent(name):
        return True
    return bool(frappe.db.exists("Error Log", {"method": ["like", f"{_SUCCESS_TITLE}{name} ->%"]}))


def allow_resync(invoice):
    """After deleting the voucher in Tally: let the Sync button send this invoice again (see api.allow_resync)."""
    count = _forget(invoice)
    frappe.db.commit()
    return f"{invoice}: can be synced again ({count} earlier success log(s) marked)."


def _forget(invoice):
    """Forget that this invoice is in Tally. No commit here."""
    try:
        _cache().hdel(_DONE_KEY, invoice)
        _cache().hdel(_VOUCHER_KEY, invoice)
        _cache().hdel(_UNSURE_KEY, invoice)
    except Exception:
        pass
    logs = frappe.get_all("Error Log", filters={"method": ["like", f"{_SUCCESS_TITLE}{invoice} ->%"]}, pluck="name")
    for log in logs:  # keep the history, but mark it so it no longer blocks
        title = frappe.db.get_value("Error Log", log, "method")
        frappe.db.set_value("Error Log", log, "method",
                            title.replace("Tally sync success:", "Tally sync success (resync allowed):", 1),
                            update_modified=False)
    return len(logs)


def _lock(name):
    """One sync per invoice at a time (double clicks, two users, the retry job)."""
    try:
        cache = _cache()
        key = cache.make_key(f"tally_sync_lock::{name}") if hasattr(cache, "make_key") else f"tally_sync_lock::{name}"
        return bool(cache.set(key, 1, nx=True, ex=180))
    except Exception:
        return True


def _unlock(name):
    try:
        cache = _cache()
        key = cache.make_key(f"tally_sync_lock::{name}") if hasattr(cache, "make_key") else f"tally_sync_lock::{name}"
        cache.delete(key)
    except Exception:
        pass


def _pending_add(name, data):
    try:
        _cache().hset(_PENDING_KEY, name, json.dumps({**data, "_user": data.get("_user") or frappe.flags.get("tally_user") or frappe.session.user}))
    except Exception:
        pass


def _pending_remove(name):
    try:
        _cache().hdel(_PENDING_KEY, name)
    except Exception:
        pass


def _start_queue():
    """Send the queue now, in the background, instead of at the next 10-minute round."""
    try:
        frappe.enqueue(f"{__name__}.retry_pending_invoices", queue="long", enqueue_after_commit=True, job_id="tally::queue", deduplicate=True)
    except Exception:
        pass  # the 10-minute job sends it


def retry_pending_invoices():
    """Scheduler, and right after a clash: send the invoices in the queue, also those added meanwhile. One that has to wait
    (its company is closed, a ledger is missing) does not hold up the others; only when Tally does not answer it stops."""
    cache, done = _cache(), set()
    while True:
        names = [n for n in map(_text, cache.hkeys(_PENDING_KEY) or []) if n not in done]
        if not names:
            return
        name = names[0]
        done.add(name)
        raw = cache.hget(_PENDING_KEY, name)
        if not raw or not frappe.db.exists("Sales Invoice", name):
            _pending_remove(name)
            continue
        waiting = json.loads(raw)
        frappe.flags.tally_user = waiting.pop("_user", None)
        try:
            result = _push_configured(frappe.get_doc("Sales Invoice", name), waiting, from_queue=True)
        finally:
            frappe.flags.tally_user = None
        if result.get("stop"):
            return  # Tally does not answer: next round
        if result.get("queued"):
            continue  # it stays in the queue
        if not result.get("ok") and not result.get("voucher_attempted") and "already in Tally" in result.get("error", ""):
            _pending_remove(name)
        if result.get("error") == OLD_POPUP:  # queued by the old popup: tell the user to press Sync again
            _pending_remove(name)
            log_failure(f"Tally sync failed: Sales Invoice {name}",
                        TallyError("It was waiting for Tally in the old popup's format. Press Sync on it again."), None, "Sales Invoice", name)

# ================================================================ 3c. SALES INVOICE / CREDIT NOTE cancelled or deleted in ERPNext
#
#   Two add-ons, each with its own switch. Switched off, the voucher stays as it is in Tally, and the activity says so.
#   Cancelled in ERPNext  ->  the voucher is cancelled in Tally at once (background job).
#   Deleted in ERPNext    ->  the form asks first: cancel or delete the voucher in Tally. The answer is
#                             carried out while ERPNext deletes; if Tally refuses, nothing is deleted in ERPNext.

_VOUCHER_KEY = "tally_sync_voucher::Sales Invoice"  # invoice -> {company, voucher_id, cancelled, missing}
_CANCEL_KEY = "tally_sync_cancel::Sales Invoice"  # cancellations waiting for Tally: invoice -> user


def voucher_memory(name):
    """What is known about an invoice's voucher without asking Tally: {company, voucher_id, cancelled}, or None if
    it was never sent. From the cache, else from the success entries in the Error Log."""
    try:
        known = _text(_cache().hget(_VOUCHER_KEY, name))
        if known:
            return json.loads(known)
    except Exception:
        pass
    logs = frappe.get_all("Error Log", filters={"method": ["like", f"{_SUCCESS_TITLE}{name} ->%"]},
                          fields=["method", "error"], order_by="creation desc")
    memory = {"company": None, "voucher_id": None, "cancelled": False}
    for log in logs:
        title = re.search(r" -> (.*) \(([^()]*)", log.method or "")
        number = re.search(r"voucher id (\d+)", log.error or "")
        if title and not memory["company"]:
            memory["company"], memory["cancelled"] = title.group(1), title.group(2).startswith("voucher cancelled")
        if number and not memory["voucher_id"]:
            memory["voucher_id"] = number.group(1)
    try:
        sent = _text(_cache().hget(_DONE_KEY, name))
    except Exception:
        sent = None
    if sent and not memory["voucher_id"] and str(sent).isdigit():
        memory["voucher_id"] = str(sent)
    return memory if logs or sent else None


def _remember_voucher(name, **values):
    try:
        _cache().hset(_VOUCHER_KEY, name, json.dumps({**(voucher_memory(name) or {}), **values}))
    except Exception:
        pass


def _day_vouchers(company, start, end, master_id=None):
    """Vouchers of a company between two dates (only the one with this Master ID, if given). Reads only."""
    only = (
        "<FILTERS>TSThisVoucher</FILTERS></COLLECTION>"
        f'<SYSTEM TYPE="Formulae" NAME="TSThisVoucher">$MasterID = {int(master_id)}</SYSTEM>'
        if master_id else "</COLLECTION>"
    )
    xml = (
        "<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST>"
        "<TYPE>Collection</TYPE><ID>TSVouchers</ID></HEADER><BODY><DESC>"
        f"<STATICVARIABLES><SVCURRENTCOMPANY>{esc(company)}</SVCURRENTCOMPANY>"
        f'<SVFROMDATE TYPE="Date">{start:%Y%m%d}</SVFROMDATE><SVTODATE TYPE="Date">{end:%Y%m%d}</SVTODATE>'
        "<SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT></STATICVARIABLES>"
        '<TDL><TDLMESSAGE><COLLECTION NAME="TSVouchers" ISMODIFY="No"><TYPE>Voucher</TYPE>'
        "<FETCH>MasterID, Date, VoucherNumber, Reference, VoucherTypeName, IsCancelled</FETCH>"
        f"{only}</TDLMESSAGE></TDL></DESC></BODY></ENVELOPE>"
    )
    text = post(xml)
    if "<LINEERROR>" in text:
        raise TallyError(f"Tally could not list its vouchers: {parse_import_response(text).get('error')}", xml, text)
    try:
        collection = ET.fromstring(_clean(text)).find(".//COLLECTION")
    except ET.ParseError:
        collection = None
    if collection is None:
        raise TallyError("Tally did not return its vouchers.", xml, text)
    read = lambda el, tag: (el.findtext(tag) or "").strip()
    return [
        {"id": read(el, "MASTERID"), "date": read(el, "DATE"), "number": read(el, "VOUCHERNUMBER"),
         "reference": read(el, "REFERENCE"), "type": read(el, "VOUCHERTYPENAME") or el.get("VCHTYPE") or "",
         "remote_id": el.get("REMOTEID") or "", "cancelled": read(el, "ISCANCELLED") == "Yes"}
        for el in collection.iter("VOUCHER")
    ]


def _find_voucher(doc, company, memory):
    """This invoice's voucher in Tally, or None. The Master ID alone is not trusted: the voucher type and the
    invoice number (or reference) have to match too, so that another voucher is never cancelled or deleted."""
    vtype, date = _voucher_type(doc).casefold(), getdate(doc.posting_date)
    master_id = memory.get("voucher_id")
    remote_id = f"ERPNext-{frappe.local.site}-SINV-{doc.name}"

    def is_it(v):
        if v["type"].casefold() != vtype:
            return False
        named = v["remote_id"] == remote_id or v["number"].casefold() == doc.name.casefold() or (
            not doc.get("is_return") and v["reference"].casefold() == doc.name.casefold())
        if not master_id:
            return named
        if v["id"] != str(master_id):
            return False
        against = (doc.get("return_against") or "").casefold()
        return named or bool(against and v["reference"].casefold() == against) or (
            v["cancelled"] and company == memory.get("company"))  # a cancelled voucher may lose its reference

    found = [v for v in _day_vouchers(company, date, date) if is_it(v)]
    if not found and master_id:  # its date was changed in Tally
        year = getdate(f"{date.year - 1}-01-01"), getdate(f"{date.year + 1}-12-31")
        other = _day_vouchers(company, *year, master_id=master_id)
        found = [v for v in other if is_it(v)]
        if other and not found:
            raise TallyError(f"Voucher id {master_id} in Tally company '{company}' is not {doc.name} any more "
                             f"({other[0]['type']} {other[0]['number']}). Nothing was changed. Please correct it in Tally by hand.")
    if len(found) > 1:
        raise TallyError(f"Tally company '{company}' has {len(found)} vouchers for {doc.name}. Nothing was changed. "
                         "Please correct them in Tally by hand.")
    return found[0] if found else None


def _change_voucher(doc, action, memory):
    """Cancel or Delete this invoice's voucher in Tally, then read Tally again to be sure.
    Returns {outcome: "done" / "already" (was cancelled) / "missing", company, voucher_id, xml, text}."""
    company = memory.get("company")
    if company:
        if company not in list_open_companies():
            raise _company_error(f"Company '{company}' is not open in Tally.")
    else:
        company = resolve_open(get_company(doc.company), list_open_companies())
    voucher = _find_voucher(doc, company, memory)
    result = {"company": company, "voucher_id": (voucher or memory).get("id" if voucher else "voucher_id"), "xml": None, "text": None}
    if not voucher:
        return {**result, "outcome": "missing"}
    if action == "Cancel" and voucher["cancelled"]:
        return {**result, "outcome": "already"}
    xml, text = act_on_voucher(company, voucher, action, doc.name, getdate(doc.posting_date))
    return {**result, "outcome": "done", "xml": xml, "text": text}


def act_on_voucher(company, voucher, action, name, day):
    """Cancel or Delete one voucher that was just read from Tally (a row of _day_vouchers). Returns (xml, reply) when Tally has done it."""
    if not voucher["id"].isdigit():
        raise TallyError(f"Tally did not give the Master ID of {name}. Nothing was changed.")
    date = getdate(f"{voucher['date'][:4]}-{voucher['date'][4:6]}-{voucher['date'][6:8]}") if re.fullmatch(r"\d{8}", voucher["date"]) else day
    tags = [("Master ID", voucher["id"])]
    same = [v for v in _day_vouchers(company, date, date)
            if v["type"] == voucher["type"] and v["number"].casefold() == voucher["number"].casefold()]
    if voucher["number"] and len(same) == 1:
        tags.append(("Voucher Number", voucher["number"]))  # second try, only when no other voucher has this number
    tried = []
    for tag, value in tags:
        # Tally refuses an empty voucher ("Cannot process 'empty' object"), so its own date and type are inside
        xml = import_envelope(
            company, "Vouchers",
            f'<VOUCHER DATE="{date:%d-%b-%Y}" TAGNAME="{tag}" TAGVALUE="{esc(value)}" '
            f'VCHTYPE="{esc(voucher["type"])}" ACTION="{action}">'
            f'<DATE>{date:%Y%m%d}</DATE><VOUCHERTYPENAME>{esc(voucher["type"])}</VOUCHERTYPENAME></VOUCHER>',
        )
        text = post(xml)
        now = next((v for v in _day_vouchers(company, date, date, voucher["id"]) if v["id"] == voucher["id"]), None)
        if now["cancelled"] if action == "Cancel" and now else action == "Delete" and now is None:
            return xml, text
        tried.append((parse_import_response(text).get("error") or f"Tally replied OK, but the voucher of {name} is unchanged.", xml, text))
    raise TallyError(tried[0][0], "\n\n".join(t[1] for t in tried), "\n\n".join(t[2] for t in tried))


def _wait_lock(name):
    for _ in range(120):  # up to 30 seconds
        if _lock(name):
            return True
        time.sleep(0.25)
    return False


def _label(doc):
    return "Credit Note" if doc.get("is_return") else "Sales Invoice"


def _on_cancel(doc):
    """Sales Invoice on_cancel: ERPNext is not held up; the voucher is cancelled right after the cancellation is saved."""
    if not cint(conf("tally_invoice_cancel")):
        _pending_remove(doc.name)  # it was still waiting to be sent: not any more
        set_status("Sales Invoice", doc.name, "Synced")
        return _stays(doc, "cancelled")
    frappe.enqueue(f"{__name__}.cancel_voucher", queue="short", enqueue_after_commit=True, name=doc.name)
    memory = voucher_memory(doc.name)
    if memory and not memory.get("cancelled"):
        frappe.msgprint(f"{doc.name} is being cancelled in Tally too...", alert=True, indicator="blue")


def _stays(doc, what, later=False):
    """The add-on is off: a line in the activity, because ERPNext and Tally now differ."""
    memory = voucher_memory(doc.name)
    if memory and not memory.get("missing") and not memory.get("cancelled"):
        from syncgenie import activity

        activity.add(later=later, action="note", document_type=_label(doc), document=doc.name, party=doc.get("customer_name") or doc.customer, company=doc.company,
                     tally_company=memory.get("company") or "", voucher_id=memory.get("voucher_id") or "", how=f"{what.title()} in ERPNext",
                     message=f"{what.title()} in ERPNext only. Its voucher stays in Tally, because {'Delete' if what == 'deleted' else 'Cancel'} in Tally is switched off.")


def cancel_voucher(name, user=None):
    """Background job: cancel the voucher of a cancelled invoice. user is given only on a retry."""
    retry, user = bool(user), user or frappe.session.user
    _pending_remove(name)  # it was still waiting to be sent: not any more
    doc = frappe.get_doc("Sales Invoice", name) if frappe.db.exists("Sales Invoice", name) else None
    if not doc or doc.docstatus != 2:
        _cache().hdel(_CANCEL_KEY, name)
        return {"ok": True, "skipped": "not a cancelled invoice"}
    memory = voucher_memory(name)
    if not memory and not linked_company(doc.company):
        return {"ok": True, "skipped": "never sent, and its company is not linked"}

    locked = _wait_lock(name)
    try:
        if not locked:
            raise TallyError(f"{name} is being synced right now.", fatal=True)
        frappe.db.commit()  # see what the other one saved
        memory = voucher_memory(name)  # a sync that was running may have just finished
        done = _change_voucher(doc, "Cancel", memory or {})
    except Exception as e:
        wait = getattr(e, "fatal", False) or getattr(e, "company_error", False)
        if wait:
            _cache().hset(_CANCEL_KEY, name, user)
        else:
            _cache().hdel(_CANCEL_KEY, name)
        if not retry or not wait:
            log_failure(f"Tally sync {'pending' if wait else 'failed'}: Cancel {name}", e, None, "Sales Invoice", name)
        return {"ok": False, "queued": wait, "error": str(e)}
    finally:
        if locked:
            _unlock(name)

    _cache().hdel(_CANCEL_KEY, name)
    if done["outcome"] == "missing":
        if memory:
            _remember_voucher(name, missing=True)
            _log(title=f"Tally sync note: Cancel {name}", message=f"Cancelled in ERPNext. Its voucher was not found in '{done['company']}', so there was nothing to cancel. Was it deleted there by hand?")
        return {"ok": True, **done}
    _remember_voucher(name, company=done["company"], voucher_id=done["voucher_id"], cancelled=True)
    if done["outcome"] == "done":
        log_sync("Sales Invoice", name, done["company"], "Success", "voucher cancelled",
                 f"{_voucher_type(doc)} voucher cancelled in '{done['company']}' (Tally voucher id {done['voucher_id']}).",
                 done["xml"], done["text"])
    return {"ok": True, **done}


def retry_cancels():
    """Scheduler: cancellations that were waiting for Tally."""
    try:
        names = [_text(n) for n in _cache().hkeys(_CANCEL_KEY) or []]
    except Exception:
        return
    for name in names:
        cancel_voucher(name, user=_text(_cache().hget(_CANCEL_KEY, name)))


def _choice_key(name):
    key = f"tally_sync_delete::{frappe.session.user}::{name}"
    cache = _cache()
    return cache.make_key(key) if hasattr(cache, "make_key") else key


def _values(data):
    """The confirmed popup figures, as kept with the invoice: {items: {row: [qty, rate]}, taxes: {row: amount} or None, round_off}."""
    return {"items": {i["row_id"]: [abs(flt(i["qty"])), abs(flt(i["rate"]))] for i in data["items"]},
            "whole": all(abs(flt(i["qty"]) * flt(i["rate"]) - flt(i["amount"])) < 0.0051 for i in data["items"]),  # rates of more than two decimals: not exact
            "taxes": {t["row_id"]: flt(t["amount"]) for t in data.get("taxes") or []} if data.get("apply_taxes") else None,
            "round_off": flt(data.get("round_off"))}


def sent_values(doc):
    """What was sent to Tally for this invoice: {items: {row name: [qty, rate]}, taxes: [amount, ...] or None, round_off}, or None.
    Invoices sent before version 2.3 have it in their activity only."""
    memory, waiting = voucher_memory(doc.name), json.loads(_text(_cache().hget(_PENDING_KEY, doc.name)) or "{}")
    if waiting.get("auto"):
        waiting = submitted_values(doc)[0]
    sent = _values(waiting) if waiting.get("items") else (memory or {}).get("values")
    if not sent and memory:
        for details in frappe.get_all("SyncGenie Activity", filters={"document": doc.name, "action": "created"}, pluck="details", order_by="time desc"):
            found = re.search(r"^Payload: (\{.*\})$", details or "", re.M)
            if found and "taxes" in json.loads(found.group(1)):
                sent = _values(json.loads(found.group(1)))
                break
    if not sent:
        return None
    return {**sent, "taxes": None if sent["taxes"] is None else [flt(sent["taxes"].get(t.name)) for t in doc.get("taxes") or []] or None}


def tally_values(doc):
    """What this invoice holds in Tally now, also when it was changed there by hand. Same form as sent_values. Reads only.
    whole = False: something in the voucher is not from this invoice, so its totals are not used for a credit note."""
    memory = voucher_memory(doc.name)
    if not memory or memory.get("missing"):
        raise TallyError(f"{doc.name} is not in Tally")
    company = memory.get("company")
    if not company:
        company = resolve_open(get_company(doc.company), list_open_companies())
    elif company not in list_open_companies():
        raise TallyError(f"company '{company}' is not open in Tally")
    voucher = _find_voucher(doc, company, memory)
    if not voucher or voucher["cancelled"]:
        raise TallyError(f"{doc.name} is {'cancelled' if voucher else 'not there any more'} in Tally")

    day = voucher["date"] if re.fullmatch(r"\d{8}", voucher["date"]) else getdate(doc.posting_date).strftime("%Y%m%d")
    text = post(
        "<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST>"
        "<TYPE>Collection</TYPE><ID>TSVoucherValues</ID></HEADER><BODY><DESC>"
        f"<STATICVARIABLES><SVCURRENTCOMPANY>{esc(company)}</SVCURRENTCOMPANY>"
        f'<SVFROMDATE TYPE="Date">{day}</SVFROMDATE><SVTODATE TYPE="Date">{day}</SVTODATE>'
        "<SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT></STATICVARIABLES>"
        '<TDL><TDLMESSAGE><COLLECTION NAME="TSVoucherValues" ISMODIFY="No"><TYPE>Voucher</TYPE>'
        "<FETCH>MasterID, AllInventoryEntries, LedgerEntries, AllLedgerEntries</FETCH>"
        f'<FILTERS>TSThisVoucher</FILTERS></COLLECTION><SYSTEM TYPE="Formulae" NAME="TSThisVoucher">$MasterID = {int(voucher["id"])}</SYSTEM>'
        "</TDLMESSAGE></TDL></DESC></BODY></ENVELOPE>"
    )

    def lists(el, *tags):  # Tally can give the same lines under two names: use one
        return next((found for found in (el.findall(tag) for tag in tags) if found), [])

    def number(el, tag):  # "-500.00", " 2.50 Nos"
        found = re.match(r"\s*(-?[\d,]*\.?\d+)", el.findtext(tag) or "")
        return float(found.group(1).replace(",", "")) if found else 0.0

    try:
        # by its ID: Tally's reply starts with a statistics block that has a <VOUCHER> tag too
        el = next((v for v in ET.fromstring(_clean(text)).iter("VOUCHER") if (v.findtext("MASTERID") or "").strip() == voucher["id"]), None)
    except ET.ParseError:
        el = None
    lines = [] if el is None else [
        {"item": (x.findtext("STOCKITEMNAME") or "").strip().casefold(), "qty": abs(number(x, "BILLEDQTY") or number(x, "ACTUALQTY")), "amount": abs(number(x, "AMOUNT"))}
        for x in lists(el, "ALLINVENTORYENTRIES.LIST", "INVENTORYENTRIES.LIST")]
    items, whole = {}, True
    for row in doc.items:
        line = next((x for x in lines if x["item"] == row.item_code.casefold()), None)
        qty = round(line["qty"] / (flt(row.conversion_factor) or 1), 3) if line else 0
        if not qty:
            whole = False
            continue
        lines.remove(line)
        items[row.name] = (qty, round(line["amount"] / qty, 2))
        whole = whole and abs(items[row.name][1] * qty - line["amount"]) < 0.0051
    if not items:
        _log(f"Tally sync note: Sales Invoice {doc.name}", _details("Tally's reply has no items of this invoice.", None, text[:50000]), reference_doctype="Sales Invoice", reference_name=doc.name)
        frappe.db.commit()
        raise TallyError(f"Tally did not give the items of {doc.name}")

    ledgers = [[(x.findtext("LEDGERNAME") or "").strip().casefold(), number(x, "AMOUNT")]
               for x in lists(el, "LEDGERENTRIES.LIST", "ALLLEDGERENTRIES.LIST") if (x.findtext("ISPARTYLEDGER") or "").strip() != "Yes"]
    party = (el.findtext("PARTYLEDGERNAME") or "").strip().casefold()
    ledgers = [x for x in ledgers if not party or x[0] != party]

    def take(name):
        found = next((x for x in ledgers if x[0] == name.casefold()), None)
        if found:
            ledgers.remove(found)
        return found and round(found[1], 2)

    taxes = [take(ledger_for_account(t.account_head, doc.company)) for t in doc.get("taxes") or []]
    round_off = take(conf("tally_round_off_ledger")) or 0
    return {"items": items, "taxes": [t or 0 for t in taxes] if any(taxes) else None, "round_off": round_off,
            "whole": whole and not lines and not ledgers}


@frappe.whitelist()
def return_values(credit_note):
    """For the popup of a credit note: the figures its sales invoice holds in Tally now, not the ones in ERPNext. When Tally
    cannot be read, the figures that were sent. The user is told which of the two it is (live, reason).
    rows: {credit note row: {qty, rate}}. A row returned completely gets the quantity that was sent; a part keeps its own.
    exact: {taxes, round_off} when the whole invoice is returned, so that the credit note is equal to the invoice."""
    doc = frappe.get_doc("Sales Invoice", credit_note)
    frappe.has_permission("Sales Invoice", "read", doc=doc, throw=True)
    return _return_values(doc)


def _return_values(doc):
    if not cint(conf("tally_return_values")):
        return {"off": True}  # the popup starts with the ERPNext figures
    against = doc.get("return_against")
    if not doc.get("is_return") or not against or not frappe.db.exists("Sales Invoice", against):
        return {}
    invoice = frappe.get_doc("Sales Invoice", against)
    sent, reason = None, ""
    try:
        if not enabled("invoices"):
            raise TallyError("invoice sync is switched off")
        _turn.timeout = 10  # somebody is waiting for the popup
        sent = tally_values(invoice)
    except Exception as e:
        reason = str(e) if isinstance(e, TallyError) else f"{type(e).__name__}: {e}"
    finally:
        _turn.timeout = None
    live = bool(sent)
    sent = sent or sent_values(invoice)
    if not sent:
        return {"invoice": against, "found": False, "reason": reason}
    sold, rows, complete = {row.name: row for row in invoice.items}, {}, []
    for row in doc.items:
        origin = sold.get(row.get("sales_invoice_item"))
        if not origin:  # the link is empty: only when the item is in the invoice once
            same = [s for s in invoice.items if s.item_code == row.item_code]
            origin = same[0] if len(same) == 1 else None
        if not origin or origin.item_code != row.item_code or (origin.get("uom") or "") != (row.get("uom") or "") or origin.name not in sent["items"]:
            continue
        qty, rate = sent["items"][origin.name]
        whole = abs(flt(row.qty)) == abs(flt(origin.qty))
        rows[row.name] = {"qty": qty if whole else min(abs(flt(row.qty)), qty), "rate": rate}
        if whole:
            complete.append(origin.name)
    heads = lambda d: [t.account_head for t in d.get("taxes") or []]
    all_back = sent.get("whole", True) and sorted(complete) == sorted(sent["items"]) and len(rows) == len(doc.items) and heads(doc) == heads(invoice)
    return {"invoice": against, "found": True, "live": live, "reason": reason, "rows": rows, "apply_taxes": sent["taxes"] is not None,
            "exact": {"taxes": sent["taxes"] or [], "round_off": sent["round_off"]} if all_back else None}


@frappe.whitelist()
def voucher_state(invoice):
    """For the Client Script (status text, and before a delete): is this invoice in Tally, or waiting? Tally is not contacted."""
    frappe.has_permission("Sales Invoice", "read", doc=invoice, throw=True)
    state, waits = _voucher_state(invoice), lambda key: bool(_cache().hget(key, invoice))
    return {**state, "edit": cint(conf("tally_invoice_edit")), "waiting": waits(_PENDING_KEY), "cancel_waiting": waits(_CANCEL_KEY), "reason": last_error("Sales Invoice", invoice) or ""}


def _voucher_state(invoice):
    memory = voucher_memory(invoice) if enabled("invoices") else None
    if not memory or memory.get("missing"):
        return {"in_tally": False}
    return {"in_tally": True, "delete": cint(conf("tally_invoice_delete")), "company": memory.get("company") or "", "voucher_id": memory.get("voucher_id") or "",
            "cancelled": bool(memory.get("cancelled"))}


@frappe.whitelist(methods=["POST"])
def choose_tally_action(invoice, action):
    """The user's answer before a delete: "cancel" or "delete" the voucher in Tally. Kept for 10 minutes."""
    if action not in ("cancel", "delete"):
        frappe.throw("Choose cancel or delete.")
    frappe.has_permission("Sales Invoice", "delete", doc=invoice, throw=True)
    _cache().set(_choice_key(invoice), action, ex=600)
    return {"ok": True}


def _on_trash(doc):
    """Sales Invoice on_trash: no delete without the user's answer when the invoice is in Tally."""
    if cint(conf("tally_invoice_delete")) and _voucher_state(doc.name)["in_tally"] and not _text(_cache().get(_choice_key(doc.name))):
        frappe.throw(
            f"{doc.name} is in Tally. Open it and use Menu > Delete there: you will be asked whether to cancel or "
            "delete it in Tally. Nothing was deleted.",
            title="Choose what happens in Tally",
        )


def _after_delete(doc):
    """Sales Invoice after_delete, inside the same database transaction: an error here undoes the delete in ERPNext.
    No commit in here, for the same reason; the log entries are inserted later by Frappe (defer_insert)."""
    name = doc.name
    _pending_remove(name)
    _cache().hdel(f"{_FAILED_KEY}::Sales Invoice", name)
    if not cint(conf("tally_invoice_delete")):
        return _stays(doc, "deleted", later=True)
    action = _text(_cache().get(_choice_key(name)))
    memory = voucher_memory(name) if action else None
    if not memory or memory.get("missing"):
        return
    label, where = _label(doc), escape_html(memory.get("company") or "Tally")
    if action == "cancel" and memory.get("cancelled"):
        _cache().delete(_choice_key(name))
        frappe.msgprint(f"{label} <b>{escape_html(name)}</b> is deleted in ERPNext. It stays as a cancelled voucher in <b>{where}</b>.",
                        title="Deleted in ERPNext", indicator="green")
        return

    locked = _lock(name)
    try:
        if not locked:
            raise TallyError(f"{name} is being synced right now. Try again in a minute.")
        done = _change_voucher(doc, action.title(), memory)
    except Exception as e:
        _log(title=f"Tally sync failed: {action.title()} {name}", later=True,
                         message=_details(str(e), getattr(e, "xml", None), getattr(e, "response", None))
                         + ("" if isinstance(e, TallyError) else "\n\n" + frappe.get_traceback()))
        frappe.throw(f"{escape_html(str(e))}<br><br>{escape_html(name)} was <b>not</b> deleted in ERPNext. Try again when this is solved.",
                     title="Tally did not do it")
    finally:
        if locked:
            _unlock(name)

    _cache().delete(_choice_key(name))
    _cache().hdel(_CANCEL_KEY, name)
    where = escape_html(done["company"])
    if done["outcome"] == "missing":
        result = f"Its voucher was not found in <b>{where}</b> (already deleted there?)."
    elif action == "delete":
        result = f"Its voucher is deleted in <b>{where}</b> too."
    else:
        result = f"Its voucher is cancelled in <b>{where}</b>."
    if action == "delete" or done["outcome"] == "missing":
        _forget(name)  # ERPNext may give the same number to the next invoice: that one can be synced
    else:
        _remember_voucher(name, company=done["company"], voucher_id=done["voucher_id"], cancelled=True)
    if done["outcome"] == "done":
        _log(
            title=f"Tally voucher {'deleted' if action == 'delete' else 'cancelled'}: {name} -> {done['company']}", later=True,
            message=_details(f"{label} {name} was deleted in ERPNext by {frappe.session.user}; its voucher (id {done['voucher_id']}) "
                             f"was {'deleted' if action == 'delete' else 'cancelled'} in '{done['company']}'.", done["xml"], done["text"]))
    frappe.msgprint(f"{label} <b>{escape_html(name)}</b> is deleted in ERPNext. {result}", title="Deleted", indicator="green")
