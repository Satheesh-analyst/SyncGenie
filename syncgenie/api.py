"""What the screens call. The dashboard is for everyone in accounts; setup is for System Managers and SyncGenie Managers."""

import json
import re

import frappe
from frappe import _
from frappe.utils import cint, get_url

from syncgenie import __version__, activity, check, connector, engine, install, settings
from syncgenie.tally import dashboard
from syncgenie.tally import live_sync as tally
from syncgenie.tally.live_sync import TallyError
from syncgenie.targets import TARGETS, public_catalogue
from syncgenie.templates import TEMPLATES

ROLES = ("System Manager", "SyncGenie Manager")
DASHBOARD_ROLES = dashboard.PAGE_ROLES
LAYOUT = ("Section Break", "Column Break", "Tab Break", "HTML", "Button", "Heading", "Fold", "Image", "Password", "Signature", "Geolocation", "Table", "Table MultiSelect")
HIDDEN_MODULES = ("Core", "Custom", "Desk", "Email", "Automation", "Printing", "Website", "Workflow", "Integrations", "Social", "SyncGenie")
SETTING_FIELDS = ("enabled", "tally_url", "timeout", "auto_retry", "max_attempts", "keep_logs_days", "round_off_ledger", "discount_ledger", "godown", "ledger_format",
                  "customer_group", "sales_voucher_type", "credit_note_voucher_type", "keep_history_days", "sync_customers", "sync_items", "sync_invoices", "customer_companies", "rename_items", "tally_place",
                  "items_everywhere", "return_from_tally", "connect_by", "sync_suppliers", "supplier_group", "supplier_approved_state", "invoice_cancel", "invoice_delete", "invoice_edit")
ADDONS = ("cancel_in_tally", "delete_in_tally", "edit_values")  # of a mapping; of sales invoices: invoice_cancel, invoice_delete, invoice_edit


def has_app_permission():
    return bool(set(DASHBOARD_ROLES) & set(frappe.get_roles()))


def is_manager():
    return bool(set(ROLES) & set(frappe.get_roles()))


def only_managers():
    frappe.only_for(ROLES)


def boot(bootinfo):
    """For the forms: DocTypes with a "Send to Tally" button, and whether sales invoices get "Sync". Never breaks the desk."""
    try:
        bootinfo.syncgenie = {"doctypes": list(engine.active_mappings()), "invoices": int(bool(cint(settings.get().sync_invoices) and settings.allows("sales")))}
    except Exception:
        bootinfo.syncgenie = {"doctypes": [], "invoices": 0}


# ================================================================ DASHBOARD

@frappe.whitelist()
def start():
    """What the page needs before its first screen."""
    frappe.only_for(DASHBOARD_ROLES)
    s, linked = settings.get(), settings.linked_companies()
    return {"manager": is_manager(), "may_resend": bool({*ROLES, "Accounts Manager"} & set(frappe.get_roles())), "live": cint(s.enabled), "plan": settings.plan(), "ready": bool(settings.connected() and linked), "version": __version__, "user": _me(),
            "companies": [c for c in frappe.get_list("Company", pluck="name", order_by="name asc", limit_page_length=0) if c in linked]}


def _me():
    user = frappe.db.get_value("User", frappe.session.user, ["full_name", "email"], as_dict=True) or {}
    return {"name": user.get("full_name") or frappe.session.user, "email": user.get("email") or frappe.session.user, "role": "Manager" if is_manager() else "User"}


@frappe.whitelist()
def activity_detail(name):
    """The XML sent and Tally's reply, for one line of the history."""
    only_managers()
    return frappe.db.get_value("SyncGenie Activity", name, "details") or ""


@frappe.whitelist(methods=["POST"])
def send_again(doctype, name, log=""):
    """From the "Needs attention" list. Anyone who may change the document may do this."""
    frappe.only_for(DASHBOARD_ROLES)
    if log:
        d = frappe.get_doc("SyncGenie Log", log)
        doctype, name = d.reference_doctype, d.reference_name
    doctype = "Sales Invoice" if doctype == "Credit Note" else doctype
    doc = frappe.get_doc(doctype, name)
    doc.check_permission("submit" if frappe.get_meta(doctype).is_submittable else "write")
    settings.need_live()
    if log:
        settings.need("addons")
        frappe.flags.tally_button = "Sync button"
        return engine.again(d.mapping, doc, d.company)
    if doctype in ("Customer", "Supplier", "Item"):
        r = tally._run(doctype, name)
        if r.get("skipped"):
            return {"status": "Skipped", "message": r["skipped"]}
        return {"status": "Success" if r.get("ok") else "Failed", "message": r.get("company_error") or r.get("error") or tally.last_error(doctype, name) or _("{0} is in Tally.").format(name)}
    if doctype != "Sales Invoice":
        frappe.throw(_("Open the document and send it from there."))
    if doc.docstatus == 2:
        r = tally.cancel_voucher(name, user=frappe.session.user)
        return {"status": "Success" if r.get("ok") else "Failed", "message": r.get("error") or _("{0} is cancelled in Tally.").format(name)}
    return _send_waiting(doc)


def _send_waiting(doc):
    """An invoice that waits for Tally, or whose reply was lost: with the figures confirmed in the popup, never others."""
    store = tally._cache()
    if store.hget(tally._UNSURE_KEY, doc.name) and not store.hget(tally._PENDING_KEY, doc.name):
        if not tally._lock(doc.name):
            frappe.throw(_("{0} is being synced right now.").format(doc.name))
        try:
            found = tally._after_lost_reply(doc, tally.resolve_open(tally.get_company(doc.company), tally.list_open_companies()))
        except TallyError as e:
            return {"status": "Failed", "message": str(e)}
        finally:
            tally._unlock(doc.name)
        if found:
            return {"status": "Success", "message": _("{0} had reached Tally: voucher ID {1}. It was not sent again.").format(doc.name, found["voucher_id"])}
        return {"status": "Failed", "message": _("{0} is not in Tally. Open it and press Sync again.").format(doc.name)}
    raw = store.hget(tally._PENDING_KEY, doc.name)
    if not raw and settings.addon("invoice_edit"):
        return {"status": "Failed", "message": _("Open {0} and press Sync.").format(doc.name)}
    data = json.loads(raw) if raw else {"auto": 1, "how": "Sync button"}
    data.pop("_user", None)
    r = tally._push_configured(doc, data, from_queue=True)
    if r.get("queued"):
        return {"status": "Failed", "message": r["message"]}
    if r.get("recovered"):
        return {"status": "Success", "message": _("{0} had reached Tally: voucher ID {1}. It was not sent again.").format(doc.name, r["voucher_id"])}
    return {"status": "Success" if r.get("ok") else "Failed", "message": r.get("error") or _("{0} is in Tally: voucher ID {1}.").format(doc.name, r.get("voucher_id"))}


@frappe.whitelist(methods=["POST"])
def allow_resync(invoice):
    """The voucher was deleted in Tally by hand: let the Sync button send this invoice again. Tally is asked first."""
    frappe.only_for((*ROLES, "Accounts Manager"))
    settings.need("sales")
    doc = frappe.get_doc("Sales Invoice", invoice)
    doc.check_permission("submit")
    memory = tally.voucher_memory(doc.name) or {}
    try:
        company = tally.resolve_open(tally.get_company(doc.company), tally.list_open_companies())
        voucher = tally._find_voucher(doc, company, memory)
    except TallyError as e:
        frappe.throw(_("Tally has to be checked first: {0}").format(str(e)))
    if voucher:
        frappe.throw(_("{0} is still in Tally (voucher ID {1}). Delete that voucher in Tally first.").format(doc.name, voucher["id"]))
    tally._forget(doc.name)
    activity.add(action="note", document_type="Sales Invoice", document=doc.name, tally_company=company, how="Dashboard",
                 message="Its voucher is not in Tally any more, so it may be sent again with the Sync button.")
    return {"ok": True}


# ================================================================ SETUP

@frappe.whitelist()
def bootstrap():
    only_managers()
    s, linked = settings.get(), {r.company: r for r in settings.get().get("companies") or []}
    companies = frappe.get_all("Company", fields=["name", "abbr"], order_by="name")
    return {
        "settings": {f: s.get(f) for f in SETTING_FIELDS}, "server_ip": check.tailscale_ip(), "connector": connector.status(), "server": _server(),
        "deal_field": tally.deal_field() or "", "supplier_states": _supplier_states(),
        "companies": [{"company": c["name"], "abbr": c["abbr"], "tally_company": (linked[c["name"]].tally_company or "") if c["name"] in linked else "",
                       "enabled": cint(linked[c["name"]].enabled) if c["name"] in linked else 0,
                       "new_items": cint(linked[c["name"]].new_items) if c["name"] in linked else 1} for c in companies],
        "mappings": mapping_list(), "catalogue": public_catalogue(),
        "templates": [{"key": k, "title": t["title"], "document_type": t["document_type"], "target": t["target"]} for k, t in TEMPLATES.items()
                      if frappe.db.exists("DocType", t["document_type"])],
    }


def _server():
    """The ERP side, for the Connection page."""
    versions = {}
    for app in ("erpnext", "frappe"):
        try:
            versions[app] = str(frappe.get_attr(f"{app}.__version__"))
        except Exception:
            versions[app] = ""
    return {"site": get_url(), **versions}


def _supplier_states():
    """The states of the Supplier workflow, to choose the approved ones from. [] = this site has none."""
    flow = frappe.db.get_value("Workflow", {"document_type": "Supplier", "is_active": 1}, "name")
    return list(dict.fromkeys(frappe.get_all("Workflow Document State", filters={"parent": flow, "parenttype": "Workflow"}, pluck="state", order_by="idx asc"))) if flow else []


def mapping_list():
    rows = frappe.get_all("SyncGenie Mapping", fields=["name", "title", "enabled", "document_type", "target", "send_on", "template", *ADDONS], order_by="creation asc")
    rows = [r for r in rows if r["document_type"] not in engine.CORE]  # a Supplier mapping of an older version: built in now
    return [{**r, "voucher": int(TARGETS[r["target"]]["kind"] == "voucher"), "target_label": TARGETS[r["target"]]["label"], "group": TARGETS[r["target"]]["group"], "tested": TARGETS[r["target"]]["tested"]}
            for r in rows if r["target"] in TARGETS]


@frappe.whitelist(methods=["POST"])
def save_settings(values=None, companies=None, ledger_map=None):
    only_managers()
    s = frappe.get_doc(settings.SETTINGS)
    if any(cint(v) and not cint(s.get(k)) for k, v in (frappe.parse_json(values) or {}).items() if k in ("invoice_cancel", "invoice_delete", "invoice_edit")):
        settings.need("addons")
    for key, value in (frappe.parse_json(values) or {}).items():
        if key in SETTING_FIELDS:
            s.set(key, value.strip() if isinstance(value, str) else value)
    if s.tally_url and not re.match(r"^https?://[^\s/]+/?$", s.tally_url):
        frappe.throw(_("The Tally address must look like http://100.64.0.5:9000"))
    if companies is not None:
        s.set("companies", [{"company": c["company"], "tally_company": (c.get("tally_company") or "").strip(), "enabled": cint(c.get("enabled")), "new_items": cint(c.get("new_items", 1))}
                            for c in frappe.parse_json(companies) if (c.get("tally_company") or "").strip()])
    if ledger_map is not None:  # {account: ledger}; an empty name goes back to the ERPNext name
        current = settings.ledger_map()
        current.update(frappe.parse_json(ledger_map))
        s.set("ledger_map", [{"account": a, "tally_ledger": l.strip()} for a, l in current.items() if (l or "").strip()])
    linked = [c for c in s.get("companies") or [] if cint(c.enabled)]
    if cint(s.items_everywhere) and linked and not any(cint(c.new_items) for c in linked):
        frappe.throw(_("New items go to several companies: tick at least one linked company under Doctypes > Items, or switch that off."))
    if cint(s.enabled):
        other = install.earlier_app()
        if other:
            frappe.throw(_("The app {0} is still installed on this site and sends the same documents, so everything would go to Tally twice. Uninstall it, or remove its live_sync lines from its hooks.py and run bench migrate. Then switch live sync on.").format(other))
        install.move_over()
    s.save()
    return {"ok": True}


def _base(name):
    """'ABC Traders Private Limited' and 'ABC TRADERS PVT LTD - FY 2026-27' -> 'ABC TRADERS'."""
    words = " ".join((name or "").split())
    cut = re.search(r"\s*(\(|-|,|\bprivate\b|\bpvt\b|\blimited\b|\bltd\b|\bllp\b|\bfy\b|\b20\d\d\b|\bfrom\b)", words, re.I)
    return words[: cut.start()].strip() if cut and cut.start() else words


def _without_year(name):
    """'ABC TRADERS PVT LTD - FY 2026-27' -> 'ABC TRADERS PVT LTD': next year's company is found too."""
    cut = re.search(r"\s*[-(,]?\s*(\bFY\b|\bF\.Y\.|\bfrom\b|\(?\b20\d\d\b).*$", " ".join((name or "").split()), re.I)
    return (name[: cut.start()].strip() if cut and cut.start() else name) if " ".join(name.split()) == name else name


@frappe.whitelist(methods=["POST"])
def check_everything():
    """The System check page: is the app complete on this server, and where does the way to Tally end?"""
    only_managers()
    return {"app": check.app(), "connection": check.connection(), "server_ip": check.tailscale_ip()}


@frappe.whitelist(methods=["POST"])
def test_connection():
    """Which companies are open in Tally, and which ERPNext company each one looks like."""
    only_managers()
    try:
        names = [n for n in tally.list_open_companies() if n]
    except TallyError as e:
        return {"ok": False, "message": str(e)}
    suggestions = {}
    for c in frappe.get_all("Company", pluck="name"):
        same = {_without_year(n) for n in names if _base(n).casefold() == _base(c).casefold()}
        if len(same) == 1:
            suggestions[c] = same.pop()
    # What the user chooses from: the full name as Tally shows it, saved without the year so that next year's books are found too.
    # Two books that differ only in the year keep their full names.
    short = [_without_year(n) for n in names]
    choices = [{"label": n, "value": s if short.count(s) == 1 else n} for n, s in zip(names, short)]
    return {"ok": True, "open": names, "suggestions": suggestions, "choices": choices}


@frappe.whitelist(methods=["POST"])
def quick_setup(template=None):
    """Add one ready-made mapping, or with no name every one this site can use. They are added switched off."""
    only_managers()
    settings.need("addons")
    if template and template not in TEMPLATES:
        frappe.throw(_("There is no such ready-made doctype."))
    have = set(frappe.get_all("SyncGenie Mapping", pluck="template"))
    made = []
    for key, t in TEMPLATES.items():
        if template and key != template or key in have or not frappe.db.exists("DocType", t["document_type"]):
            continue
        frappe.get_doc({"doctype": "SyncGenie Mapping", **from_template(key)}).insert()
        made.append(t["title"])
    engine.clear_cache()
    return {"made": made, "mappings": mapping_list()}


# ================================================================ FIELDS OF ANY DOCTYPE

@frappe.whitelist()
def doctypes():
    only_managers()
    settings.need("addons")
    rows = frappe.get_all("DocType", filters={"istable": 0, "issingle": 0}, fields=["name", "module", "custom", "is_submittable"], order_by="name")
    return [r for r in rows if (r["module"] not in HIDDEN_MODULES or r["custom"]) and r["name"] not in (*engine.CORE, "Address", "Contact", "Bank Account")]


def _fields(doctype, prefix=""):
    out = [{"path": f"{prefix}name", "label": "ID", "type": "Data", "link": ""}]
    meta = frappe.get_meta(doctype)
    for df in meta.fields:
        if df.fieldtype not in LAYOUT:
            out.append({"path": prefix + df.fieldname, "label": df.label or df.fieldname, "type": df.fieldtype, "link": df.options if df.fieldtype == "Link" else ""})
    names = {df.fieldname for df in meta.fields}
    return [{"path": prefix + k, "label": label, "type": "Worked out", "link": ""} for k, (label, needs) in engine.VIRTUAL.items() if needs in names] + out


@frappe.whitelist()
def doctype_fields(doctype, prefix=""):
    """The document's own fields, then one group per child table. With a prefix: the fields of a linked document."""
    only_managers()
    settings.need("addons")
    if prefix:
        return [{"table": "", "label": doctype, "fields": _fields(doctype, prefix)}]
    meta = frappe.get_meta(doctype)
    groups = [{"table": "", "label": doctype, "fields": _fields(doctype)}]
    if meta.get_field(f"{doctype.lower()}_primary_address"):
        groups[0]["fields"].insert(1, {"path": engine.ADDRESS, "label": "Primary address", "type": "Link", "link": "Address", "only_open": 1})
    return groups + [{"table": df.fieldname, "label": df.label or df.fieldname, "fields": _fields(df.options, f"{df.fieldname}.")}
                     for df in meta.fields if df.fieldtype in ("Table", "Table MultiSelect")]


def _path_ok(doctype, path):
    """True when every step of "items.item_code.gst_hsn_code" exists on this site."""
    current, parts = doctype, path.split(".")
    for n, part in enumerate(parts):
        last = n == len(parts) - 1
        if part in engine.VIRTUAL:
            return last and frappe.get_meta(current).get_field(engine.VIRTUAL[part][1]) is not None
        if part == engine.ADDRESS:
            current = "Address"
            continue
        if part == "name":
            return last
        df = frappe.get_meta(current).get_field(part)
        if not df or df.fieldtype == "Password":
            return False
        if last:
            return df.fieldtype not in LAYOUT
        current = df.options if df.fieldtype in ("Link", "Table", "Table MultiSelect") else None
        if not current:
            return False
    return False


# ================================================================ MAPPINGS

def from_template(key):
    t = TEMPLATES[key]
    rows = []
    for target_field, source in t["fields"].items():
        if source.startswith("="):
            rows.append({"target_field": target_field, "source_type": "Fixed", "fixed_value": source[1:]})
        elif _path_ok(t["document_type"], source):
            rows.append({"target_field": target_field, "source_type": "Field", "source": source})
    conditions = [c for c in t["conditions"] if _path_ok(t["document_type"], c["field"])]
    voucher = TARGETS[t["target"]]["kind"] == "voucher"
    return {"title": t["title"], "document_type": t["document_type"], "target": t["target"], "send_on": t["send_on"], "enabled": 0, "template": key,
            "update_existing": t.get("update_existing", 0 if voucher else 1), "create_missing": 1, "cancel_in_tally": 0, "delete_in_tally": 0, "edit_values": 0,
            "company_mode": t.get("company_mode", "From the document"), "conditions": json.dumps(conditions), "fields_map": rows}


SAME = {"name": ("title", "name"), "number": ("name",), "date": ("posting_date", "transaction_date", "date"), "party": ("customer", "supplier", "party"),
        "total": ("@total", "grand_total", "total", "amount"), "item": ("item_code", "item"), "qty": ("stock_qty", "qty", "quantity"), "unit": ("stock_uom", "uom", "unit"),
        "amount": ("base_amount", "amount"), "ledger": ("account", "account_head", "income_account", "expense_account"), "narration": ("remarks", "description"),
        "reference": ("reference_no", "bill_no"), "reference_date": ("reference_date", "bill_date"), "mobile": ("mobile_no", "mobile"), "email": ("email_id", "email"),
        "hsn": ("gst_hsn_code",), "parent": (), "debit": ("debit",), "credit": ("credit",)}


@frappe.whitelist()
def auto_map(doctype, target):
    """Fill the mapping: the ready-made one for this pair if there is one, else fields with matching names."""
    only_managers()
    settings.need("addons")
    for key, t in TEMPLATES.items():
        if t["document_type"] == doctype and t["target"] == target:
            return from_template(key)
    meta, rows = frappe.get_meta(doctype), []
    tables = [df for df in meta.fields if df.fieldtype == "Table"]

    def pick(names, prefix, dt, label):
        have = {f["path"][len(prefix):]: f for f in _fields(dt, prefix)}
        for n in names:
            if n in have:
                return prefix + n
        return next((f["path"] for f in have.values() if f["label"].strip().lower() == label.lower()), None)

    for section in TARGETS[target]["sections"]:
        best = {}
        if section["table"]:
            for df in tables:
                found = {f["key"]: pick(SAME.get(f["key"], (f["key"],)), f"{df.fieldname}.", df.options, f["label"]) for f in section["fields"]}
                found = {k: v for k, v in found.items() if v}
                if len(found) > max(len(best), 1):
                    best = found
        else:
            best = {f["key"]: pick(SAME.get(f["key"], (f["key"],)), "", doctype, f["label"]) for f in section["fields"]}
        rows += [{"target_field": f"{section['key']}.{k}", "source_type": "Field", "source": v} for k, v in best.items() if v]
    if TARGETS[target].get("parent"):
        rows.append({"target_field": "main.parent", "source_type": "Fixed", "fixed_value": TARGETS[target]["parent"]})
    voucher = TARGETS[target]["kind"] == "voucher"
    return {"title": f"{meta.name} to {TARGETS[target]['label']}", "document_type": doctype, "target": target, "enabled": 0, "template": "",
            "send_on": "Save" if not voucher else "Submit" if meta.is_submittable else "Manual", "update_existing": 0 if voucher else 1, "create_missing": 1,
            "cancel_in_tally": 0, "delete_in_tally": 0, "edit_values": 0, "company_mode": "From the document", "conditions": "[]", "fields_map": rows}


MAPPING_FIELDS = ("title", "enabled", "document_type", "target", "send_on", "update_existing", "create_missing", *ADDONS, "company_mode", "conditions", "template")


@frappe.whitelist()
def get_mapping(name):
    only_managers()
    settings.need("addons")
    m = frappe.get_doc("SyncGenie Mapping", name)
    return {"name": m.name, **{f: m.get(f) for f in MAPPING_FIELDS},
            "fields_map": [{k: r.get(k) or "" for k in ("target_field", "source_type", "source", "fixed_value", "transform")} for r in m.fields_map]}


def _mapping_doc(data, save=False):
    data = frappe.parse_json(data)
    values = {f: data.get(f) for f in MAPPING_FIELDS if f in data}
    if not isinstance(values.get("conditions"), str):
        values["conditions"] = json.dumps(values.get("conditions") or [])
    rows = [{k: r.get(k) or "" for k in ("target_field", "source_type", "source", "fixed_value", "transform")} for r in data.get("fields_map") or []]
    if data.get("name") and save:
        m = frappe.get_doc("SyncGenie Mapping", data["name"])
        m.update(values)
    else:
        m = frappe.get_doc({"doctype": "SyncGenie Mapping", **values})
    m.set("fields_map", rows)
    return m


@frappe.whitelist(methods=["POST"])
def save_mapping(data):
    only_managers()
    settings.need("addons")
    m = _mapping_doc(data, save=True)
    m.save()
    return get_mapping(m.name)


@frappe.whitelist(methods=["POST"])
def toggle_mapping(name, enabled):
    only_managers()
    if cint(enabled):
        settings.need("addons")
    m = frappe.get_doc("SyncGenie Mapping", name)
    m.enabled = cint(enabled)
    m.save()
    return mapping_list()


@frappe.whitelist(methods=["POST"])
def set_addon(name, addon, on):
    """One add-on of one doctype: cancel in Tally, delete in Tally, or change values before sending."""
    only_managers()
    if addon not in ADDONS:
        frappe.throw(_("There is no such add-on."))
    if cint(on):
        settings.need("addons")
    m = frappe.get_doc("SyncGenie Mapping", name)
    m.set(addon, cint(on))
    m.save()
    return mapping_list()


@frappe.whitelist(methods=["POST"])
def delete_mapping(name):
    only_managers()
    if frappe.db.count("SyncGenie Log", {"mapping": name, "status": ["in", ["Success", "Check Tally", "Sending"]]}):
        frappe.throw(_("This mapping has already sent documents, and its history stops them being sent twice. Switch it off instead."))
    for log in frappe.get_all("SyncGenie Log", filters={"mapping": name}, pluck="name"):
        frappe.delete_doc("SyncGenie Log", log, ignore_permissions=True)
    frappe.delete_doc("SyncGenie Mapping", name)
    return mapping_list()


@frappe.whitelist()
def sample_docs(doctype, txt=""):
    only_managers()
    settings.need("addons")
    filters = {"name": ["like", f"%{txt}%"]} if txt else {}
    if frappe.get_meta(doctype).is_submittable:
        filters["docstatus"] = 1
    return frappe.get_list(doctype, filters=filters, pluck="name", order_by="creation desc", limit=10)


@frappe.whitelist(methods=["POST"])
def preview(data, docname):
    """What Tally would get for one real document. Sends nothing."""
    only_managers()
    settings.need("addons")
    m = _mapping_doc(data)
    doc = frappe.get_doc(m.document_type, docname)
    doc.check_permission("read")
    company = (engine.companies_for(m, doc) or [None])[0]
    out = {"company": company, "applies": True}
    try:
        out["applies"] = engine.matches(m, doc)
        values, _reader = engine.read_values(m, doc, company)
        out["values"] = {k: v if isinstance(v, (int, float, list)) else str(v) for k, v in values.items()}
        out["xml"] = engine.render(m, doc, company)[0]
        out["ok"] = True
    except TallyError as e:
        out.update(ok=False, message=str(e))
    return json.loads(json.dumps(out, default=str))


# ================================================================ LEDGERS

@frappe.whitelist()
def ledgers(company, check=0):
    """Every ERPNext account of a company with the Tally ledger it goes to, and whether that ledger exists."""
    only_managers()
    mapped, have = settings.ledger_map(), None
    message = ""
    if cint(check):
        try:
            have = tally.fetch_objects("Ledger", company=engine.tally_company(company))
        except TallyError as e:
            message = str(e)
    known = {r["name"].lower() for r in have} if have is not None else None
    rows = []
    for a in frappe.get_all("Account", filters={"company": company, "is_group": 0}, fields=["name", "account_type", "root_type"], order_by="name"):
        name = mapped.get(a["name"]) or tally.ledger_for_account(a["name"], company)
        rows.append({"account": a["name"], "type": a["account_type"] or a["root_type"] or "", "ledger": name, "custom": a["name"] in mapped,
                     "found": None if known is None else name.lower() in known})
    return {"rows": rows, "names": sorted(r["name"] for r in have or []), "message": message}


# ================================================================ SENDING

@frappe.whitelist(methods=["POST"])
def retry(name, force=0):
    """Send one log entry again. force: the user has checked that the voucher is not in Tally."""
    only_managers()
    settings.need("addons")
    d = frappe.get_doc("SyncGenie Log", name)
    frappe.flags.tally_button = "Sync button"
    return engine.again(d.mapping, frappe.get_doc(d.reference_doctype, d.reference_name), d.company, force=cint(force))


@frappe.whitelist()
def form_documents():
    """DocTypes whose forms get a Sync button from a mapping. Asked by the forms, so a mapping works without reloading the desk."""
    return list(engine.active_mappings())


@frappe.whitelist()
def document_state(doctype, name):
    """The text beside that button. applies = a mapping that is switched on wants this document."""
    doc = frappe.get_doc(doctype, name)
    doc.check_permission("read")
    mine = [m["name"] for m in engine.active_mappings().get(doctype, []) if engine.matches(frappe.get_cached_doc("SyncGenie Mapping", m["name"]), doc)]
    logs = frappe.get_all("SyncGenie Log", filters={"reference_doctype": doctype, "reference_name": name, "mapping": ["in", mine]},
                          fields=["status", "message", "tally_company", "voucher_id", "can_retry"], limit_page_length=0) if mine else []
    first = lambda *states: next((l for l in logs if l.status in states), None)
    bad, busy, done = first("Failed", "Check Tally"), first("Queued", "Sending"), first("Success", "Cancelled")
    log = bad or busy or done or {}
    edit = any(cint(m["edit_values"]) for m in engine.active_mappings().get(doctype, []) if m["name"] in mine)
    return {"applies": bool(mine), "edit": int(edit), "state": "failed" if bad else "sending" if busy else {"Success": "synced", "Cancelled": "cancelled"}[done.status] if done else "",
            "message": log.get("message") or "", "company": log.get("tally_company") or "", "voucher_id": log.get("voucher_id") or "",
            "again": bool(bad and cint(bad.can_retry) and cint(settings.get().auto_retry))}


@frappe.whitelist()
def send_form(doctype, name):
    """The popup "Change values" of a mapped document: [{mapping, title, target, company, sections}]. Sends nothing."""
    doc = frappe.get_doc(doctype, name)
    doc.check_permission("submit" if frappe.get_meta(doctype).is_submittable else "write")
    settings.need("addons")
    forms = []
    for row in engine.active_mappings().get(doctype, []):
        m = frappe.get_doc("SyncGenie Mapping", row["name"])
        if cint(m.edit_values) and engine.matches(m, doc):
            for company in engine.companies_for(m, doc):
                try:
                    forms.append({"mapping": m.name, "title": m.title, "target": TARGETS[m.target]["label"], "tally_company": settings.linked_companies().get(company) or "", **engine.value_form(m, doc, company)})
                except TallyError as e:
                    frappe.throw(str(e))
    return forms


@frappe.whitelist(methods=["POST"])
def send(doctype, name, values=None):
    """The "Sync" button on the form of a mapped document: anyone who may submit (or save) the document may use it.
    values: {mapping: {section: [{field: number}]}} from the popup, only for a mapping with the add-on "Change values"."""
    doc = frappe.get_doc(doctype, name)
    doc.check_permission("submit" if frappe.get_meta(doctype).is_submittable else "write")
    settings.need_live()
    settings.need("addons")
    results, values = [], frappe.parse_json(values) or {}
    frappe.flags.tally_button = "Sync button"
    for m in engine.active_mappings().get(doctype, []):
        edited = values.get(m["name"])
        if edited and not cint(m["edit_values"]):
            frappe.throw(_("Changing values is switched off for this doctype. Reload the page, then press Sync again."))
        results += engine.run(m["name"], doctype, name, edited=edited or ({} if cint(m["edit_values"]) else None))
    return results or [{"status": "Skipped", "message": _("No mapping applies to this document.")}]
