"""Ready-made mappings for the standard ERPNext documents. Customers, items, sales invoices and credit notes are
not here: they are built in (tally/live_sync.py).

"main.name": "customer_name" reads a field, "=Sundry Debtors" is a fixed value.
Fields a site does not have (for example GST fields without India Compliance) are left out."""


def _party(field):
    return {"main.name": "name", "main.mailing_name": field, "address.address_1": "@address.address_line1", "address.address_2": "@address.address_line2",
            "address.address_3": "@address.city", "address.state": "@address.state", "address.country": "@address.country", "address.pincode": "@address.pincode",
            "address.mobile": "mobile_no", "address.email": "email_id", "tax.gstin": "gstin", "tax.gst_type": "gst_category", "tax.pan": "pan"}


def _lines(qty="stock_qty", unit="stock_uom", ledger=None, godown=None):
    out = {"items.item": "items.item_code", "items.qty": f"items.{qty}", "items.unit": f"items.{unit}", "items.amount": "items.base_amount", "items.ledger": ledger}
    return {**out, "items.godown": godown} if godown else out


def _totals(party):
    return {"main.number": "name", "main.party": party, "main.total": "@total", "ledgers.ledger": "taxes.account_head", "ledgers.amount": "taxes.@tax",
            "adjust.discount": "base_discount_amount", "adjust.round_off": "@round_off"}


def T(doctype, target, title, fields, on="Submit", when=(), **kw):
    return {"document_type": doctype, "target": target, "title": title, "fields": fields, "send_on": on,
            "conditions": [{"field": f, "op": op, "value": v} for f, op, v in when], **kw}


BUY = {"main.date": "posting_date", "main.reference": "bill_no", "main.reference_date": "bill_date", **_totals("supplier"), **_lines(ledger="items.expense_account")}
MONEY = {"main.number": "name", "main.date": "posting_date", "main.party": "party", "main.reference": "reference_no", "main.reference_date": "reference_date",
         "bills.bill": "references.reference_name", "bills.amount": "references.allocated_amount", "ledgers.ledger": "deductions.account", "ledgers.amount": "deductions.amount"}

# Added switched off: nothing reaches the books until someone reviews the mapping and switches it on.
TEMPLATES = {
    "supplier": T("Supplier", "supplier", "Suppliers", {"main.parent": "=Sundry Creditors", **_party("supplier_name")}, "Save"),
    "purchase_invoice": T("Purchase Invoice", "purchase", "Purchase invoices", BUY, when=[("is_return", "=", 0)]),
    "purchase_return": T("Purchase Invoice", "debit_note", "Purchase returns", {**BUY, "main.against": "return_against"}, when=[("is_return", "=", 1)]),
    "receipt": T("Payment Entry", "receipt", "Payments received", {**MONEY, "main.bank": "paid_to", "main.total": "@party_amount", "main.bank_amount": "base_received_amount"},
                 when=[("payment_type", "=", "Receive")]),
    "payment": T("Payment Entry", "payment", "Payments made", {**MONEY, "main.bank": "paid_from", "main.total": "@party_amount", "main.bank_amount": "base_paid_amount"},
                 when=[("payment_type", "=", "Pay")]),
    "contra": T("Payment Entry", "contra", "Bank and cash transfers", {"main.number": "name", "main.date": "posting_date", "main.from_ledger": "paid_from",
                "main.to_ledger": "paid_to", "main.total": "base_paid_amount", "main.reference": "reference_no"}, when=[("payment_type", "=", "Internal Transfer")]),
    "journal": T("Journal Entry", "journal", "Journal entries", {"main.number": "name", "main.date": "posting_date", "main.narration": "user_remark",
                 "lines.ledger": "accounts.@party_or_account", "lines.debit": "accounts.debit", "lines.credit": "accounts.credit"}, when=[("is_opening", "!=", "Yes")]),
    "stock_entry": T("Stock Entry", "stock_journal", "Stock entries", {"main.number": "name", "main.date": "posting_date", "items.item": "items.item_code",
                     "items.qty": "items.transfer_qty", "items.unit": "items.stock_uom", "items.amount": "items.basic_amount",
                     "items.from_godown": "items.s_warehouse", "items.to_godown": "items.t_warehouse"}),
    "delivery_note": T("Delivery Note", "delivery_note", "Delivery notes", {"main.date": "posting_date", **_totals("customer"), **_lines(ledger="=Sales", godown="items.warehouse")}, when=[("is_return", "=", 0)]),
    "purchase_receipt": T("Purchase Receipt", "receipt_note", "Purchase receipts", {"main.date": "posting_date", **_totals("supplier"), **_lines(ledger="=Purchase", godown="items.warehouse")}, when=[("is_return", "=", 0)]),
    "sales_order": T("Sales Order", "sales_order", "Sales orders", {"main.date": "transaction_date", **_totals("customer"), **_lines(ledger="=Sales"), "items.due_date": "items.delivery_date"}),
    "purchase_order": T("Purchase Order", "purchase_order", "Purchase orders", {"main.date": "transaction_date", **_totals("supplier"), **_lines(ledger="=Purchase"), "items.due_date": "items.schedule_date"}),
    "warehouse": T("Warehouse", "godown", "Warehouses", {"main.name": "name"}, "Save", when=[("is_group", "=", 0)]),
    "item_group": T("Item Group", "stock_group", "Item groups", {"main.name": "name", "main.parent": "parent_item_group"}, "Save", when=[("parent_item_group", "set", "")], company_mode="All linked companies"),
    "uom": T("UOM", "unit", "Units", {"main.name": "name", "main.whole": "must_be_whole_number"}, "Save", company_mode="All linked companies", update_existing=0),
    "cost_center": T("Cost Center", "cost_centre", "Cost centres", {"main.name": "name"}, "Save", when=[("is_group", "=", 0)]),
    "account": T("Account", "ledger", "Accounts", {"main.name": "name", "main.parent": "parent_account"}, "Save", when=[("is_group", "=", 0)], update_existing=0),
}
