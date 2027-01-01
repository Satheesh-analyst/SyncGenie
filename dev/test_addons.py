"""python dev/test_addons.py   Version 4: connection key, sync on submit, add-ons by doctype, suppliers, CRM Deal, value matching."""
import base64, gzip, json, os, subprocess, sys, tempfile, threading, time
import xml.etree.ElementTree as ET
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim
from sim import AB, CO, DB, TALLY, frappe, invoice, new

from syncgenie import api, billing, connector, engine, install, settings
from syncgenie.tally import dashboard, live_sync

good = bad = 0
def ok(what, cond, info=""):
    global good, bad
    good, bad = good + bool(cond), bad + (not cond)
    if not cond: print("FAIL", what, info)
def fails(what, fn, part):
    try: fn(); ok(what, False, "no error")
    except Exception as e: ok(what, part.lower() in str(e).lower(), repr(e))
T1, T2, TODAY = "NOVA WINDOWS PVT LTD - FY 2026-27", "Testing Company", sim.utils.today()
url = sim.start(); B, B2 = TALLY.books[T1], TALLY.books[T2]
def V(name): return next((v for k, v in B["vouchers"].items() if k.endswith("-" + name)), None)
def task(name): return next((r for r in dashboard.get_data("attention")["rows"] if r["name"] == name), None)
def story(name): return [r for r in sorted(DB["SyncGenie Activity"].values(), key=lambda r: str(r["time"])) if r["document"] == name]
def total(name): return V(name)["el"].find("LEDGERENTRIES.LIST").findtext("AMOUNT")
def names(key, b=B): return [n.text for n in b["Ledger"][key].findall("NAME.LIST/NAME")]
def rec(n, day=TODAY): r = dashboard.get_data("reconcile", CO, day, day); return next((x for x in r["rows"] if x["name"] == n), {}), r
_invoice = sim.invoice
def bill(n, dt="Sales Invoice", submit=True, **k):
    d = _invoice(n, dt=dt, submit=False, **{"party": "Kavi & Sons" if dt == "Sales Invoice" else "Glass House", **k})
    DB[dt][n]["posting_date"] = TODAY
    d = frappe.get_doc(dt, n)
    if submit: d.submit(); sim.flush()
    return d

LINKS = [{"company": CO, "tally_company": "NOVA WINDOWS PVT LTD", "enabled": 1}]
ok("a new site is not ready", not api.start()["ready"]); api.save_settings(companies=LINKS); ok("companies linked, still no key", not api.start()["ready"])

# ------------------------------------------------ connection key
def guest(fn, key, **kw):
    sim.HEADERS.now = {"X-SyncGenie-Key": key}; me, frappe.session.user = frappe.session.user, "Guest"
    try: return fn(**kw)
    finally: sim.HEADERS.now = {}; frappe.session.user = me
ME, OTHER = "a" * 64, "b" * 64
ok("no key yet", connector.status() == {"state": "none"}); r = api.test_connection(); ok("without a key: says what to do", not r["ok"] and "Make one in SyncGenie" in str(r), r)
made = connector.create_key(); KEY = made["key"]
ok("key: long, and only its hash is kept", len(KEY) > 45 and made["status"]["state"] == "new" and KEY not in json.dumps(DB, default=str) and made["status"]["hint"] == KEY[-4:], made["status"])
fails("a wrong key", lambda: guest(connector.poll, "sgk_wrong", computer="X", computer_id=ME), "KEY_WRONG"); fails("no key", lambda: guest(connector.poll, "", computer_id=ME), "KEY_WRONG")
ok("the right one", guest(connector.poll, KEY, computer="TALLY-PC", computer_id=ME, version="1.0") == {} and connector.status()["state"] == "on" and connector.status()["computer"] == "TALLY-PC", connector.status())
fails("another computer with the same key", lambda: guest(connector.poll, KEY, computer="X", computer_id=OTHER), "OTHER_COMPUTER")
fails("an answer without the key", lambda: guest(connector.answer, "x", id="0" * 32, state="ok", computer_id=ME), "KEY_WRONG")
frappe.session.user = "accounts@example.com"
for what, fn in (("make", connector.create_key), ("delete", connector.revoke_key), ("see", connector.status)): fails(f"accounts user may not {what} a key", fn, "not permitted")
frappe.session.user = "Administrator"
def worker(stop, state="ok"):  # a connector in a few lines
    job = None
    while not stop.is_set():
        if job:
            body = base64.b64encode(gzip.compress(TALLY.handle(base64.b64decode(job["xml"]).decode()).encode())).decode() if state == "ok" else ""
            job = connector.answer(id=job["id"], state=state, body=body, computer="TALLY-PC", computer_id=ME)
        else: job = connector.poll(computer="TALLY-PC", computer_id=ME); job or time.sleep(0.02)
def with_worker(fn, state="ok"):
    stop = threading.Event()
    def run(): sim.HEADERS.now = {"X-SyncGenie-Key": KEY}; worker(stop, state)
    t = threading.Thread(target=run, daemon=True); t.start()
    try: return fn()
    finally: stop.set(); t.join(3)
r = with_worker(api.test_connection); ok("by key: companies are found", r["ok"] and r["suggestions"][CO] == "NOVA WINDOWS PVT LTD", r); ok("ready", api.start()["ready"])
with_worker(lambda: new("Customer", name="By Key", customer_name="By Key").insert() and sim.flush()); ok("by key: a customer reaches Tally", names("by key") == ["By Key"], task("By Key"))
r = with_worker(api.test_connection, "closed"); ok("Tally closed on that computer: said so", not r["ok"] and "TallyPrime does not answer there" in str(r), r)
real = connector.PICK_UP; connector.PICK_UP = 0.3; r = api.test_connection(); ok("nobody takes it: nothing was sent", "Nothing was sent" in str(r), r); connector.PICK_UP = real
sim.frappe.cache.d.pop("site|" + connector.SEEN); r = api.test_connection(); ok("connector off: said at once", "is not running" in str(r), r)
ok("system check names it", any("not running" in l["message"] and l["guide"] == "connector" for l in api.check_everything()["connection"]), api.check_everything()["connection"])
old = KEY; KEY = connector.create_key()["key"]; fails("a new key ends the old one", lambda: guest(connector.poll, old, computer_id=ME), "KEY_WRONG")

# the real program for Windows
if os.name == "nt":
    web = sim.ThreadingHTTPServer(("127.0.0.1", 0), sim.Web); web.daemon_threads = True; threading.Thread(target=web.serve_forever, daemon=True).start()
    site, home = f"http://127.0.0.1:{web.server_address[1]}", tempfile.mkdtemp(prefix="syncgenie_test_")
    script = os.path.join(sim.ROOT, "syncgenie", "public", "connector", "syncgenie_connector.ps1"); run = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File"]
    setup = lambda key, where: subprocess.run([*run, script, "-Setup", "-Site", where, "-Port", url.rsplit(":", 1)[1], "-Folder", home, "-NoStart"], capture_output=True, text=True, timeout=60, env={**os.environ, "SYNCGENIE_KEY": key})
    r = setup(KEY, "http://erp.example.com"); ok("program: no key over plain http", r.returncode == 1 and "https is needed" in r.stdout, r)
    r = setup(KEY[:-1] + ("A" if KEY[-1] != "A" else "B"), site); ok("program: wrong key is told", r.returncode == 1 and "not valid" in r.stdout, r)
    r = setup(KEY, site); ok("program: set up", r.returncode == 0 and "TallyPrime answers" in r.stdout, (r.stdout, r.stderr)); ok("program: key is not readable in its file", KEY not in open(os.path.join(home, "connector.json"), encoding="utf-8-sig").read())
    p = subprocess.Popen([*run, os.path.join(home, "syncgenie_connector.ps1"), "-Folder", home, "-StopAfter", "14"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    time.sleep(4); r = api.test_connection(); ok("program: reaches Tally", r["ok"], r); t = time.time(); new("Customer", name="Ä & B Söhne", customer_name="Ä & B Söhne").insert(); sim.flush(); took = time.time() - t
    ok("program: a customer with special letters", names("ä & b söhne") == ["Ä & B Söhne"] and not task("Ä & B Söhne"), task("Ä & B Söhne")); ok("program: quick enough", took < 8, took); print(f"one customer through the real connector: {took:.1f} s")
    p.wait(40); log = open(os.path.join(home, "connector.log"), encoding="utf-8-sig").read(); ok("program: log without business data", "Started" in log and "Söhne" not in log and KEY not in log, log)
    subprocess.run([*run, script, "-Remove", "-Folder", home], capture_output=True, timeout=60); ok("program: removed", not os.listdir(home), os.listdir(home)); os.path.isdir(home) and not os.listdir(home) and os.rmdir(home); web.shutdown()
connector.revoke_key(); ok("deleted key", connector.status() == {"state": "none"})

# ------------------------------------------------ base: on submit, no popup
api.save_settings({"connect_by": "Direct address", "tally_url": url, "timeout": 2}); frappe.get_doc("Customer", "Kavi & Sons").save(); frappe.get_doc("Supplier", "Glass House").save(); sim.flush(); sim.POPUPS.clear()
bill("S-DRAFT", submit=False); sim.flush(); ok("a draft is not sent", not V("S-DRAFT"))
bill("S-1"); ok("submit sends", V("S-1") and total("S-1") == "-3953.00" and story("S-1")[-1]["action"] == "created" and not task("S-1"), (task("S-1"), story("S-1")))
bill("S-C1", sign=-1, return_against="S-1"); ok("credit note too", V("S-C1") and V("S-C1")["el"].findtext("VOUCHERTYPENAME") == "Credit Note" and total("S-C1") == "3953.00", task("S-C1"))
n = len(B["vouchers"]); r = live_sync.push_configured_invoice(json.dumps({"sales_invoice_id": "S-1", "auto": 1})); ok("the button cannot send it twice", not r["ok"] and len(B["vouchers"]) == n, r)
r = live_sync.push_configured_invoice(sim.popup("S-1", round_off=5)); ok("no popup values without the add-on", not r["ok"], r)
bill("S-N", party="ARJUN M"); ok("customer not in Tally: waits, and says why", not V("S-N") and "ARJUN M" in task("S-N")["message"], task("S-N")); frappe.get_doc("Customer", "ARJUN M").save(); sim.flush(); sim.flush(); ok("the customer comes: the invoice follows by itself", V("S-N") and not task("S-N"), task("S-N"))
TALLY.open.remove(T1); bill("S-CLOSED"); ok("company closed: waiting", task("S-CLOSED") and not V("S-CLOSED"), task("S-CLOSED")); TALLY.open.insert(0, T1); engine.retry_failed(); ok("then sent", V("S-CLOSED") and not task("S-CLOSED"), task("S-CLOSED"))
bill("S-X", company="Sample Studio"); ok("an unlinked company: nothing, and no alarm", not V("S-X") and not task("S-X"), task("S-X")); ok("no messages on anybody's screen", not sim.POPUPS, sim.POPUPS[:2])
s = live_sync.voucher_state("S-1"); ok("form: synced, no popup, no delete question", s.get("in_tally") and not s.get("edit") and not s.get("delete"), s)

# ------------------------------------------------ add-ons of invoices, one by one
frappe.get_doc("Sales Invoice", "S-CLOSED").cancel(); sim.flush(); ok("cancel off: the voucher stays, noted", not V("S-CLOSED").get("cancelled") and rec("S-CLOSED")[0]["status"] == "Still active in Tally", (rec("S-CLOSED")[0], story("S-CLOSED")[-1]))
sim.erase("Sales Invoice", "S-CLOSED"); sim.flush(); ok("delete off: ERPNext deletes freely, the voucher stays", "S-CLOSED" not in DB["Sales Invoice"] and V("S-CLOSED"))
api.set_addon("Sales Invoice", "cancel", 1) if False else api.save_settings({"invoice_cancel": 1}); bill("S-2"); frappe.get_doc("Sales Invoice", "S-2").cancel(); sim.flush(); ok("cancel on", V("S-2").get("cancelled"), story("S-2")[-1])
api.save_settings({"invoice_delete": 1}); live_sync.choose_tally_action("S-2", "delete"); sim.erase("Sales Invoice", "S-2"); sim.flush(); ok("delete on", not V("S-2") and "S-2" not in DB["Sales Invoice"], story("S-2")[-1:])
api.save_settings({"invoice_edit": 1}); bill("S-3"); ok("change values on: submit waits for the popup", not V("S-3") and live_sync.voucher_state("S-3").get("edit"), live_sync.voucher_state("S-3"))
d = json.loads(sim.popup("S-3")); d["items"][0].update(rate=1000, amount=1000.0); sub = sum(i["amount"] for i in d["items"]); tax = sum(t["amount"] for t in d["taxes"]); t = round(sub + tax); d.update(subtotal=sub, grand_total=t, round_off=round(t - sub - tax, 2))
r = live_sync.push_configured_invoice(json.dumps(d)); ok("the changed values go", r["ok"] and total("S-3") == f"-{t:.2f}", r); ok("reconciliation knows they were changed", "hanged" in str(rec("S-3")[0].get("status")), rec("S-3")[0])
api.save_settings({"invoice_edit": 0, "invoice_cancel": 0, "invoice_delete": 0})

# ------------------------------------------------ add-ons of another doctype
api.save_settings(ledger_map={f"Cost of Goods Sold - {AB}": "Purchase Accounts"}); api.quick_setup(); MAP = {m["template"]: m["name"] for m in api.mapping_list()}; PI = MAP["purchase_invoice"]
def flags(): return next((m["cancel_in_tally"], m["delete_in_tally"], m["edit_values"]) for m in api.mapping_list() if m["name"] == PI)
def put(**kw): m = api.get_mapping(PI); m.update(enabled=1, **kw); api.save_mapping(json.dumps(m))
put(); ok("switched on without add-ons", flags() == (0, 0, 0), flags())
bill("P-1", "Purchase Invoice"); ok("purchase on submit", V("P-1") and api.document_state("Purchase Invoice", "P-1")["state"] == "synced", api.document_state("Purchase Invoice", "P-1"))
frappe.get_doc("Purchase Invoice", "P-1").cancel(); sim.flush(); ok("cancel off: stays", not V("P-1").get("cancelled")); sim.erase("Purchase Invoice", "P-1"); sim.flush(); ok("delete off: stays", V("P-1") and "P-1" not in DB["Purchase Invoice"])
put(cancel_in_tally=1); bill("P-2", "Purchase Invoice"); frappe.get_doc("Purchase Invoice", "P-2").cancel(); sim.flush(); ok("cancel on", V("P-2").get("cancelled"))
put(delete_in_tally=1); sim.erase("Purchase Invoice", "P-2"); sim.flush(); ok("delete on: the voucher goes too", not V("P-2"), story("P-2")[-1:])
put(edit_values=1); bill("P-3", "Purchase Invoice"); s = api.document_state("Purchase Invoice", "P-3"); ok("change values on: nothing on submit", not V("P-3") and s["edit"], s)
f = api.send_form("Purchase Invoice", "P-3"); ok("popup: the figures of the voucher", len(f) == 1 and {"items", "ledgers"} <= {s["key"] for s in f[0]["sections"]}, f)
def boxes(form): return {s["key"]: [{x["key"]: r[x["key"]] for x in s["fields"] if x["number"]} for r in s["rows"]] for s in form["sections"]}
v = boxes(f[0]); ok("popup: numbers only", v["items"][0].get("amount") == 1250.25, v)
v["items"][0]["amount"] = 1000; main = v.get("main", [{}])[0]; r = api.send("Purchase Invoice", "P-3", values=json.dumps({f[0]["mapping"]: v}))
ok("a total that does not fit is refused, nothing is sent", r[0]["status"] == "Failed" and not V("P-3"), r)
items, led = sum(x["amount"] for x in v["items"]), sum(x["amount"] for x in v["ledgers"]); adj = v.get("adjust", [{}])[0]; main["total"] = round(items + led - float(adj.get("discount") or 0) + float(adj.get("round_off") or 0), 2)
r = api.send("Purchase Invoice", "P-3", values=json.dumps({f[0]["mapping"]: v})); ok("the changed values go", r[0]["status"] == "Success" and V("P-3") and abs(float(total("P-3"))) == main["total"], (r, main)); ok("reconciliation: changed, not wrong", "hanged" in rec("P-3")[0]["status"], rec("P-3")[0])
bill("P-4", "Purchase Invoice"); fails("a box that does not exist", lambda: api.send("Purchase Invoice", "P-4", values=json.dumps({f[0]["mapping"]: {"items": [{"rate_x": 5}]}})) and None or (_ for _ in ()).throw(Exception("bad" if not V("P-4") else "sent")), "bad")
put(edit_values=0, cancel_in_tally=0, delete_in_tally=0)

# ------------------------------------------------ suppliers
new("Supplier", name="SUP-1", supplier_name="Window World", gstin="33ABCDE1234F1Z5", pan="ABCDE1234F").insert(); sim.flush(); L = B["Ledger"]["window world"]
ok("supplier on save: name, ID as alias, group, GSTIN", names("window world") == ["Window World", "SUP-1"] and L.findtext("PARENT") == "Sundry Creditors" and L.findtext(".//GSTIN") == "33ABCDE1234F1Z5", story("SUP-1"))
new("Address", name="Sup-Bill", address_line1="1 Road", city="Salem", state="Tamil Nadu", country="India", pincode="636001", links=[{"link_doctype": "Supplier", "link_name": "SUP-1"}]).insert(); sim.flush(); ok("its address follows", B["Ledger"]["window world"].findtext(".//PINCODE") == "636001")
d = frappe.get_doc("Supplier", "SUP-1"); d.supplier_name = "Window World LLP"; d.save(); sim.flush(); ok("its new name follows", names("window world llp") == ["Window World LLP", "SUP-1"] and "window world" not in B["Ledger"])
B["Ledger"]["bank charges x"] = ET.fromstring('<LEDGER NAME="Bank Charges X"><NAME.LIST><NAME>Bank Charges X</NAME></NAME.LIST><PARENT>Indirect Expenses</PARENT></LEDGER>'); new("Supplier", name="SUP-2", supplier_name="Bank Charges X").insert(); sim.flush(); ok("a ledger of another group is left alone", names("bank charges x") == ["Bank Charges X"] and "sup-2" not in B["Ledger"])
sim.new("Workflow", name="Sup Flow", document_type="Supplier", is_active=1, workflow_state_field="workflow_state").store(); [new("Workflow Document State", name=f"w{i}", state=x).store() or DB["Workflow Document State"][f"w{i}"].update(parent="Sup Flow", parenttype="Workflow") for i, x in enumerate(("Draft", "Approved"))]
ok("approval states for the screen", api.bootstrap()["supplier_states"] == ["Draft", "Approved"], api.bootstrap()["supplier_states"]); api.save_settings({"supplier_approved_state": "Approved"})
new("Supplier", name="SUP-3", supplier_name="Waits", workflow_state="Draft").insert(); sim.flush(); ok("not approved: not sent, no alarm", "waits" not in B["Ledger"] and not task("SUP-3"), task("SUP-3")); d = frappe.get_doc("Supplier", "SUP-3"); d.workflow_state = "Approved"; d.save(); sim.flush(); ok("approved: sent", "waits" in B["Ledger"]); api.save_settings({"supplier_approved_state": ""})
TALLY.duplicates = "ignore"; d = frappe.get_doc("Supplier", "SUP-3"); d.pan = "ABCDE9999F"; d.save(); sim.flush(); ok("Tally set to ignore duplicates: the update still arrives", B["Ledger"]["waits"].findtext(".//INCOMETAXNUMBER") == "ABCDE9999F" and not task("SUP-3"), task("SUP-3"))
B["opening"] = {"waits": -500}; d.pan = "ABCDE1111F"; d.save(); sim.flush(); ok("with an opening balance: not forced, listed as an error", B["Ledger"]["waits"].findtext(".//INCOMETAXNUMBER") == "ABCDE9999F" and "opening balance" in task("SUP-3")["message"], task("SUP-3")); TALLY.duplicates = "modify"; r = api.send_again("Supplier", "SUP-3"); ok("send again", r["status"] == "Success" and not task("SUP-3"), r)
api.save_settings({"sync_suppliers": 0}); new("Supplier", name="SUP-4", supplier_name="Off").insert(); sim.flush(); ok("suppliers switched off", "off" not in B["Ledger"]); api.save_settings({"sync_suppliers": 1})

# ------------------------------------------------ customer companies: Lead or CRM Deal
api.save_settings({"customer_companies": "The company of the customer's CRM Deal"}, companies=[*LINKS, {"company": T2, "tally_company": T2, "enabled": 1}]); ok("the company field of the deal is found", api.bootstrap()["deal_field"] == "custom_company")
new("CRM Deal", name="D-1", custom_company=T2).store(); new("Customer", name="From Deal", customer_name="From Deal", crm_deal="D-1").insert(); sim.flush(); ok("to the deal's company only", "from deal" in B2["Ledger"] and "from deal" not in B["Ledger"], task("From Deal"))
new("Customer", name="No Deal", customer_name="No Deal").insert(); sim.flush(); ok("without a deal: an error with the reason", task("No Deal")["state"] == "blocked" and "no CRM Deal" in task("No Deal")["message"], task("No Deal")); new("CRM Deal", name="D-2", custom_company=CO, erpnext_customer="No Deal").store(); frappe.get_doc("Customer", "No Deal").save(); sim.flush(); ok("linked later: goes", "no deal" in B["Ledger"] and not task("No Deal"))
api.save_settings({"customer_companies": "All linked companies"}, companies=LINKS)

# ------------------------------------------------ plan, dashboard, errors
r = rec("S-1")[1]; T = {t["type"]: t for t in r["totals"]}; ok("value matching by doctype", {"Sales Invoice", "Credit Note", "Purchase Invoice"} <= set(T) and all(round(t["erp"] - t["tally"], 2) == t["difference"] or round(t["tally"] - t["erp"], 2) == t["difference"] for t in T.values()), T)
ok("value matching adds up", T["Credit Note"]["documents"] == 1 and abs(T["Credit Note"]["erp"]) == abs(T["Credit Note"]["tally"]) == 3953, T["Credit Note"])
keep = B["Ledger"].pop("output cgst @ 9%"); bill("S-E"); B["Ledger"]["output cgst @ 9%"] = keep; ok("an error names the ledger", task("S-E")["state"] == "failed" and "Output CGST" in task("S-E")["message"] and task("S-E")["action"] == "now", task("S-E")); r = api.send_again("Sales Invoice", "S-E"); ok("send again from the errors page", r["status"] == "Success" and V("S-E") and not task("S-E"), r)
bill("S-P"); billing.buy("economy", "upi"); fails("add-ons are Premium", lambda: api.save_settings({"invoice_cancel": 1}), "Premium"); ok("economy: base sync goes on", bill("S-4") and V("S-4")); DB["SyncGenie Settings"]["SyncGenie Settings"]["invoice_cancel"] = 1; frappe.get_doc("Sales Invoice", "S-4").cancel(); sim.flush(); ok("an add-on does nothing without Premium", not V("S-4").get("cancelled")); billing.buy("premium", "upi"); DB["SyncGenie Settings"]["SyncGenie Settings"]["invoice_cancel"] = 0

# ------------------------------------------------ upgrade, and another app that sends too
keep = DB["SyncGenie Settings"]["SyncGenie Settings"]; was = dict(keep)
for k in ("connect_by", "sync_suppliers", "supplier_group", "invoice_cancel", "invoice_delete", "invoice_edit"): keep.pop(k, None)
install.add_ons(); ok("upgrade: a running site goes on as it was", (keep["connect_by"], keep["sync_suppliers"], keep["invoice_cancel"], keep["invoice_delete"], keep["invoice_edit"]) == ("Direct address", 0, 1, 1, 1), {k: keep.get(k) for k in was if k.startswith("invoice") or k in ("connect_by", "sync_suppliers")})
keep["invoice_edit"] = 0; install.add_ons(); ok("once only", keep["invoice_edit"] == 0); keep.clear(); keep.update(was)
sim.OLD_APPS.append("itsapp"); sim.HOOKS["itsapp"] = {"Customer": {"on_update": "itsapp.tally.live_sync.handle"}}; ok("another app with the single file is found", install.earlier_app() == "itsapp"); api.save_settings({"enabled": 0}); fails("not both", lambda: api.save_settings({"enabled": 1}), "itsapp"); sim.HOOKS["itsapp"] = {"Customer": {"on_update": "itsapp.other.run"}}; ok("an app with other hooks is fine", install.earlier_app() == "" and api.save_settings({"enabled": 1}) is not False)

ok("no unexpected errors", not sim.ERRORS, [e[1][-700:] for e in sim.ERRORS][:2])
print(f"{good} passed, {bad} failed")
sys.exit(bool(bad))
