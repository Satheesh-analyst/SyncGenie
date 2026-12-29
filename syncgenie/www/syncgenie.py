import frappe

from syncgenie import __version__, settings
from syncgenie.api import has_app_permission, is_manager

no_cache = 1


def get_context(context):
    if frappe.session.user == "Guest":
        frappe.local.flags.redirect_location = "/login?redirect-to=/syncgenie"
        raise frappe.Redirect
    if not has_app_permission():
        raise frappe.PermissionError("Ask your administrator for an Accounts role, or the SyncGenie Manager role.")
    context.csrf_token = frappe.sessions.get_csrf_token()
    frappe.db.commit()  # the token must be stored before the page uses it
    context.version = __version__
    context.site = frappe.local.site
    context.manager = is_manager()
    context.plan = settings.plan()
    return context
