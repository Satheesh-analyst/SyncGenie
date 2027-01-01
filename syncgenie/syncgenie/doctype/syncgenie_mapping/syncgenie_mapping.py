import json

import frappe
from frappe import _
from frappe.model.document import Document

from syncgenie.engine import CORE, clear_cache
from syncgenie.targets import TARGETS, target_fields


class SyncGenieMapping(Document):
    def validate(self):
        from syncgenie.api import _path_ok

        if self.target not in TARGETS:
            frappe.throw(_("Unknown Tally record: {0}").format(self.target))
        if self.document_type in CORE:
            frappe.throw(_("{0} is built in and needs no mapping. Switch it on or off under Doctypes in SyncGenie.").format(self.document_type))
        meta, voucher = frappe.get_meta(self.document_type), TARGETS[self.target]["kind"] == "voucher"
        if meta.istable or meta.issingle:
            frappe.throw(_("{0} cannot be sent on its own.").format(self.document_type))
        if self.send_on == "Submit" and not meta.is_submittable:
            frappe.throw(_("{0} is never submitted. Send it on save instead.").format(self.document_type))
        if voucher and self.send_on == "Save" and meta.is_submittable:
            frappe.throw(_("Send {0} on submit, so drafts never reach the books.").format(self.document_type))
        if not voucher:  # a master has no figures to change, and is never cancelled
            self.cancel_in_tally = self.delete_in_tally = self.edit_values = 0
        fields, seen = target_fields(self.target), set()
        for r in self.fields_map:
            if r.target_field not in fields or r.target_field in seen:
                frappe.throw(_("Tally field {0} is unknown or used twice.").format(r.target_field))
            seen.add(r.target_field)
            if r.source_type != "Fixed" and not _path_ok(self.document_type, r.source or ""):
                frappe.throw(_("{0} has no field {1}.").format(self.document_type, r.source))
        for c in json.loads(self.conditions or "[]"):
            if not _path_ok(self.document_type, c.get("field") or ""):
                frappe.throw(_("Condition: {0} has no field {1}.").format(self.document_type, c.get("field")))
        if self.enabled:
            used_sections = {t.split(".")[0] for t in seen}
            missing = [f["label"] for key, f in fields.items() if f["required"] and key not in seen and (not f["table"] or f["section"] in used_sections)]
            if missing:
                frappe.throw(_("Map these Tally fields before switching it on: {0}").format(", ".join(missing)))

    def on_update(self):
        clear_cache()

    def on_trash(self):
        clear_cache()
