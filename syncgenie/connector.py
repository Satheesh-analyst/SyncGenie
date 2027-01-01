"""Tally by connection key, without opening a port on the Tally computer.

A small program on the Tally computer (public/connector/syncgenie_connector.ps1) asks this site for work, passes each
request to TallyPrime on its own computer, and brings back the answer. It only makes outgoing connections, so no fixed
address, VPN or router change is needed.

    live_sync.post(xml) -> send() puts the request in the queue -> poll() hands it to the connector
    -> TallyPrime -> answer() stores the reply -> send() returns it

The key is random (256 bits) and shown once; only its hash is stored. It works for the first computer that uses it.
Requests and replies are only in Redis, and only until they are used."""

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
import zlib

import frappe
from frappe import _
from frappe.utils import now_datetime

from syncgenie.memory import STORE
from syncgenie.tally.live_sync import TallyError

ROLES = ("System Manager", "SyncGenie Manager")
TOPIC, ENTRY = "syncgenie_connector", "key"
CACHED = "syncgenie_connector_key"
QUEUE, SEEN = "syncgenie_connector_queue", "syncgenie_connector_seen"
ALIVE = 30  # seconds without a sign of life before the connector counts as off
PICK_UP = 20  # seconds a request waits for the connector before it is taken back
LARGEST = 200 * 1024 * 1024  # bytes of one reply, unpacked


# ================================================================ REDIS

def _redis(command, key, *values):
    return frappe.cache.execute_command(command, frappe.cache.make_key(key), *values)


def _text(value):
    return value.decode() if isinstance(value, bytes) else value


# ================================================================ THE KEY

def _record():
    """{hash, hint, made, by, computer, computer_id} or {}. Asked at every poll, so it is cached."""
    return frappe.cache.get_value(CACHED, lambda: json.loads(STORE.hget(TOPIC, ENTRY) or "{}")) or {}


def _keep(record):
    if record:
        STORE.hset(TOPIC, ENTRY, json.dumps(record))
    else:
        STORE.hdel(TOPIC, ENTRY)
    frappe.cache.delete_value(CACHED)


def has_key():
    return bool(_record().get("hash"))


def _hash(key):
    return hashlib.sha256(key.encode()).hexdigest()


def _forget_work():
    _redis("DEL", QUEUE)
    _redis("DEL", SEEN)


@frappe.whitelist(methods=["POST"])
def create_key():
    """A new key. The old one stops working at once. This is the only time the key can be read."""
    frappe.only_for(ROLES)
    key = "sgk_" + secrets.token_urlsafe(32)
    _keep({"hash": _hash(key), "hint": key[-4:], "made": str(now_datetime())[:19], "by": frappe.session.user})
    _forget_work()
    return {"key": key, "status": status()}


@frappe.whitelist(methods=["POST"])
def revoke_key():
    """The connector with this key can do nothing any more."""
    frappe.only_for(ROLES)
    _keep(None)
    _forget_work()
    return status()


@frappe.whitelist()
def status():
    """For the Connection page. state = none | new (never used) | on | off."""
    frappe.only_for(ROLES)
    record, seen = _record(), _seen()
    if not record.get("hash"):
        return {"state": "none"}
    return {"state": "on" if alive() else "off" if record.get("computer") else "new", "hint": record["hint"], "made": record["made"], "by": record["by"],
            "computer": record.get("computer") or "", "version": seen.get("version") or "", "last_seen": seen.get("at") or ""}


# ================================================================ SENDING (called by live_sync.post)

def _seen():
    try:
        return json.loads(_text(_redis("GET", SEEN)) or "{}")
    except Exception:
        return {}


def alive():
    return float(_seen().get("until") or 0) > time.time()


def _sign_of_life(extra=0, version=""):
    seen = _seen()
    _redis("SET", SEEN, json.dumps({"until": time.time() + ALIVE + extra, "at": str(now_datetime())[:19], "version": version or seen.get("version") or ""}))


def _problem(message, maybe_sent=False):
    error = TallyError(message, fatal=True)
    error.maybe_sent = maybe_sent
    return error


def send(xml, timeout):
    """One request to Tally and its reply. maybe_sent is set only when Tally may have received the request."""
    if not has_key():
        raise _problem("No connection key is made yet. Make one in SyncGenie > Setup > Connection.")
    try:
        return _send(xml, timeout)
    except TallyError:
        raise
    except Exception as e:
        raise _problem(f"The queue of this server does not work: {type(e).__name__}.", maybe_sent=True)


def _send(xml, timeout):
    if not alive():
        raise _problem(f"The SyncGenie Connector {_where()}is not running. Switch on that computer and sign in to Windows; the connector starts by itself.")
    job, started = secrets.token_hex(16), time.monotonic()
    request, reply = f"syncgenie_request::{job}", f"syncgenie_reply::{job}"
    _redis("SET", request, json.dumps({"xml": xml, "timeout": timeout}), "EX", int(timeout) + 60)
    _redis("RPUSH", QUEUE, job)
    taken = False
    while True:
        got = _redis("GET", reply)
        if got:
            _redis("DEL", reply)
            return _read_reply(json.loads(_text(got)), timeout)
        waited = time.monotonic() - started
        if not taken and not _redis("EXISTS", request):
            taken, started, waited = True, time.monotonic(), 0
        if not taken and waited > PICK_UP:
            if _redis("LREM", QUEUE, 0, job):  # still in the queue, so nobody has it
                _redis("DEL", request)
                raise _problem(f"The SyncGenie Connector {_where()}did not take the request. Nothing was sent.")
            taken, started, waited = True, time.monotonic(), 0
        if taken and waited > timeout + 10:
            raise _problem("The connector took the request, but Tally's answer did not come back in time. Is Tally busy, or is a message open in it?", maybe_sent=True)
        time.sleep(0.05 if waited < 2 else 0.2)


def _where():
    computer = _record().get("computer")
    return f"on {computer} " if computer else ""


def _read_reply(reply, timeout):
    if reply["state"] == "ok":
        return zlib.decompress(base64.b64decode(reply["body"]), 31).decode("utf-8", errors="replace")
    if reply["state"] == "closed":  # no connection to Tally at all
        raise _problem(f"The connector {_where()}is running, but TallyPrime does not answer there. Open TallyPrime, and check that its server is on with the same port (F1 > Settings > Connectivity).")
    if reply["state"] == "timeout":
        raise _problem(f"Tally did not answer within {timeout} seconds. Is Tally busy, or is a message open in it?", maybe_sent=True)
    raise _problem("The connection to Tally broke off before it answered.", maybe_sent=True)


# ================================================================ THE CONNECTOR'S SIDE

def _refuse(message):
    frappe.throw(message, frappe.PermissionError)


def _check_key(computer, computer_id):
    """The key decides, not a login. Returns only when it is right and used on its own computer."""
    record = _record()
    given = frappe.get_request_header("X-SyncGenie-Key") or ""
    if not record.get("hash") or not hmac.compare_digest(_hash(given), record["hash"]):
        _refuse("KEY_WRONG")
    if not re.fullmatch(r"[0-9a-f]{64}", computer_id or ""):
        _refuse("COMPUTER_UNKNOWN")
    if not record.get("computer_id"):
        _keep({**record, "computer_id": computer_id, "computer": re.sub(r"[^\w .-]", "", computer or "")[:60] or "the Tally computer"})
    elif record["computer_id"] != computer_id:  # two computers with one key: documents would go to either Tally
        _refuse("OTHER_COMPUTER")


def _next(hold=0.0):
    """The next request for Tally, waiting up to `hold` seconds for one, or {}."""
    until = time.monotonic() + hold
    while True:
        job = _text(_redis("LPOP", QUEUE))
        if job:
            key = f"syncgenie_request::{job}"
            raw = _redis("GET", key)
            if raw:
                request = json.loads(_text(raw))
                _sign_of_life(request["timeout"])
                _redis("DEL", key)  # tells send() that it is on its way
                return {"id": job, "timeout": int(request["timeout"]), "xml": base64.b64encode(request["xml"].encode("utf-8")).decode()}
        elif time.monotonic() >= until:
            return {}
        else:
            time.sleep(0.05)


@frappe.whitelist(allow_guest=True, methods=["POST"])
def poll(computer="", computer_id="", version=""):
    """Every two seconds: is there something for Tally?"""
    _check_key(computer, computer_id)
    _sign_of_life(version=str(version)[:20])
    return _next()


@frappe.whitelist(allow_guest=True, methods=["POST"])
def answer(id, state, body="", computer="", computer_id=""):
    """Tally's reply to a request (body: gzip, base64). Returns the next request at once: one document needs several."""
    _check_key(computer, computer_id)
    if not re.fullmatch(r"[0-9a-f]{32}", id or "") or state not in ("ok", "closed", "timeout", "broken"):
        _refuse("ANSWER_UNKNOWN")
    if state == "ok":
        unpack = zlib.decompressobj(31)
        try:
            unpack.decompress(base64.b64decode(body), LARGEST)
            if not unpack.eof:
                state = "broken"
        except (zlib.error, ValueError):
            state = "broken"
    _redis("SET", f"syncgenie_reply::{id}", json.dumps({"state": state, "body": body if state == "ok" else ""}), "EX", 60)
    _sign_of_life()
    return _next(hold=1.0)


def check_line():
    """(state, text) for the System check."""
    record = _record()
    if not record.get("hash"):
        return "bad", _("No connection key is made yet. Make one under Setup > Connection.")
    if not record.get("computer"):
        return "bad", _("The key was not used yet. Install the connector on the computer with TallyPrime and paste the key there.")
    if not alive():
        return "bad", _("The connector on {0} is not running. Switch on that computer and sign in to Windows; the connector starts by itself.").format(record["computer"])
    return "ok", _("The connector on {0} is running").format(record["computer"])
