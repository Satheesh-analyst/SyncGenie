app_name = "syncgenie"
app_title = "SyncGenie – Live Accounting Integration"
app_publisher = "Automategenie"
app_description = "Intelligent, real-time ERP and accounting integration platform. Connects ERPNext to TallyPrime."
app_email = "support@example.com"
app_license = "Commercial"

add_to_apps_screen = [
    {
        "name": "syncgenie",
        "logo": "/assets/syncgenie/images/icon.svg",
        "title": "SyncGenie",
        "route": "/syncgenie",
        "has_permission": "syncgenie.api.has_app_permission",
    }
]

after_install = "syncgenie.install.after_install"

# "Sync" popup of sales invoices and credit notes, and the question before a delete
doctype_js = {"Sales Invoice": "public/js/sales_invoice.js"}

# "Send to Tally" button on every form whose DocType has a mapping that is switched on
app_include_js = "/assets/syncgenie/js/tally_form.js"
extend_bootinfo = "syncgenie.api.boot"

# The log must never stop someone deleting a customer or a draft
ignore_links_on_delete = ["SyncGenie Log"]

# Customers, suppliers, items, sales invoices and credit notes: events.py.
# Every other DocType, custom ones included: engine.py, if a mapping for it is switched on.
_SAVE = {"on_update": "syncgenie.events.on_document"}
doc_events = {
    "*": {
        "on_update": "syncgenie.engine.on_event",
        "on_submit": "syncgenie.engine.on_event",
        "on_cancel": "syncgenie.engine.on_event",
        "after_delete": "syncgenie.engine.on_event",
        "after_rename": "syncgenie.engine.on_rename",
    },
    "Customer": {**_SAVE, "after_rename": "syncgenie.events.on_rename"},
    "Supplier": {**_SAVE, "after_rename": "syncgenie.events.on_rename"},
    "Address": _SAVE,
    "Contact": _SAVE,
    "Bank Account": _SAVE,
    "Item": {"after_insert": "syncgenie.events.on_document", "after_rename": "syncgenie.events.on_rename"},  # new items only
    "Sales Invoice": {
        "on_submit": "syncgenie.events.on_document",
        "on_cancel": "syncgenie.events.on_document",
        "on_trash": "syncgenie.events.on_document",
        "after_delete": "syncgenie.events.on_document",
    },
}

scheduler_events = {
    "cron": {"*/10 * * * *": ["syncgenie.engine.retry_failed"]},
    "daily": ["syncgenie.engine.clear_old_logs"],
}
