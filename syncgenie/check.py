"""System check: finds what is wrong and says in plain words what to do. Changes nothing.

Each line: {title, state, message, guide}. state = ok | bad | warn | skip. guide = the part of the setup guide that helps."""

import ipaddress
import socket
from urllib.parse import urlsplit
from xml.etree.ElementTree import ParseError

import frappe
from frappe.utils import cint, get_datetime, now_datetime

from syncgenie import __version__, engine, install, settings
from syncgenie.tally import live_sync as tally
from syncgenie.tally.live_sync import TallyError

TAILSCALE = ipaddress.ip_network("100.64.0.0/10")
DOCTYPES = ("SyncGenie Settings", "SyncGenie Company Link", "SyncGenie Ledger Map", "SyncGenie Mapping", "SyncGenie Mapping Field", "SyncGenie Log", "SyncGenie Activity", "SyncGenie Memory", "SyncGenie Payment")


def line(title, state, message, guide=""):
    return {"title": title, "state": state, "message": message, "guide": guide}


def tailscale_ip():
    """This server's own Tailscale address, or "". Nothing is sent: the system only says which address it would use."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("100.100.100.100", 53))
            ip = s.getsockname()[0]
        return ip if ipaddress.ip_address(ip) in TAILSCALE else ""
    except (OSError, ValueError):
        return ""


# ================================================================ THE WAY TO TALLY

def connection():
    """Step by step from this server to the linked companies. After the first step that fails, the rest is skipped."""
    lines, steps = [], (_address, _reach, _tally, _companies)
    names = ("Tally address", "Computer with Tally", "TallyPrime", "Companies")
    if settings.by_key():
        steps, names = (_connector, _tally, _companies), ("SyncGenie Connector", "TallyPrime", "Companies")
    for name, step in zip(names, steps):
        try:
            found = step()
        except TallyError as e:
            found = [line(name, "bad", str(e), "tally")]
        except ValueError:
            found = [line(name, "bad", "The address is not valid. It looks like http://100.64.0.5:9000", "address")]
        except ParseError:
            found = [line(name, "bad", "Another program answers on this port, not TallyPrime. Check the port number in Tally and in the address.", "tally")]
        lines += found
        if any(f["state"] == "bad" for f in found):
            return lines + [line(n, "skip", "Checked after the problem above is solved.") for n in names[names.index(name) + 1:]]
    return lines


def _connector():
    from syncgenie import connector

    state, message = connector.check_line()
    return [line("SyncGenie Connector", state, message, "connector")]


def _target():
    parts = urlsplit(settings.get().tally_url or "")
    return parts.hostname or "", parts.port or (443 if parts.scheme == "https" else 80)


def _ip(host):
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        return None


def _address():
    host, port = _target()
    if not host:
        return [line("Tally address", "bad", "No address is set yet.", "address")]
    ip = _ip(host)
    if ip and ip.is_global and ip not in TAILSCALE:
        return [line("Tally address", "warn", f"{host} is a public internet address. Tally has no password on this port, so anyone could read and change your books. "
                     "Use Tailscale or another private network, and close the port on your router.", "choose")]
    if ip and ip in TAILSCALE and not tailscale_ip():
        return [line("Tally address", "bad", f"{host} is a Tailscale address, but this ERPNext server is not connected to Tailscale.", "server")]
    return [line("Tally address", "ok", f"{host}, port {port}")]


def _reach():
    host, port = _target()
    title = "Computer with Tally"
    try:
        socket.create_connection((host, port), timeout=6).close()
    except socket.gaierror:
        return [line(title, "bad", f"There is no computer with the name {host}. Use its IP address.", "address")]
    except (TimeoutError, socket.timeout):
        return [line(title, "bad", f"{host} does not react. Either the computer is off, asleep or not connected to the network, or its firewall blocks port {port}.", "pc")]
    except ConnectionRefusedError:
        return [line(title, "bad", f"The computer is on, but nothing answers on port {port}. TallyPrime is closed, or its server is switched off.", "tally")]
    except OSError as e:
        return [line(title, "bad", f"{host} cannot be reached from this server ({e.strerror or e}).", "server")]
    return [line(title, "ok", f"{host} answers on port {port}.")]


def _tally():
    names = [n for n in tally.list_open_companies() if n]  # raises when it is not Tally that answers
    if not names:
        return [line("TallyPrime", "bad", "TallyPrime answers, but no company is open in it.", "tally")]
    return [line("TallyPrime", "ok", f"Open now: {', '.join(names)}")]


def _companies():
    linked, open_now, lines = settings.linked_companies(), tally.list_open_companies(), []
    if not linked:
        return [line("Companies", "bad", "No ERPNext company is linked to a Tally company yet.", "companies")]
    for company, target in linked.items():
        try:
            lines.append(line(company, "ok", f"Goes to {tally.resolve_open(target, open_now)}"))
        except TallyError as e:
            lines.append(line(company, "warn", str(e), "tally"))
    return lines


# ================================================================ THE APP ON THIS SERVER

def app():
    lines = []
    for title, look in (("SyncGenie", _parts), ("Plan", _plan), ("Permanent records", _records), ("Background jobs", _workers), ("Automatic retry", _retry), ("Sync button", _popup)):
        try:
            lines.append(line(title, *look()))
        except Exception as e:
            lines.append(line(title, "bad", f"This check stopped: {e}", "install"))
    return lines


def _parts():
    gone = [d for d in DOCTYPES if not frappe.db.exists("DocType", d)]
    if gone:
        return "bad", f"Not complete: {', '.join(gone)}. Run bench migrate for this site.", "install"
    if install.earlier_app():
        return "bad", f"The app {install.earlier_app()} on this site sends the same documents to Tally. Keep only one of them on. SyncGenie stays paused until that app is uninstalled or its hooks are removed, so that nothing goes to Tally twice.", "install"
    return "ok", f"Version {__version__}, complete"


def _plan():
    plan = settings.plan()
    return ("ok", plan.title()) if plan else ("warn", "No plan is chosen yet, so nothing goes to Tally. Choose one under Subscription.", "")


def _records():
    store, name = tally._cache(), "check"
    store.hset(engine.HEARTBEAT, name, "1")
    works = store.hget(engine.HEARTBEAT, name) == "1"
    store.hdel(engine.HEARTBEAT, name)
    return ("ok", "What was sent is stored permanently") if works else ("bad", "Records cannot be stored. Run bench migrate for this site.", "install")


def _workers():
    from frappe.utils.background_jobs import get_workers

    count = len(get_workers())
    if not count:
        return "bad", "No background worker is running, so customers and items are not sent. Restart bench on the server.", "install"
    return "ok", f"{count} running"


def _retry():
    from frappe.utils.scheduler import is_scheduler_inactive

    if is_scheduler_inactive(verbose=False):
        return "bad", "The scheduler of this site is off, so nothing is retried automatically. Run: bench --site <site> enable-scheduler", "install"
    last = tally._cache().hget(engine.HEARTBEAT, "retry")
    if not last:
        return "warn", "It has not run yet. It runs every 10 minutes: check again a little later.", "install"
    minutes = int((get_datetime(now_datetime()) - get_datetime(last)).total_seconds() // 60)
    if minutes > 30:
        return "bad", f"It last ran {minutes} minutes ago, but should run every 10 minutes. Restart bench on the server.", "install"
    return "ok", f"Last ran {minutes} minutes ago" if minutes else "Ran just now"


def _popup():
    if not cint(settings.get().sync_invoices):
        return "warn", "Sales invoices are switched off under Doctypes, so they are not sent and the button is not shown.", ""
    old = [s.name for s in frappe.get_all("Client Script", filters={"dt": "Sales Invoice", "enabled": 1}, fields=["name", "script"]) if "push_configured_invoice" in (s.script or "")]
    if old:
        return "bad", f"The old Sync script is still on, so two buttons are shown. Switch off this Client Script: {', '.join(old)}", ""
    return "ok", "On submitted sales invoices and credit notes"
