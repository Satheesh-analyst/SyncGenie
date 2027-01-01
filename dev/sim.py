"""Development only, not part of the installed app: an in-memory Frappe and a strict TallyPrime stand-in,
so the real api.py, engine.py and screens can run without a bench.   python dev/sim.py  ->  http://127.0.0.1:8770/tally"""
import calendar, copy, datetime, fnmatch, html, importlib, json, mimetypes, os, re, sys, threading, types, urllib.parse, uuid
import xml.etree.ElementTree as ET
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


# ================================================================ TALLY
def books():
    return {"Ledger": {"cash": None, "sales": None, "purchase": None, "round off": None, "discount allowed": None, "gst sales @ 18%": None, "output cgst @ 9%": None,
                       "output sgst @ 9%": None, "hdfc bank": None, "bank charges": None, "purchase accounts": None, "input cgst": None, "input sgst": None},
            "Group": {g: None for g in ("sundry debtors", "sundry creditors", "indirect expenses")}, "StockItem": {}, "Unit": {}, "StockGroup": {}, "CostCentre": {},
            "Godown": {"main location": None, "stores": None, "finished goods": None},
            "VoucherType": {v: None for v in ("sales", "purchase", "receipt", "payment", "contra", "journal", "credit note", "debit note", "stock journal", "delivery note", "receipt note", "sales order", "purchase order")},
            "vouchers": {}}


class Tally:
    def __init__(self):
        self.books, self.open, self.requests = {}, [], []
        self.names, self.mode, self.next_id = {}, "ok", 55000
        self.reads, self.duplicates = None, "modify"  # duplicates: Tally's own import setting

    def add(self, name):
        self.books[name] = books()
        self.open.append(name)

    def err(self, m):
        return f"<RESPONSE><CREATED>0</CREATED><ERRORS>1</ERRORS><LINEERROR>{html.escape(m)}</LINEERROR></RESPONSE>"

    def handle(self, body):
        self.requests.append(body)
        rows = lambda tag, names: "<ENVELOPE><BODY><DATA><COLLECTION>" + "".join(f'<{tag} NAME="{html.escape(n)}">&#4;</{tag}>' for n in names) + "</COLLECTION></DATA></BODY></ENVELOPE>"
        if "<ID>List of Companies</ID>" in body:
            return rows("COMPANY", self.open)
        company = html.unescape(re.search(r"<SVCURRENTCOMPANY>(.*?)</SVCURRENTCOMPANY>", body).group(1))
        if company not in self.open:
            return self.err(f"Could not set 'SVCurrentCompany' to '{company}'")
        b = self.books[company]
        INFO = "<ENVELOPE><HEADER><VERSION>1</VERSION><STATUS>1</STATUS></HEADER><BODY><DESC><CMPINFO><COMPANY>0</COMPANY><LEDGER>134</LEDGER><STOCKITEM>28</STOCKITEM><VOUCHER>32</VOUCHER></CMPINFO></DESC><DATA><COLLECTION>"  # as real TallyPrime
        aliases = lambda k: [n.text for n in b["Ledger"][k].findall("NAME.LIST/NAME")][1:] if b["Ledger"][k] is not None else []
        if "<ID>TSLedgerNames</ID>" in body:
            names = lambda k: "".join(f"<NAME>{html.escape(n)}</NAME>" for n in [self.names.get(k, k.title()), *aliases(k)])
            return INFO + "".join(f'<LEDGER NAME="{html.escape(self.names.get(k, k.title()))}"><LANGUAGENAME.LIST><NAME.LIST TYPE="String">{names(k)}</NAME.LIST></LANGUAGENAME.LIST></LEDGER>' for k in b["Ledger"]) + "</COLLECTION></DATA></BODY></ENVELOPE>"
        if "<ID>TSVoucherValues</ID>" in body:
            i, (start, end) = re.search(r"\$MasterID = (\d+)<", body).group(1), (re.search(rf'<{t} TYPE="Date">(\d+)<', body).group(1) for t in ("SVFROMDATE", "SVTODATE"))
            def stored(v):  # every ledger line comes a second time as ALLLEDGERENTRIES, with the sales lines
                x = copy.deepcopy(v["el"]); ET.SubElement(x, "MASTERID", TYPE="Number").text = " " + v["id"]
                for line in x.findall("LEDGERENTRIES.LIST"): line = copy.deepcopy(line); line.tag = "ALLLEDGERENTRIES.LIST"; x.append(line)
                for line in x.findall("ALLINVENTORYENTRIES.LIST"): more = ET.SubElement(x, "ALLLEDGERENTRIES.LIST"); ET.SubElement(more, "LEDGERNAME").text = "Sales"; ET.SubElement(more, "AMOUNT").text = line.findtext("AMOUNT")
                return ET.tostring(x, "unicode")
            return INFO + "".join(stored(v) for v in b["vouchers"].values() if v["id"] == i and start <= v["el"].findtext("DATE") <= end) + "</COLLECTION></DATA></BODY></ENVELOPE>"
        if "<ID>TSBankBalance</ID>" in body:  # opening + movements; a debit is negative, as in Tally
            def total(k): return b.setdefault("opening", {}).get(k, 0) + sum(float(l.findtext("AMOUNT") or 0) for v in b["vouchers"].values() if not v.get("cancelled") for l in v["el"].findall("ALLLEDGERENTRIES.LIST") + v["el"].findall("LEDGERENTRIES.LIST") if (l.findtext("LEDGERNAME") or "").lower() == k)
            return INFO + "".join(f'<LEDGER NAME="{html.escape(self.names.get(k, k.title()))}"><CLOSINGBALANCE TYPE="Amount">{total(k):.2f}</CLOSINGBALANCE></LEDGER>' for k in b["Ledger"]) + "</COLLECTION></DATA></BODY></ENVELOPE>"
        if "<ID>TSBankVouchers</ID>" in body:
            start, end = (re.search(rf'<{t} TYPE="Date">(\d+)<', body).group(1) for t in ("SVFROMDATE", "SVTODATE")); out = ""
            for v in b["vouchers"].values():
                if not start <= v["el"].findtext("DATE") <= end: continue
                x = copy.deepcopy(v["el"]); lines = x.findall("LEDGERENTRIES.LIST") + x.findall("ALLLEDGERENTRIES.LIST")
                for l in list(lines): x.remove(l)
                for tag in ("LEDGERENTRIES.LIST", "ALLLEDGERENTRIES.LIST"):  # real Tally gives every line under both names
                    for l in lines: c = copy.deepcopy(l); c.tag = tag; x.append(c)
                for tag in ("MASTERID", "ISCANCELLED"): [x.remove(e) for e in x.findall(tag)]
                ET.SubElement(x, "MASTERID", TYPE="Number").text = " " + v["id"]; ET.SubElement(x, "ISCANCELLED", TYPE="Logical").text = "Yes" if v.get("cancelled") else "No"
                out += ET.tostring(x, "unicode")
            return INFO + out + "</COLLECTION></DATA></BODY></ENVELOPE>"
        if "TCConnectorList" in body:
            t = re.search(r"<TYPE>(\w+)</TYPE>", body.split("TDLMESSAGE")[1]).group(1)
            def parent(k): return b[t][k].findtext("PARENT") or "" if b[t][k] is not None else ""
            return "<ENVELOPE><BODY><DATA><COLLECTION>" + "".join(f'<{t.upper()} NAME="{html.escape(self.names.get(k, k.title()))}"><PARENT>{html.escape(parent(k))}</PARENT><OPENINGBALANCE>{b.get("opening", {}).get(k, 0)}</OPENINGBALANCE></{t.upper()}>' for k in b[t]) + "</COLLECTION></DATA></BODY></ENVELOPE>"
        if "TSVouchers" in body:
            start, end = (re.search(rf'<{t} TYPE="Date">(\d+)<', body).group(1) for t in ("SVFROMDATE", "SVTODATE"))
            only = re.search(r"\$MasterID = (\d+)<", body)
            out = ""
            for rid, v in b["vouchers"].items():
                if start <= v["el"].findtext("DATE") <= end and (not only or only.group(1) == v["id"]):
                    f = lambda t: html.escape(v["el"].findtext(t) or "")
                    out += (f'<VOUCHER VCHTYPE="{f("VOUCHERTYPENAME")}"><DATE TYPE="Date">{f("DATE")}</DATE><VOUCHERNUMBER>{f("VOUCHERNUMBER")}</VOUCHERNUMBER><REFERENCE>{f("REFERENCE")}</REFERENCE>'
                            f'<VOUCHERTYPENAME>{f("VOUCHERTYPENAME")}</VOUCHERTYPENAME><ISCANCELLED TYPE="Logical">{"Yes" if v.get("cancelled") else "No"}</ISCANCELLED><MASTERID TYPE="Number"> {v["id"]}</MASTERID>' + (f'<PARTYLEDGERNAME>{f("PARTYLEDGERNAME")}</PARTYLEDGERNAME><AMOUNT TYPE="Amount">{v["el"].findtext("LEDGERENTRIES.LIST/AMOUNT") or v["el"].findtext("ALLLEDGERENTRIES.LIST/AMOUNT") if not v.get("cancelled") else ""}</AMOUNT>' if ", Amount" in body else "") + f'</VOUCHER>')
            return f"<ENVELOPE><BODY><DATA><COLLECTION>{out}</COLLECTION></DATA></BODY></ENVELOPE>"
        if "TSReadLedger" in body:
            el = b["Ledger"].get(html.unescape(re.search(r'\$Name = "(.*?)"<', body).group(1)).lower())
            return "<ENVELOPE>" + (ET.tostring(self.reads(el) if self.reads else el, "unicode") if el is not None else "") + "</ENVELOPE>"
        made = changed = cancelled = 0
        for el in ET.fromstring(body.replace("&#4;", "")).find(".//TALLYMESSAGE"):
            if el.tag == "VOUCHER":
                if el.get("ACTION") in ("Cancel", "Delete"):
                    if not len(el): return self.err("Cannot process 'empty' object: VOUCHER!")  # as real TallyPrime
                    tag = el.get("TAGNAME").upper()
                    key = next((k for k, v in b["vouchers"].items() if (v["id"] == el.get("TAGVALUE") if tag == "MASTER ID" else v["el"].findtext("VOUCHERNUMBER") == el.get("TAGVALUE"))), None)
                    if tag not in ("MASTER ID", "VOUCHER NUMBER") or (tag == "MASTER ID" and self.mode == "number_only") or not key or not re.fullmatch(r"\d\d-[A-Z][a-z]{2}-\d{4}", el.get("DATE")):
                        return self.err("Voucher not found")
                    if self.mode == "ignore": continue
                    if el.get("ACTION") == "Delete":
                        del b["vouchers"][key]; changed += 1
                        continue
                    b["vouchers"][key]["cancelled"] = True
                    cancelled += 1
                    continue
                problem = self.check(el, b)
                if problem:
                    return self.err(problem)
                old = b["vouchers"].get(el.get("REMOTEID"))
                if not old:
                    self.next_id += 1
                b["vouchers"][el.get("REMOTEID")] = {"id": old["id"] if old else str(self.next_id), "el": el}
                made, changed = made + (not old), changed + bool(old)
                continue
            store = {"LEDGER": "Ledger", "GROUP": "Group", "STOCKITEM": "StockItem", "UNIT": "Unit", "STOCKGROUP": "StockGroup", "GODOWN": "Godown", "COSTCENTRE": "CostCentre"}[el.tag]
            have, name, parent = b[store], el.get("NAME"), el.findtext("PARENT")
            under = {"LEDGER": "Group", "STOCKITEM": "StockGroup"}.get(el.tag, store)
            if parent and parent.lower() not in b[under]:
                return self.err(f"{under} '{parent}' does not exist!")
            if el.tag == "STOCKITEM" and el.get("ACTION") == "Create" and (el.findtext("BASEUNITS") or "").lower() not in b["Unit"]:
                return self.err(f"Unit '{el.findtext('BASEUNITS')}' does not exist!")
            if el.tag == "LEDGER":  # a name or alias can be used only once
                mine = [n.text.lower() for n in el.findall("NAME.LIST/NAME")]
                used = {n.lower() for k in have if not (el.get("ACTION") == "Alter" and k == name.lower()) for n in (k, *aliases(k))}
                if len(set(mine)) < len(mine) or used & set(mine):
                    return self.err("Duplicate entry")
            if el.get("ACTION") == "Alter":
                if name.lower() not in have:
                    return self.err(f"{store} '{name}' does not exist!")
                if self.duplicates == "ignore" and "<IMPORTDUPS>@@DUPMODIFY</IMPORTDUPS>" not in body:
                    return "<RESPONSE><CREATED>0</CREATED><ALTERED>0</ALTERED><IGNORED>1</IGNORED><ERRORS>0</ERRORS></RESPONSE>"
                have.pop(name.lower())
                changed += 1
            else:
                if name.lower() in have:
                    return self.err("Duplicate entry")
                made += 1
            new = el.findtext("NAME.LIST/NAME") or name
            self.names[new.lower()] = new
            have[new.lower()] = el
        if self.mode == "lose_reply" and "<VOUCHER " in body:
            return None
        return (f"<RESPONSE><CREATED>{made}</CREATED><ALTERED>{changed}</ALTERED><CANCELLED>{cancelled}</CANCELLED><LASTVCHID>{self.next_id}</LASTVCHID>"
                "<ERRORS>0</ERRORS><EXCEPTIONS>0</EXCEPTIONS></RESPONSE>")

    def check(self, el, b):
        party_total, party_flag, screen = None, None, Decimal(0)
        D, total, stock = Decimal, Decimal(0), el.findtext("VOUCHERTYPENAME") == "Stock Journal"
        if el.findtext("VOUCHERTYPENAME").lower() not in b["VoucherType"]:
            return "Voucher type does not exist!"
        if not re.fullmatch(r"\d{8}", el.findtext("DATE") or ""):
            return "Voucher date is missing."
        invoice = el.findtext("ISINVOICE") == "Yes"
        for tag, wanted in (("LEDGERENTRIES.LIST", True), ("ALLLEDGERENTRIES.LIST", False)):
            for x in el.iter(tag):
                if invoice != wanted:
                    return f"{tag} is ignored in this view"
                amount = D(x.findtext("AMOUNT"))
                if x.findtext("LEDGERNAME").lower() not in b["Ledger"]:
                    return f"Ledger '{x.findtext('LEDGERNAME')}' does not exist!"
                flag = x.findtext("ISDEEMEDPOSITIVE")
                if invoice and x.findtext("ISPARTYLEDGER") == "Yes":
                    party_total, party_flag = abs(amount), flag
                elif invoice:
                    screen += amount if flag == "No" else -amount  # what the invoice screen adds up
                    if flag == party_flag:
                        return "This line would show without its minus sign on the invoice"
                elif (amount < 0) != (flag == "Yes"):
                    return "Debit/credit sign does not match ISDEEMEDPOSITIVE"
                bills = [D(y.findtext("AMOUNT")) for y in x.iter("BILLALLOCATIONS.LIST")]
                if bills and sum(bills) != amount:
                    return f"Bill allocations {sum(bills)} do not add up to {amount}"
                total += amount
        for x in list(el.iter("ALLINVENTORYENTRIES.LIST")) + list(el.iter("INVENTORYENTRIESIN.LIST")) + list(el.iter("INVENTORYENTRIESOUT.LIST")):
            amount = D(x.findtext("AMOUNT"))
            if x.findtext("STOCKITEMNAME").lower() not in b["StockItem"]:
                return f"Stock item '{x.findtext('STOCKITEMNAME')}' does not exist!"
            if x.findtext("ACTUALQTY").split(" ", 1)[1].lower() not in b["Unit"]:
                return "Unit does not exist!"
            for y in x.iter("BATCHALLOCATIONS.LIST"):
                if y.findtext("GODOWNNAME").lower() not in b["Godown"] or D(y.findtext("AMOUNT")) != amount:
                    return "Godown missing or batch amount wrong"
            if not stock:
                a = x.find("ACCOUNTINGALLOCATIONS.LIST")
                if a.findtext("LEDGERNAME").lower() not in b["Ledger"] or D(a.findtext("AMOUNT")) != amount:
                    return f"Ledger '{a.findtext('LEDGERNAME')}' does not exist!"
                total += amount
                if invoice:
                    screen += amount if x.findtext("ISDEEMEDPOSITIVE") == "No" else -amount
        if invoice and screen != party_total:
            return f"The invoice screen would show {screen}, not {party_total}"
        return f"Voucher totals do not match! Difference {total}" if total and not stock else None


TALLY = Tally()


class TallyHTTP(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        reply = TALLY.handle(self.rfile.read(int(self.headers["Content-Length"])).decode())
        if reply is None:
            threading.Event().wait(2.5)
            return
        data = reply.encode()
        self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)


# ================================================================ FRAPPE
class ValidationError(Exception): pass
class PermissionError_(ValidationError): pass
class Redirect(Exception): pass


class AttrDict(dict):
    __getattr__ = dict.get
    def __setattr__(self, k, v): self[k] = v


SCHEMA = json.load(open(os.path.join(ROOT, "dev", "schema.json"), encoding="utf-8"))
def custom(dt, *fields): SCHEMA[dt]["fields"] += [list(f) for f in fields]
for dt in ("Customer", "Supplier"): custom(dt, ("gstin", "Data", "", "GSTIN / UIN"), ("gst_category", "Select", "", "GST Category"), ("pan", "Data", "", "PAN"))
custom("Address", ("gstin", "Data", "", "Party GSTIN"), ("gst_category", "Select", "", "GST Category"))
custom("Item", ("gst_hsn_code", "Link", "GST HSN Code", "HSN/SAC"))
for dt, fields in {"Error Log": ("method", "error"), "Client Script": ("dt", "enabled", "script"), "User": ("full_name",), "Deleted Document": ("deleted_doctype", "deleted_name"), "Module Def": ("module_name", "app_name"), "Comment": ("comment_type", "reference_doctype", "reference_name", "content"),
                   "Lead": ("lead_name", "company", "mobile_no", "phone", "whatsapp_no", "email_id", "website")}.items():
    SCHEMA.setdefault(dt, {"module": "Core", "istable": 0, "issingle": 0, "is_submittable": 0, "fields": []}); have = {f[0] for f in SCHEMA[dt]["fields"]}
    SCHEMA[dt]["fields"] += [[f, "Check" if f == "enabled" else "Data", "", f] for f in fields if f not in have]
for dt, fields in {"Workflow": ("document_type", "is_active", "workflow_state_field"), "Workflow Document State": ("state",), "CRM Deal": ("organization", "erpnext_customer", "custom_company")}.items():
    SCHEMA[dt] = {"module": "Core", "istable": 0, "issingle": 0, "is_submittable": 0, "fields": [[f, "Check" if f == "is_active" else "Link" if f == "custom_company" else "Data", "Company" if f == "custom_company" else "", f] for f in fields]}
custom("Customer", ("crm_deal", "Data", "", "CRM Deal")); custom("Supplier", ("workflow_state", "Data", "", "State"))
SCHEMA["Role"] = {"module": "Core", "istable": 0, "issingle": 0, "is_submittable": 0, "fields": [["role_name", "Data", "", ""], ["desk_access", "Check", "", ""]]}
SCHEMA["GST HSN Code"] = {"module": "GST India", "istable": 0, "issingle": 0, "is_submittable": 0, "fields": []}
SCHEMA.setdefault("Bank Account", {"module": "Accounts", "istable": 0, "issingle": 0, "is_submittable": 0, "fields": [[f, "Data", "", f] for f in ("account_name", "bank", "party_type", "party", "branch_code", "bank_account_no", "iban", "disabled", "is_default")]})
SCHEMA.setdefault("User", {"module": "Core", "istable": 0, "issingle": 0, "is_submittable": 0, "fields": [["full_name", "Data", "", ""]]})["fields"].append(["email", "Data", "", ""])
SCHEMA["GL Entry"] = {"module": "Accounts", "istable": 0, "issingle": 0, "is_submittable": 0, "fields": [["voucher_type", "Data", "", ""], ["voucher_no", "Data", "", ""], ["account", "Link", "Account", ""], ["company", "Link", "Company", ""], ["posting_date", "Date", "", ""], ["debit", "Currency", "", ""], ["credit", "Currency", "", ""], ["against", "Data", "", ""], ["is_cancelled", "Check", "", ""]]}
SCHEMA["DocType"] = {"module": "Core", "istable": 0, "issingle": 0, "is_submittable": 0, "fields": [["module", "Data", "", ""], ["istable", "Check", "", ""], ["issingle", "Check", "", ""], ["is_submittable", "Check", "", ""], ["custom", "Check", "", ""]]}
# a DocType somebody made themselves
SCHEMA["Site Expense"] = {"module": "Custom", "custom": 1, "istable": 0, "issingle": 0, "is_submittable": 1, "fields": [["company", "Link", "Company", "Company"], ["expense_date", "Date", "", "Date"],
    ["site_name", "Data", "", "Site"], ["remarks", "Small Text", "", "Narration"], ["wifi_password", "Password", "", "Wifi Password"], ["lines", "Table", "Site Expense Line", "Expense lines"]]}
SCHEMA["Site Expense Line"] = {"module": "Custom", "custom": 1, "istable": 1, "issingle": 0, "is_submittable": 0, "fields": [["account", "Link", "Account", "Ledger"], ["debit", "Currency", "", "Debit"], ["credit", "Currency", "", "Credit"]]}
for d in os.listdir(os.path.join(ROOT, "syncgenie/syncgenie/doctype")):
    p = os.path.join(ROOT, "syncgenie/syncgenie/doctype", d, d + ".json")
    if os.path.exists(p):
        j = json.load(open(p, encoding="utf-8"))
        SCHEMA[j["name"]] = {"module": j["module"], "istable": j.get("istable", 0), "issingle": j.get("issingle", 0), "is_submittable": 0,
                             "fields": [[f["fieldname"], f["fieldtype"], f.get("options") or "", f.get("label") or "", f.get("default"), f.get("reqd")] for f in j["fields"]]}
STANDARD = {"name", "owner", "creation", "modified", "modified_by", "docstatus", "idx", "doctype", "parent", "parenttype", "parentfield"}
TABLES = ("Table", "Table MultiSelect")


class Meta:
    def __init__(self, dt):
        s = SCHEMA[dt]
        self.name, self.istable, self.issingle, self.is_submittable = dt, s["istable"], s["issingle"], s["is_submittable"]
        self.fields = [AttrDict(fieldname=f[0], fieldtype=f[1], options=f[2], label=f[3], default=f[4] if len(f) > 4 else None, reqd=f[5] if len(f) > 5 else 0) for f in s["fields"]]
        self.by = {f.fieldname: f for f in self.fields}
    def get_field(self, f): return self.by.get(f)
    def has_field(self, f): return f in self.by
METAS = {}
def get_meta(dt):
    SCHEMA.setdefault(dt, {"module": "Core", "istable": 1, "issingle": 0, "is_submittable": 0, "fields": []})  # a DocType the demo does not carry
    return METAS.setdefault(dt, Meta(dt))


DB, ERRORS, QUEUE, POPUPS, LOCK = {}, [], [], [], threading.RLock()


class Document:
    def __init__(self, d):
        d = dict(d)
        self.__dict__.update(doctype=d.pop("doctype"), flags=AttrDict())
        self.meta_ = get_meta(self.doctype)
        base = {"name": None, "owner": frappe.session.user, "docstatus": 0, "idx": 0, "creation": None, "modified": None}
        self.__dict__.update(base)
        for f in self.meta_.fields:
            self.__dict__[f.fieldname] = [] if f.fieldtype in TABLES else (int(f.default) if f.fieldtype in ("Check", "Int") and f.default else f.default if f.default else 0 if f.fieldtype in ("Check", "Int", "Currency", "Float") else None)
        self.update(d)
    def __getattr__(self, k): raise AttributeError(f"'{self.__dict__.get('doctype')}' has no attribute '{k}'")
    def get(self, k, default=None):
        v = self.__dict__.get(k)
        return default if v is None else v
    def set(self, k, v):
        f = self.meta_.by.get(k)
        if f and f.fieldtype in TABLES:
            v = [Document({**(r if isinstance(r, dict) else r.as_dict()), "doctype": f.options, "idx": i + 1}) for i, r in enumerate(v or [])]
        self.__dict__[k] = v
    def update(self, d):
        for k, v in d.items(): self.set(k, v)
        return self
    def append(self, k, row): self.set(k, [*(self.get(k) or []), row])
    def as_dict(self):
        out = {}
        for k in {*self.meta_.by, *STANDARD}:
            v = self.__dict__.get(k)
            out[k] = [r.as_dict() for r in v] if isinstance(v, list) else v
        return out
    def controller(self, method):
        s = self.doctype.lower().replace(" ", "_")
        try: mod = importlib.import_module(f"syncgenie.syncgenie.doctype.{s}.{s}")
        except ModuleNotFoundError: return
        fn = getattr(getattr(mod, self.doctype.replace(" ", "")), method, None)
        if fn: fn(self)
    def store(self):
        for f in self.meta_.fields:
            if f.reqd and self.get(f.fieldname) in (None, "", []): raise ValidationError(f"{f.label} is mandatory")
        now = datetime.datetime.now().isoformat(sep=" ")
        self.creation, self.modified = self.creation or now, now
        DB.setdefault(self.doctype, {})[self.name] = copy.deepcopy(self.as_dict())
    def insert(self, ignore_permissions=None, ignore_links=None, set_name=None):
        if self.doctype.startswith("SyncGenie "): self.name = set_name  # as Frappe: a hash name replaces the one given
        self.name = self.name or uuid.uuid4().hex[:10]
        self.controller("validate"); self.store(); self.controller("on_update"); fire(self, "after_insert"); fire(self, "on_update")
        return self
    def save(self, ignore_permissions=None):
        if self.meta_.issingle: self.name = self.doctype
        if not self.name: return self.insert()
        self.controller("validate"); self.store(); self.controller("on_update"); fire(self, "on_update")
        return self
    def submit(self): self.docstatus = 1; self.store(); fire(self, "on_update"); fire(self, "on_submit"); return self
    def cancel(self): self.docstatus = 2; self.store(); fire(self, "on_cancel"); return self
    def reload(self): self.__init__({**DB[self.doctype][self.name], "doctype": self.doctype}); return self
    def check_permission(self, p=None):
        if frappe.session.user == "nobody@example.com": raise PermissionError_("Not permitted")


def fire(doc, method):
    for events in (hooks.doc_events.get(doc.doctype, {}), hooks.doc_events["*"]):
        if method in events: get_attr(events[method])(doc, method)
    if LIVE: flush(background=True)


def flush(background=False):
    jobs, QUEUE[:] = QUEUE[:], []
    def work():
        with LOCK:
            for path, kw, user, _ in jobs:  # a job runs as the user who queued it
                me, frappe.session.user, frappe.flags = frappe.session.user, user, AttrDict()
                try: get_attr(path)(**kw)
                finally: frappe.session.user = me
    threading.Thread(target=work).start() if background else work()


def get_attr(path):
    mod, fn = path.rsplit(".", 1)
    return getattr(importlib.import_module(mod), fn)


def like(v, p): return fnmatch.fnmatch(str(v or "").lower(), p.lower().replace("[", "[[]").replace("%", "*"))
OPS = {"is": lambda a, b: (a in (None, "")) == (b == "not set"), ">=": lambda a, b: a is not None and str(a) >= str(b), "=": lambda a, b: (a or 0) == (b or 0) if isinstance(b, int) else a == b, "!=": lambda a, b: (a or "") != b, "in": lambda a, b: a in b, "like": like,
       "<": lambda a, b: a is not None and str(a) < str(b) if isinstance(b, str) else (a or 0) < b,
       "between": lambda a, b: a is not None and str(b[0]) <= str(a) <= str(b[1])}


def get_all(dt, filters=None, fields=None, pluck=None, order_by=None, limit=None, start=0, distinct=False, limit_page_length=None):
    limit = limit or limit_page_length
    if isinstance(filters, list):  # [[field, operator, value], ...]: one field may come twice
        for k, op, v in filters[1:]: get_meta(dt).by[k]
        k, op, v = filters[0]; rest = filters[1:]
        return [r for r in get_all(dt, {k: [op, v]}, fields=[f for f, _o, _v in filters], limit=0) if all(OPS[o](r.get(f), x) for f, o, x in rest)]
    meta, rows = get_meta(dt), DB.get(dt, {}).values()
    if dt == "DocType": rows = [{"name": k, "custom": 0, **v} for k, v in SCHEMA.items()]
    if dt == "Dynamic Link": rows = [{**l, "parent": a["name"], "parenttype": t} for t in ("Address", "Contact") for a in DB.get(t, {}).values() for l in a["links"]]
    for f in [*(filters or {}), *(fields or []), *([pluck] if pluck else [])]:
        if f not in meta.by and f not in STANDARD: raise Exception(f"Unknown column '{f}' in {dt}")
    keep = [r for r in rows if all(OPS[v[0]](r.get(k), v[1]) if isinstance(v, (list, tuple)) else OPS["="](r.get(k), v) for k, v in (filters or {}).items())]
    if order_by:
        for part in reversed(order_by.split(",")):
            k, way = (part.split() + ["asc"])[:2]
            keep.sort(key=lambda r: str(r.get(k) or ""), reverse=way == "desc")
    keep = keep[int(start):][: limit or None]
    if pluck and distinct: return list(dict.fromkeys(r.get(pluck) for r in keep))
    return [r.get(pluck) for r in keep] if pluck else [AttrDict({f: r.get(f) for f in fields or ["name"]}) for r in keep]


def get_doc(dt, name=None):
    if isinstance(dt, dict): return Document(dt)
    if get_meta(dt).issingle: return Document({**DB.get(dt, {}).get(dt, {}), "doctype": dt, "name": dt})
    if name not in DB.get(dt, {}): raise ValidationError(f"{dt} {name} not found")
    return Document({**copy.deepcopy(DB[dt][name]), "doctype": dt})


def exists(dt, name):
    if dt == "DocType" and isinstance(name, str): return name if name in SCHEMA else None
    if isinstance(name, dict): return next(iter(get_all(dt, filters=name, pluck="name")), None)
    return name if name in DB.get(dt, {}) else None


def get_value(dt, name, field, as_dict=False):
    if isinstance(name, dict): name = exists(dt, name)
    if isinstance(field, list):
        row = DB.get(dt, {}).get(name)
        return AttrDict({f: get_value(dt, name, f) for f in field}) if row else None
    if field not in get_meta(dt).by and field not in STANDARD: raise Exception(f"Unknown column {field}")
    return DB.get(dt, {}).get(name, {}).get(field)


def set_value(dt, name, field, value=None, update_modified=True):
    names = get_all(dt, filters=name, pluck="name") if isinstance(name, dict) else [name]
    for n in names: DB[dt][n].update(field if isinstance(field, dict) else {field: value})


class Cache:
    def __init__(self): self.d, self.h = {}, {}
    def get_value(self, k, generator=None):
        if k not in self.d and generator: self.d[k] = generator()
        return self.d.get(k)
    def delete_value(self, k): self.d.pop(k, None)
    def hset(self, n, k, v): self.h.setdefault(n, {})[k] = v
    def hget(self, n, k): return self.h.get(n, {}).get(k)
    def hdel(self, n, k): self.h.get(n, {}).pop(k, None)
    def hkeys(self, n): return list(self.h.get(n, {}))
    def hgetall(self, n): return dict(self.h.get(n, {}))
    def make_key(self, k): return "site|" + k
    def set(self, k, v, nx=False, ex=None):
        if nx and k in self.d: return None
        self.d[k] = v; return True
    def delete(self, k): self.d.pop(k, None)
    def get(self, k): return self.d.get(k)
    def execute_command(self, command, key, *v):  # the Redis commands of connector.py
        with REDIS:
            d = self.d
            if command == "GET": return d.get(key)
            if command == "SET": d[key] = v[0].encode(); return True
            if command == "DEL": return int(d.pop(key, None) is not None)
            if command == "EXISTS": return int(key in d)
            if command == "RPUSH": d.setdefault(key, []).append(v[0].encode()); return len(d[key])
            if command == "LPOP": return d[key].pop(0) if d.get(key) else None
            if command == "LREM":
                had = len(d.get(key, [])); d[key] = [x for x in d.get(key, []) if x != v[1].encode()]; return had - len(d[key])
            raise NotImplementedError(command)
REDIS = threading.Lock()


def flt(v, p=None):
    try: v = float(str(v if v not in (None, "") else 0).replace(",", ""))
    except ValueError: v = 0.0
    return round(v + (1e-9 if v > 0 else -1e-9 if v < 0 else 0), p) if p is not None else v


frappe, utils = types.ModuleType("frappe"), types.ModuleType("frappe.utils")
utils.flt, utils.cint = flt, lambda v=0: int(flt(v))
utils.getdate = lambda v: v if isinstance(v, datetime.date) else datetime.date.fromisoformat(str(v)[:10])
utils.today, utils.add_days = lambda: datetime.date.today().isoformat(), lambda d, n: (utils.getdate(d) + datetime.timedelta(days=n)).isoformat()
def add_months(d, n):
    d = utils.getdate(d); y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return datetime.date(y, m + 1, min(d.day, calendar.monthrange(y, m + 1)[1])).isoformat()
utils.add_months, utils.get_url = add_months, lambda path="": "http://demo.localhost" + path
utils.now_datetime, utils.strip_html, utils.escape_html = lambda: datetime.datetime.now().isoformat(sep=" ", timespec="seconds"), lambda s: re.sub(r"<[^>]*>", "", s), lambda s: html.escape(str(s or ""))
def throw(m, *a, **k): raise ValidationError(m)
def whitelist(methods=None, **k):
    def deco(fn): fn.whitelisted = methods or ["GET", "POST"]; return fn
    return deco
ROLES = {"Administrator": ["System Manager"], "accounts@example.com": ["Accounts User"], "head@example.com": ["Accounts Manager"]}
COMPANIES = {}  # user -> the only companies this user may see
def get_list(dt, **kw):
    rows, mine = get_all(dt, **kw), COMPANIES.get(frappe.session.user)
    return [r for r in rows if (r if isinstance(r, str) else r.get("name")) in mine] if dt == "Company" and mine else rows
def has_permission(dt, ptype="read", doc=None, throw=False):
    ok = frappe.session.user != "nobody@example.com" and not (dt == "Company" and COMPANIES.get(frappe.session.user) and doc not in COMPANIES[frappe.session.user])
    if throw and not ok: raise PermissionError_("Not permitted")
    return ok
MESSAGES, OLD_APPS, HOOKS, HEADERS = [], [], {}, threading.local()  # HOOKS: app -> its doc_events
def enqueue(method, queue=None, timeout=None, enqueue_after_commit=False, job_id=None, deduplicate=False, now=False, **kw):
    if not (deduplicate and any(j[3] == job_id for j in QUEUE)): QUEUE.append((method, kw, frappe.session.user, job_id))
def only_for(roles):
    if not set(roles) & set(frappe.get_roles()): raise PermissionError_("Not permitted")
def log_error(title=None, message=None, reference_doctype=None, reference_name=None, defer_insert=False): ERRORS.append((title, message))
def db_delete(dt, filters):
    for n in get_all(dt, filters=filters, pluck="name"): DB[dt].pop(n)
def erase(dt, name):
    """A user's delete, in Frappe's order; an error undoes it."""
    doc, keep = get_doc(dt, name), copy.deepcopy(DB)
    try:
        groups = hooks.doc_events.get(dt, {}), hooks.doc_events["*"]
        for events in groups:
            if "on_trash" in events: get_attr(events["on_trash"])(doc, "on_trash")
        DB[dt].pop(name)
        for events in groups:
            if "after_delete" in events: get_attr(events["after_delete"])(doc, "after_delete")
    except Exception:
        DB.clear(); DB.update(keep)
        raise
def delete_doc(dt, name, **k): Document({**DB[dt][name], "doctype": dt}).controller("on_trash"); DB[dt].pop(name)
def bank_sum(query, values):  # the one query of tally/bank.py
    company, account, end = values
    rows = [r for r in DB.get("GL Entry", {}).values() if r["company"] == company and r["account"] == account and not r["is_cancelled"] and str(r["posting_date"]) <= end]
    return [[sum(r["debit"] - r["credit"] for r in rows) if rows else None]]
import traceback
frappe.__dict__.update(utils=utils, _=lambda s: s, throw=throw, whitelist=whitelist, only_for=only_for, get_roles=lambda *a: ROLES.get(frappe.session.user, ["Sales User"]),
    conf=AttrDict(), get_installed_apps=lambda: ["frappe", "erpnext", "syncgenie", *OLD_APPS], local=AttrDict(site="demo.localhost", flags=AttrDict()), flags=AttrDict(), session=AttrDict(user="Administrator"), cache=Cache(), log_error=log_error, get_traceback=traceback.format_exc,
    get_meta=get_meta, get_all=get_all, get_list=get_list, has_permission=has_permission, msgprint=lambda m, **k: MESSAGES.append((m, k)), clear_cache=lambda **k: None, get_doc=get_doc, get_cached_doc=get_doc, get_cached_value=get_value, delete_doc=delete_doc, parse_json=lambda v: json.loads(v) if isinstance(v, str) else v,
    get_attr=get_attr, get_hooks=lambda name=None, app_name=None: HOOKS.get(app_name, {}), get_request_header=lambda name, default=None: getattr(HEADERS, "now", {}).get(name) or default,
    db=types.SimpleNamespace(get_singles_dict=lambda dt: DB.get(dt, {}).get(dt, {}), set_single_value=lambda dt, k, v: DB[dt][dt].update({k: v}), sql=bank_sum, get_value=get_value, set_value=set_value, exists=exists, commit=lambda: None, rollback=lambda: None, count=lambda dt, filters=None: len(get_all(dt, filters)), delete=db_delete),
    defaults=types.SimpleNamespace(get_user_default=lambda k, user=None: None, get_global_default=lambda k: "Nova Windows Private Limited"),
    enqueue=enqueue, publish_realtime=lambda *a, **k: POPUPS.append((a, k)), ValidationError=ValidationError, PermissionError=PermissionError_, Redirect=Redirect)
sys.modules["frappe"], sys.modules["frappe.utils"] = frappe, utils
utils.get_datetime = lambda v: v if isinstance(v, datetime.datetime) else datetime.datetime.fromisoformat(str(v))
SERVER = {"workers": 2, "scheduler_off": False}  # for the System check
sys.modules["frappe.utils.background_jobs"] = m = types.ModuleType("frappe.utils.background_jobs"); m.get_workers = lambda: [1] * SERVER["workers"]
sys.modules["frappe.utils.scheduler"] = m = types.ModuleType("frappe.utils.scheduler"); m.is_scheduler_inactive = lambda verbose=True: SERVER["scheduler_off"]
frappe.model = types.ModuleType("frappe.model"); sys.modules["frappe.model"] = frappe.model
sys.modules["frappe.model.document"] = m = types.ModuleType("frappe.model.document"); m.Document = type("Document", (), {})
LIVE = False
import syncgenie.hooks as hooks


# ================================================================ SAMPLE DATA
CO, AB = "Nova Windows Private Limited", "NWPL"
def new(_doctype, **kw): return get_doc({"doctype": _doctype, **kw})
def seed():
    for c, a in ((CO, AB), ("Testing Company", "TC"), ("Sample Studio", "AG")): new("Company", name=c, company_name=c, abbr=a, default_currency="INR").insert()
    for n, p in (("All Item Groups", None), ("Windows", "All Item Groups"), ("Sliding", "Windows")): new("Item Group", name=n, parent_item_group=p).insert()
    for n, w in (("Nos", 1), ("Sq Ft", 0)): new("UOM", name=n, must_be_whole_number=w).insert()
    for n, t in (("GST Sales @ 18%", "Income Account"), ("Output CGST @ 9%", "Tax"), ("Output SGST @ 9%", "Tax"), ("Input CGST", "Tax"), ("Input SGST", "Tax"), ("Cost of Goods Sold", "Expense Account"),
                 ("HDFC Bank", "Bank"), ("Cash", "Cash"), ("Bank Charges", "Expense Account"), ("Round Off", "Round Off"), ("Site Expenses", "Expense Account")):
        new("Account", name=f"{n} - {AB}", account_name=n, account_type=t, root_type="Asset", company=CO, is_group=0).insert()
    for n in ("Stores", "Finished Goods"): new("Warehouse", name=f"{n} - {AB}", company=CO, warehouse_name=n).insert()
    new("Address", name="Arjun-Billing", address_line1="14 Mill Road", city="Coimbatore", state="Tamil Nadu", country="India", pincode="641001", links=[{"link_doctype": "Customer", "link_name": "ARJUN M"}]).insert()
    new("Customer", name="ARJUN M", customer_name="ARJUN M", gstin="33ABCDE1234F1Z5", gst_category="Registered Regular", pan="ABCDE1234F", mobile_no="9000000001").insert()
    new("Customer", name="Kavi & Sons", customer_name="Kavi & Sons", gst_category="Unregistered").insert()
    new("Supplier", name="Glass House", supplier_name="Glass House").insert()
    new("Item", name="SL001", item_name="2 Track Sliding", item_group="Sliding", stock_uom="Nos", is_stock_item=1, gst_hsn_code="76101000").insert()
    new("Item", name="SLM001", item_name="2.5 Track Sliding", item_group="Sliding", stock_uom="Sq Ft", is_stock_item=1, gst_hsn_code="76101000").insert()


def invoice(name, dt="Sales Invoice", lines=(("SL001", 1, 1250.25, "Nos"), ("SLM001", 1, 2100, "Sq Ft")), discount=0, sign=1, company=CO, party="ARJUN M", submit=True, **kw):
    sales = dt in ("Sales Invoice", "Sales Order", "Delivery Note")
    net = flt(sum(q * r for _, q, r, _ in lines), 2)
    tax = flt(net * 0.09, 2)
    grand = flt(net + 2 * tax - discount, 2)
    rounded = int(grand * 100 + 50.0001) // 100
    names = ("Output SGST @ 9%", "Output CGST @ 9%") if sales else ("Input SGST", "Input CGST")
    d = new(dt, name=name, company=company, currency="INR", conversion_rate=1, posting_date="2026-12-22", transaction_date="2026-12-22", **{"customer" if sales else "supplier": party},
        items=[dict(name=f"{name}-i{n}", item_code=i, qty=q * sign, uom=u, conversion_factor=1, rate=r,  stock_qty=q * sign, stock_uom=u, base_amount=flt(q * r, 2) * sign, warehouse=f"Stores - {AB}", income_account=f"GST Sales @ 18% - {AB}", expense_account=f"Cost of Goods Sold - {AB}",
                    delivery_date="2026-12-30", schedule_date="2026-12-30", **({"base_net_amount": flt(q * r, 2) * sign} if dt == "Sales Invoice" else {})) for n, (i, q, r, u) in enumerate(lines)],
        taxes=[dict(name=f"{name}-t{n[7]}", rate=9, charge_type="On Net Total", tax_amount=tax * sign, account_head=f"{n} - {AB}", base_tax_amount=tax * sign, **({"base_tax_amount_after_discount_amount": tax * sign} if dt == "Sales Invoice" else {}), category="Total", add_deduct_tax="Add") for n in names], base_discount_amount=discount * sign, base_grand_total=grand * sign,
        base_rounded_total=rounded * sign, base_rounding_adjustment=flt(rounded - grand, 2) * sign, is_return=int(sign < 0), **kw)
    d.insert()
    return d.submit() if submit else d


def popup(name, **over):
    """The payload the Sync popup sends for an invoice as it is."""
    d = DB["Sales Invoice"][name]; paise = lambda v: int(abs(v) * 100 + 0.5)
    items = [dict(row_id=i["name"], item_code=i["item_code"], qty=abs(i["qty"]), rate=i["rate"], amount=flt(abs(i["qty"]) * i["rate"], 2)) for i in d["items"]]
    net = flt(sum(i["amount"] for i in items), 2); taxes = [dict(row_id=t["name"], amount=abs(t["base_tax_amount"])) for t in d["taxes"]]
    exact = flt(net + sum(t["amount"] for t in taxes), 2); total = (paise(exact) + 50) // 100
    return json.dumps(dict(sales_invoice_id=name, customer=d["customer"], items=items, subtotal=net, apply_taxes=True, taxes=taxes, round_off=flt(total - exact, 2), grand_total=total) | over)


def start(live=False):
    global LIVE
    LIVE = live
    srv = ThreadingHTTPServer(("127.0.0.1", 0), TallyHTTP); srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    for n in ("NOVA WINDOWS PVT LTD - FY 2026-27", "Testing Company"): TALLY.add(n)
    TALLY.names.update({"gst sales @ 18%": "GST Sales @ 18%", "hdfc bank": "HDFC Bank", "output cgst @ 9%": "Output CGST @ 9%", "output sgst @ 9%": "Output SGST @ 9%"})
    seed()
    importlib.import_module("syncgenie.install").after_install()
    importlib.import_module("syncgenie.billing").buy("premium", "upi")  # the plan tests change it
    return f"http://127.0.0.1:{srv.server_address[1]}"


# ================================================================ WEB SERVER FOR THE SCREENS
class Web(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, code, data, kind="application/json"):
        data = data if isinstance(data, bytes) else data.encode()
        self.send_response(code); self.send_header("Content-Type", kind); self.send_header("Content-Length", str(len(data))); self.send_header("Cache-Control", "no-store"); self.end_headers(); self.wfile.write(data)
    def do_GET(self):
        path, _, query = self.path.partition("?")
        if path in ("/syncgenie", "/tally"):  # /tally?as=accounts@example.com shows the page as that user
            frappe.session.user = dict(urllib.parse.parse_qsl(query)).get("as", "Administrator")
            page, manager = open(f"{ROOT}/syncgenie/www/syncgenie.html", encoding="utf-8").read(), "System Manager" in frappe.get_roles()
            page = re.sub(r"{% if not manager %}(.*?){% endif %}", (lambda m: m.group(1)) if not manager else "", page, flags=re.S)
            page = re.sub(r"{% if manager %}(.*?){% endif %}", (lambda m: m.group(1)) if manager else "", page, flags=re.S)
            return self.send(200, page.replace("{{ version }}", "dev").replace("{{ csrf_token }}", "demo").replace("{{ site }}", "demo.localhost").replace("{{ plan }}", importlib.import_module("syncgenie.settings").plan()), "text/html")
        if path == "/api/method/syncgenie.tally.dashboard.get_data":
            return self.answer(importlib.import_module("syncgenie.tally.dashboard").get_data, dict(urllib.parse.parse_qsl(query)))
        if path.startswith("/assets/syncgenie/") and ".." not in path:
            f = f"{ROOT}/syncgenie/public/" + path[len("/assets/syncgenie/"):]
            if os.path.isfile(f): return self.send(200, open(f, "rb").read(), mimetypes.guess_type(f)[0] or "text/plain")
        self.send(404, "Not here in the demo", "text/plain")
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or "{}")
        module, name = self.path.removeprefix("/api/method/").rsplit(".", 1)
        HEADERS.now = self.headers
        if module == "syncgenie.connector" and name in ("poll", "answer"):  # a guest with the key; must not wait for the job that waits for it
            return self.answer(getattr(importlib.import_module(module), name), body, lock=threading.Lock())
        self.answer(getattr(importlib.import_module(module if module in ("syncgenie.api", "syncgenie.billing", "syncgenie.connector", "syncgenie.tally.bank", "syncgenie.tally.live_sync") else "syncgenie.api"), name, None), body, self.headers.get("X-Frappe-CSRF-Token") == "demo")
    def answer(self, fn, body, token=True, lock=None):
        try:
            if not token or not getattr(fn, "whitelisted", None): raise PermissionError_("Not permitted")
            with lock or LOCK: data = json.dumps({"message": fn(**body)}, default=str)
            self.send(200, data)
        except ValidationError as e:
            self.send(403 if isinstance(e, PermissionError_) else 417, json.dumps({"_server_messages": json.dumps([json.dumps({"message": str(e)})])}))
        except Exception:
            traceback.print_exc(); self.send(500, json.dumps({"exc": "error"}))


def demo():
    """Sample data that shows every state of the dashboard."""
    global LIVE
    LIVE = False
    api, tally = importlib.import_module("syncgenie.api"), importlib.import_module("syncgenie.tally.live_sync")
    T1, T2 = TALLY.open
    api.save_settings({"timeout": 2, "tally_place": "Another place", "connect_by": "Direct address", "invoice_edit": 1, "invoice_cancel": 1}, companies=[{"company": CO, "tally_company": "NOVA WINDOWS PVT LTD", "enabled": 1}, {"company": "Testing Company", "tally_company": "Testing Company", "enabled": 1}]); api.quick_setup()
    DB["User"] = {u: {"name": u, "full_name": n} for u, n in (("Administrator", "Administrator"), ("meena@example.com", "Meena R"), ("arun@example.com", "Arun K"), ("accounts@example.com", "Priya S"))}
    ROLES.update({"meena@example.com": ["Accounts User"], "arun@example.com": ["Accounts Manager"]})
    api.save_settings({"customer_companies": "The company of the customer's Lead"})
    for n in ("Lakshmi Constructions", "Sri Murugan Homes", "Anand Interiors"): new("Lead", name=f"L-{n}", lead_name=n, company=CO).insert(); new("Customer", name=n, customer_name=n, lead_name=f"L-{n}").insert()
    new("Lead", name="L-ARJUN", lead_name="Arjun", company=CO).insert()
    for n in ("ARJUN M",): DB["Customer"][n]["lead_name"] = "L-ARJUN"; get_doc("Customer", n).save()
    DB["Customer"]["Kavi & Sons"]["lead_name"] = "L-ARJUN"; get_doc("Customer", "Kavi & Sons").save()
    new("Customer", name="Ravi Traders", customer_name="Ravi Traders").insert()  # no Lead: shown as a problem
    for n in ("SL001", "SLM001"): DB["Item"][n]["item_defaults"] = [{"company": CO}]; tally.push_item(n)
    flush()
    today = datetime.date.today().isoformat()
    def make(name, who="meena@example.com", sync=True, **kw):
        frappe.session.user = who; invoice(name, **kw); DB["Sales Invoice"][name].update(posting_date=today, posting_time="11:20:00", customer_name=DB["Sales Invoice"][name]["customer"])
        if sync: r = tally.push_configured_invoice(popup(name))
        flush()
    many = [("Lakshmi Constructions", 4, 3200), ("Sri Murugan Homes", 12, 1850.5), ("Anand Interiors", 2, 8400), ("ARJUN M", 6, 2210), ("Lakshmi Constructions", 9, 990), ("Sri Murugan Homes", 1, 45000)]
    for n, (party, q, r) in enumerate(many): make(f"SINV-26-{101 + n:05}", ("meena@example.com", "arun@example.com")[n % 2], party=party, lines=(("SL001", q, r, "Nos"),))
    make("SINV-26-00110", party="Anand Interiors", sign=-1, return_against="SINV-26-00103", lines=(("SL001", 1, 8400, "Nos"),))
    make("SINV-26-00111", party="ARJUN M", lines=(("SLM001", 3, 1200, "Sq Ft"),)); get_doc("Sales Invoice", "SINV-26-00111").cancel(); flush()
    make("SINV-26-00112", party="ARJUN M"); key = next(k for k in TALLY.books[T1]["vouchers"] if k.endswith("00112")); TALLY.books[T1]["vouchers"].pop(key)
    make("SINV-26-00113", party="Kavi & Sons", sync=False)
    make("SINV-26-00114", party="Kavi & Sons"); next(v for k, v in TALLY.books[T1]["vouchers"].items() if k.endswith("00114"))["el"].find("LEDGERENTRIES.LIST/AMOUNT").text = "-4000.00"
    TALLY.open.remove(T1); make("SINV-26-00115", party="Sri Murugan Homes"); TALLY.open.insert(0, T1)
    TALLY.mode = "lose_reply"; make("SINV-26-00116", party="Lakshmi Constructions"); TALLY.mode = "ok"
    B = TALLY.books[T1]; keep = B["Ledger"].pop("output cgst @ 9%"); make("SINV-26-00117", party="Anand Interiors"); B["Ledger"]["output cgst @ 9%"] = keep
    frappe.session.user = "Administrator"
    new("Site Expense", name="EXP-0001", company=CO, expense_date=today, site_name="Avinashi Road", remarks="Labour", lines=[dict(account=f"Bank Charges - {AB}", debit=700), dict(account=f"Cash - {AB}", credit=700)]).insert().submit()
    get_doc("Supplier", "Glass House").save(); flush()
    for t in ("purchase_invoice",): m = get_doc("SyncGenie Mapping", next(x["name"] for x in api.mapping_list() if x["template"] == t)); m.enabled = 1; m.save()
    new("Item", name="DOOR-01", item_name="Sample Door", item_group="Sliding", stock_uom="Nos", is_stock_item=1).store()
    for n, q in (("PINV-26-00004", 3), ("PINV-26-00005", 1)): invoice(n, dt="Purchase Invoice", party="Glass House", lines=(("DOOR-01", q, 122, "Nos"),)); DB["Purchase Invoice"][n].update(posting_date=today, supplier_name="Glass House"); n == "PINV-26-00004" and flush(); QUEUE.clear()
    # the bank: payments that went to Tally, one with another amount there, one missing, one made by hand; and the same on a statement
    for k in ("receipt", "payment"): m = get_doc("SyncGenie Mapping", next(x["name"] for x in api.mapping_list() if x["template"] == k)); m.enabled = 1; m.save()
    for n, kind, party, amount, ref in ((1, "Receive", "Lakshmi Constructions", 12800, "UTR5500112233"), (2, "Receive", "Anand Interiors", 16800, "CHQ000451"), (3, "Pay", "Glass House", 4320, "UTR5500112299"), (4, "Receive", "ARJUN M", 5000, "UTR5500112401")):
        bank_entry(f"PAY-26-{n:05}", kind, party, amount, ref, today, send=n != 4)
    for l in next(v for k, v in TALLY.books[T1]["vouchers"].items() if k.endswith("PAY-26-00002"))["el"].findall("ALLLEDGERENTRIES.LIST"): l.find("AMOUNT").text = l.findtext("AMOUNT").replace("16800", "16000")
    by_hand(TALLY.books[T1], "77001", "Payment", "12", today.replace("-", ""), {"HDFC Bank": 236, "Bank Charges": -236})
    # earlier months, for the figures under Billing
    first = datetime.date.today().replace(day=1)
    for back, much in enumerate((41, 38, 52, 29, 33, 18), 1):
        date = first
        for _n in range(back): date = (date - datetime.timedelta(days=1)).replace(day=1)
        for n in range(much): new("SyncGenie Activity", name=f"old-{back}-{n}", time=f"{date.isoformat()} 10:{n:02d}:00", action="created", document_type="Sales Invoice", document=f"SINV-OLD-{back}{n:03}", user="Meena R", tally_company=T1, message="Voucher created.").store()
    api.save_settings({"invoice_edit": 0})  # the figures above were sent with the popup; a new site sends on submit
    LIVE = True


def by_hand(b, i, kind, number, date, lines):
    """A voucher typed in Tally itself: {ledger: amount}, a debit is negative."""
    el = ET.fromstring(f"<VOUCHER><DATE>{date}</DATE><VOUCHERTYPENAME>{kind}</VOUCHERTYPENAME><VOUCHERNUMBER>{number}</VOUCHERNUMBER><PARTYLEDGERNAME>{list(lines)[-1]}</PARTYLEDGERNAME></VOUCHER>")
    for k, v in lines.items(): line = ET.SubElement(el, "ALLLEDGERENTRIES.LIST"); ET.SubElement(line, "LEDGERNAME").text = k; ET.SubElement(line, "AMOUNT").text = f"{v:.2f}"
    b["vouchers"][f"hand-{i}"] = {"id": i, "el": el}


def bank_entry(name, kind, party, amount, ref, date, send=True):
    """A payment entry with its general ledger lines, as ERPNext writes them."""
    came, mine = kind == "Receive", f"HDFC Bank - {AB}"
    d = new("Payment Entry", name=name, company=CO, posting_date=date, payment_type=kind, party_type="Customer" if came else "Supplier", party=party, paid_from=f"Debtors - {AB}" if came else mine, paid_to=mine if came else f"Creditors - {AB}",
            paid_amount=amount, received_amount=amount, base_paid_amount=amount, base_received_amount=amount, base_total_allocated_amount=0, unallocated_amount=amount, source_exchange_rate=1, target_exchange_rate=1, references=[], deductions=[], reference_no=ref, reference_date=date)
    for account, debit in ((mine, came), (f"Debtors - {AB}", not came)): new("GL Entry", name=f"GL-{name}-{account[:4]}", voucher_type="Payment Entry", voucher_no=name, account=account, company=CO, posting_date=date, debit=amount if debit else 0, credit=0 if debit else amount, against=party if account == mine else mine, is_cancelled=0).store()
    if send: d.insert().submit(); flush()
    else: d.store(); DB["Payment Entry"][name]["docstatus"] = 1


if __name__ == "__main__":
    url = start(live=True)
    print("Simulated Tally:", url, flush=True)
    frappe.conf.tally_url = url
    s = get_doc("SyncGenie Settings"); s.tally_url = "" if "--setup" in sys.argv else url; s.save()
    demo() if "--setup" not in sys.argv else DB["SyncGenie Payment"].clear()
    port = int(os.environ.get("PORT", 8770))
    print(f"http://127.0.0.1:{port}/syncgenie", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), Web).serve_forever()
