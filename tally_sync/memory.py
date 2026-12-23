"""What the sync must never forget: which invoices are in Tally, what is waiting, what failed.

Same calls as Frappe's cache (hset, hget, hdel, hkeys), but kept in the database (DocType "Tally Sync Memory"),
so clearing the cache or the Error Log can never make an invoice go to Tally twice. Locks and short-lived
answers (set, get, delete) stay in the cache."""

import hashlib

import frappe

DOCTYPE = "Tally Sync Memory"


def _name(topic, entry):
    return hashlib.sha1(f"{topic}|{entry}".encode()).hexdigest()[:20]


class Store:
    def hset(self, topic, entry, value):
        name = _name(topic, entry)
        if frappe.db.exists(DOCTYPE, name):
            frappe.db.set_value(DOCTYPE, name, "value", value)
        else:
            frappe.get_doc({"doctype": DOCTYPE, "name": name, "topic": topic, "entry": entry, "value": value}).insert(ignore_permissions=True, set_name=name)

    def hget(self, topic, entry):
        return frappe.db.get_value(DOCTYPE, _name(topic, entry), "value")

    def hdel(self, topic, entry):
        frappe.db.delete(DOCTYPE, {"name": _name(topic, entry)})

    def hkeys(self, topic):
        return frappe.get_all(DOCTYPE, filters={"topic": topic}, pluck="entry", order_by="creation asc", limit_page_length=0)

    def rows(self, topic, entries=None):
        """[{entry, value, modified}] of a topic, or only of these entries."""
        found, fields = [], ["entry", "value", "modified"]
        if entries is None:
            return frappe.get_all(DOCTYPE, filters={"topic": topic}, fields=fields, order_by="modified desc", limit_page_length=0)
        entries = list(entries)
        for i in range(0, len(entries), 200):
            found += frappe.get_all(DOCTYPE, filters={"topic": topic, "entry": ["in", entries[i:i + 200]]}, fields=fields, limit_page_length=0)
        return found

    def make_key(self, key):
        return frappe.cache.make_key(key)

    def set(self, *args, **kwargs):
        return frappe.cache.set(*args, **kwargs)

    def get(self, key):
        return frappe.cache.get(key)

    def delete(self, *keys):
        return frappe.cache.delete(*keys)


STORE = Store()
