"""python dev/test_app.py   Runs the real app code against dev/sim.py."""
import json, os, random, sys
import xml.etree.ElementTree as ET
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim
from sim import AB, CO, DB, TALLY, frappe, invoice, new

from syncgenie import api, engine
from syncgenie.tally import live_sync

good = bad = 0
def ok(what, cond, info=""):
    global good, bad
    good, bad = good + bool(cond), bad + (not cond)
    if not cond: print("FAIL", what, info)
def fails(what, fn, part):
    try: fn(); ok(what, False, "no error")
    except Exception as e: ok(what, part.lower() in str(e).lower(), repr(e))
def last(name, dt=None):
    rows = [r for r in DB["SyncGenie Log"].values() if r["reference_name"] == name and (not dt or r["reference_doctype"] == dt)]
    return rows[-1] if rows else {}
T1 = "NOVA WINDOWS PVT LTD - FY 2026-27"

def V(name): return next((v for k, v in B["vouchers"].items() if k.endswith("-" + name)), None)
def push(name, **over): return live_sync.push_configured_invoice(sim.popup(name, **over))
def history(name): return [r for r in sorted(DB["SyncGenie Activity"].values(), key=lambda r: str(r["time"])) if r["document"] == name]
def task(name): return next((r for r in dashboard.get_data("attention")["rows"] if r["name"] == name), None)
def amounts(v): return {x.findtext("LEDGERNAME"): x.findtext("AMOUNT") for x in v["el"].iter("LEDGERENTRIES.LIST")}
from syncgenie import activity, install, memory
from syncgenie.tally import dashboard

url = sim.start(); B = TALLY.books[T1]
# --- upgrade from the single file: settings, history and memory come over
frappe.conf.update(tally_url="http://10.0.0.9:9000", tally_company_match={"Nova Windows": "NOVA WINDOWS"}, tally_ledger_map={f"Cash - {AB}": "Cash", "Gone - X": "Y"})
new("Client Script", name="old popup", dt="Sales Invoice", enabled=1, script="method: 'push_configured_invoice'").insert(); new("Client Script", name="other", dt="Sales Invoice", enabled=1, script="something").insert()
S = "Tally sync success: Sales Invoice "
for n, (title, text) in enumerate((
    (S + "OLD-1 -> Testing Company (voucher created from Sync button)", "Sales voucher created in 'Testing Company' (Tally voucher id 21).\nConfigured values: X 1 Nos = 10.00; no GST; round off 0.00; total 10.00\nPayload: " + json.dumps({"customer": 'Kavi "K" & Sons'}) + "\n\n---- XML sent to Tally ----\n<A/>"),
    (S + "OLD-2 -> Testing Company (voucher created from Sync button)", "Sales voucher created in 'Testing Company' (Tally voucher id 22).\nConfigured values: total 20.00"),
    (S + "OLD-2 -> Testing Company (voucher cancelled)", "Sales voucher cancelled in 'Testing Company' (Tally voucher id 22)."),
    (S.replace("success", "success (resync allowed)") + "OLD-3 -> Testing Company (voucher created from Sync button)", "Sales voucher created in 'Testing Company' (Tally voucher id 23)."),
    ("Tally sync failed: Customer Old Man", "no lead"), ("Something else", "x"))):
    new("Error Log", name=f"E{n}", method=title, error=text).insert(); DB["Error Log"][f"E{n}"]["creation"] = f"2026-12-1{n} 10:00:00"
frappe.cache.hset(live_sync._PENDING_KEY, b"WAIT-1", '{"a": 1}')
new("Comment", name="n1", comment_type="Info", reference_doctype="Sales Invoice", reference_name="NOTE-1", content="Synced to Tally: A &amp; B, voucher ID 77").insert()
# the earlier app is still installed: nothing is sent, nothing is switched off
sim.OLD_APPS.append("tally_sync"); DB["SyncGenie Settings"] = {}; DB["SyncGenie Memory"] = {}; DB["SyncGenie Activity"] = {}; install.after_install()
ok("beside the earlier app: paused, its button stays", not frappe.get_doc("SyncGenie Settings").enabled and DB["Client Script"]["old popup"]["enabled"] == 1 and not DB["SyncGenie Activity"])
fails("cannot be switched on beside it", lambda: api.save_settings({"enabled": 1}), "still installed")
ok("system check says so", __import__("syncgenie.check", fromlist=["x"]).app()[0]["state"] == "bad"); sim.OLD_APPS.clear()
api.save_settings({"enabled": 1}); s = frappe.get_doc("SyncGenie Settings"); ok("switched on after it is gone", s.enabled == 1)
ok("upgrade keeps settings", s.tally_url == "http://10.0.0.9:9000" and [(r.company, r.tally_company) for r in s.companies] == [(CO, "NOVA WINDOWS")] and len(s.ledger_map) == 1 and "Lead" in s.customer_companies)
DIRECT = (s.connect_by, s.invoice_cancel, s.invoice_delete, s.invoice_edit)
ok("old popup off, other script untouched", DB["Client Script"]["old popup"]["enabled"] == 0 and DB["Client Script"]["other"]["enabled"] == 1)
ok("history comes over", len(DB["SyncGenie Activity"]) == 5 and history("OLD-1")[0]["amount"] == 10 and history("OLD-1")[0]["party"] == 'Kavi "K" & Sons' and str(history("OLD-1")[0]["time"]).startswith("2026-12-10") and "<A/>" in history("OLD-1")[0]["details"], history("OLD-1"))
ok("memory comes over", live_sync._synced_before("OLD-1") and live_sync.voucher_memory("OLD-1")["voucher_id"] == "21" and live_sync.voucher_memory("OLD-2")["cancelled"] and not live_sync._synced_before("OLD-3") and memory.STORE.hkeys(live_sync._PENDING_KEY) == ["WAIT-1"])
ok("the line on an invoice counts too", live_sync._synced_before("NOTE-1") and live_sync.voucher_memory("NOTE-1") == {"company": "A & B", "voucher_id": "77"}, live_sync.voucher_memory("NOTE-1"))
n = len(DB["SyncGenie Memory"]); live_sync._forget("OLD-1"); api.save_settings({"enabled": 0}); api.save_settings({"enabled": 1}); ok("the move happens once: a forgotten invoice stays forgotten", not live_sync._synced_before("OLD-1"))
ok("again: nothing twice", activity.bring_over_error_log() == 0 and len(DB["SyncGenie Activity"]) == 5)
frappe.conf.clear(); frappe.cache.h.clear(); DB["SyncGenie Activity"].clear(); DB["SyncGenie Memory"].clear(); DB["Error Log"].clear()

# --- setup, as the screens do it
DB["SyncGenie Settings"] = {}; install.after_install()
ok("new site: every linked company", frappe.get_doc("SyncGenie Settings").customer_companies == "All linked companies")
ok("not ready yet", not api.start()["ready"])
ok("new site: key, and no add-on", (lambda s: (s.connect_by, s.invoice_cancel, s.invoice_delete, s.invoice_edit, s.sync_suppliers))(frappe.get_doc("SyncGenie Settings")) == ("Connection key", 0, 0, 0, 1))
ok("old site: the address stays, and everything it did", DIRECT == ("Direct address", 1, 1, 1), DIRECT)
api.save_settings({"connect_by": "Direct address", "tally_url": url, "timeout": 2, "invoice_cancel": 1, "invoice_delete": 1, "invoice_edit": 1})  # the add-ons; without them: see 4.0
fails("bad address refused", lambda: api.save_settings({"tally_url": "javascript:alert(1)"}), "must look like")
t = api.test_connection()
ok("connection finds companies", t["ok"] and t["suggestions"] == {CO: "NOVA WINDOWS PVT LTD", "Testing Company": "Testing Company"}, t)
TALLY.add("NOVA WINDOWS PVT LTD - FY 2027-28"); c = {x["label"]: x["value"] for x in api.test_connection()["choices"]}
ok("choose list: every open company, two years kept apart", c == {"NOVA WINDOWS PVT LTD - FY 2026-27": "NOVA WINDOWS PVT LTD - FY 2026-27", "NOVA WINDOWS PVT LTD - FY 2027-28": "NOVA WINDOWS PVT LTD - FY 2027-28", "Testing Company": "Testing Company"}, c); TALLY.open.pop(); TALLY.books.popitem()
ok("one year: saved without it", {x["label"]: x["value"] for x in api.test_connection()["choices"]}["NOVA WINDOWS PVT LTD - FY 2026-27"] == "NOVA WINDOWS PVT LTD")
ok("year left out", [api._without_year(n) for n in ("A PVT LTD - FY 2026-27", "A Ltd (2026-27)", "B from 1-Apr-26", "Studio 2020", "2026 Traders", "Fyne Ltd")] == ["A PVT LTD", "A Ltd", "B", "Studio", "2026 Traders", "Fyne Ltd"], [api._without_year(n) for n in ("A PVT LTD - FY 2026-27", "A Ltd (2026-27)", "B from 1-Apr-26", "Studio 2020", "2026 Traders", "Fyne Ltd")])
api.save_settings(companies=[{"company": CO, "tally_company": "NOVA WINDOWS PVT LTD", "enabled": 1}])
ok("ready", api.start()["ready"] and api.start()["companies"] == [CO])
made = api.quick_setup()
ok("ready-made mappings, all off", len(made["made"]) == 16 and not any(m["enabled"] for m in made["mappings"]), made["made"])
ok("quick setup twice adds none", api.quick_setup()["made"] == [])
MAP = {m["template"]: m["name"] for m in api.mapping_list()}
def on(key, **kw):
    m = frappe.get_doc("SyncGenie Mapping", MAP[key]); m.update({"enabled": 1, **kw}); m.save()
fails("core documents need no mapping", lambda: frappe.get_doc({"doctype": "SyncGenie Mapping", "title": "x", "document_type": "Sales Invoice", "target": "sales", "fields_map": []}).insert(), "built in")

# --- company links are exact on the ERPNext side
new("Company", name=CO + " Exports", company_name="x", abbr="X").insert()
fails("a longer company name is not linked", lambda: live_sync.get_company(CO + " Exports"), "not linked"); ok("popup says so", live_sync.linked_company(CO + " Exports") == "" and live_sync.linked_company(CO))
DB["Company"].pop(CO + " Exports")

# --- masters live on save
c = frappe.get_doc("Customer", "ARJUN M"); c.save(); sim.flush(); led = B["Ledger"].get("arjun m")
ok("customer created", led is not None and history("ARJUN M")[-1]["action"] == "created" and history("ARJUN M")[-1]["company"] == CO, history("ARJUN M"))
ok("customer details", led.findtext("PARENT") == "Sundry Debtors" and led.findtext(".//GSTIN") == "33ABCDE1234F1Z5" and led.findtext(".//PINCODE") == "641001")
a = frappe.get_doc("Address", "Arjun-Billing"); a.pincode = "641002"; a.save(); sim.flush()
ok("address edit updates ledger", B["Ledger"]["arjun m"].findtext(".//PINCODE") == "641002" and history("ARJUN M")[-1]["action"] == "altered")
n = len(TALLY.requests); frappe.get_doc("Item", "SL001").save(); sim.flush(); ok("saving an existing item sends nothing", len(TALLY.requests) == n and "sl001" not in B["StockItem"])
i = new("Item", name="SL-NEW", item_name="New one", item_group="Sliding", stock_uom="Nos", is_stock_item=1, gst_hsn_code="7610").insert(); sim.flush(); ok("a new item is created", "sl-new" in B["StockItem"] and history("SL-NEW")[-1]["action"] == "created", history("SL-NEW"))
n = len(TALLY.requests); i.gst_hsn_code = "9999"; i.save(); sim.flush(); ok("changing it later sends nothing", len(TALLY.requests) == n and B["StockItem"]["sl-new"].findtext(".//HSNCODE") == "7610")
live_sync.push_item("SL001")
ok("item with groups and unit", "sl001" in B["StockItem"] and "sliding" in B["StockGroup"] and "windows" in B["StockGroup"] and "nos" in B["Unit"], history("SL001"))
DB["Customer"]["ARJUN MOHAN"] = {**DB["Customer"].pop("ARJUN M"), "name": "ARJUN MOHAN"}
DB["Address"]["Arjun-Billing"]["links"][0]["link_name"] = "ARJUN MOHAN"
from syncgenie import events
events.on_rename(frappe.get_doc("Customer", "ARJUN MOHAN"), "after_rename", "ARJUN M", "ARJUN MOHAN", False); sim.flush()
names = lambda key, b=B: [n.text for n in b["Ledger"][key].findall("NAME.LIST/NAME")]
ok("rename keeps one ledger: same name, new ID as alias", names("arjun m") == ["ARJUN M", "ARJUN MOHAN"] and "arjun mohan" not in B["Ledger"], history("ARJUN MOHAN"))
api.save_settings({"customer_companies": "The company of the customer's Lead"}); frappe.get_doc("Customer", "Kavi & Sons").save(); sim.flush()
ok("lead rule: named in the list, not retried", task("Kavi & Sons")["state"] == "blocked" and "no Lead" in task("Kavi & Sons")["message"] and not live_sync.failed_names("Customer"), task("Kavi & Sons"))
api.save_settings({"customer_companies": "All linked companies"}); r = api.send_again("Customer", "Kavi & Sons"); ok("send again", r["status"] == "Success" and "kavi & sons" in B["Ledger"] and not task("Kavi & Sons"), r)
api.save_settings({"sync_items": 0}); n = len(TALLY.requests); new("Item", name="SL-OFF", item_name="x", item_group="Sliding", stock_uom="Nos").insert(); sim.flush(); ok("items switched off", len(TALLY.requests) == n); api.save_settings({"sync_items": 1})

# --- sales invoice: only the popup's figures, once
KS = dict(party="Kavi & Sons")
invoice("SINV-1", **KS); sim.flush(); ok("submit alone sends nothing", not B["vouchers"])
r = push("SINV-1"); ok("popup sends", r["ok"] and r["tally_voucher_id"] == V("SINV-1")["id"], r)
ok("invoice figures", amounts(V("SINV-1")) == {"Kavi & Sons": "-3953.00", "Output SGST @ 9%": "301.52", "Output CGST @ 9%": "301.52", "Round Off": "-0.29"}, amounts(V("SINV-1")))
h = history("SINV-1")[-1]; ok("history line", (h["action"], h["amount"], h["party"], h["company"], h["tally_company"], h["how"], h["voucher_id"]) == ("created", 3953, "Kavi & Sons", CO, T1, "Sync button", V("SINV-1")["id"]) and "<VOUCHER" in h["details"] and "<" not in h["message"], h)
n = len(TALLY.requests); r = push("SINV-1"); ok("second press sends nothing", not r["ok"] and "already in Tally" in r["error"] and len(TALLY.requests) == n, r)
frappe.cache.__init__(); DB["Error Log"] = {}; DB["SyncGenie Activity"].clear(); r = push("SINV-1"); ok("cache, logs and history gone: still never twice", not r["ok"] and "already in Tally" in r["error"] and len(TALLY.requests) == n, r)
r = push(invoice("SINV-DRAFT", submit=False, **KS).name); ok("draft never sent", not r["ok"] and "submitted" in r["error"])
r = push(invoice("SINV-3", company="Sample Studio", **KS).name); ok("unlinked company sends nothing", not r["ok"] and "not linked" in r["error"] and not V("SINV-3") and task("SINV-3")["state"] == "failed", r)
invoice("CN-1", sign=-1, return_against="SINV-1", **KS); r = push("CN-1"); ok("credit note", r["ok"] and r["voucher_type"] == "Credit Note" and history("CN-1")[-1]["document_type"] == "Credit Note", r)
frappe.session.user = "nobody@example.com"; ok("no permission, no send", "permission" in push(invoice("SINV-NP", **KS).name)["error"]); frappe.session.user = "Administrator"

# --- a customer without a Lead, made by its first invoice
api.save_settings({"customer_companies": "The company of the customer's Lead"}); new("Customer", name="Walk In", customer_name="Walk In").insert(); sim.flush()
ok("no lead: listed", task("Walk In")["state"] == "blocked"); r = push(invoice("SINV-W", party="Walk In").name); ok("its invoice does not make it: told why, nothing sent", not r["ok"] and "was not found in Tally" in r["error"] and "no Lead" in r["error"] and "walk in" not in B["Ledger"] and not V("SINV-W"), r)
api.save_settings({"customer_companies": "All linked companies"}); r = push("SINV-W"); ok("other rule: save the customer", not r["ok"] and "Open the customer and save it" in r["error"], r); frappe.get_doc("Customer", "Walk In").save(); sim.flush(); r = push("SINV-W"); ok("after saving the customer it goes", r["ok"] and V("SINV-W") and not task("Walk In"), r)
B["Ledger"].pop("round off"); r = push(invoice("SINV-RO", party="Walk In").name); B["Ledger"]["round off"] = None
ok("missing ledger names the screen, not a config key", r["queued"] and "Ledgers page" in r["message"] and "tally_" not in r["message"] and task("SINV-RO")["state"] == "failed", r)

# --- lost reply: Tally is asked before anything is sent again
TALLY.mode = "lose_reply"; r = push(invoice("SINV-4", **KS).name); TALLY.mode = "ok"; n = len(B["vouchers"])
ok("lost reply", r["queued"] and "did not answer" in r["message"] and task("SINV-4")["state"] == "waiting" and "looked for" in task("SINV-4")["message"], (r, task("SINV-4")))
r = push("SINV-4"); ok("found in Tally, not sent twice", r["ok"] and r["recovered"] and len(B["vouchers"]) == n and r["tally_voucher_id"] == V("SINV-4")["id"] and not task("SINV-4"), r)
ok("amount kept", live_sync.voucher_memory("SINV-4")["sent"] == 3953 and history("SINV-4")[-1]["amount"] == 3953, history("SINV-4")[-1])
TALLY.mode = "lose_reply"; push(invoice("SINV-4B", **KS).name); TALLY.mode = "ok"; engine.retry_failed(); ok("the schedule finds it too", live_sync._already_sent("SINV-4B") and not task("SINV-4B"))
TALLY.mode = "lose_reply"; push(invoice("SINV-4C", **KS).name); TALLY.mode = "ok"; B["vouchers"].pop(next(k for k in B["vouchers"] if k.endswith("-SINV-4C")))
r = api.send_again("Sales Invoice", "SINV-4C"); ok("not there: sent again with the popup's figures", r["status"] == "Success" and V("SINV-4C") and not task("SINV-4C"), r); r = push("SINV-4C"); ok("and not twice", not r["ok"] and "already in Tally" in r["error"], r)

# --- Tally off: waits, then goes by itself with the popup's figures and the user's name
address = api.settings.get().tally_url; api.save_settings({"tally_url": "http://127.0.0.1:9"}); frappe.session.user = "meena@example.com"; sim.ROLES["meena@example.com"] = ["Accounts User"]
r = push(invoice("SINV-5", **KS).name); frappe.session.user = "Administrator"; ok("queued", r["ok"] and r["queued"] and task("SINV-5")["state"] == "waiting", r)
api.save_settings({"tally_url": address, "auto_retry": 0}); engine.retry_failed(); h = history("SINV-5")[-1]; ok("sent by the schedule", V("SINV-5") and h["how"] == "Automatic retry" and h["user"] == "meena@example.com" and not task("SINV-5"), h); api.save_settings({"auto_retry": 1})

# --- cancel and delete
frappe.get_doc("Sales Invoice", "SINV-5").cancel(); sim.flush(); ok("cancelled in Tally too", V("SINV-5")["cancelled"] and history("SINV-5")[-1]["action"] == "cancelled")
fails("delete asks first", lambda: sim.erase("Sales Invoice", "SINV-4"), "Menu > Delete"); ok("nothing deleted", "SINV-4" in DB["Sales Invoice"] and V("SINV-4"))
frappe.get_doc("Sales Invoice", "SINV-4").cancel(); sim.flush(); live_sync.choose_tally_action("SINV-4", "delete"); sim.erase("Sales Invoice", "SINV-4"); sim.flush()
ok("deleted in both", "SINV-4" not in DB["Sales Invoice"] and not V("SINV-4") and history("SINV-4")[-1]["action"] == "deleted" and not live_sync._synced_before("SINV-4"), history("SINV-4")[-1:])
frappe.get_doc("Sales Invoice", "SINV-4B").cancel(); sim.flush(); TALLY.mode = "ignore"; live_sync.choose_tally_action("SINV-4B", "delete"); fails("Tally refuses", lambda: sim.erase("Sales Invoice", "SINV-4B"), "not</b> deleted"); TALLY.mode = "ok"; sim.flush()
ok("refused delete changes nothing, but is in the history", "SINV-4B" in DB["Sales Invoice"] and live_sync._synced_before("SINV-4B") and history("SINV-4B")[-1]["action"] == "failed", history("SINV-4B")[-1:])

# --- voucher deleted in Tally by hand
fails("still there: refused", lambda: api.allow_resync("SINV-1"), "still in Tally")
B["vouchers"].pop(next(k for k in B["vouchers"] if k.endswith("-SINV-1"))); rec = dashboard.get_data("reconcile", CO, "2026-12-22", "2026-12-22")
row = lambda n: next((x for x in rec["rows"] if x["name"] == n), {}); ok("reconciliation: missing", rec["ok"] and row("SINV-1")["status"] == "Missing in Tally" and row("SINV-1")["sent"] == 3953 and row("SINV-1")["sent_by"], row("SINV-1"))
ok("reconciliation: match and cancelled", row("SINV-4C")["status"] == "Match" and row("CN-1")["status"] == "Match" and row("CN-1")["type"] == "Credit Note" and row("SINV-5")["status"] == "Cancelled in both", (row("SINV-4C"), row("SINV-5")))
api.allow_resync("SINV-1"); r = push("SINV-1"); ok("allowed again", r["ok"] and V("SINV-1"), r)

# --- paused: nothing goes, nothing is lost
api.save_settings({"enabled": 0}); n = len(TALLY.requests); frappe.get_doc("Customer", "Kavi & Sons").save(); frappe.get_doc("Sales Invoice", "SINV-4C").cancel(); sim.flush()
ok("paused sends nothing", len(TALLY.requests) == n and task("Kavi & Sons")["state"] == "waiting" and task("SINV-4C")["state"] == "waiting", (task("Kavi & Sons"), task("SINV-4C")))
fails("paused: no delete of a sent invoice", lambda: sim.erase("Sales Invoice", "SINV-1"), "paused"); engine.retry_failed(); ok("schedule sleeps", len(TALLY.requests) == n)
api.save_settings({"enabled": 1}); engine.retry_failed(); ok("caught up", not task("Kavi & Sons") and V("SINV-4C")["cancelled"] and not task("SINV-4C"), (task("Kavi & Sons"), task("SINV-4C")))

# --- dashboard: who sees what
d = dashboard.get_data("history", from_date="2026-01-01", to_date=sim.utils.today(), document_type="Credit Note"); ok("history by type", {r["doctype"] for r in d["rows"]} == {"Credit Note"} and d["types"]["Credit Note"]["documents"] == 1 and d["types"]["Sales Invoice"]["documents"] > 3, d["types"])
ok("page address of the web page still works", {"counts", "rows", "total"} <= set(dashboard.get_data("history", from_date="2026-01-01", to_date=sim.utils.today())))
c = dashboard.get_data("companies"); ok("companies", [(x["erpnext"], x["state"]) for x in c["linked"]] == [([CO], "open")] and c["other_open"] == ["Testing Company"], c)
frappe.session.user = "accounts@example.com"; ok("accounts user sees the dashboard", api.start()["manager"] is False and dashboard.get_data("attention") and dashboard.get_data("companies")["linked"])
for name, call in (("setup", api.bootstrap), ("settings", lambda: api.save_settings({"enabled": 0})), ("details", lambda: api.activity_detail("x")), ("resync", lambda: api.allow_resync("SINV-1")), ("force", lambda: api.retry("x", 1)), ("connection", api.test_connection)): fails(f"accounts user: no {name}", call, "not permitted")
sim.COMPANIES["accounts@example.com"] = ["Testing Company"]; d = dashboard.get_data("history", from_date="2026-01-01", to_date=sim.utils.today()); ok("only own companies", not d["rows"] and not dashboard.get_data("companies")["linked"] and not any(r["doctype"] == "Sales Invoice" for r in dashboard.get_data("attention")["rows"]), d["rows"][:2])
fails("other company refused", lambda: dashboard.get_data("reconcile", CO, "2026-12-22", "2026-12-22"), "no access"); sim.COMPANIES.clear()
frappe.session.user = "clerk@example.com"; fails("others see nothing", api.start, "not permitted"); fails("nor the data", lambda: dashboard.get_data("companies"), "not permitted"); frappe.session.user = "Administrator"

# --- items renamed in ERPNext
def rename(old, new_name):
    DB["Item"][new_name] = {**DB["Item"].pop(old), "name": new_name}; events.on_rename(frappe.get_doc("Item", new_name), "after_rename", old, new_name, False); sim.flush()
def itm(n, **k): return new("Item", name=n, item_name=n, item_group="Sliding", stock_uom="Nos", is_stock_item=1, item_defaults=[{"company": CO}], **k).insert()
itm("REN-A"); sim.flush(); rename("REN-A", "REN-B"); S_ = B["StockItem"]
ok("renamed item: one stock item, new name", "ren-b" in S_ and "ren-a" not in S_ and history("REN-B")[-1]["action"] == "altered", history("REN-B"))
TALLY.open.remove(T1); rename("REN-B", "REN-C"); ok("company closed: noted, nothing lost", "ren-b" in S_ and "used next" in history("REN-C")[-1]["message"], history("REN-C")[-1:]); TALLY.open.append(T1)
r = push(invoice("SINV-REN", party="Kavi & Sons", lines=(("REN-C", 1, 100, "Nos"),)).name); ok("its next invoice renames it, no second item", r["ok"] and "ren-c" in S_ and "ren-b" not in S_, r)
itm("REN-B"); sim.flush(); ok("a new item may take the old name", "ren-b" in S_ and "ren-c" in S_); live_sync.push_item("REN-C"); ok("and is left alone", "ren-b" in S_ and "ren-c" in S_)
api.save_settings({"rename_items": 0}); rename("REN-B", "REN-D"); ok("rename switched off", "ren-b" in S_ and "ren-d" not in S_); api.save_settings({"rename_items": 1})

# --- the number of a deleted invoice is used again
invoice("SINV-AG", party="Kavi & Sons"); push("SINV-AG"); frappe.get_doc("Sales Invoice", "SINV-AG").cancel(); sim.flush(); live_sync.choose_tally_action("SINV-AG", "cancel"); sim.erase("Sales Invoice", "SINV-AG"); sim.flush()
r = push(invoice("SINV-AG", party="Kavi & Sons").name); ok("told what to do", not r["ok"] and "still has a cancelled voucher" in r["error"] and "Allow sending again" in r["error"], r)
fails("not before it is deleted in Tally", lambda: api.allow_resync("SINV-AG"), "still in Tally"); B["vouchers"].pop(next(k for k in B["vouchers"] if k.endswith("-SINV-AG"))); api.allow_resync("SINV-AG"); r = push("SINV-AG"); ok("then it goes", r["ok"] and not V("SINV-AG").get("cancelled"), r)

# --- system check
from syncgenie import check
import socket
def con(): return [(l["state"], l["guide"]) for l in check.connection()]
def line_of(group, title): return next(l for l in getattr(check, group)() if l["title"] == title)
home, real_ip, real_connect = api.settings.get().tally_url, check.tailscale_ip, socket.create_connection
def at(u): d = frappe.get_doc("SyncGenie Settings"); d.tally_url = u; d.save()
def net(e):
    def f(*a, **k): raise e
    socket.create_connection = f
c = api.check_everything(); ok("all in order", all(l["state"] == "ok" for l in c["connection"]), c["connection"]); ok("app part", [l["state"] for l in c["app"]] == ["ok"] * 6, c["app"])
at(""); ok("no address", con() == [("bad", "address"), ("skip", ""), ("skip", ""), ("skip", "")], con())
at("http://10.0.0.5:abc"); ok("address not valid", con()[0] == ("bad", "address"), con())
at("http://8.8.8.8:9000"); net(TimeoutError()); ok("public address: warned", con()[0] == ("warn", "choose") and con()[1] == ("bad", "pc"), con())
at("http://100.90.1.2:9000"); check.tailscale_ip = lambda: ""; ok("server without Tailscale", con()[0] == ("bad", "server"), con())
check.tailscale_ip = lambda: "100.90.1.1"; ok("computer off or firewall", con()[:2] == [("ok", ""), ("bad", "pc")], con()); net(ConnectionRefusedError()); ok("Tally closed", con()[1] == ("bad", "tally"), con()); net(socket.gaierror()); ok("unknown name", con()[1] == ("bad", "address"), con()); net(OSError(101, "Network is unreachable")); ok("no way there", con()[1] == ("bad", "server"), con())
socket.create_connection, check.tailscale_ip = real_connect, real_ip; at(home); keep, TALLY.open[:] = list(TALLY.open), []; ok("no company open", con()[2] == ("bad", "tally"), con()); TALLY.open[:] = ["Other"]; ok("linked company closed", con()[3] == ("warn", "tally"), con()); TALLY.open[:] = keep
post = live_sync.post; live_sync.post = lambda x: "<html><p>nginx</html>"; ok("another program on the port", con()[2] == ("bad", "tally") and "not TallyPrime" in check.connection()[2]["message"], check.connection()); live_sync.post = post
sim.SERVER["workers"] = 0; ok("no workers", line_of("app", "Background jobs")["state"] == "bad"); sim.SERVER["workers"] = 2; sim.SERVER["scheduler_off"] = True; ok("scheduler off", "enable-scheduler" in line_of("app", "Automatic retry")["message"]); sim.SERVER["scheduler_off"] = False
memory.STORE.hset(engine.HEARTBEAT, "retry", "2026-01-01 00:00:00"); ok("retry stopped", line_of("app", "Automatic retry")["state"] == "bad"); engine.retry_failed(); ok("retry runs", line_of("app", "Automatic retry")["message"] == "Ran just now", line_of("app", "Automatic retry"))
DB["Client Script"]["old popup"]["enabled"] = 1; ok("old script still on", line_of("app", "Sync button")["state"] == "bad"); DB["Client Script"]["old popup"]["enabled"] = 0
frappe.session.user = "accounts@example.com"; fails("accounts user: no system check", api.check_everything, "not permitted"); frappe.session.user = "Administrator"

# --- every other voucher type
for k in ("purchase_invoice", "purchase_return", "receipt", "payment", "contra", "journal", "stock_entry", "delivery_note", "purchase_receipt", "sales_order", "purchase_order", "warehouse", "uom", "item_group", "cost_center"): on(k)
api.save_settings(ledger_map={f"Cost of Goods Sold - {AB}": "Purchase Accounts"})
def sent(name, vt):
    sim.flush(); l = last(name); v = next((x["el"] for k, x in B["vouchers"].items() if k.endswith("-" + name)), None)
    ok(f"{vt} {name}", l.get("status") == "Success" and v is not None and v.findtext("VOUCHERTYPENAME") == vt, l.get("message")); return v
invoice("PINV-1", dt="Purchase Invoice", party="Glass House", bill_no="GH/9", bill_date="2026-12-20"); v = sent("PINV-1", "Purchase")
if v is not None: ok("supplier bill number", v.findtext("REFERENCE") == "GH/9" and v.findtext("REFERENCEDATE") == "20261220" and "purchase accounts" == next(v.iter("ACCOUNTINGALLOCATIONS.LIST")).findtext("LEDGERNAME").lower())
invoice("PRET-1", dt="Purchase Invoice", party="Glass House", sign=-1, return_against="PINV-1"); sent("PRET-1", "Debit Note")
invoice("DN-1", dt="Delivery Note", **KS); sent("DN-1", "Delivery Note")
invoice("PR-1", dt="Purchase Receipt", party="Glass House"); sent("PR-1", "Receipt Note")
invoice("SO-1", dt="Sales Order", **KS); sent("SO-1", "Sales Order")
invoice("PO-1", dt="Purchase Order", party="Glass House"); v = sent("PO-1", "Purchase Order")
if v is not None: ok("order due date", v.findtext(".//ORDERDUEDATE") == "20261230")
def pay(name, kind, frm, to, alloc, unalloc, bank, ded=0, party=("Customer", "Kavi & Sons"), ref="SINV-1"):
    new("Payment Entry", name=name, company=CO, posting_date="2026-12-22", payment_type=kind, party_type=party[0], party=party[1], paid_from=f"{frm} - {AB}", paid_to=f"{to} - {AB}",
        base_paid_amount=bank, base_received_amount=bank, base_total_allocated_amount=alloc, unallocated_amount=unalloc, source_exchange_rate=1, target_exchange_rate=1,
        references=[dict(reference_doctype="Sales Invoice", reference_name=ref, allocated_amount=alloc)] if alloc else [], deductions=[dict(account=f"Bank Charges - {AB}", amount=ded)] if ded else []).insert().submit()
pay("PAY-1", "Receive", "Cash", "HDFC Bank", 3953, 47, 3990, 10); v = sent("PAY-1", "Receipt")
if v is not None:
    x = {e.findtext("LEDGERNAME"): e.findtext("AMOUNT") for e in v.iter("ALLLEDGERENTRIES.LIST")}
    ok("receipt with charges and advance", x == {"Kavi & Sons": "4000.00", "HDFC Bank": "-3990.00", "Bank Charges": "-10.00"}, x)
pay("PAY-2", "Pay", "HDFC Bank", "Cash", 1000, 0, 1005, 5, ("Supplier", "Glass House"), "PINV-1"); sent("PAY-2", "Payment")
pay("PAY-3", "Internal Transfer", "HDFC Bank", "Cash", 0, 0, 2500, party=("", "")); sent("PAY-3", "Contra")
new("Journal Entry", name="JV-1", company=CO, posting_date="2026-12-22", user_remark="Charges", accounts=[dict(account=f"Bank Charges - {AB}", debit=100), dict(account=f"HDFC Bank - {AB}", credit=60), dict(account="x", party_type="Customer", party="Kavi & Sons", credit=40)]).insert().submit()
v = sent("JV-1", "Journal")
new("Stock Entry", name="STE-1", company=CO, posting_date="2026-12-22", items=[dict(item_code="SL001", transfer_qty=2, stock_uom="Nos", basic_amount=900, s_warehouse=f"Stores - {AB}", t_warehouse=f"Finished Goods - {AB}")]).insert().submit(); sent("STE-1", "Stock Journal")
new("Warehouse", name=f"Yard - {AB}", company=CO, warehouse_name="Yard").insert(); sim.flush(); ok("warehouse to godown", "yard" in B["Godown"], last(f"Yard - {AB}"))
on("journal", cancel_in_tally=1); frappe.get_doc("Journal Entry", "JV-1").cancel(); sim.flush(); ok("cancel follows", last("JV-1")["status"] == "Cancelled", last("JV-1"))

# --- purchase invoices as a user meets them: supplier and item new to Tally, then status, Activity and Reconciliation
def state(n, dt="Purchase Invoice"): return api.document_state(dt, n)
def rec_row(n): r = dashboard.get_data("reconcile", CO, "2026-12-22", "2026-12-22"); return next((x for x in r["rows"] if x["name"] == n), {}), r["types"]
def buy(n, **k): invoice(n, dt="Purchase Invoice", party="Glass Depot", lines=(("DOOR-01", 1, 122, "Nos"),), **k)
api.save_settings({"sync_suppliers": 0}); frappe.get_doc("SyncGenie Mapping", MAP["purchase_invoice"]).update({"enabled": 0}).save()
new("Supplier", name="Glass Depot", supplier_name="Glass Depot").insert(); new("Item", name="DOOR-01", item_name="Teak", item_group="Sliding", stock_uom="Nos", is_stock_item=1).store()
buy("BUY-0"); sim.flush(); ok("mapping off: no button", not state("BUY-0")["applies"])
m = api.get_mapping(MAP["purchase_invoice"]); m["enabled"] = 1; api.save_mapping(json.dumps(m)); ok("saved in the editor: on at once", "Purchase Invoice" in api.form_documents())
ok("submitted before: button, no status", state("BUY-0")["applies"] and state("BUY-0")["state"] == "", state("BUY-0")); ok("and listed as not synced", rec_row("BUY-0")[0].get("status") == "Not synced" and "Purchase Invoice" in rec_row("BUY-0")[1], rec_row("BUY-0"))
ok("its box is in Activity", "Purchase Invoice" in dashboard.get_data("history", from_date="2026-12-22", to_date="2026-12-22")["types"])
r = api.send("Purchase Invoice", "BUY-0"); ok("supplier missing: says what to do", r[0]["status"] == "Failed" and "switch on Suppliers" in r[0]["message"], r); ok("status with the reason", state("BUY-0")["state"] == "failed" and state("BUY-0")["again"] and "Suppliers" in state("BUY-0")["message"], state("BUY-0")); ok("failed in Reconciliation", rec_row("BUY-0")[0]["status"] == "Failed", rec_row("BUY-0")[0])
api.save_settings({"sync_suppliers": 1}); r = api.send("Purchase Invoice", "BUY-0"); ok("new supplier and new item are created, then the voucher", r[0]["status"] == "Success" and "glass depot" in B["Ledger"] and "door-01" in B["StockItem"], r)
ok("synced, with voucher ID", state("BUY-0")["state"] == "synced" and state("BUY-0")["voucher_id"], state("BUY-0")); x = rec_row("BUY-0")[0]; ok("match", x["status"] == "Match" and x["erp_amount"] == x["tally_amount"] == x["sent"] == 144, x)
buy("BUY-1"); sim.flush(); ok("submit sends by itself", state("BUY-1")["state"] == "synced"); key = next(k_ for k_ in B["vouchers"] if k_.endswith("-BUY-1")); keep = B["vouchers"].pop(key); ok("deleted in Tally: missing", rec_row("BUY-1")[0]["status"] == "Missing in Tally", rec_row("BUY-1")[0])
B["vouchers"][key] = keep; keep["el"].find("LEDGERENTRIES.LIST/AMOUNT").text = "150.00"; ok("changed in Tally: differs", rec_row("BUY-1")[0]["status"] == "Amount differs", rec_row("BUY-1")[0])
frappe.get_doc("Purchase Invoice", "BUY-1").cancel(); sim.flush(); ok("cancelled in ERPNext only", rec_row("BUY-1")[0]["status"] == "Still active in Tally", rec_row("BUY-1")[0])
buy("BUY-R", sign=-1, return_against="BUY-0"); sim.flush(); ok("a return goes to its own mapping only", all(l["mapping"] != MAP["purchase_invoice"] for l in DB["SyncGenie Log"].values() if l["reference_name"] == "BUY-R"))
frappe.session.user = "nobody@example.com"; fails("no permission, no status", lambda: state("BUY-0"), "not permitted"); frappe.session.user = "Administrator"

# --- ERPNext books bought stock items on an account that Tally does not have
new("Account", name=f"Stock Received But Not Billed - {AB}", account_name="Stock Received But Not Billed", account_type="Stock Received But Not Billed", company=CO, is_group=0).store()
buy("BUY-S", submit=False); DB["Purchase Invoice"]["BUY-S"]["items"][0]["expense_account"] = f"Stock Received But Not Billed - {AB}"; frappe.get_doc("Purchase Invoice", "BUY-S").submit(); sim.flush()
ok("says which account, where, and what it usually is", "Open Ledgers in SyncGenie" in state("BUY-S")["message"] and f"'Stock Received But Not Billed - {AB}'" in state("BUY-S")["message"] and "usually your purchase ledger" in state("BUY-S")["message"], state("BUY-S"))
api.save_settings(ledger_map={f"Stock Received But Not Billed - {AB}": "Purchase Accounts"}); r = api.send("Purchase Invoice", "BUY-S"); v = next(x["el"] for k_, x in B["vouchers"].items() if k_.endswith("-BUY-S"))
ok("after choosing it: sent to the purchase ledger", r[0]["status"] == "Success" and next(v.iter("ACCOUNTINGALLOCATIONS.LIST")).findtext("LEDGERNAME") == "Purchase Accounts", r)

# --- a DocType the user made
ok("custom doctype listed, core ones not", any(x["name"] == "Site Expense" for x in api.doctypes()) and not any(x["name"] in ("DocType", "Error Log", "SyncGenie Mapping") for x in api.doctypes()))
g = api.doctype_fields("Site Expense"); paths = [f["path"] for x in g for f in x["fields"]]
ok("its fields and table fields, no passwords", {"site_name", "lines.account", "lines.debit"} <= set(paths) and "wifi_password" not in paths, paths)
a = api.auto_map("Site Expense", "journal"); got = {r["target_field"]: r["source"] for r in a["fields_map"]}
ok("automatic mapping by name", got.get("lines.ledger") == "lines.account" and got.get("lines.debit") == "lines.debit" and got.get("main.number") == "name", got)
ok("date matched by its label", got.get("main.date") == "expense_date", got); a["enabled"] = 1
saved = api.save_mapping(json.dumps(a))
new("Site Expense", name="EXP-1", company=CO, expense_date="2026-12-22", site_name="Avinashi Road", remarks="Labour", lines=[dict(account=f"Site Expenses - {AB}", debit=700), dict(account=f"Cash - {AB}", credit=700)]).insert().submit(); sim.flush()
ok("missing ledger is named", "Site Expenses" in last("EXP-1")["message"], last("EXP-1"))
n = len(TALLY.requests); p = api.preview(json.dumps(saved), "EXP-1")
ok("preview sends nothing", p["ok"] and p["values"]["lines"][0]["debit"] == 700 and len(TALLY.requests) == n, p)
api.save_settings(ledger_map={f"Site Expenses - {AB}": "Bank Charges"}); engine.retry_failed()
ok("custom doctype in Tally", last("EXP-1")["status"] == "Success", last("EXP-1"))
fails("cannot delete with history", lambda: api.delete_mapping(saved["name"]), "Switch it off")
l = api.ledgers(CO, 1); row = {r["account"]: r for r in l["rows"]}
ok("ledger check", row[f"HDFC Bank - {AB}"]["found"] and row[f"Site Expenses - {AB}"]["ledger"] == "Bank Charges" and row[f"Input CGST - {AB}"]["found"], l)

# --- mistakes in the mapping are refused
fails("unknown field", lambda: api.save_mapping({**a, "fields_map": [{"target_field": "main.date", "source_type": "Field", "source": "nope"}]}), "no field")
fails("password field", lambda: api.save_mapping({**a, "fields_map": [{"target_field": "main.date", "source_type": "Field", "source": "wifi_password"}]}), "no field")
fails("missing required", lambda: api.save_mapping({**a, "fields_map": a["fields_map"][:1]}), "Map these Tally fields")
fails("drafts never sent", lambda: api.save_mapping({**a, "send_on": "Save"}), "on submit")
frappe.session.user = "clerk@example.com"
fails("clerk cannot configure", api.bootstrap, "not permitted")
frappe.session.user = "Administrator"
boot = sim.AttrDict(); api.boot(boot); ok("button list", "Site Expense" in boot.syncgenie["doctypes"] and boot.syncgenie["invoices"] == 1)
h = history("PINV-1")[-1]; ok("mapped documents are in the history too", (h["action"], h["document_type"], h["party"], h["amount"] > 0) == ("created", "Purchase Invoice", "Glass House", True), h)
n = len(TALLY.requests); invoice("PO-SAME", dt="Purchase Order", party="Glass House"); sim.flush(); ok("missing master from the built-in sync", last("PO-SAME")["status"] == "Success")
TALLY.mode = "lose_reply"; invoice("PINV-L", dt="Purchase Invoice", party="Glass House"); sim.flush(); TALLY.mode = "ok"; ok("mapped: lost reply asks to check", last("PINV-L")["status"] == "Check Tally" and task("PINV-L")["action"] == "force", task("PINV-L"))
engine.retry_failed(); ok("no automatic retry", last("PINV-L")["status"] == "Check Tally"); n = len(B["vouchers"]); r = api.retry(last("PINV-L")["name"], force=1); ok("forced resend cannot duplicate", r["status"] == "Success" and len(B["vouchers"]) == n, r)

# --- 300 random invoices must balance in Tally
random.seed(4); before = bad
for k in range(300):
    lines = [(random.choice(("SL001", "SLM001")), random.randint(1, 40), round(random.uniform(1, 9000), 2), "Nos") for _ in range(random.randint(1, 6))]
    s = random.choice((1, 1, -1)); name = f"R-{k}"; buy = k % 2
    if buy:  # through the mapper
        invoice(name, dt="Purchase Invoice", party="Glass House", lines=lines, sign=s, discount=random.choice((0, 0, round(random.uniform(0.01, 0.9), 2))), return_against="PINV-1" if s < 0 else None); sim.flush()
        good_one = last(name).get("status") == "Success"; v = next((x["el"] for q, x in B["vouchers"].items() if q.endswith("-" + name)), None)
    else:  # through the popup
        invoice(name, lines=lines, sign=s, return_against="SINV-1" if s < 0 else None, **KS); r = push(name); good_one, v = r["ok"], (V(name) or {}).get("el")
    ok(f"random {name} in Tally with a full rupee", good_one and v is not None and next(v.iter("LEDGERENTRIES.LIST")).findtext("AMOUNT").endswith(".00"), last(name).get("message") if buy else r)
# --- 2.3: customer name = ledger, ID = alias, in every document
B2 = TALLY.books["Testing Company"]
two = [{"company": CO, "tally_company": "NOVA WINDOWS PVT LTD", "enabled": 1}, {"company": "Testing Company", "tally_company": "Testing Company", "enabled": 1}]
api.save_settings({"enabled": 1, "customer_companies": "All linked companies", "sync_customers": 1, "sync_items": 1, "sync_invoices": 1}, companies=two)
def customer(name, title, **kw): new("Customer", name=name, customer_name=title, **kw).insert(); sim.flush()
customer("CUST-0001", "Priya Homes"); ok("ledger named by the customer, ID as alias, in both companies", names("priya homes") == names("priya homes", B2) == ["Priya Homes", "CUST-0001"])
customer("CUST-0002", "Priya Homes"); ok("the same name again: named by its ID", names("cust-0002") == ["CUST-0002"] and names("priya homes") == ["Priya Homes", "CUST-0001"], history("CUST-0002"))
customer("CUST-0003", "HDFC Bank"); ok("a customer called like another ledger keeps its ID", names("cust-0003") == ["CUST-0003"])
B["Ledger"]["cust-0004"] = ET.fromstring('<LEDGER NAME="CUST-0004"><NAME.LIST><NAME>CUST-0004</NAME></NAME.LIST></LEDGER>'); TALLY.names["cust-0004"] = "CUST-0004"
customer("CUST-0004", "Old Client"); ok("a ledger from before gets the name, no second one", names("old client") == ["Old Client", "CUST-0004"] and "cust-0004" not in B["Ledger"])
c = frappe.get_doc("Customer", "CUST-0001"); c.customer_name = "Priya Homes LLP"; c.save(); sim.flush(); ok("a new customer name reaches the ledger", names("priya homes llp") == ["Priya Homes LLP", "CUST-0001"] and "priya homes" not in B["Ledger"])
invoice("N-1", party="CUST-0001"); r = push("N-1"); ok("invoice on the ledger's name", r["ok"] and "Priya Homes LLP" in amounts(V("N-1")) and V("N-1")["el"].findtext("PARTYLEDGERNAME") == "Priya Homes LLP", r)
invoice("N-SO", dt="Sales Order", party="CUST-0001"); v = sent("N-SO", "Sales Order"); ok("sales order too", v is not None and v.findtext("PARTYLEDGERNAME") == "Priya Homes LLP")
pay("N-PAY", "Receive", "Cash", "HDFC Bank", 100, 0, 100, party=("Customer", "CUST-0001"), ref="N-1"); v = sent("N-PAY", "Receipt"); ok("payment too", v is not None and "Priya Homes LLP" in [x.findtext("LEDGERNAME") for x in v.iter("ALLLEDGERENTRIES.LIST")])
new("Journal Entry", name="N-JV", company=CO, posting_date="2026-12-22", accounts=[dict(account=f"HDFC Bank - {AB}", debit=40), dict(account="x", party_type="Customer", party="CUST-0001", credit=40)]).insert().submit(); v = sent("N-JV", "Journal"); ok("journal too", v is not None and "Priya Homes LLP" in [x.findtext("LEDGERNAME") for x in v.iter("ALLLEDGERENTRIES.LIST")])
sim.QUEUE.clear(); new("Customer", name="CUST-0005", customer_name="Never Sent").insert(); sim.QUEUE.clear(); new("Journal Entry", name="N-JV2", company=CO, posting_date="2026-12-22", accounts=[dict(account=f"HDFC Bank - {AB}", debit=40), dict(account="x", party_type="Customer", party="CUST-0005", credit=40)]).insert().submit(); v = sent("N-JV2", "Journal")
ok("a customer made by a journal, then used by its name", v is not None and names("never sent") == ["Never Sent", "CUST-0005"] and "Never Sent" in [x.findtext("LEDGERNAME") for x in v.iter("ALLLEDGERENTRIES.LIST")], last("N-JV2"))

# --- 2.3: new items in the ticked companies
def item(code, **kw): new("Item", name=code, item_name=code, item_group="Sliding", stock_uom="Nos", is_stock_item=1, **kw).insert(); sim.flush()
where = lambda code: (code.lower() in B["StockItem"], code.lower() in B2["StockItem"])
item("M-OFF", item_defaults=[{"company": CO}]); ok("switch off: the item's company only", where("M-OFF") == (True, False))
api.save_settings({"items_everywhere": 1}); item("M-ON", item_defaults=[{"company": CO}]); ok("switch on: every ticked company", where("M-ON") == (True, True))
item("M-NONE"); ok("without a company in the item too", where("M-NONE") == (True, True))
api.save_settings(companies=[two[0], {**two[1], "new_items": 0}]); item("M-ONE", item_defaults=[{"company": "Testing Company"}]); ok("an unticked company does not get it", where("M-ONE") == (True, False))
ok("ticks come back to the screen", {c["company"]: c["new_items"] for c in api.bootstrap()["companies"]} == {CO: 1, "Testing Company": 0, "Sample Studio": 1})
fails("nothing ticked is refused", lambda: api.save_settings(companies=[{**c, "new_items": 0} for c in two]), "tick at least one")
api.save_settings(companies=two); TALLY.open.remove("Testing Company"); n = len(sim.POPUPS); item("M-CLOSED"); ok("a closed company does not hold up the other", where("M-CLOSED") == (True, False) and "M-CLOSED" in live_sync.failed_names("Item") and task("M-CLOSED")["action"] == "retry", task("M-CLOSED"))
TALLY.open.append("Testing Company"); n = len(TALLY.requests); live_sync.push_item("M-CLOSED"); ok("after it is opened, only that one is asked", where("M-CLOSED") == (True, True) and "M-CLOSED" not in live_sync.failed_names("Item") and not any("NOVA" in q for q in TALLY.requests[n:]))
api.save_settings({"items_everywhere": 0})
frappe.conf.tally_item_companies = ["Nova Windows"]; item("M-OLDCONF", item_defaults=[{"company": CO}]); ok("switch off: a leftover of the earlier app in site_config is not used", where("M-OLDCONF") == (True, False), where("M-OLDCONF")); frappe.conf.pop("tally_item_companies")

# --- 2.3: a credit note starts with what its invoice holds in Tally
def changed(name, qty, rate, taxes, off):
    d = json.loads(sim.popup(name)); row = d["items"][0]; row.update(qty=qty, rate=rate, amount=qty * rate)
    d["items"], d["subtotal"] = [row], qty * rate
    for t, a in zip(d["taxes"], taxes): t["amount"] = a
    return {**d, "round_off": off, "grand_total": qty * rate + sum(taxes) + off}
def back(name, against, qty=2):
    d = DB["Sales Invoice"][against]
    invoice(name, sign=-1, return_against=against, party="CUST-0001", lines=(("SL001", qty, 1000, "Nos"),)); return live_sync.return_values(name)
one = (("SL001", 2, 1000, "Nos"),)
invoice("BACK-1", party="CUST-0001", lines=one); r = live_sync.push_configured_invoice(changed("BACK-1", 2, 500, (90, 90), 0)); ok("sent with 500 instead of 1000", r["ok"], r)
r = back("BACK-C1", "BACK-1"); ok("the popup gets 500", r["live"] and r["rows"] == {"BACK-C1-i0": {"qty": 2, "rate": 500}} and r["exact"] == {"taxes": [90, 90], "round_off": 0}, r)
el = V("BACK-1")["el"]; el.find("ALLINVENTORYENTRIES.LIST/AMOUNT").text = "800.00"; r = live_sync.return_values("BACK-C1"); ok("changed by hand in Tally: that value", r["live"] and r["rows"]["BACK-C1-i0"]["rate"] == 400, r); el.find("ALLINVENTORYENTRIES.LIST/AMOUNT").text = "1000.00"
r = back("BACK-C2", "BACK-1", 1); ok("a part comes back: its own quantity, no fixed totals", r["rows"]["BACK-C2-i0"] == {"qty": 1, "rate": 500} and r["exact"] is None, r)
TALLY.open.remove(T1); r = live_sync.return_values("BACK-C1"); TALLY.open.insert(0, T1); ok("company closed: the values that were sent, and why", r["found"] and not r["live"] and r["reason"] and r["rows"]["BACK-C1-i0"]["rate"] == 500 and r["exact"]["taxes"] == [90, 90], r)
memory_row = json.loads(memory.STORE.hget(live_sync._VOUCHER_KEY, "BACK-1")); memory_row.pop("values"); memory.STORE.hset(live_sync._VOUCHER_KEY, "BACK-1", json.dumps(memory_row))
TALLY.open.remove(T1); r = live_sync.return_values("BACK-C1"); TALLY.open.insert(0, T1); ok("sent by an older version: found in the activity", r["found"] and r["rows"]["BACK-C1-i0"]["rate"] == 500, r)
invoice("BACK-2", party="CUST-0001", lines=one); r = back("BACK-C3", "BACK-2"); ok("invoice never sent: said so", r == {"invoice": "BACK-2", "found": False, "reason": "BACK-2 is not in Tally"}, r)
invoice("BACK-3", party="CUST-0001", lines=one); TALLY.mode = "lose_reply"; live_sync.push_configured_invoice(changed("BACK-3", 2, 600, (108, 108), 0)); TALLY.mode = "ok"; memory.STORE.hdel(live_sync._PENDING_KEY, "BACK-3"); live_sync.check_lost_replies()
TALLY.open.remove(T1); r = back("BACK-C4", "BACK-3"); TALLY.open.insert(0, T1); ok("found after a lost reply: its values are kept too", r["found"] and r["rows"]["BACK-C4-i0"]["rate"] == 600, r)
api.save_settings({"return_from_tally": 0}); n = len(TALLY.requests); ok("switch off: ERPNext values, Tally is not asked", live_sync.return_values("BACK-C1") == {"off": True} and len(TALLY.requests) == n); api.save_settings({"return_from_tally": 1})
ok("an ordinary invoice asks nothing", live_sync.return_values("BACK-1") == {})

# --- 2.3: upgrade of a site that has settings already
kept = {k: v for k, v in DB["SyncGenie Settings"]["SyncGenie Settings"].items()}; stored = {k: v for k, v in kept.items() if k != "return_from_tally"}
frappe.db.get_singles_dict, frappe.db.set_single_value = lambda dt: stored, lambda dt, k, v: stored.update({k: v})
install.new_switches(); ok("upgrade: credit note switch on", stored["return_from_tally"] == 1); stored["return_from_tally"] = "0"; install.new_switches(); ok("switched off stays off", stored["return_from_tally"] == "0")

# --- 3.0: bank reconciliation
import base64, io
from syncgenie import billing
from syncgenie.tally import bank
TODAY = sim.utils.today(); HDFC = f"HDFC Bank - {AB}"; frappe.session.user = "Administrator"
for k in ("receipt", "payment"): m = frappe.get_doc("SyncGenie Mapping", MAP[k]); m.enabled = 1; m.save()
B = TALLY.books[T1]
sim.bank_entry("BANK-1", "Receive", "Kavi & Sons", 1500.5, "UTR900100200", TODAY); sim.bank_entry("BANK-2", "Receive", "Kavi & Sons", 700, "CHQ777001", TODAY); sim.bank_entry("BANK-3", "Pay", "Glass House", 250, "UTR900100300", TODAY)
sim.bank_entry("BANK-4", "Receive", "ARJUN M", 90, "UTR900100400", TODAY, send=False); sim.bank_entry("BANK-5", "Receive", "ARJUN M", 333, "", TODAY, send=False)
for l in V("BANK-2")["el"].findall("ALLLEDGERENTRIES.LIST"): l.find("AMOUNT").text = l.findtext("AMOUNT").replace("700", "650")
sim.by_hand(B, "88001", "Payment", "HAND-1", TODAY.replace("-", ""), {"HDFC Bank": 59, "Bank Charges": -59}); sim.by_hand(B, "88002", "Receipt", "HAND-2", TODAY.replace("-", ""), {"HDFC Bank": -333, "Cash": 333})
def books(): return bank.books(CO, HDFC, TODAY, TODAY)
r = books(); by = {(x["erp"] or {}).get("name") or x["tally"]["number"]: x for x in r["rows"]}
ok("bank: read", r["ok"] and r["ledger"].lower() == "hdfc bank", r)
for n, want in (("BANK-1", "Match"), ("BANK-2", "Amount differs"), ("BANK-3", "Match"), ("BANK-4", "Missing in Tally"), ("BANK-5", "Same amount, other number"), ("HAND-1", "Only in Tally")): ok(f"bank: {n} {want}", by.get(n, {}).get("status") == want, by.get(n))
ok("bank: money in is positive, out negative, on both sides", by["BANK-1"]["erp"]["amount"] == by["BANK-1"]["tally"]["amount"] == 1500.5 and by["BANK-3"]["erp"]["amount"] == by["BANK-3"]["tally"]["amount"] == -250, by["BANK-3"])
ok("bank: every line once", len(r["rows"]) == 6, [x["status"] for x in r["rows"]])
ok("bank: problems first", [x["level"] for x in r["rows"]] == sorted((x["level"] for x in r["rows"]), key=["problem", "info", "ok"].index))
ok("bank: balance in ERPNext", r["erp_balance"] == round(1500.5 + 700 - 250 + 90 + 333, 2), r["erp_balance"]); ok("bank: balance in Tally is there", isinstance(r["tally_balance"], float), r["tally_balance"])
before = r["tally_balance"]; V("BANK-1")["cancelled"] = True; r = books(); ok("bank: a cancelled voucher does not count", next(x for x in r["rows"] if (x["erp"] or {}).get("name") == "BANK-1")["status"] == "Missing in Tally"); V("BANK-1").pop("cancelled")
TALLY.open.remove(T1); r = books(); TALLY.open.insert(0, T1); ok("bank: company closed is said", not r["ok"] and r["error"], r)
api.save_settings({}, ledger_map={HDFC: "No Such Ledger"}); r = books(); ok("bank: a missing ledger is said", not r["ok"] and "No Such Ledger" in r["error"] and "Ledgers" in r["error"], r); api.save_settings({}, ledger_map={HDFC: "HDFC Bank"})
ok("bank: accounts", {"account": HDFC, "ledger": "HDFC Bank", "type": "Bank"} in bank.accounts(CO), bank.accounts(CO))
fails("bank: account of another company", lambda: bank.books("Testing Company", HDFC, TODAY, TODAY), "does not belong")
fails("bank: too many days", lambda: bank.books(CO, HDFC, "2026-01-01", "2026-12-31"), "92")
n = len(DB["SyncGenie Activity"]); books(); ok("bank: only reads", len(DB["SyncGenie Activity"]) == n and not any("Import" in x.split("</HEADER>")[0] for x in TALLY.requests[-4:]))

b64 = lambda text: base64.b64encode(text.encode() if isinstance(text, str) else text).decode()
D = f"{TODAY[8:]}/{TODAY[5:7]}/{TODAY[:4]}"
csv_text = f"""My Bank Ltd,,,,,
Account No : XX1234,,,,,
Date,Narration,Chq./Ref.No.,Withdrawal Amt.,Deposit Amt.,Closing Balance
{D},NEFT CR KAVI,UTR900100200,,"1,500.50","1,500.50"
{D},CHQ DEP,CHQ777001,,700.00,"2,200.50"
{D},UPI GLASS HOUSE,UTR900100300,250.00,,"1,950.50"
{D},CHARGES,,59.00,,"1,891.50"
{D},UNKNOWN DEPOSIT,,,42.00,"1,933.50"
,Total,,309,2242.5,
"""
f = bank.read_statement("hdfc.csv", b64(csv_text)); ok("statement: titles found below the address", f["guess"] == {"date": 0, "text": 1, "reference": 2, "out": 3, "in": 4, "balance": 5} and len(f["rows"]) == 6, f)
m = bank.match_statement(CO, HDFC, json.dumps(f["rows"]), json.dumps(f["guess"])); got = {x["text"]: x["status"] for x in m["rows"]}
ok("statement: matched with both books", got == {"NEFT CR KAVI": "In all three", "CHQ DEP": "Not in Tally", "UPI GLASS HOUSE": "In all three", "CHARGES": "Not in ERPNext", "UNKNOWN DEPOSIT": "Only on the statement"}, got)
ok("statement: total line skipped, what the bank lacks is listed", m["skipped"] == 1 and {x["name"] for x in m["only_erp"]} == {"BANK-4", "BANK-5"} and {x["number"] for x in m["only_tally"]} >= {"HAND-2"}, m)
TALLY.open.remove(T1); m = bank.match_statement(CO, HDFC, f["rows"], f["guess"]); TALLY.open.insert(0, T1); ok("statement: without Tally, ERPNext still", m["tally_error"] and [x["status"] for x in m["rows"]].count("In ERPNext") == 3, m)
one = f"Txn Date;Description;Amount;Balance\n{D};IN;1500.50 Cr;9\n{D};OUT;250.00 Dr;9\n"
f = bank.read_statement("x.csv", b64(one)); m = bank.match_statement(CO, HDFC, f["rows"], f["guess"]); ok("statement: one amount column with Dr and Cr, semicolons", [x["amount"] for x in m["rows"]] == [1500.5, -250], (f, m["rows"]))
for text, want in (("05/04/2026", "2026-04-05"), ("5-4-26", "2026-04-05"), ("05-Apr-2026", "2026-04-05"), ("5 April 2026", "2026-04-05"), ("2026-04-05 00:00:00", "2026-04-05"), ("05.04.2026 10:11", "2026-04-05"), ("31/02/2026", "None"), ("Total", "None"), ("", "None")): ok(f"date {text!r}", str(bank._date(text)) == want, bank._date(text))
for text, want in (("1,234.50", 1234.5), ("Rs. 500", 500), ("(20.00)", -20), ("-3", -3), ("10 Dr", -10), ("10 CR", 10), ("INR 1,00,000.25", 100000.25), ("", 0), ("-", 0)): ok(f"amount {text!r}", bank._money(text)[0] == want, bank._money(text))
import datetime as _dt, openpyxl
wb = openpyxl.Workbook(); ws = wb.active; [ws.append(x) for x in (["Bank"], ["Date", "Particulars", "Debit", "Credit"], [_dt.datetime.fromisoformat(TODAY), "KAVI", None, 1500.5])]; out = io.BytesIO(); wb.save(out)
x = sys.modules["frappe.utils.xlsxutils"] = type(sys)("frappe.utils.xlsxutils"); x.read_xlsx_file_from_attached_file = lambda fcontent: [list(r) for r in openpyxl.load_workbook(io.BytesIO(fcontent)).active.iter_rows(values_only=True)]
f = bank.read_statement("s.XLSX", b64(out.getvalue())); m = bank.match_statement(CO, HDFC, f["rows"], f["guess"]); ok("statement: Excel", m["rows"][0]["status"] == "In all three" and m["rows"][0]["date"] == TODAY, m["rows"])
fails("statement: broken Excel", lambda: bank.read_statement("s.xlsx", b64("nonsense")), "could not be read"); fails("statement: a PDF", lambda: bank.read_statement("s.pdf", b64("x")), "Excel"); fails("statement: no titles", lambda: bank.read_statement("s.csv", b64("a,b\n1,2\n")), "titles"); fails("statement: empty", lambda: bank.read_statement("s.csv", ""), "content")
fails("statement: wrong columns", lambda: bank.match_statement(CO, HDFC, [["a", "b"]], {"date": 0, "amount": 1}), "Check the columns")
two = [{"date": TODAY, "amount": 10.0, "text": "A", "reference": ""}, {"date": TODAY, "amount": 10.0, "text": "REF55501", "reference": ""}]
found, left = bank._match(two, [{"date": TODAY, "amount": 10.0, "reference": "REF55501"}, {"date": TODAY, "amount": 10.0, "reference": ""}], lambda e: (e["reference"],)); ok("statement: the reference decides between equal amounts, each used once", found[1]["reference"] == "REF55501" and found[0]["reference"] == "" and not left, found)
frappe.session.user = "nobody@example.com"
for name, fn in (("accounts", lambda: bank.accounts(CO)), ("books", books), ("read", lambda: bank.read_statement("a.csv", b64(csv_text))), ("match", lambda: bank.match_statement(CO, HDFC, [], {}))): fails(f"bank: {name} needs a role", fn, "Not permitted")
frappe.session.user = "accounts@example.com"; ok("bank: an accounts user may", books()["ok"]); fails("billing: managers only", billing.overview, "Not permitted")
sim.COMPANIES["accounts@example.com"] = ["Testing Company"]; fails("bank: not another company", books, "no access"); sim.COMPANIES.pop("accounts@example.com"); frappe.session.user = "Administrator"

# --- 3.0: one document, search, subscription
r = dashboard.get_data("document", document_type="Payment Entry", name="BANK-1"); ok("document: its story", r["rows"] and all(x["name"] == "BANK-1" for x in r["rows"]) and r["rows"][0]["action"] == "created" and r["task"] is None, r)
ok("document: nothing known", dashboard.get_data("document", document_type="Item", name="NOPE") == {"rows": [], "task": None})
bad_doc = next(x for x in dashboard.get_data("attention")["rows"]) if dashboard.get_data("attention")["rows"] else None
if bad_doc: ok("document: what it needs", dashboard.get_data("document", document_type=bad_doc["doctype"], name=bad_doc["name"])["task"] is not None, bad_doc)
r = dashboard.get_data("search", search="bank-1")["rows"]; ok("search by number", r and r[0]["name"] == "BANK-1", r)
r = dashboard.get_data("search", search="kavi")["rows"]; ok("search by party, each document once, 12 at most", r and len(r) <= 12 and len({(x["doctype"], x["name"]) for x in r}) == len(r), r)
ok("search: one letter or a wildcard finds nothing by itself", dashboard.get_data("search", search="k")["rows"] == [] == dashboard.get_data("search", search="")["rows"])
frappe.session.user = "nobody@example.com"; fails("search needs a role", lambda: dashboard.get_data("search", search="kavi"), "Not permitted"); frappe.session.user = "Administrator"
r = billing.overview(); ok("plans: economy 1999 and premium 4999 a month", [(p["key"], p["price"]) for p in r["plans"]] == [("economy", 1999), ("premium", 4999)] and all(len(p["modules"]) >= 4 for p in r["plans"]))
ok("billing: the use is counted, not typed", r["months"][-1]["month"] == TODAY[:7] and r["months"][-1]["sent"] == r["usage"]["sent"] == sum(n for _t, n in r["usage"]["types"]) > 0 and len(r["months"]) == 12, r["months"][-1])
ok("billing: bills are read only", all(not p.get("create") and not p.get("write") and not p.get("delete") for p in json.load(open(os.path.join(os.path.dirname(billing.__file__), "syncgenie/doctype/syncgenie_payment/syncgenie_payment.json")))["permissions"]))
from syncgenie import settings as plan_settings
from syncgenie.tally import bank as bank_api
PAY = DB["SyncGenie Payment"]; PAY.clear(); boot = lambda: (api.boot(b := type("B", (), {})()), b.syncgenie)[1]; hist = lambda: dashboard.get_data("history", from_date=TODAY, to_date=TODAY)
new("SyncGenie Payment", name="P-USER", paid_on=TODAY, amount=77, plan="premium", invoice_no="X").store(); ok("no plan: a payment noted down by hand in 3.0 opens nothing", plan_settings.plan() == "" and not billing.overview()["bills"])
api.save_settings({"enabled": 1}); n = len(TALLY.requests)
ok("no plan: the page knows, no buttons on the forms", api.start()["plan"] == "" and boot() == {"doctypes": [], "invoices": 0} and api.form_documents() == [], boot())
for what, fn in (("activity", hist), ("reconciliation", lambda: dashboard.get_data("reconcile", company=CO, from_date=TODAY, to_date=TODAY)), ("search", lambda: dashboard.get_data("search", search="SINV")), ("document", lambda: dashboard.get_data("document", document_type="Item", name="SL001")),
                 ("customize", api.doctypes), ("bank", lambda: bank_api.accounts(CO)), ("send again", lambda: api.send_again("Item", "SL001"))): fails(f"no plan: {what} is closed on the server", fn, "Choose a plan first")
ok("no plan: overview and setup are open", dashboard.get_data("attention") == {"rows": []} and "linked" in dashboard.get_data("companies") and api.bootstrap()["companies"])
n = len(TALLY.requests); new("Customer", name="Plan Buyer", customer_name="Plan Buyer").insert(); invoice("PLAN-0", party="Plan Buyer"); r = live_sync.push_configured_invoice(sim.popup("PLAN-0")); ok("no plan: an invoice is not sent", not r["ok"] and "no plan" in r["error"], r)
new("Item", name="PLAN-IT", item_name="PLAN-IT", item_group="Sliding", stock_uom="Nos", is_stock_item=1, gst_hsn_code="7610", item_defaults=[{"company": CO}]).insert(); sim.flush(); engine.retry_failed(); ok("no plan: a new item waits, nothing reaches Tally", len(TALLY.requests) == n and "PLAN-IT" in live_sync.failed_names("Item"), len(TALLY.requests) - n)
fails("buy: only a real plan", lambda: billing.buy("gold", "upi"), "Choose a plan"); fails("buy: only a real way to pay", lambda: billing.buy("economy", "cash"), "Choose a plan")
frappe.session.user = "accounts@example.com"; fails("buy: managers only", lambda: billing.buy("economy", "upi"), "Not permitted"); fails("cancel: managers only", billing.cancel, "Not permitted"); frappe.session.user = "Administrator"
billing.buy("economy", "card"); r = billing.overview(); ok("economy: open at once, one bill of 1999", api.start()["plan"] == r["plan"] == "economy" and [(b["amount"], b["plan"], b["method"], b["number"]) for b in r["bills"]] == [(1999, "Economy", "Card", "DEMO-0001")] and r["next_bill"] == sim.utils.add_months(TODAY, 1), r["bills"])
fails("buy: not the same plan twice", lambda: billing.buy("economy", "upi"), "already")
engine.retry_failed(); sim.flush(); ok("economy: what waited goes now", "PLAN-IT" not in live_sync.failed_names("Item"), live_sync.last_error("Item", "PLAN-IT"))
r = live_sync.push_configured_invoice(sim.popup("PLAN-0")); ok("economy: the popup is an add-on", not r["ok"] and "switched off" in r["error"], r); r = live_sync.push_configured_invoice({"sales_invoice_id": "PLAN-0", "auto": 1}); ok("economy: the invoice submitted without a plan went by itself", V("PLAN-0") and not r["ok"] and "already in Tally" in r["error"], r); ok("economy: the Sync button is there, no add-on buttons", boot() == {"doctypes": [], "invoices": 1})
ok("economy: activity shows sales only", set(hist()["types"]) <= {"Sales Invoice", "Credit Note", "Customer", "Supplier", "Item"} and all(x["doctype"] in dashboard.CORE_TYPES for x in hist()["rows"]) and hist()["rows"])
some = next(iter(DB["SyncGenie Mapping"].values()))["name"]
for what, fn in (("customize", api.doctypes), ("its settings", lambda: api.get_mapping(some)), ("switching on", lambda: api.toggle_mapping(some, 1)), ("adding", lambda: api.quick_setup("supplier")), ("bank", lambda: bank_api.accounts(CO)), ("statement", lambda: bank_api.read_statement("a.csv", "")), ("send button", lambda: api.send("Purchase Invoice", "BUY-0")),
                 ("document", lambda: dashboard.get_data("document", document_type="Payment Entry", name="X"))): fails(f"economy: add-on {what} is closed on the server", fn, "Premium")
had = {k: v["enabled"] for k, v in DB["SyncGenie Mapping"].items()}; m = frappe.get_doc("SyncGenie Mapping", next(x["name"] for x in api.mapping_list() if x["template"] == "warehouse")); m.enabled = 1; m.save(); n = len(TALLY.requests)
new("Warehouse", name=f"Plan Yard - {AB}", company=CO, warehouse_name="Plan Yard").insert(); sim.flush(); ok("economy: an add-on document is not sent", len(TALLY.requests) == n and engine.run(m.name, "Warehouse", f"Plan Yard - {AB}") == [])
new("Supplier", name="Plan Supplier", supplier_name="Plan Supplier").insert(); sim.flush(); ok("economy: suppliers are built in", "plan supplier" in TALLY.books[T1]["Ledger"], history("Plan Supplier"))
n = len(TALLY.requests)
billing.buy("premium", "upi"); r = billing.overview(); ok("upgrade: premium, a new bill, the old plan ended", r["plan"] == "premium" and [b["amount"] for b in r["bills"]] == [4999, 1999] and sum(not p.get("ended_on") for p in PAY.values() if p.get("source")) == 1, r["bills"])
frappe.get_doc("Warehouse", f"Plan Yard - {AB}").save(); sim.flush(); ok("premium: add-ons go again, the mapping was kept", len(TALLY.requests) > n and "plan yard" in TALLY.books[T1]["Godown"]); ok("premium: customize and bank are open", api.doctypes() and bank_api.accounts(CO) and "Warehouse" in boot()["doctypes"])
for k, v in had.items(): DB["SyncGenie Mapping"][k]["enabled"] = v
engine.clear_cache()
billing.cancel(); r = billing.overview(); ok("cancel: ends at once, the bills stay", api.start()["plan"] == "" and len(r["bills"]) == 2 and r["next_bill"] == ""); billing.cancel()
real = tuple(k for k in DB["Sales Invoice"] if k == "PLAN-0"); frappe.get_doc("Sales Invoice", "PLAN-0").cancel(); sim.flush(); ok("no plan: a cancelled invoice is remembered for later", live_sync._cache().hget(live_sync._CANCEL_KEY, "PLAN-0"))
sim.MESSAGES.clear(); events.on_document(frappe.get_doc("Sales Invoice", "PLAN-0"), "on_trash"); ok("no plan: nobody is kept from deleting in ERPNext, but told", "stays in Tally" in sim.MESSAGES[-1][0], sim.MESSAGES)
PAY.clear(); new("SyncGenie Payment", name="P1", paid_on="2026-01-31", amount=1999, plan="economy", source="Demo", ended_on="2026-04-10 10:00:00", creation="2026-01-31 09:00:00").store(); new("SyncGenie Payment", name="P2", paid_on="2026-04-10", amount=4999, plan="premium", source="Demo", creation="2026-04-10 10:00:00").store()
billing.today = lambda: "2026-06-15"; r = billing.overview(); ok("bills: one a month until the change, short months too", [(b["date"], b["amount"]) for b in r["bills"]] == [("2026-06-10", 4999), ("2026-05-10", 4999), ("2026-04-10", 4999), ("2026-03-31", 1999), ("2026-02-28", 1999), ("2026-01-31", 1999)] and r["next_bill"] == "2026-07-10" and [b["number"][-1] for b in r["bills"]] == list("654321"), r["bills"]); billing.today = sim.utils.today
PAY.clear(); install.keep_running(); install.keep_running(); r = billing.overview(); ok("upgrade of a running site: premium, no bill, once", r["plan"] == "premium" and r["included"] and not r["bills"] and len(PAY) == 1, list(PAY.values()))
PAY.clear(); s = frappe.get_doc("SyncGenie Settings"); url_was = s.tally_url; s.tally_url = ""; s.save(); install.keep_running(); ok("upgrade of a site that never sent: no plan", not PAY); s.tally_url = url_was; s.save(); billing.buy("premium", "upi")
had = len(api.mapping_list()); api.delete_mapping(MAP["cost_center"]); r = api.quick_setup("cost_center"); ok("one ready-made doctype is added, switched off", r["made"] == ["Cost centres"] and len(r["mappings"]) == had and not r["mappings"][-1]["enabled"], r["made"]); fails("unknown ready-made", lambda: api.quick_setup("nope"), "no such")
ok("start: who is signed in", api.start()["user"]["role"] == "Manager" and api.start()["user"]["name"], api.start()["user"])

engine.clear_old_logs()
ok("no unexpected errors", not sim.ERRORS, [e[1][-600:] for e in sim.ERRORS][:2])
print(f"{good} passed, {bad} failed")
sys.exit(bool(bad))
