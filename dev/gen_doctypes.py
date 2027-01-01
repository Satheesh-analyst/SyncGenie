import json, os, re
B = "syncgenie/syncgenie/doctype"
def f(name, ftype, label=None, **k): return {"fieldname": name, "fieldtype": ftype, "label": label or name.replace("_", " ").title(), **k}
PERM = [{"role": r, "read": 1, "write": 1, "create": 1, "delete": 1, "report": 1, "export": 1} for r in ("System Manager", "SyncGenie Manager")]
def dt(name, fields, **k):
    s = name.lower().replace(" ", "_"); d = f"{B}/{s}"; os.makedirs(d, exist_ok=True)
    child = k.get("istable")
    doc = {"actions": [], "creation": "2026-12-23 20:00:00", "doctype": "DocType", "engine": "InnoDB", "field_order": [x["fieldname"] for x in fields],
           "fields": fields, "links": [], "modified": "2026-12-23 20:00:00", "modified_by": "Administrator", "module": "SyncGenie", "name": name,
           "owner": "Administrator", "permissions": [] if child else k.pop("permissions", PERM), "sort_field": "modified", "sort_order": "DESC", "states": [], **k}
    if doc.get("issingle"): doc["permissions"] = [{x: v for x, v in p.items() if x in ("role", "read", "write", "create", "delete")} for p in doc["permissions"]]
    json.dump(doc, open(f"{d}/{s}.json", "w", newline="\n"), indent=1)
    open(f"{d}/__init__.py", "w").close()
    if not os.path.exists(f"{d}/{s}.py"):
        open(f"{d}/{s}.py", "w", newline="\n").write(f"from frappe.model.document import Document\n\n\nclass {name.replace(' ', '')}(Document):\n    pass\n")

dt("SyncGenie Company Link", [f("company", "Link", "ERPNext Company", options="Company", reqd=1, in_list_view=1),
    f("tally_company", "Data", "Tally name starts with", in_list_view=1), f("enabled", "Check", default="1", in_list_view=1),
    f("new_items", "Check", "Gets every new item", default="1")], istable=1)
dt("SyncGenie Ledger Map", [f("account", "Link", "ERPNext Account", options="Account", reqd=1, in_list_view=1),
    f("tally_ledger", "Data", "Tally Ledger", reqd=1, in_list_view=1)], istable=1)
dt("SyncGenie Settings", [
    f("enabled", "Check", "Live sync", default="1"),
    f("connect_by", "Select", "Connect to Tally with", options="Connection key\nDirect address", default="Connection key", description="Connection key: the SyncGenie Connector on the Tally computer asks this site for work. Direct address: this server opens the address below."),
    f("tally_url", "Data", "Tally address", description="http://<Tally PC IP>:9000"),
    f("tally_place", "Select", "Where TallyPrime runs", options="\nSame network\nAnother place\nOwn cloud server\nHosted by a provider"),
    f("timeout", "Int", "Wait for Tally (seconds)", default="30"), f("auto_retry", "Check", "Retry automatically", default="1"),
    f("max_attempts", "Int", "Stop retrying after", default="50"), f("keep_logs_days", "Int", "Keep request details (days)", default="90"),
    f("cb1", "Column Break"), f("round_off_ledger", "Data", default="Round Off"), f("discount_ledger", "Data", default="Discount Allowed"),
    f("godown", "Data", "Default Godown", default="Main Location"), f("ledger_format", "Select", "Tally version", options="TallyPrime 3 or later\nOlder", default="TallyPrime 3 or later"),
    f("customer_group", "Data", "Group for customers", default="Sundry Debtors"), f("sales_voucher_type", "Data", default="Sales"),
    f("credit_note_voucher_type", "Data", default="Credit Note"), f("keep_history_days", "Int", "Keep history (days)", description="0 = for good", default="0"),
    f("sb0", "Section Break", "Built-in documents"), f("sync_customers", "Check", "Customers", default="1"), f("sync_items", "Check", "Items", default="1"),
    f("sync_suppliers", "Check", "Suppliers", default="1"),
    f("sync_invoices", "Check", "Sales invoices and credit notes", default="1"), f("rename_items", "Check", "Rename items in Tally too", default="1"),
    f("customer_companies", "Select", "A new customer goes to", options="All linked companies\nThe company of the customer's Lead\nThe company of the customer's CRM Deal", default="All linked companies"),
    f("supplier_group", "Data", "Group for suppliers", default="Sundry Creditors"),
    f("supplier_approved_state", "Data", "Only suppliers in this approval state", description="States of the Supplier workflow, with a comma between them. Empty = every supplier."),
    f("items_everywhere", "Check", "Create new items in several companies", default="0"),
    f("return_from_tally", "Check", "Credit note starts with the values in Tally", default="1"),
    f("sb_addons", "Section Break", "Add-ons of sales invoices and credit notes"),
    f("invoice_cancel", "Check", "Cancel in Tally too", default="0"), f("invoice_delete", "Check", "Delete in Tally too", default="0"),
    f("invoice_edit", "Check", "Change values before sending", default="0"),
    f("sb1", "Section Break", "Companies"), f("companies", "Table", options="SyncGenie Company Link"),
    f("sb2", "Section Break", "Ledger names"), f("ledger_map", "Table", options="SyncGenie Ledger Map")], issingle=1, modified="2027-01-01 10:00:00")
dt("SyncGenie Mapping Field", [f("target_field", "Data", reqd=1, in_list_view=1), f("source_type", "Select", options="Field\nFixed", default="Field", in_list_view=1),
    f("source", "Data", "ERPNext Field", in_list_view=1), f("fixed_value", "Data", in_list_view=1),
    f("transform", "Select", options="\nAbsolute\nNegative\nUppercase\nPlain text")], istable=1)
dt("SyncGenie Mapping", [f("title", "Data", reqd=1, in_list_view=1), f("enabled", "Check", in_list_view=1, default="0"),
    f("document_type", "Link", options="DocType", reqd=1, in_list_view=1, in_standard_filter=1), f("target", "Data", "Tally record", reqd=1, in_list_view=1),
    f("send_on", "Select", options="Save\nSubmit\nManual", default="Manual", in_list_view=1), f("cb1", "Column Break"),
    f("update_existing", "Check", default="1"), f("create_missing", "Check", "Create missing customers and items first", default="1"),
    f("cancel_in_tally", "Check", default="0"), f("delete_in_tally", "Check", default="0"), f("edit_values", "Check", "Change values before sending", default="0"),
    f("company_mode", "Select", options="From the document\nAll linked companies", default="From the document"),
    f("conditions", "Code", "Conditions", options="JSON"), f("template", "Data", hidden=1), f("sb1", "Section Break", "Fields"),
    f("fields_map", "Table", "Fields", options="SyncGenie Mapping Field")], autoname="hash", title_field="title", track_changes=1, modified="2027-01-01 10:00:00")
ro = dict(read_only=1)
dt("SyncGenie Log", [f("reference_doctype", "Link", "Document Type", options="DocType", in_list_view=1, in_standard_filter=1, search_index=1, **ro),
    f("reference_name", "Dynamic Link", "Document", options="reference_doctype", in_list_view=1, in_standard_filter=1, search_index=1, **ro),
    f("status", "Select", options="Queued\nSending\nSuccess\nFailed\nCheck Tally\nCancelled", in_list_view=1, in_standard_filter=1, search_index=1, **ro),
    f("message", "Small Text", in_list_view=1, **ro), f("cb1", "Column Break"), f("mapping", "Link", options="SyncGenie Mapping", search_index=1, **ro),
    f("company", "Link", options="Company", **ro), f("tally_company", "Data", in_standard_filter=1, **ro), f("action", "Data", **ro), f("voucher_id", "Data", "Tally Voucher ID", **ro),
    f("attempts", "Int", **ro), f("can_retry", "Check", **ro), f("last_attempt", "Datetime", **ro), f("sb1", "Section Break", "Details"),
    f("edited", "Code", "Values changed before sending", options="JSON", **ro), f("request", "Code", "Sent to Tally", options="XML", **ro), f("response", "Code", "Tally's reply", options="XML", **ro)],
    autoname="hash", in_create=1, modified="2027-01-01 10:00:00", permissions=[{"role": r, "read": 1, "write": 1, "create": 1, "delete": 1, "report": 1, "export": 1} for r in ("System Manager", "SyncGenie Manager")])
LOOK = [{"role": r, "read": 1, "report": 1, "export": 1} for r in ("System Manager", "SyncGenie Manager")]
dt("SyncGenie Activity", [f("time", "Datetime", in_list_view=1, search_index=1, **ro),
    f("action", "Select", options="created\naltered\ncancelled\ndeleted\nfailed\nwaiting\nnote", in_list_view=1, in_standard_filter=1, **ro),
    f("document_type", "Data", in_list_view=1, in_standard_filter=1, **ro), f("document", "Data", in_list_view=1, in_standard_filter=1, search_index=1, **ro),
    f("party", "Data", **ro), f("how", "Data", **ro), f("user", "Data", **ro), f("cb1", "Column Break"), f("company", "Data", "ERPNext Company", in_standard_filter=1, **ro),
    f("tally_company", "Data", in_standard_filter=1, **ro), f("amount", "Currency", **ro), f("voucher_id", "Data", "Tally Voucher ID", **ro),
    f("sb1", "Section Break", "Details"), f("message", "Text", **ro), f("details", "Code", **ro), f("source", "Data", hidden=1, search_index=1, **ro)],
    autoname="hash", in_create=1, sort_field="time", permissions=LOOK)
dt("SyncGenie Payment", [f("paid_on", "Date", "Paid on", reqd=1, in_list_view=1, **ro), f("amount", "Currency", reqd=1, in_list_view=1, **ro), f("plan", "Data", in_list_view=1, **ro),
    f("invoice_no", "Data", "Invoice number", in_list_view=1, **ro), f("valid_till", "Date", "Valid until", in_list_view=1, **ro), f("note", "Data", **ro), f("source", "Data", "Written by", search_index=1, **ro),
    f("ended_on", "Datetime", "Ended on", **ro)], autoname="hash", in_create=1, sort_field="paid_on", permissions=LOOK, modified="2026-12-29 10:00:00")
dt("SyncGenie Memory", [f("topic", "Data", reqd=1, in_list_view=1, search_index=1, **ro), f("entry", "Data", reqd=1, in_list_view=1, **ro), f("value", "Long Text", **ro)],
    autoname="prompt", in_create=1, permissions=LOOK[:1])
