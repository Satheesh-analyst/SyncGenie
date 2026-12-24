app_name = "tally_sync"
app_title = "SyncGenie"
app_publisher = "Your Company"
app_description = "Live sync from ERPNext to TallyPrime, with reconciliation and history"
app_email = "support@example.com"
app_license = "Commercial"

add_to_apps_screen = [
    {
        "name": "tally_sync",
        "logo": "/assets/tally_sync/images/logo.svg",
        "title": "SyncGenie",
        "route": "/syncgenie",
        "has_permission": "tally_sync.api.has_app_permission",
    }
]

after_install = "tally_sync.install.after_install"

# "Sync" popup of sales invoices and credit notes, and the question before a delete
doctype_js = {"Sales Invoice": "public/js/sales_invoice.js"}

# "Send to Tally" button on every form whose DocType has a mapping that is switched on
app_include_js = "/assets/tally_sync/js/tally_form.js"
extend_bootinfo = "tally_sync.api.boot"

# The log must never stop someone deleting a customer or a draft
ignore_links_on_delete = ["Tally Sync Log"]

# Customers, items, sales invoices and credit notes: events.py.
# Every other DocType, custom ones included: engine.py, if a mapping for it is switched on.
_SAVE = {"on_update": "tally_sync.events.on_document"}
doc_events = {
    "*": {
        "on_update": "tally_sync.engine.on_event",
        "on_submit": "tally_sync.engine.on_event",
        "on_cancel": "tally_sync.engine.on_event",
        "after_rename": "tally_sync.engine.on_rename",
    },
    "Customer": {**_SAVE, "after_rename": "tally_sync.events.on_rename"},
    "Address": _SAVE,
    "Contact": _SAVE,
    "Bank Account": _SAVE,
    "Item": {"after_insert": "tally_sync.events.on_document", "after_rename": "tally_sync.events.on_rename"},  # new items only
    "Sales Invoice": {
        "on_cancel": "tally_sync.events.on_document",
        "on_trash": "tally_sync.events.on_document",
        "after_delete": "tally_sync.events.on_document",
    },
}

scheduler_events = {
    "cron": {"*/10 * * * *": ["tally_sync.engine.retry_failed"]},
    "daily": ["tally_sync.engine.clear_old_logs"],
}
