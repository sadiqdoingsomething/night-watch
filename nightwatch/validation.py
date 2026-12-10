"""Request validation (Problem Statement SS7-SS8.4).

Each invalid event has exactly one problem; checks are ordered so the
most specific structural problem wins:
  MALFORMED_JSON -> envelope presence/type -> UNKNOWN_TYPE ->
  envelope timestamps -> UNKNOWN_SESSION (engine) -> duplicate/stale
  (engine) -> per-type fields -> UNKNOWN_ACCOUNT (engine).

Only MISSING_FIELD / INVALID_FIELD / UNKNOWN_TYPE are decided here.
A required field that is absent OR present with value null is
MISSING_FIELD, except memo (optional/nullable) and
counterparty.first_seen (key required, null allowed).
"""
import re
from datetime import date as _date

TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

EVENT_TYPES = {
    "ANALYST_VERDICT", "BENEFICIARY_ADD", "BILL_PAY", "CARD_TXN",
    "DEVICE_CHANGE", "LOGIN", "MFS_CASHOUT", "PASSWORD_RESET",
    "REMITTANCE_IN", "RULES_UPDATE", "SALARY_CREDIT", "SESSION_END",
    "SESSION_START", "SIM_SWAP", "TRANSFER",
}

SEGMENTS = {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}
AGE_BANDS = {"18-25", "26-35", "36-45", "46-59", "60+"}
RAILS = {"NPSB", "BEFTN", "RTGS", "INTERNAL"}
ENTRY_MODES = {"ONLINE", "POS"}
VERDICTS = {"FRAUD", "LEGIT"}


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _valid_ts(v):
    if not isinstance(v, str) or not TS_RE.match(v):
        return False
    try:
        _date(int(v[0:4]), int(v[5:7]), int(v[8:10]))
        hh, mm, ss = int(v[11:13]), int(v[14:16]), int(v[17:19])
        return 0 <= hh <= 23 and 0 <= mm <= 59 and 0 <= ss <= 59
    except Exception:
        return False


def _valid_date(v):
    if not isinstance(v, str) or not DATE_RE.match(v):
        return False
    try:
        _date(int(v[0:4]), int(v[5:7]), int(v[8:10]))
        return True
    except Exception:
        return False


class ValError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _req(obj, field):
    """Required field: absent or null -> MISSING_FIELD."""
    if field not in obj or obj[field] is None:
        raise ValError("MISSING_FIELD")
    return obj[field]


def _req_str(obj, field):
    v = _req(obj, field)
    if not isinstance(v, str):
        raise ValError("INVALID_FIELD")
    return v


def _req_int(obj, field, minimum=None):
    v = _req(obj, field)
    if not _is_int(v):
        raise ValError("INVALID_FIELD")
    if minimum is not None and v < minimum:
        raise ValError("INVALID_FIELD")
    return v


def _req_enum(obj, field, allowed):
    v = _req(obj, field)
    if not isinstance(v, str) or v not in allowed:
        raise ValError("INVALID_FIELD")
    return v


def _req_bool(obj, field):
    v = _req(obj, field)
    if not isinstance(v, bool):
        raise ValError("INVALID_FIELD")
    return v


def _validate_customer(cust):
    if not isinstance(cust, dict):
        raise ValError("INVALID_FIELD")
    _req_str(cust, "id")
    _req_enum(cust, "segment", SEGMENTS)
    _req_enum(cust, "age_band", AGE_BANDS)
    _req_int(cust, "account_age_days", minimum=0)
    _req_int(cust, "last_active_days", minimum=0)
    _req_int(cust, "avg_monthly_out", minimum=0)
    _req_str(cust, "home_geo")


def _validate_block(obj, field, subfields):
    blk = _req(obj, field)
    if not isinstance(blk, dict):
        raise ValError("INVALID_FIELD")
    for f in subfields:
        _req_str(blk, f)
    return blk


def _validate_counterparty(obj):
    blk = _req(obj, "counterparty")
    if not isinstance(blk, dict):
        raise ValError("INVALID_FIELD")
    _req_str(blk, "account_id")
    _req_str(blk, "bank")
    _req_str(blk, "name")
    # first_seen: key itself required, value date or null.
    if "first_seen" not in blk:
        raise ValError("MISSING_FIELD")
    fs = blk["first_seen"]
    if fs is not None and not _valid_date(fs):
        raise ValError("INVALID_FIELD")
    return blk


def validate_envelope(obj):
    """Envelope checks.  Returns None or raises ValError.

    Also returns the event type string when valid so far.
    """
    _req(obj, "session_id")
    if not isinstance(obj["session_id"], str):
        raise ValError("INVALID_FIELD")
    _req(obj, "seq")
    if not _is_int(obj["seq"]) or obj["seq"] < 1:
        raise ValError("INVALID_FIELD")
    _req(obj, "type")
    if not isinstance(obj["type"], str):
        raise ValError("INVALID_FIELD")
    if obj["type"] not in EVENT_TYPES:
        raise ValError("UNKNOWN_TYPE")
    _req(obj, "ts")
    if not _valid_ts(obj["ts"]):
        raise ValError("INVALID_FIELD")
    _req(obj, "received_at")
    if not _valid_ts(obj["received_at"]):
        raise ValError("INVALID_FIELD")
    return obj["type"]


def validate_event_fields(obj):
    """Per-type field validation (after envelope + session checks)."""
    t = obj["type"]
    if t == "SESSION_START":
        validate_config(_req(obj, "config"))
        return
    if t == "SESSION_END":
        return
    if t == "RULES_UPDATE":
        _req(obj, "rules")
        if not isinstance(obj["rules"], dict):
            raise ValError("INVALID_FIELD")
        return
    if t == "ANALYST_VERDICT":
        _req_int(obj, "ref_seq", minimum=1)
        _req_enum(obj, "verdict", VERDICTS)
        return
    if t == "BENEFICIARY_ADD":
        _validate_customer(_req(obj, "customer"))
        _validate_block(obj, "beneficiary",
                        ("account_id", "bank", "name"))
        return
    if t == "DEVICE_CHANGE":
        _validate_customer(_req(obj, "customer"))
        _req_str(obj, "old_device_id")
        _req_str(obj, "new_device_id")
        return
    if t == "LOGIN":
        _validate_customer(_req(obj, "customer"))
        _req_str(obj, "device_id")
        _req_str(obj, "geo")
        _req_bool(obj, "success")
        return
    if t == "PASSWORD_RESET":
        _validate_customer(_req(obj, "customer"))
        _req_str(obj, "device_id")
        _req_str(obj, "method")
        return
    if t == "SIM_SWAP":
        _validate_customer(_req(obj, "customer"))
        return
    # money events share customer + account + amount
    _validate_customer(_req(obj, "customer"))
    _req_str(obj, "account_id")
    amt = _req(obj, "amount")
    if not _is_int(amt) or amt <= 0:
        raise ValError("INVALID_FIELD")
    if t == "TRANSFER":
        _req_enum(obj, "rail", RAILS)
        _req_str(obj, "device_id")
        _req_str(obj, "geo")
        _validate_counterparty(obj)
        if "memo" in obj and obj["memo"] is not None and not isinstance(obj["memo"], str):
            raise ValError("INVALID_FIELD")
    elif t == "MFS_CASHOUT":
        _req_str(obj, "agent_id")
        _req_str(obj, "geo")
        if "memo" in obj and obj["memo"] is not None and not isinstance(obj["memo"], str):
            raise ValError("INVALID_FIELD")
    elif t == "CARD_TXN":
        _req_str(obj, "card_id")
        _validate_block(obj, "merchant", ("id", "category", "country"))
        _req_enum(obj, "entry_mode", ENTRY_MODES)
    elif t == "BILL_PAY":
        _req_str(obj, "biller_category")
    elif t == "SALARY_CREDIT":
        _req_str(obj, "source")
    elif t == "REMITTANCE_IN":
        _req_str(obj, "source_country")


def validate_config(config):
    """SESSION_START config.  Ruleset inner structure is NOT validated
    here (Rule Language SS1.1: rulesets are always well-formed; a
    text that cannot be compiled is a compile problem, not a 400)."""
    if not isinstance(config, dict):
        raise ValError("INVALID_FIELD")
    _req(config, "night_start")
    if not _valid_ts(config["night_start"]):
        raise ValError("INVALID_FIELD")
    _req(config, "night_end")
    if not _valid_ts(config["night_end"]):
        raise ValError("INVALID_FIELD")
    _req(config, "hold_capacity_per_hour")
    if not _is_int(config["hold_capacity_per_hour"]):
        raise ValError("INVALID_FIELD")
    _req(config, "gap_timeout_ms")
    if not _is_int(config["gap_timeout_ms"]):
        raise ValError("INVALID_FIELD")
    accounts = _req(config, "accounts")
    if not isinstance(accounts, list):
        raise ValError("INVALID_FIELD")
    for a in accounts:
        if not isinstance(a, dict):
            raise ValError("INVALID_FIELD")
        _req_str(a, "account_id")
        _req_str(a, "customer_id")
        _req_int(a, "balance")
    _req(config, "rules")
    if not isinstance(config["rules"], dict):
        raise ValError("INVALID_FIELD")
