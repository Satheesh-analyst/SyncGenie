"""Bank reconciliation: a bank account in ERPNext against its ledger in Tally, and a bank statement against both.

Reads only. Nothing is changed in ERPNext or Tally, and an uploaded statement is not kept."""

import base64
import binascii
import csv
import datetime
import io
import re
import xml.etree.ElementTree as ET

import frappe
from frappe.utils import flt, getdate

from syncgenie import engine, settings
from syncgenie.tally import dashboard
from syncgenie.tally import live_sync as tally
from syncgenie.tally.live_sync import TallyError

MAX_DAYS = 92
MAX_FILE = 5 * 1024 * 1024
MAX_LINES = 5000
NEAR = 5  # days between the books and the bank


def _allowed(company, account=None):
    frappe.only_for(dashboard.PAGE_ROLES)
    if not company or not frappe.has_permission("Company", "read", doc=company):
        frappe.throw("You have no access to this company.")
    if account and frappe.db.get_value("Account", account, "company") != company:
        frappe.throw("This account does not belong to the chosen company.")


@frappe.whitelist()
def accounts(company):
    """The bank and cash accounts of a company, with the Tally ledger of each one."""
    settings.need("addons")
    _allowed(company)
    mapped, rows = settings.ledger_map(), []
    for kind in ("Bank", "Cash"):
        for name in frappe.get_all("Account", filters={"company": company, "is_group": 0, "account_type": kind}, pluck="name", order_by="name", limit_page_length=0):
            rows.append({"account": name, "ledger": mapped.get(name) or tally.ledger_for_account(name, company), "type": kind})
    return rows


# ================================================================ THE TWO BOOKS

def _erp_entries(company, account, start, end):
    """One line per document: money in is positive, money out negative."""
    rows = {}
    for g in frappe.get_all("GL Entry", filters={"company": company, "account": account, "is_cancelled": 0, "posting_date": ["between", [str(start), str(end)]]},
                            fields=["voucher_type", "voucher_no", "posting_date", "debit", "credit", "against"], order_by="posting_date asc", limit_page_length=0):
        row = rows.setdefault((g.voucher_type, g.voucher_no), {"doctype": g.voucher_type, "name": g.voucher_no, "date": str(g.posting_date), "amount": 0, "party": g.against or "", "reference": ""})
        row["amount"] = flt(row["amount"] + flt(g.debit) - flt(g.credit), 2)
    for doctype, field in (("Payment Entry", "reference_no"), ("Journal Entry", "cheque_no")):
        names = [n for d, n in rows if d == doctype]
        for i in range(0, len(names), 200):
            for d in frappe.get_all(doctype, filters={"name": ["in", names[i:i + 200]]}, fields=["name", field], limit_page_length=0):
                rows[doctype, d.name]["reference"] = d.get(field) or ""
    return [r for r in rows.values() if r["amount"]]


def _erp_balance(company, account, end):
    # added up by the database: a bank account can have very many entries
    rows = frappe.db.sql("select sum(debit) - sum(credit) from `tabGL Entry` where company = %s and account = %s and is_cancelled = 0 and posting_date <= %s", (company, account, str(end)))
    return flt(rows[0][0] if rows else 0, 2)


def _ask(company, name, kind, fetch, start, end, only=""):
    text = tally.post(
        "<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST>"
        f"<TYPE>Collection</TYPE><ID>{name}</ID></HEADER><BODY><DESC>"
        f"<STATICVARIABLES><SVCURRENTCOMPANY>{tally.esc(company)}</SVCURRENTCOMPANY>"
        f'<SVFROMDATE TYPE="Date">{start:%Y%m%d}</SVFROMDATE><SVTODATE TYPE="Date">{end:%Y%m%d}</SVTODATE>'
        "<SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT></STATICVARIABLES>"
        f'<TDL><TDLMESSAGE><COLLECTION NAME="{name}" ISMODIFY="No"><TYPE>{kind}</TYPE><FETCH>{fetch}</FETCH>'
        + (f'<FILTERS>TSOnly</FILTERS></COLLECTION><SYSTEM TYPE="Formulae" NAME="TSOnly">{tally.esc(only)}</SYSTEM>' if only else "</COLLECTION>")
        + "</TDLMESSAGE></TDL></DESC></BODY></ENVELOPE>")
    if "<LINEERROR>" in text:
        raise TallyError(f"Tally could not read the bank ledger: {tally.parse_import_response(text).get('error')}", None, text)
    try:
        found = ET.fromstring(tally._clean(text)).find(".//COLLECTION")
    except ET.ParseError:
        found = None
    if found is None:
        raise TallyError("Tally did not return the bank ledger.", None, text)
    return found


def _number(text):
    """Tally's debit is negative; here money in is positive."""
    found = re.match(r"\s*(-?[\d,]*\.?\d+)", text or "")
    return -float(found.group(1).replace(",", "")) if found else 0.0


def _tally_entries(company, ledger, start, end):
    rows, read = [], lambda el, tag: (el.findtext(tag) or "").strip()
    fetch = "MasterID, Date, VoucherNumber, Reference, VoucherTypeName, IsCancelled, IsOptional, PartyLedgerName, LedgerEntries, AllLedgerEntries"
    for v in _ask(company, "TSBankVouchers", "Voucher", fetch, start, end).iter("VOUCHER"):
        if read(v, "ISCANCELLED") == "Yes" or read(v, "ISOPTIONAL") == "Yes":
            continue
        lines = v.findall("ALLLEDGERENTRIES.LIST") or v.findall("LEDGERENTRIES.LIST")  # the same lines can come under both names
        amount = flt(sum(_number(x.findtext("AMOUNT")) for x in lines if read(x, "LEDGERNAME").casefold() == ledger.casefold()), 2)
        if amount:
            rows.append({"id": read(v, "MASTERID"), "date": dashboard._iso_day(read(v, "DATE")), "number": read(v, "VOUCHERNUMBER"), "reference": read(v, "REFERENCE"),
                         "type": read(v, "VOUCHERTYPENAME") or v.get("VCHTYPE") or "", "party": read(v, "PARTYLEDGERNAME"), "amount": amount})
    return rows


def _tally_balance(company, ledger, start, end):
    for el in _ask(company, "TSBankBalance", "Ledger", "Name, ClosingBalance", start, end).iter("LEDGER"):
        if (el.get("NAME") or el.findtext("NAME") or "").strip().casefold() == ledger.casefold():
            return flt(_number(el.findtext("CLOSINGBALANCE")), 2)
    return None


def _open_books(company, account):
    """(Tally company, ledger). Raises when the ledger is not there."""
    target = tally.resolve_open(tally.get_company(company), tally.list_open_companies())
    ledger = settings.ledger_map().get(account) or tally.ledger_for_account(account, company)
    if ledger.lower() not in tally.fetch_names("Ledger", target):
        raise TallyError(f"The ledger '{ledger}' is not in Tally company '{target}'. Choose the Tally ledger of '{account}' under Setup > Ledgers.")
    return target, ledger


def _pair(erp, vouchers):
    """[(ERPNext line or None, Tally line or None, how)]: by the document's number or voucher ID first, then by the same amount on a near day."""
    left, pairs, sent = list(vouchers), [], {}
    names = [r["name"] for r in erp]
    for i in range(0, len(names), 200):
        for log in frappe.get_all("SyncGenie Log", filters={"reference_name": ["in", names[i:i + 200]], "status": "Success"}, fields=["reference_name", "voucher_id"], limit_page_length=0):
            sent[log.reference_name] = str(log.voucher_id or "")

    def take(row, test):
        found = next((v for v in left if test(v)), None)
        if found:
            left.remove(found)
        return found

    rest = []
    for row in erp:
        v = take(row, lambda v: row["name"].casefold() in (v["number"].casefold(), v["reference"].casefold()) or (sent.get(row["name"]) and v["id"] == sent[row["name"]]))
        pairs.append((row, v, "number")) if v else rest.append(row)
    for row in rest:
        near = sorted((v for v in left if abs(v["amount"] - row["amount"]) < 0.005 and _days(v["date"], row["date"]) <= NEAR), key=lambda v: _days(v["date"], row["date"]))
        if near:
            left.remove(near[0])
        pairs.append((row, near[0] if near else None, "amount"))
    return pairs + [(None, v, "") for v in left]


def _days(a, b):
    return abs((getdate(a) - getdate(b)).days)


@frappe.whitelist()
def books(company, account, from_date, to_date):
    """Every movement of one bank account in ERPNext beside the same ledger in Tally, live."""
    settings.need("addons")
    _allowed(company, account)
    start, end = dashboard._page_dates(from_date, to_date, MAX_DAYS)
    erp = _erp_entries(company, account, start, end)
    try:
        target, ledger = _open_books(company, account)
        vouchers, tally_balance = _tally_entries(target, ledger, start, end), _tally_balance(target, ledger, start, end)
    except TallyError as e:
        return {"ok": False, "error": str(e)}
    rows = []
    for e, v, how in _pair(erp, vouchers):
        if e and v:
            level, status, note = "ok", "Match", ""
            if abs(e["amount"] - v["amount"]) >= 0.005:
                level, status, note = "problem", "Amount differs", f"Tally has {dashboard._more_or_less(abs(v['amount']) - abs(e['amount']))} than ERPNext."
            elif how == "amount":
                level, status, note = "info", "Same amount, other number", "Matched by amount and date. Check that it is the same payment."
            elif e["date"] != v["date"]:
                level, status, note = "info", "Date differs", ""
        elif e:
            level, status, note = "problem", "Missing in Tally", "It is in the ERPNext bank account only."
        else:
            level, status, note = "info", "Only in Tally", "Entered in Tally by hand?"
        rows.append({"level": level, "status": status, "note": note, "erp": e, "tally": v, "date": (e or v)["date"]})
    order = {"problem": 0, "info": 1, "ok": 2}
    rows.sort(key=lambda r: r["date"], reverse=True)
    rows.sort(key=lambda r: order[r["level"]])
    return {"ok": True, "tally_company": target, "ledger": ledger, "rows": rows, "erp_balance": _erp_balance(company, account, end), "tally_balance": tally_balance}


# ================================================================ BANK STATEMENT

WORDS = {"date": ("transaction date", "txn date", "tran date", "value date", "posting date", "date"),
         "text": ("narration", "description", "particulars", "transaction remarks", "remarks", "details"),
         "reference": ("chq./ref.no", "chq/ref", "ref no", "reference", "cheque", "chq", "utr", "ref"),
         "out": ("withdrawal", "debit", "paid out", "dr amount", "dr"), "in": ("deposit", "credit", "paid in", "cr amount", "cr"),
         "amount": ("transaction amount", "amount"), "balance": ("closing balance", "running balance", "balance")}


def _file_rows(filename, content):
    try:
        data = base64.b64decode(content or "", validate=True)
    except (binascii.Error, ValueError):
        frappe.throw("The file did not arrive complete. Choose it again.")
    if not data or len(data) > MAX_FILE:
        frappe.throw("Choose a file with content, up to 5 MB.")
    kind = (filename or "").rsplit(".", 1)[-1].lower()
    try:
        if kind == "xlsx":
            from frappe.utils.xlsxutils import read_xlsx_file_from_attached_file

            rows = read_xlsx_file_from_attached_file(fcontent=data)
        elif kind == "xls":
            from frappe.utils.xlsxutils import read_xls_file_from_attached_file

            rows = read_xls_file_from_attached_file(data)
        elif kind in ("csv", "txt"):
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = data.decode("cp1252", errors="replace")
            top = "\n".join(text.splitlines()[:40])
            rows = list(csv.reader(io.StringIO(text), delimiter=max(",;\t|", key=top.count)))
        else:
            frappe.throw("Use an Excel file (.xlsx, .xls) or a CSV file.")
    except (csv.Error, ValueError, KeyError, OSError) as e:
        if isinstance(e, frappe.ValidationError):
            raise
        frappe.throw("This file could not be read. Download the statement again as Excel or CSV.")
    except Exception as e:
        if isinstance(e, frappe.ValidationError):
            raise
        frappe.throw("This file could not be read. Some banks send a web page or a protected file named .xls: open it in Excel and save it as .xlsx.")
    clean = lambda c: "" if c is None else c.date().isoformat() if isinstance(c, datetime.datetime) else c.isoformat() if isinstance(c, datetime.date) else str(c).strip()
    rows = [[clean(c) for c in r] for r in rows]
    rows = [r for r in rows if any(r)]
    if len(rows) > MAX_LINES:
        frappe.throw(f"The statement has more than {MAX_LINES} lines. Use a shorter period.")
    return rows


def _guess(titles):
    found, used = {}, set()
    low = [" ".join(t.lower().replace(".", " . ").split()).replace(" . ", ".").strip(". ") for t in titles]
    for key in ("date", "text", "balance", "reference", "out", "in", "amount"):
        for word in WORDS[key]:
            n = next((i for i, t in enumerate(low) if i not in used and re.search(rf"(?<![a-z]){re.escape(word)}(?![a-z])" if len(word) < 4 else re.escape(word), t)), None)
            if n is not None:
                found[key] = n
                used.add(n)
                break
    if "out" in found and "in" in found:
        found.pop("amount", None)
    return found


@frappe.whitelist(methods=["POST"])
def read_statement(filename, content):
    """The lines of the file, and which column looks like what. Nothing is stored."""
    settings.need("addons")
    frappe.only_for(dashboard.PAGE_ROLES)
    rows = _file_rows(filename, content)
    best, at = {}, -1
    for n, row in enumerate(rows[:40]):  # banks put the address and account number above the titles
        guess = _guess(row)
        if "date" in guess and ({"out", "in"} <= set(guess) or "amount" in guess) and len(guess) > len(best):
            best, at = guess, n
    if at < 0:
        frappe.throw("No line with column titles was found. The file needs a title line with a date and amounts.")
    width = max(len(r) for r in rows[at:])
    pad = lambda r: r + [""] * (width - len(r))
    return {"columns": [t or f"Column {n + 1}" for n, t in enumerate(pad(rows[at]))], "guess": best, "rows": [pad(r) for r in rows[at + 1:]]}


MONTHS = {m: n + 1 for n, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}


def _date(text):
    """Day first, as Indian banks write it: 05/04/2026, 5-4-26, 05-Apr-2026. Also 2026-04-05."""
    text = (text or "").strip()
    try:
        m = re.match(r"(\d{4})-(\d\d)-(\d\d)", text)
        if m:
            return datetime.date(*map(int, m.groups()))
        m = re.match(r"(\d{1,2})[\s/.-]+(\d{1,2}|[A-Za-z]{3})[A-Za-z]*[\s/.,-]+(\d{4}|\d\d)(?!\d)", text)
        if m:
            day, month, year = m.groups()
            month = int(month) if month.isdigit() else MONTHS.get(month.lower(), 0)
            return datetime.date(int(year) + (2000 if len(year) == 2 else 0), month, int(day))
    except ValueError:
        pass
    return None


def _money(text):
    """(amount, sign word): "1,234.50 Dr", "(500.00)", "-12"."""
    text = re.sub(r"\b(?:rs|inr)\b\.?|₹", "", str(text or ""), flags=re.I).strip()
    found = re.search(r"\d[\d,]*\.?\d*|\.\d+", text)
    if not found:
        return 0.0, ""
    value = float(found.group(0).replace(",", ""))
    negative = text.startswith("-") or text.startswith("(") or bool(re.search(r"\bdr\b", text, re.I))
    return -value if negative else value, "cr" if re.search(r"\bcr\b", text, re.I) else "dr" if negative else ""


def _lines(rows, columns):
    cell = lambda r, key: str(r[int(columns[key])]) if columns.get(key) not in (None, "") and int(columns[key]) < len(r) else ""
    lines, skipped = [], 0
    for r in rows:
        day = _date(cell(r, "date"))
        if columns.get("amount") not in (None, ""):
            amount = _money(cell(r, "amount"))[0]
        else:
            amount = abs(_money(cell(r, "in"))[0]) - abs(_money(cell(r, "out"))[0])
        if not day or not amount:
            skipped += 1  # totals, opening balance, notes
            continue
        balance = cell(r, "balance")
        lines.append({"date": str(day), "text": cell(r, "text")[:300], "reference": cell(r, "reference")[:80], "amount": flt(amount, 2), "balance": flt(_money(balance)[0], 2) if balance else None})
    return lines, skipped


def _score(line, date, words):
    """How well a book entry of the same amount fits this statement line; None = not at all."""
    text = re.sub(r"[^a-z0-9]", "", f"{line['text']} {line['reference']}".lower())
    days = _days(line["date"], date)
    named = any(len(w) >= 4 and w in text for w in (re.sub(r"[^a-z0-9]", "", str(w or "").lower()) for w in words))
    if named and days <= 60:
        return 1000 - days
    return 100 - days if days <= NEAR else None


def _match(lines, entries, words):
    """{statement line number: entry}. The best pairs first, each used once."""
    options = []
    for n, line in enumerate(lines):
        for k, e in enumerate(entries):
            if abs(line["amount"] - e["amount"]) < 0.005:
                score = _score(line, e["date"], words(e))
                if score is not None:
                    options.append((-score, n, k))
    found, used = {}, set()
    for _score_, n, k in sorted(options):
        if n not in found and k not in used:
            found[n] = entries[k]
            used.add(k)
    return found, [e for k, e in enumerate(entries) if k not in used]


@frappe.whitelist(methods=["POST"])
def match_statement(company, account, rows, columns):
    """Statement lines beside the entries of ERPNext and Tally. The file's lines are used for this answer only."""
    settings.need("addons")
    _allowed(company, account)
    rows, columns = frappe.parse_json(rows) or [], frappe.parse_json(columns) or {}
    if len(rows) > MAX_LINES:
        frappe.throw(f"The statement has more than {MAX_LINES} lines. Use a shorter period.")
    lines, skipped = _lines(rows, columns)
    if not lines:
        frappe.throw("No line has a date and an amount in the chosen columns. Check the columns.")
    first, last = getdate(min(x["date"] for x in lines)), getdate(max(x["date"] for x in lines))
    if (last - first).days > MAX_DAYS:
        frappe.throw(f"The statement covers more than {MAX_DAYS} days. Upload a shorter one.")
    day = datetime.timedelta(days=1)
    around = first - NEAR * day, last + NEAR * day
    erp, vouchers, message = _erp_entries(company, account, *around), None, ""
    try:
        vouchers = _tally_entries(*_open_books(company, account), *around)
    except TallyError as e:
        message = str(e)
    in_erp, erp_left = _match(lines, erp, lambda e: (e["reference"], e["name"], e["party"]))
    in_tally, tally_left = _match(lines, vouchers or [], lambda v: (v["reference"], v["number"], v["party"]))
    out = []
    for n, line in enumerate(lines):
        e, v = in_erp.get(n), in_tally.get(n)
        if vouchers is None:
            level, status = ("ok", "In ERPNext") if e else ("problem", "Not in ERPNext")
        else:
            level, status = {(1, 1): ("ok", "In all three"), (1, 0): ("problem", "Not in Tally"), (0, 1): ("problem", "Not in ERPNext"), (0, 0): ("problem", "Only on the statement")}[bool(e) + 0, bool(v) + 0]
        out.append({**line, "level": level, "status": status, "erp": e, "tally": v})
    inside = lambda rows: [r for r in rows if str(first) <= r["date"] <= str(last)]
    return {"rows": out, "skipped": skipped, "tally_error": message, "from_date": str(first), "to_date": str(last),
            "only_erp": inside(erp_left), "only_tally": inside(tally_left)}
