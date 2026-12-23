"""Every kind of Tally record the app can write: its fields (shown in the mapper) and its XML.

A builder gets plain values, already read from the ERPNext document:
    {"name": ..., "items": [{...}], "ledgers": [{...}]}
and returns (xml, refs). refs = {"Ledger": {names}, ...}: what must already exist in Tally."""

from collections import defaultdict

from frappe.utils import cint, flt, getdate

from tally_sync.tally.live_sync import GST_TYPES, TallyError, _tag, esc, fmt_amount, fmt_number


def F(key, label, required=0, kind="text", hint=""):
    return {"key": key, "label": label, "required": required, "kind": kind, "hint": hint}


def S(key, label, fields, table=0, hint=""):
    return {"key": key, "label": label, "fields": fields, "table": table, "hint": hint}


PARTY = [
    S("main", "Ledger", [F("name", "Name", 1), F("parent", "Under (group)", 1), F("mailing_name", "Mailing name"),
                         F("opening_balance", "Opening balance", kind="number"), F("credit_period", "Credit period (days)", kind="number")]),
    S("address", "Address and contact", [F("address_1", "Address line 1"), F("address_2", "Address line 2"), F("address_3", "Address line 3"),
                                         F("state", "State"), F("country", "Country"), F("pincode", "PIN code"),
                                         F("contact", "Contact person"), F("mobile", "Mobile"), F("email", "Email")]),
    S("tax", "Tax", [F("gstin", "GSTIN"), F("gst_type", "GST registration type"), F("pan", "PAN")]),
]


def _voucher(party=None, extra=()):
    head = [F("number", "Voucher number", 1), F("date", "Date", 1, "date")]
    if party:
        head += [F("party", party, 1, "ledger"), F("total", "Total", 1, "number")]
    return head + list(extra) + [F("reference", "Reference no."), F("reference_date", "Reference date", kind="date"), F("narration", "Narration")]


def _lines(items_required=0, ledger=1, due=0):
    fields = [F("item", "Stock item", 1, "item"), F("qty", "Quantity", 1, "number"), F("unit", "Unit", 1), F("amount", "Amount", 1, "number"),
              F("rate", "Rate", kind="number", hint="Worked out from the amount when left empty")]
    if ledger:
        fields.append(F("ledger", "Sales or purchase ledger", 1, "ledger"))
    fields.append(F("godown", "Godown"))
    if due:
        fields.append(F("due_date", "Due date", kind="date"))
    return S("items", "Item lines", fields, 1)


TAXES = S("ledgers", "Tax and charge lines", [F("ledger", "Ledger", 1, "ledger"), F("amount", "Amount", 1, "number")], 1)
ADJUST = S("adjust", "Discount and round off", [
    F("discount", "Discount", kind="number", hint="Taken off the total"), F("discount_ledger", "Discount ledger", kind="ledger"),
    F("round_off", "Round off", kind="number"), F("round_off_ledger", "Round off ledger", kind="ledger")])


def _invoice(label, vtype, party_debit, tested=0, order=0, due=0, group="Accounting", party="Party ledger"):
    extra = [F("against", "Against bill", hint="The original invoice, for a return")] if vtype in ("Credit Note", "Debit Note") else []
    return {"label": label, "group": group, "kind": "voucher", "tested": tested, "vtype": vtype, "party_debit": party_debit, "order": order,
            "build": build_invoice, "sections": [S("main", "Voucher", _voucher(party, extra)), _lines(due=due), TAXES, ADJUST]}


def _money(label, vtype):
    return {"label": label, "group": "Accounting", "kind": "voucher", "tested": 0, "vtype": vtype, "build": build_money, "sections": [
        S("main", "Voucher", [F("number", "Voucher number", 1), F("date", "Date", 1, "date"),
                              F("party", "Party ledger", 1, "ledger"), F("bank", "Bank or cash ledger", 1, "ledger"),
                              F("total", "Party amount", 1, "number"), F("bank_amount", "Bank amount", kind="number", hint="Same as the party amount when left empty"),
                              F("reference", "Cheque or UTR no."), F("reference_date", "Reference date", kind="date"), F("narration", "Narration")]),
        S("bills", "Bills settled", [F("bill", "Bill no.", 1), F("amount", "Amount", 1, "number")], 1),
        S("ledgers", "Deductions and charges", [F("ledger", "Ledger", 1, "ledger"), F("amount", "Amount", 1, "number")], 1)]}


def _simple(label, tally_type, root, group, parent="Under", parent_required=0, tested=0):
    return {"label": label, "group": group, "kind": "master", "tested": tested, "type": tally_type, "root": root, "build": build_simple,
            "sections": [S("main", label, [F("name", "Name", 1), F("parent", parent, parent_required)])]}


def _party(label, parent, tested=0):
    return {"label": label, "group": "Accounting", "kind": "master", "tested": tested, "type": "Ledger", "root": "LEDGER",
            "build": build_ledger, "sections": PARTY, "parent": parent}


# ---------------------------------------------------------------- XML

def _date(value):
    return getdate(value).strftime("%Y%m%d") if value else ""


def _names(*names):
    return '<NAME.LIST TYPE="String">' + "".join(f"<NAME>{esc(n)}</NAME>" for n in names if n) + "</NAME.LIST>"


def build_simple(spec, v, ctx):
    refs = {spec["type"]: {v["parent"]}} if v.get("parent") else {}
    return (f'<{spec["root"]} NAME="{esc(v["name"])}" ACTION="{ctx["action"]}">{_names(v["name"])}'
            f'<PARENT>{esc(v.get("parent") or "")}</PARENT></{spec["root"]}>'), refs


def build_unit(spec, v, ctx):
    return (f'<UNIT NAME="{esc(v["name"])}" ACTION="{ctx["action"]}"><NAME>{esc(v["name"])}</NAME><ISSIMPLEUNIT>Yes</ISSIMPLEUNIT>'
            f'<DECIMALPLACES>{0 if cint(v.get('whole')) else 3}</DECIMALPLACES></UNIT>'), {}


def build_ledger(spec, v, ctx):
    alter = ctx["action"] == "Alter"
    lines = [v.get(k) for k in ("address_1", "address_2", "address_3") if v.get(k)]
    address = '<ADDRESS.LIST TYPE="String">' + "".join(f"<ADDRESS>{esc(x)}</ADDRESS>" for x in lines) + "</ADDRESS.LIST>" if lines else ""
    party, gst_type = spec.get("parent"), GST_TYPES.get(v.get("gst_type"), v.get("gst_type"))
    x = [f'<LEDGER NAME="{esc(v["name"])}" ACTION="{ctx["action"]}">', _names(v["name"]),
         "" if alter else f"<PARENT>{esc(v['parent'])}</PARENT>",
         "<ISBILLWISEON>Yes</ISBILLWISEON><AFFECTSSTOCK>No</AFFECTSSTOCK>" if party else "",
         _tag("INCOMETAXNUMBER", v.get("pan")), _tag("LEDGERCONTACT", v.get("contact")), _tag("LEDGERMOBILE", v.get("mobile")), _tag("EMAIL", v.get("email")),
         f"<BILLCREDITPERIOD>{cint(v['credit_period'])} Days</BILLCREDITPERIOD>" if cint(v.get("credit_period")) else "",
         # Tally: debit balances are negative
         f"<OPENINGBALANCE>{fmt_amount(-flt(v['opening_balance']))}</OPENINGBALANCE>" if flt(v.get("opening_balance")) and not alter else ""]
    if ctx.get("legacy"):
        x += [f'<MAILINGNAME.LIST TYPE="String"><MAILINGNAME>{esc(v.get("mailing_name") or v["name"])}</MAILINGNAME></MAILINGNAME.LIST>', address,
              _tag("LEDSTATENAME", v.get("state")), _tag("COUNTRYNAME", v.get("country")), _tag("PINCODE", v.get("pincode")),
              _tag("GSTREGISTRATIONTYPE", gst_type), _tag("PARTYGSTIN", v.get("gstin"))]
    else:
        if party or address or v.get("state"):
            x += ["<LEDMAILINGDETAILS.LIST>", address, "<APPLICABLEFROM>20170401</APPLICABLEFROM>", _tag("MAILINGNAME", v.get("mailing_name") or v["name"]),
                  _tag("STATE", v.get("state")), _tag("COUNTRY", v.get("country")), _tag("PINCODE", v.get("pincode")), "</LEDMAILINGDETAILS.LIST>"]
        if v.get("gstin") or v.get("gst_type"):
            x += ["<LEDGSTREGDETAILS.LIST><APPLICABLEFROM>20170701</APPLICABLEFROM>", _tag("GSTREGISTRATIONTYPE", gst_type),
                  _tag("PLACEOFSUPPLY", v.get("state")), _tag("GSTIN", v.get("gstin")), "</LEDGSTREGDETAILS.LIST>"]
    return "".join(x) + "</LEDGER>", {} if alter else {"Group": {v["parent"]}}


def build_item(spec, v, ctx):
    alter, hsn = ctx["action"] == "Alter", v.get("hsn")
    alias = v.get("alias") if (v.get("alias") or "").lower() != v["name"].lower() else None
    services = str(v.get("is_stock", 1)).strip().lower() in ("0", "0.0", "false", "no", "services")
    x = [f'<STOCKITEM NAME="{esc(v["name"])}" ACTION="{ctx["action"]}">', _names(v["name"], alias), f"<PARENT>{esc(v.get('parent') or '')}</PARENT>",
         "" if alter else f"<BASEUNITS>{esc(v['unit'])}</BASEUNITS>", _tag("DESCRIPTION", v.get("description")),
         "<ISBATCHWISEON>No</ISBATCHWISEON><GSTAPPLICABLE>&#4; Applicable</GSTAPPLICABLE>",
         f"<GSTTYPEOFSUPPLY>{'Services' if services else 'Goods'}</GSTTYPEOFSUPPLY>"]
    if hsn:
        x.append(f"<GSTDETAILS.LIST><APPLICABLEFROM>20170701</APPLICABLEFROM><HSNCODE>{esc(hsn)}</HSNCODE></GSTDETAILS.LIST>" if ctx.get("legacy") else
                 "<HSNDETAILS.LIST><APPLICABLEFROM>20170701</APPLICABLEFROM><SRCOFHSNDETAILS>Specify Details Here</SRCOFHSNDETAILS>"
                 f"<HSNCODE>{esc(hsn)}</HSNCODE></HSNDETAILS.LIST>")
    refs = {"Unit": {v["unit"]}}
    if v.get("parent"):
        refs["StockGroup"] = {v["parent"]}
    return "".join(x) + "</STOCKITEM>", refs


def _entry(ledger, amount, party=False, inner="", deemed=None):
    """Tally's sign rule: debit = negative amount with ISDEEMEDPOSITIVE Yes; credit = positive with No.
    deemed: on an invoice, tax, discount and round off lines keep the invoice's own side even when they are
    negative. Otherwise Tally's invoice screen drops the minus sign and adds the line to the total."""
    deemed = deemed or ("Yes" if amount < 0 else "No")
    return (f"<LEDGERENTRIES.LIST><LEDGERNAME>{esc(ledger)}</LEDGERNAME><ISDEEMEDPOSITIVE>{deemed}</ISDEEMEDPOSITIVE>"
            f"{'<ISPARTYLEDGER>Yes</ISPARTYLEDGER>' if party else ''}<AMOUNT>{fmt_amount(amount)}</AMOUNT>{inner}</LEDGERENTRIES.LIST>")


def _bill(name, amount, kind="New Ref"):
    ref = f"<NAME>{esc(name)}</NAME>" if name else ""
    return f"<BILLALLOCATIONS.LIST>{ref}<BILLTYPE>{kind}</BILLTYPE><AMOUNT>{fmt_amount(amount)}</AMOUNT></BILLALLOCATIONS.LIST>"


def _wrap(spec, v, ctx, body, view="Accounting Voucher View", party=None):
    d, vt = _date(v["date"]), esc(ctx["vtype"])
    if not view.startswith("Invoice"):  # Tally reads ledger lines from another tag outside invoice view
        body = body.replace("LEDGERENTRIES.LIST>", "ALLLEDGERENTRIES.LIST>")
    ref = v.get("reference") or v["number"]
    return (f'<VOUCHER REMOTEID="{esc(ctx["remote_id"])}" VCHTYPE="{vt}" ACTION="{ctx["action"]}" OBJVIEW="{view}">'
            f"<DATE>{d}</DATE><EFFECTIVEDATE>{d}</EFFECTIVEDATE><VOUCHERTYPENAME>{vt}</VOUCHERTYPENAME>"
            f"<VOUCHERNUMBER>{esc(v['number'])}</VOUCHERNUMBER><REFERENCE>{esc(ref)}</REFERENCE>"
            f"<REFERENCEDATE>{_date(v.get('reference_date')) or d}</REFERENCEDATE>"
            + (f"<PARTYLEDGERNAME>{esc(party)}</PARTYLEDGERNAME><PARTYNAME>{esc(party)}</PARTYNAME><BASICBUYERNAME>{esc(party)}</BASICBUYERNAME>" if party else "")
            + f"<NARRATION>{esc(v.get('narration') or 'ERPNext ' + ctx['doc_label'])}</NARRATION><PERSISTEDVIEW>{view}</PERSISTEDVIEW>"
            f"<ISINVOICE>{'Yes' if view.startswith('Invoice') else 'No'}</ISINVOICE>{body}</VOUCHER>")


def _balance(difference, what):
    if abs(difference) > 0.05:
        raise TallyError(f"The voucher does not balance: {what} differ by {difference:.2f}. Check the amount fields in the mapping.")


def build_invoice(spec, v, ctx):
    refs, side = defaultdict(set), 1 if spec["party_debit"] else -1
    total = flt(v["total"], 2)
    flip = -1 if total < 0 else 1  # ERPNext returns carry negative values; the voucher type already means "return"
    total *= flip
    items = [{**i, "amount": flt(i["amount"], 2) * flip, "qty": flt(i["qty"]) * flip} for i in v.get("items") or []]
    ledgers = [(x["ledger"], flt(x["amount"], 2) * flip) for x in v.get("ledgers") or [] if flt(x["amount"], 2)]
    discount, rounding = flt(v.get("discount"), 2) * flip, flt(v.get("round_off"), 2) * flip
    if discount:
        ledgers.append((v.get("discount_ledger") or ctx["discount_ledger"], -discount))
    difference = flt(total - sum(i["amount"] for i in items) - sum(a for _, a in ledgers) - rounding, 2)
    _balance(difference, "the lines and the total")
    rounding = flt(rounding + difference, 2)
    if rounding:
        ledgers.append((v.get("round_off_ledger") or ctx["round_off_ledger"], rounding))
    if not items and not ledgers:
        raise TallyError("This document has no lines to send.")

    bill = _bill(v.get("against") or v["number"], -side * total, "Agst Ref" if v.get("against") else "New Ref")
    body = [_entry(v["party"], -side * total, True, "" if spec["order"] else bill)]
    refs["Ledger"].add(v["party"])
    for i in items:
        if not i["qty"]:
            raise TallyError(f"Quantity is zero for item '{i['item']}'.")
        qty, amount = f"{fmt_number(i['qty'])} {esc(i['unit'])}", side * i["amount"]
        pos = "No" if side > 0 else "Yes"
        rate = flt(i.get("rate")) or i["amount"] / i["qty"]
        godown = i.get("godown") or ctx["godown"]
        order = f"<ORDERNO>{esc(v['number'])}</ORDERNO><ORDERDUEDATE>{_date(i.get('due_date') or v['date'])}</ORDERDUEDATE>" if spec["order"] else ""
        batch = (f"<BATCHALLOCATIONS.LIST><GODOWNNAME>{esc(godown)}</GODOWNNAME>{order}<AMOUNT>{fmt_amount(amount)}</AMOUNT>"
                 f"<ACTUALQTY>{qty}</ACTUALQTY><BILLEDQTY>{qty}</BILLEDQTY></BATCHALLOCATIONS.LIST>") if godown else ""
        body.append(
            f"<ALLINVENTORYENTRIES.LIST><STOCKITEMNAME>{esc(i['item'])}</STOCKITEMNAME><ISDEEMEDPOSITIVE>{pos}</ISDEEMEDPOSITIVE>"
            f"<RATE>{fmt_number(round(rate, 4))}/{esc(i['unit'])}</RATE><AMOUNT>{fmt_amount(amount)}</AMOUNT><ACTUALQTY>{qty}</ACTUALQTY><BILLEDQTY>{qty}</BILLEDQTY>{batch}"
            f"<ACCOUNTINGALLOCATIONS.LIST><LEDGERNAME>{esc(i['ledger'])}</LEDGERNAME><ISDEEMEDPOSITIVE>{pos}</ISDEEMEDPOSITIVE>"
            f"<AMOUNT>{fmt_amount(amount)}</AMOUNT></ACCOUNTINGALLOCATIONS.LIST></ALLINVENTORYENTRIES.LIST>")
        refs["StockItem"].add(i["item"])
        refs["Ledger"].add(i["ledger"])
        refs["Unit"].add(i["unit"])
        if godown:
            refs["Godown"].add(godown)
    for ledger, amount in ledgers:
        body.append(_entry(ledger, side * amount, deemed="No" if side > 0 else "Yes"))
        refs["Ledger"].add(ledger)
    return _wrap(spec, v, ctx, "".join(body), "Invoice Voucher View", v["party"]), refs


def build_money(spec, v, ctx):
    receipt = spec["vtype"] == "Receipt"
    amount = abs(flt(v["total"], 2))
    cuts = [(x["ledger"], flt(x["amount"], 2)) for x in v.get("ledgers") or [] if flt(x["amount"], 2)]
    cut = flt(sum(a for _, a in cuts), 2)
    bank = abs(flt(v.get("bank_amount"), 2)) or flt(amount - cut if receipt else amount + cut, 2)
    party_signed, bank_signed = (amount, -bank) if receipt else (-amount, bank)
    difference = flt(party_signed + bank_signed - cut, 2)
    _balance(difference, "the party, bank and deduction amounts")
    if difference:
        cuts.append((ctx["round_off_ledger"], difference))
    sign, left, bills = (1 if receipt else -1), amount, ""
    for b in v.get("bills") or []:
        paid = min(abs(flt(b["amount"], 2)), left)
        if paid and b["bill"]:
            bills += _bill(b["bill"], sign * paid, "Agst Ref")
            left = flt(left - paid, 2)
    if left:
        bills += _bill("", sign * left, "On Account")
    entries = [_entry(v["party"], party_signed, True, bills), _entry(v["bank"], bank_signed)] + [_entry(l, -a) for l, a in cuts]
    entries.sort(key=lambda e: "<ISDEEMEDPOSITIVE>Yes" in e, reverse=not receipt)
    return _wrap(spec, v, ctx, "".join(entries), party=v["party"]), {"Ledger": {v["party"], v["bank"], *(l for l, _ in cuts)}}


def build_contra(spec, v, ctx):
    amount = abs(flt(v["total"], 2))
    return _wrap(spec, v, ctx, _entry(v["to_ledger"], -amount) + _entry(v["from_ledger"], amount)), {"Ledger": {v["from_ledger"], v["to_ledger"]}}


def build_journal(spec, v, ctx):
    lines = [(x["ledger"], flt(flt(x.get("credit")) - flt(x.get("debit")), 2), x.get("bill")) for x in v.get("lines") or []]
    lines = [x for x in lines if x[1]]
    if len(lines) < 2:
        raise TallyError("A journal needs at least one debit and one credit line.")
    difference = flt(-sum(a for _, a, _ in lines), 2)
    _balance(difference, "debit and credit")
    if difference:
        lines.append((ctx["round_off_ledger"], difference, None))
    body = "".join(_entry(l, a, False, _bill(b, a, "Agst Ref") if b else "") for l, a, b in sorted(lines, key=lambda x: x[1] > 0))
    return _wrap(spec, v, ctx, body), {"Ledger": {l for l, _, _ in lines}}


def build_stock_journal(spec, v, ctx):
    refs, out = defaultdict(set), []
    for i in v.get("items") or []:
        qty, amount = abs(flt(i["qty"])), abs(flt(i.get("amount"), 2))
        if not (i.get("from_godown") or i.get("to_godown")):
            raise TallyError(f"Item '{i['item']}' has no source or target godown.")
        for godown, tag, sign in ((i.get("from_godown"), "INVENTORYENTRIESOUT.LIST", 1), (i.get("to_godown"), "INVENTORYENTRIESIN.LIST", -1)):
            if not godown:
                continue
            q, a = f"{fmt_number(qty)} {esc(i['unit'])}", fmt_amount(sign * amount)
            out.append(f"<{tag}><STOCKITEMNAME>{esc(i['item'])}</STOCKITEMNAME><ISDEEMEDPOSITIVE>{'No' if sign > 0 else 'Yes'}</ISDEEMEDPOSITIVE>"
                       f"<RATE>{fmt_number(round(amount / qty, 4) if qty else 0)}/{esc(i['unit'])}</RATE><AMOUNT>{a}</AMOUNT><ACTUALQTY>{q}</ACTUALQTY><BILLEDQTY>{q}</BILLEDQTY>"
                       f"<BATCHALLOCATIONS.LIST><GODOWNNAME>{esc(godown)}</GODOWNNAME><AMOUNT>{a}</AMOUNT><ACTUALQTY>{q}</ACTUALQTY><BILLEDQTY>{q}</BILLEDQTY></BATCHALLOCATIONS.LIST></{tag}>")
            refs["Godown"].add(godown)
        refs["StockItem"].add(i["item"])
        refs["Unit"].add(i["unit"])
    if not out:
        raise TallyError("This document has no item lines to send.")
    return _wrap(spec, v, ctx, "".join(out), "Consumption Voucher View"), refs


VOUCHER_HEAD = [F("number", "Voucher number", 1), F("date", "Date", 1, "date"), F("reference", "Reference no."), F("narration", "Narration")]

# tested = 1: this exact record was accepted by a real TallyPrime. The others are shown as "Beta".
TARGETS = {
    "customer": _party("Customer (debtor)", "Sundry Debtors", 1),
    "supplier": _party("Supplier (creditor)", "Sundry Creditors"),
    "ledger": {**_party("Other ledger", None), "sections": PARTY},
    "group": _simple("Account group", "Group", "GROUP", "Accounting", "Under (group)", 1),
    "cost_centre": _simple("Cost centre", "CostCentre", "COSTCENTRE", "Accounting"),
    "sales": _invoice("Sales invoice", "Sales", 1, 1, party="Customer ledger"),
    "purchase": _invoice("Purchase invoice", "Purchase", 0, party="Supplier ledger"),
    "credit_note": _invoice("Credit note (sales return)", "Credit Note", 0, party="Customer ledger"),
    "debit_note": _invoice("Debit note (purchase return)", "Debit Note", 1, party="Supplier ledger"),
    "receipt": _money("Receipt", "Receipt"),
    "payment": _money("Payment", "Payment"),
    "contra": {"label": "Contra (bank and cash transfer)", "group": "Accounting", "kind": "voucher", "tested": 0, "vtype": "Contra", "build": build_contra, "sections": [
        S("main", "Voucher", VOUCHER_HEAD[:2] + [F("from_ledger", "From ledger", 1, "ledger"), F("to_ledger", "To ledger", 1, "ledger"), F("total", "Amount", 1, "number")] + VOUCHER_HEAD[2:])]},
    "journal": {"label": "Journal", "group": "Accounting", "kind": "voucher", "tested": 0, "vtype": "Journal", "build": build_journal, "sections": [
        S("main", "Voucher", VOUCHER_HEAD),
        S("lines", "Journal lines", [F("ledger", "Ledger", 1, "ledger"), F("debit", "Debit", kind="number"), F("credit", "Credit", kind="number"), F("bill", "Bill no.")], 1)]},
    "stock_item": {"label": "Stock item", "group": "Stock", "kind": "master", "tested": 1, "type": "StockItem", "root": "STOCKITEM", "build": build_item, "sections": [
        S("main", "Stock item", [F("name", "Name", 1), F("alias", "Alias"), F("parent", "Under (stock group)"), F("unit", "Unit", 1),
                                 F("description", "Description"), F("hsn", "HSN or SAC"), F("is_stock", "Goods or services", hint="1 or Goods, 0 or Services")])]},
    "stock_group": _simple("Stock group", "StockGroup", "STOCKGROUP", "Stock", tested=1),
    "unit": {"label": "Unit", "group": "Stock", "kind": "master", "tested": 1, "type": "Unit", "root": "UNIT", "build": build_unit,
             "sections": [S("main", "Unit", [F("name", "Name", 1), F("whole", "Whole numbers only", hint="Off: 3 decimal places")])]},
    "godown": _simple("Godown", "Godown", "GODOWN", "Stock"),
    "stock_journal": {"label": "Stock journal", "group": "Stock", "kind": "voucher", "tested": 0, "vtype": "Stock Journal", "build": build_stock_journal, "sections": [
        S("main", "Voucher", VOUCHER_HEAD),
        S("items", "Item lines", [F("item", "Stock item", 1, "item"), F("qty", "Quantity", 1, "number"), F("unit", "Unit", 1), F("amount", "Amount", kind="number"),
                                  F("from_godown", "From godown"), F("to_godown", "To godown")], 1)]},
    "delivery_note": _invoice("Delivery note", "Delivery Note", 1, group="Stock", party="Customer ledger"),
    "receipt_note": _invoice("Receipt note", "Receipt Note", 0, group="Stock", party="Supplier ledger"),
    "sales_order": _invoice("Sales order", "Sales Order", 1, order=1, due=1, group="Orders", party="Customer ledger"),
    "purchase_order": _invoice("Purchase order", "Purchase Order", 0, order=1, due=1, group="Orders", party="Supplier ledger"),
}


def target_fields(target):
    """{"section.key": field}, e.g. "main.name" or "items.qty"."""
    return {f"{s['key']}.{f['key']}": {**f, "section": s["key"], "table": s["table"]} for s in TARGETS[target]["sections"] for f in s["fields"]}


def public_catalogue():
    keep = ("label", "group", "kind", "tested", "sections")
    return [{"key": k, **{x: t[x] for x in keep}} for k, t in TARGETS.items()]
