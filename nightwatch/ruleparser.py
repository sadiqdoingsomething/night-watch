"""Compile spoken-English fraud rules into exact conditions.

Implements Night Watch Rule Language SS1-SS2:
  * outcome words (decline/hold/approve, fraud family, freeze, stop/continue)
  * SS1.7 desk conventions (digits, quoted values, boundary wording,
    grouping words, "it is not the case that", empty lists/groups)
  * SS1.3/SS1.4 condition semantics (all/any/not, strict types, missing
    facts, contains_any with NFC + lower-casing)
  * SS1.6 item 5: a phrase the keyword table does not define reads a
    missing fact -- it is compiled to an unknown leaf, never computed.

Best-effort policy (SS1.8): the expected answer to SESSION_START /
RULES_UPDATE is always ACK, never 422.  A rule whose text cannot be
parsed at all is therefore skipped (treated as disabled) instead of
failing the whole ruleset, so the remaining rules still protect the
night.  Compilation failures are logged to stderr.
"""
import json
import re
import sys
import unicodedata

# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------

def _category(v):
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, (int, float)):
        return "number"
    if isinstance(v, str):
        return "string"
    if v is None:
        return "null"
    return "other"


def _same_type_eq(a, b):
    ca, cb = _category(a), _category(b)
    if ca != cb:
        return False
    if ca == "number":
        return a == b
    return a == b


def eval_condition(cond, get_fact):
    """Evaluate a compiled condition. get_fact(keyword) -> value or None.

    None means missing.  For every operator except is_missing a missing
    fact (or a type mismatch) makes the leaf false (SS1.4).
    """
    if "all" in cond:
        return all(eval_condition(c, get_fact) for c in cond["all"])
    if "any" in cond:
        return any(eval_condition(c, get_fact) for c in cond["any"])
    if "not" in cond:
        return not eval_condition(cond["not"], get_fact)
    fact = get_fact(cond["fact"])
    op = cond["op"]
    value = cond.get("value")
    if op == "is_missing":
        return fact is None
    if fact is None:
        return False
    # A value may itself be a fact reference ("less than the amount").
    if isinstance(value, dict) and "$fact" in value:
        value = get_fact(value["$fact"])
        if value is None:
            return False
    if op == "eq":
        return _same_type_eq(fact, value)
    if op == "neq":
        # SS1.4: a leaf is false when the fact is of a type the
        # operator/value does not accept.  eq/neq compare values of
        # the same JSON type, so a type mismatch makes neq false too
        # (it is not "not eq" over a mismatched comparison).
        return _category(fact) == _category(value) and \
            not _same_type_eq(fact, value)
    if op in ("gt", "gte", "lt", "lte"):
        if _category(fact) != "number" or _category(value) != "number":
            return False
        if op == "gt":
            return fact > value
        if op == "gte":
            return fact >= value
        if op == "lt":
            return fact < value
        return fact <= value
    if op in ("in", "not_in"):
        if not isinstance(value, list):
            return False
        hit = any(_same_type_eq(fact, e) for e in value)
        return hit if op == "in" else not hit
    if op == "contains_any":
        if not isinstance(fact, str) or not isinstance(value, list):
            return False
        if not value:
            return False
        hay = unicodedata.normalize("NFC", fact).lower()
        for elem in value:
            if not isinstance(elem, str):
                continue
            needle = unicodedata.normalize("NFC", elem).lower()
            if needle in hay:
                return True
        return False
    return False


def collect_fact_names(cond, out):
    """Fact keywords a condition reads, in first-appearance order.

    event.* leaves are excluded: they are never echoed in `facts`
    (Problem Statement SS8.2).  Unknown names are included; the grader
    ignores names outside the keyword table.
    """
    if "all" in cond:
        for c in cond["all"]:
            collect_fact_names(c, out)
    elif "any" in cond:
        for c in cond["any"]:
            collect_fact_names(c, out)
    elif "not" in cond:
        collect_fact_names(cond["not"], out)
    else:
        name = cond.get("fact")
        if name and not name.startswith("event."):
            out[name] = True
        value = cond.get("value")
        if isinstance(value, dict) and "$fact" in value:
            vname = value["$fact"]
            if not vname.startswith("event."):
                out[vname] = True


# ---------------------------------------------------------------------------
# Enum / plain-word value mapping (SS1.7: published enum values are said in
# plain words that fit exactly one value)
# ---------------------------------------------------------------------------

_SEGMENTS = {
    "student": "STUDENT", "students": "STUDENT",
    "salaried": "SALARIED",
    "business": "BUSINESS",
    "elderly": "ELDERLY",
    "expat family": "EXPAT_FAMILY", "expat families": "EXPAT_FAMILY",
    "general": "GENERAL",
}
_RAILS = {"npsb": "NPSB", "beftn": "BEFTN", "rtgs": "RTGS", "internal": "INTERNAL"}
_ENTRY_MODES = {"online": "ONLINE", "pos": "POS", "point of sale": "POS"}
_TYPES = {
    "login": "LOGIN", "log in": "LOGIN",
    "device change": "DEVICE_CHANGE",
    "sim swap": "SIM_SWAP",
    "password reset": "PASSWORD_RESET",
    "beneficiary add": "BENEFICIARY_ADD",
    "transfer": "TRANSFER",
    "mfs cash out": "MFS_CASHOUT", "mfs cash-out": "MFS_CASHOUT",
    "card payment": "CARD_TXN",
    "bill payment": "BILL_PAY",
    "salary credit": "SALARY_CREDIT",
    "incoming remittance": "REMITTANCE_IN", "remittance": "REMITTANCE_IN",
    "analyst verdict": "ANALYST_VERDICT",
}
_VERDICTS = {"fraud": "FRAUD", "legit": "LEGIT"}

_ENUM_DOMAINS = {
    "event.customer.segment": _SEGMENTS,
    "event.rail": _RAILS,
    "event.entry_mode": _ENTRY_MODES,
    "event.type": _TYPES,
    "event.verdict": _VERDICTS,
}


def map_enum_value(fact, word):
    """Map a plain-word value to its enum value for a given fact, or None."""
    domain = _ENUM_DOMAINS.get(fact)
    if domain is None:
        return None
    w = re.sub(r"\s+", " ", word.strip().lower())
    if w in domain:
        return domain[w]
    # age bands: "60 or more" / "aged 60 or more" -> "60+"; "18-25" etc.
    if fact == "event.customer.age_band":
        m = re.fullmatch(r"(?:aged\s+)?(\d+)\s*(?:or more|\+)", w)
        if m:
            return m.group(1) + "+"
        m = re.fullmatch(r"(\d+)\s*-\s*(\d+)", w)
        if m:
            return "%s-%s" % (m.group(1), m.group(2))
        m = re.fullmatch(r"(\d+)\s+to\s+(\d+)", w)
        if m:
            return "%s-%s" % (m.group(1), m.group(2))
    return None


# ---------------------------------------------------------------------------
# Text normalisation
# ---------------------------------------------------------------------------

_QRE = re.compile(r'"(?:[^"\\]|\\.)*"')
_PH_RE = re.compile(r"\x01q(\d+)\x01")


def _protect_quotes(text):
    values = []

    def repl(m):
        raw = m.group(0)
        try:
            v = json.loads(raw)
        except Exception:
            v = raw[1:-1].replace('\\"', '"').replace("\\\\", "\\")
        values.append(v)
        return "\x01Q%d\x01" % (len(values) - 1)

    return _QRE.sub(repl, text), values


def _normalise(text):
    text, values = _protect_quotes(text)
    text = text.replace("\u2019", "'").replace("\u2018", "'")
    text = text.lower()
    # Hyphens become spaces, except a minus sign before a digit
    # (negative numbers, age-band ranges like 18-25).
    text = re.sub(r"-(?!\d)", " ", text)
    text = re.sub(r"'s\b", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text, values


def _restore(text, values):
    def repl(m):
        return values[int(m.group(1))]
    return _PH_RE.sub(repl, text)


# ---------------------------------------------------------------------------
# Fact phrase library (fact-first surfaces).  Longest match at a position
# wins, so specific phrases beat generic ones.
# ---------------------------------------------------------------------------
# Each entry: (compiled regex, keyword).  Regexes are matched with
# re.match at the current position of the lower-cased, normalised text.
# Quoted placeholders (\x01qN\x01) never occur inside a fact phrase.

def _rx(pat):
    return re.compile(pat)


FACT_PATTERNS = [
    # counterparty built-ins -------------------------------------------------
    (_rx(r"the date (?:on which )?this customer first paid (?:this |the )?payee"),
     "event.counterparty.first_seen"),
    (_rx(r"(?:the )?how many days ago (?:the )?customer first paid (?:this |the )?payee"),
     "counterparty.first_seen_days"),
    (_rx(r"(?:the )?days since (?:the )?customer first paid (?:this |the )?payee"),
     "counterparty.first_seen_days"),
    (_rx(r"(?:the )?payee (?:has been )?confirmed (?:as )?a fraudster"),
     "counterparty.confirmed_fraud"),
    (_rx(r"(?:the )?payee is (?:a )?confirmed fraudster"),
     "counterparty.confirmed_fraud"),
    (_rx(r"(?:the )?analysts? (?:have |has )?confirmed (?:this |the )?payee (?:as )?a fraudster"),
     "counterparty.confirmed_fraud"),
    (_rx(r"transfer to a payee (?:they|this customer) ha(?:s|ve) never paid before"),
     "counterparty.is_new"),
    (_rx(r"payee (?:this customer )?has never paid before"),
     "counterparty.is_new"),
    (_rx(r"(?:the )?payee is new\b"),
     "counterparty.is_new"),
    (_rx(r"never paid (?:this )?payee before"),
     "counterparty.is_new"),
    (_rx(r"(?:a )?new payee\b"),
     "counterparty.is_new"),
    (_rx(r"first time (?:paying |they (?:have |had )?paid )?this payee"),
     "counterparty.is_new"),
    # account / txn built-ins ------------------------------------------------
    (_rx(r"what the customer could still spend(?: from (?:the |this )?account)?"),
     "account.balance"),
    (_rx(r"the available balance"),
     "account.balance"),
    (_rx(r"the (?:account )?balance(?: just before this event)?"),
     "account.balance"),
    (_rx(r"the amount (?:expressed )?as a percentage of (?:the )?(?:customer )?average monthly outgoing(?: amount)?"),
     "txn.amount_pct_of_monthly_avg"),
    (_rx(r"amount (?:expressed )?as a percentage of (?:the )?(?:customer )?average monthly outgoing(?: amount)?"),
     "txn.amount_pct_of_monthly_avg"),
    (_rx(r"the amount as a percentage of (?:the )?average monthly outgoing"),
     "txn.amount_pct_of_monthly_avg"),
    (_rx(r"the hour a clock in dhaka showed"),
     "txn.hour"),
    (_rx(r"the hour (?:of (?:the|this) event|when (?:the|this) event happened)"),
     "txn.hour"),
    (_rx(r"the hour\b"),
     "txn.hour"),
    (_rx(r"whether (?:the )?geo is (?:exactly )?(?:the customer )?home"),
     "txn.geo_is_home"),
    (_rx(r"geo is (?:exactly )?(?:the customer )?home"),
     "txn.geo_is_home"),
    (_rx(r"(?:the )?event was made in (?:the )?customer (?:usual|home) (?:city|district)"),
     "txn.geo_is_home"),
    (_rx(r"whether the event was made (?:in|at) (?:the )?home"),
     "txn.geo_is_home"),
    (_rx(r"geo matches (?:the )?home"),
     "txn.geo_is_home"),
    # minutes-since, fact-first forms ---------------------------------------
    (_rx(r"(?:the )?minutes? since (?:the )?(?:latest )?sim swap"),
     "f.mins_since_sim_swap"),
    (_rx(r"time since (?:the )?(?:latest )?sim swap"),
     "f.mins_since_sim_swap"),
    (_rx(r"(?:the )?minutes? since (?:the )?(?:latest )?device change"),
     "f.mins_since_device_change"),
    (_rx(r"time since (?:the )?(?:latest )?device change"),
     "f.mins_since_device_change"),
    (_rx(r"(?:the )?minutes? since (?:the )?(?:latest )?password reset"),
     "f.mins_since_reset"),
    (_rx(r"time since (?:the )?(?:latest )?password reset"),
     "f.mins_since_reset"),
    (_rx(r"(?:the )?minutes? since (?:the )?(?:latest )?failed login"),
     "f.mins_since_fail"),
    (_rx(r"(?:the )?minutes? since (?:the )?(?:latest )?successful login"),
     "f.mins_since_login"),
    (_rx(r"(?:the )?minutes? since (?:the )?(?:latest )?outgoing payment"),
     "f.mins_since_out"),
    (_rx(r"(?:the )?minutes? since (?:the )?(?:last )?outgoing payment"),
     "f.mins_since_out"),
    (_rx(r"(?:the )?minutes? since (?:this |the )?customer last added (?:this |the )?payee as a beneficiary"),
     "counterparty.mins_since_beneficiary_add"),
    # latest-value facts ------------------------------------------------------
    (_rx(r"the memo of the latest transfer"),
     "f.last_memo"),
    (_rx(r"the latest transfer(?: s)? memo"),
     "f.last_memo"),
    (_rx(r"the memo of the most recent transfer"),
     "f.last_memo"),
    (_rx(r"the memo of the latest (?:transfer or mfs cash out|outgoing payment)"),
     "f.last_out_memo"),
    (_rx(r"the method of the latest password reset"),
     "f.last_reset_method"),
    (_rx(r"the latest password reset method"),
     "f.last_reset_method"),
    (_rx(r"the most recent password reset method"),
     "f.last_reset_method"),
    (_rx(r"the new device (?:id )?(?:of|from) the latest device change"),
     "f.new_device"),
    (_rx(r"the latest device change (?:s )?new device"),
     "f.new_device"),
    # customer block ----------------------------------------------------------
    (_rx(r"the customer segment"),
     "event.customer.segment"),
    (_rx(r"customer segment"),
     "event.customer.segment"),
    (_rx(r"the segment of the customer"),
     "event.customer.segment"),
    (_rx(r"the customer age (?:band|group)"),
     "event.customer.age_band"),
    (_rx(r"the age band"),
     "event.customer.age_band"),
    (_rx(r"the customer age\b"),
     "event.customer.age_band"),
    (_rx(r"(?:the )?account age(?: in days)?"),
     "event.customer.account_age_days"),
    (_rx(r"days since the account was opened"),
     "event.customer.account_age_days"),
    (_rx(r"how old the account is"),
     "event.customer.account_age_days"),
    (_rx(r"(?:the )?days since (?:the )?customer was last active"),
     "event.customer.last_active_days"),
    (_rx(r"(?:the )?days since last activity"),
     "event.customer.last_active_days"),
    (_rx(r"(?:the )?average monthly outgoing(?: amount)?"),
     "event.customer.avg_monthly_out"),
    (_rx(r"average monthly out\b"),
     "event.customer.avg_monthly_out"),
    (_rx(r"the customer (?:usual|home) (?:city|district)"),
     "event.customer.home_geo"),
    (_rx(r"(?:the )?home (?:city|district|geo)"),
     "event.customer.home_geo"),
    (_rx(r"(?:the )?usual (?:city|district)"),
     "event.customer.home_geo"),
    # event fields ------------------------------------------------------------
    (_rx(r"where (?:this|the) event was made"),
     "event.geo"),
    (_rx(r"the place where (?:this|the) event was made"),
     "event.geo"),
    (_rx(r"the (?:event )?location\b"),
     "event.geo"),
    (_rx(r"the device before the change"),
     "event.old_device_id"),
    (_rx(r"the old device"),
     "event.old_device_id"),
    (_rx(r"the device after the change"),
     "event.new_device_id"),
    (_rx(r"the (?:transfer )?rail\b"),
     "event.rail"),
    (_rx(r"how (?:the money|it) was sent"),
     "event.rail"),
    (_rx(r"the memo(?: text)?\b"),
     "event.memo"),
    (_rx(r"the free text\b"),
     "event.memo"),
    (_rx(r"what the customer wrote"),
     "event.memo"),
    (_rx(r"the payee account\b"),
     "event.counterparty.account_id"),
    (_rx(r"the payee bank\b"),
     "event.counterparty.bank"),
    (_rx(r"the payee name\b"),
     "event.counterparty.name"),
    (_rx(r"the mfs agent\b"),
     "event.agent_id"),
    (_rx(r"the agent who paid(?: the cash out)?"),
     "event.agent_id"),
    (_rx(r"the agent\b"),
     "event.agent_id"),
    (_rx(r"the card used"),
     "event.card_id"),
    (_rx(r"the card\b"),
     "event.card_id"),
    (_rx(r"what the merchant sells"),
     "event.merchant.category"),
    (_rx(r"the merchant category"),
     "event.merchant.category"),
    (_rx(r"merchant category"),
     "event.merchant.category"),
    (_rx(r"the merchant country"),
     "event.merchant.country"),
    (_rx(r"merchant country"),
     "event.merchant.country"),
    (_rx(r"the merchant\b"),
     "event.merchant.id"),
    (_rx(r"how the card was used"),
     "event.entry_mode"),
    (_rx(r"the entry mode"),
     "event.entry_mode"),
    (_rx(r"what kind of bill"),
     "event.biller_category"),
    (_rx(r"the bill (?:type|category)"),
     "event.biller_category"),
    (_rx(r"(?:the )?biller category"),
     "event.biller_category"),
    (_rx(r"who paid the salary"),
     "event.source"),
    (_rx(r"the salary source"),
     "event.source"),
    (_rx(r"where the remittance came from"),
     "event.source_country"),
    (_rx(r"(?:the )?remittance source country"),
     "event.source_country"),
    (_rx(r"(?:the )?source country"),
     "event.source_country"),
    (_rx(r"whether the login (?:worked|succeeded|was successful)"),
     "event.success"),
    (_rx(r"the login (?:worked|succeeded|was successful)"),
     "event.success"),
    (_rx(r"login worked"),
     "event.success"),
    (_rx(r"the login (?:was )?successful"),
     "event.success"),
    (_rx(r"login success\b"),
     "event.success"),
    (_rx(r"how the password was reset"),
     "event.method"),
    (_rx(r"(?:the )?reset method"),
     "event.method"),
    (_rx(r"password reset method"),
     "event.method"),
    (_rx(r"the account saved as a payee"),
     "event.beneficiary.account_id"),
    (_rx(r"the beneficiary account"),
     "event.beneficiary.account_id"),
    (_rx(r"the saved payee account"),
     "event.beneficiary.account_id"),
    (_rx(r"the saved payee bank"),
     "event.beneficiary.bank"),
    (_rx(r"beneficiary bank"),
     "event.beneficiary.bank"),
    (_rx(r"the saved payee name"),
     "event.beneficiary.name"),
    (_rx(r"beneficiary name"),
     "event.beneficiary.name"),
    (_rx(r"the event type"),
     "event.type"),
    (_rx(r"the type of (?:this )?event"),
     "event.type"),
    (_rx(r"this event is a\b"),
     "event.type"),
    (_rx(r"the analyst verdict"),
     "event.verdict"),
    (_rx(r"the verdict\b"),
     "event.verdict"),
    (_rx(r"the seq of the earlier event"),
     "event.ref_seq"),
    (_rx(r"the device used"),
     "event.device_id"),
    (_rx(r"the device\b"),
     "event.device_id"),
    (_rx(r"the amount\b"),
     "event.amount"),
    (_rx(r"this amount\b"),
     "event.amount"),
    (_rx(r"the account\b"),
     "event.account_id"),
    (_rx(r"the customer account\b"),
     "event.account_id"),
    (_rx(r"the customer\b"),
     "event.customer.id"),
]


def match_fact(text, pos):
    """Longest FACT_PATTERNS match at pos, or None -> (keyword, end)."""
    best = None
    for rx, kw in FACT_PATTERNS:
        m = rx.match(text, pos)
        if m:
            if best is None or m.end() > best[1]:
                best = (kw, m.end())
    return best


# ---------------------------------------------------------------------------
# Event-type list classification (for count/sum/max/distinct templates)
# ---------------------------------------------------------------------------

_OUT_TYPES = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}


def classify_types(span):
    """Set of event types named in a (lower-cased, normalised) span."""
    s = " " + span + " "
    types = set()
    if "outgoing payment" in s or "outgoing payments" in s:
        types |= _OUT_TYPES
    if "transfer" in s:
        types.add("TRANSFER")
    if "mfs cash out" in s or "cash out" in s or "cashout" in s:
        types.add("MFS_CASHOUT")
    if "card payment" in s:
        types.add("CARD_TXN")
    if "bill payment" in s:
        types.add("BILL_PAY")
    if "login" in s or "log in" in s:
        types.add("LOGIN")
    if "password reset" in s:
        types.add("PASSWORD_RESET")
    if "device change" in s:
        types.add("DEVICE_CHANGE")
    if "sim swap" in s:
        types.add("SIM_SWAP")
    if "beneficiary add" in s:
        types.add("BENEFICIARY_ADD")
    if "salary credit" in s:
        types.add("SALARY_CREDIT")
    if "remittance" in s:
        types.add("REMITTANCE_IN")
    if "analyst verdict" in s:
        types.add("ANALYST_VERDICT")
    return types


def key_from_span(span):
    """Key path named in a span, or None."""
    s = " " + span + " "
    if "same payee" in s or "to the same payee" in s or "payee account" in s:
        return "counterparty.account_id"
    if "same card" in s or "the same card" in s:
        return "card_id"
    if "same account" in s or "the same account" in s:
        return "account_id"
    if "same customer" in s or "the same customer" in s:
        return "customer.id"
    if "same device" in s or "the same device" in s:
        return "device_id"
    if "same agent" in s:
        return "agent_id"
    return None


_INCLUDE_WORDS = (
    "including this", "this one included", "counting this",
    "also counts", "this event also", "including the current",
    "current event also", "this event included", "include this",
    "with this one", "this one counts",
)


def includes_current(span):
    return any(w in span for w in _INCLUDE_WORDS)


# Feature keyword selection for count/sum/max/distinct templates.
# Returns a keyword string, or an "unknown" keyword (reads missing) when
# the window / combination is not defined by the table (SS1.6 item 5).

def _unknown_feature(base, window):
    return "f.%s_%dm" % (base, window)


def count_feature(types, key, window, inc):
    if types == _OUT_TYPES and key == "account_id":
        if window == 60:
            return "f.out_cnt_60m"
        if window in (10, 15, 20, 25, 30):
            return "f.out_count_%dm" % window
        return _unknown_feature("out_count", window)
    if types == {"CARD_TXN"} and key == "card_id":
        return {5: "f.card_cnt_5m", 10: "f.card_count_10m",
                15: "f.card_txn_15m", 30: "f.card_30m"}.get(
                    window, _unknown_feature("card_count", window))
    if types == {"BILL_PAY"} and key == "account_id":
        return "f.bills_20m" if window == 20 else _unknown_feature("bills", window)
    if types == {"MFS_CASHOUT"} and key == "account_id":
        return "f.cashouts_10m" if window == 10 else _unknown_feature("cashouts", window)
    if types == {"MFS_CASHOUT"} and key == "customer.id":
        return "f.cash_count_60m" if window == 60 else _unknown_feature("cash_count", window)
    if types == {"LOGIN"} and key == "customer.id":
        # failed-login counts are handled separately (filter success=false);
        # a plain login count is not in the table.
        return _unknown_feature("logins", window)
    if types == {"TRANSFER"} and key == "counterparty.account_id":
        return _unknown_feature("cp_count", window)
    return _unknown_feature("count", window)


def sum_feature(types, key, window, inc):
    if types == _OUT_TYPES and key == "account_id":
        if inc and window == 30:
            return "f.out_sum_30m_inc"
        if window in (15, 30, 60, 90):
            return "f.out_sum_%dm" % window
        return _unknown_feature("out_sum", window)
    if types == {"TRANSFER"} and key == "account_id":
        return _unknown_feature("tr_sum", window)
    return _unknown_feature("sum", window)


def max_feature(types, key, window, inc):
    if types == {"CARD_TXN"} and key == "card_id":
        if window == 120:
            return "f.card_max_120m"
        if window == 30:
            return "f.card_max_30m"
        return _unknown_feature("card_max", window)
    if types == {"MFS_CASHOUT"} and key == "account_id":
        return "f.cash_max_45m" if window == 45 else _unknown_feature("cash_max", window)
    if types == {"TRANSFER"} and key == "account_id":
        return "f.tr_max_60m" if window == 60 else _unknown_feature("tr_max", window)
    return _unknown_feature("max", window)


def distinct_feature(kind, types, key, window, inc):
    # kind: "agents" | "senders" | "devices" | "people"
    if kind == "agents" and types == {"MFS_CASHOUT"} and key == "account_id":
        return "f.agents_90m" if window == 90 else _unknown_feature("agents", window)
    if kind == "senders" and types == {"TRANSFER"} and key == "counterparty.account_id":
        if window == 30:
            return "f.cp_senders_30m"
        if window == 60:
            return "f.senders_to_cp_60m" if inc else "f.payers_60m"
        if window == 15:
            return "f.senders_15m"
        return _unknown_feature("senders", window)
    if kind == "devices" and types == {"LOGIN"} and key == "customer.id":
        return "f.devices_60m" if window == 60 else _unknown_feature("devices", window)
    if kind == "people" and types in ({"LOGIN", "TRANSFER"}, {"LOGIN"}, {"TRANSFER"}) and key == "device_id":
        return "f.dev_people_60m" if window == 60 else _unknown_feature("dev_people", window)
    return _unknown_feature("distinct", window)


# ---------------------------------------------------------------------------
# Condition parser
# ---------------------------------------------------------------------------

_FILLER_RES = [
    re.compile(p) for p in (
        r"that\b", r"also\b", r"in addition\b", r"furthermore\b",
        r"moreover\b", r"on top of both of those\b", r"on top of that\b",
        r"on top of this\b", r"together\b", r"at the same time\b",
        r"already\b", r"just\b", r"it is a\b", r"it a\b",
        r"this is a\b", r"their\b",
    )
]

_CONNECTOR_WORDS = ("and", "or")


class ConditionParser:
    def __init__(self, text, quoted_values):
        self.text = text
        self.values = quoted_values
        self.pos = 0
        self.n = len(text)

    # -- low-level helpers --------------------------------------------------
    def skip_ws(self):
        while self.pos < self.n and self.text[self.pos] in " \t\r\n":
            self.pos += 1

    def skip_fillers(self):
        while True:
            self.skip_ws()
            progressed = False
            for rx in _FILLER_RES:
                m = rx.match(self.text, self.pos)
                if m:
                    self.pos = m.end()
                    progressed = True
                    break
            if not progressed:
                break

    def skip_ws_fillers(self):
        self.skip_fillers()

    def at_end(self):
        self.skip_ws()
        return self.pos >= self.n

    def peek_word(self):
        self.skip_ws()
        m = re.match(r"[a-z]+", self.text[self.pos:])
        return m.group(0) if m else ""

    def consume_word(self, word):
        self.skip_ws()
        m = re.match(re.escape(word) + r"\b", self.text[self.pos:])
        if m:
            self.pos += m.end()
            return True
        return False

    def consume_char(self, ch):
        self.skip_ws()
        if self.pos < self.n and self.text[self.pos] == ch:
            self.pos += 1
            return True
        return False

    # -- entry point ---------------------------------------------------------
    def parse(self):
        self.skip_ws_fillers()
        if self.at_end():
            return None
        tree = self.parse_sequence()
        self.skip_ws()
        return tree

    # -- sequences / grouping -------------------------------------------------
    def parse_sequence(self, stop_at_paren=False):
        units = []
        connector = None  # "all" or "any"
        first = self.parse_unit(stop_at_paren=stop_at_paren)
        if first is None:
            return None
        units.append(first)
        while True:
            save = self.pos
            self.skip_ws()
            if self.pos >= self.n:
                break
            if stop_at_paren and self.text[self.pos] == ")":
                break
            sep = None
            if self.text[self.pos] in ";,":
                self.pos += 1
                self.skip_ws()
                w = self.peek_word()
                if w in _CONNECTOR_WORDS:
                    sep = w
                    self.consume_word(w)
                self.skip_ws_fillers()
            else:
                w = self.peek_word()
                if w in _CONNECTOR_WORDS:
                    sep = w
                    self.consume_word(w)
                    self.skip_ws_fillers()
                else:
                    break
            if self.pos >= self.n or (stop_at_paren and self.text[self.pos] == ")"):
                # trailing separator, e.g. "A and" -- ignore
                break
            # A separator followed by a closing paren / end is not a unit.
            nxt = self.parse_unit(stop_at_paren=stop_at_paren)
            if nxt is None:
                self.pos = save
                break
            new_conn = "any" if sep == "or" else "all"
            if connector is None:
                connector = new_conn
            elif connector != new_conn:
                # Mixed connectors at one level should not occur (SS1.7);
                # nest what we have so far under the old connector.
                units = [{connector: units}]
                connector = new_conn
            units.append(nxt)
        if len(units) == 1:
            return units[0]
        return {connector or "all": units}

    def parse_unit(self, stop_at_paren=False):
        self.skip_ws_fillers()
        if self.pos >= self.n:
            return None
        if stop_at_paren and self.text[self.pos] == ")":
            return None
        rest = self.text[self.pos:]

        # "it is not the case that ..."
        m = re.match(r"it is not the case that\b\s*", rest)
        if m:
            self.pos += m.end()
            inner = self.parse_sequence(stop_at_paren=stop_at_paren)
            if inner is None:
                return None
            return {"not": inner}

        # "not all of these: ..." / "not either ..."
        if re.match(r"not\b", rest):
            save = self.pos
            self.consume_word("not")
            self.skip_ws()
            inner = self.parse_group_opener(stop_at_paren=stop_at_paren)
            if inner is not None:
                return {"not": inner}
            self.pos = save

        # Parenthesised group
        if rest.startswith("("):
            self.pos += 1
            inner = self.parse_sequence(stop_at_paren=True)
            self.skip_ws()
            if self.pos < self.n and self.text[self.pos] == ")":
                self.pos += 1
            if inner is None:
                return None
            return inner

        # Group openers
        grp = self.parse_group_opener(stop_at_paren=stop_at_paren)
        if grp is not None:
            return grp

        # Leaf
        leaf = self.try_leaf()
        if leaf is not None:
            return leaf

        # Fallback: consume one segment and interpret it as an unknown leaf.
        seg = self.consume_segment(stop_at_paren=stop_at_paren)
        if seg:
            return self.unknown_leaf_from_segment(seg)
        return None

    def parse_group_opener(self, stop_at_paren=False):
        rest = self.text[self.pos:]
        m = re.match(r"all of an empty list\b", rest)
        if m:
            self.pos += m.end()
            return {"all": []}
        m = re.match(r"any (?:one )?of an empty list\b", rest)
        if m:
            self.pos += m.end()
            return {"any": []}
        m = re.match(r"all of (?:these|the following)(?: conditions)?\s*:\s*", rest)
        if m:
            self.pos += m.end()
            return {"all": self.parse_list_items(stop_at_paren)}
        m = re.match(r"any (?:one )?of (?:these|the following)(?: conditions)?\s*:\s*", rest)
        if m:
            self.pos += m.end()
            return {"any": self.parse_list_items(stop_at_paren)}
        m = re.match(r"both of (?:these|the following)\s*:\s*", rest)
        if m:
            self.pos += m.end()
            return {"all": self.parse_list_items(stop_at_paren)}
        m = re.match(r"either of (?:these|the following)\s*:\s*", rest)
        if m:
            self.pos += m.end()
            return {"any": self.parse_list_items(stop_at_paren)}
        m = re.match(r"(?:one|two|three|four|five|six|\d+) (?:things|conditions|requirements)(?: come together| are met| must hold| are true| must all be true| must all hold)?\s*:\s*", rest)
        if m:
            self.pos += m.end()
            return {"all": self.parse_list_items(stop_at_paren)}
        m = re.match(r"the following\s*:\s*", rest)
        if m:
            self.pos += m.end()
            return {"all": self.parse_list_items(stop_at_paren)}
        # both X and Y
        m = re.match(r"both\b\s*", rest)
        if m:
            self.pos += m.end()
            first = self.parse_unit(stop_at_paren=stop_at_paren)
            if first is None:
                return None
            self.skip_ws()
            if self.consume_word("and"):
                second = self.parse_unit(stop_at_paren=stop_at_paren)
                if second is None:
                    return first
                return {"all": [first, second]}
            return first
        # either X or Y
        m = re.match(r"either\b\s*", rest)
        if m:
            self.pos += m.end()
            first = self.parse_unit(stop_at_paren=stop_at_paren)
            if first is None:
                return None
            self.skip_ws()
            if self.consume_word("or"):
                second = self.parse_unit(stop_at_paren=stop_at_paren)
                if second is None:
                    return first
                return {"any": [first, second]}
            return first
        return None

    def parse_list_items(self, stop_at_paren=False):
        """Items of a colon-introduced list, to end of scope.

        Each item is a single unit; separators between items are
        commas/semicolons or and/or words.  A unit may itself be a
        group (either/or, not-group, parenthesised).
        """
        items = []
        while True:
            self.skip_ws_fillers()
            if self.pos >= self.n:
                break
            if stop_at_paren and self.text[self.pos] == ")":
                break
            unit = self.parse_unit(stop_at_paren=stop_at_paren)
            if unit is None:
                break
            items.append(unit)
            self.skip_ws()
            if self.pos >= self.n:
                break
            if stop_at_paren and self.text[self.pos] == ")":
                break
            if self.text[self.pos] in ";,":
                self.pos += 1
                self.skip_ws()
                w = self.peek_word()
                if w in _CONNECTOR_WORDS:
                    self.consume_word(w)
                continue
            w = self.peek_word()
            if w in _CONNECTOR_WORDS:
                self.consume_word(w)
                continue
            break
        return items

    def consume_segment(self, stop_at_paren=False):
        """Consume text up to a top-level connector / end / ')', tracking
        parentheses and quoted placeholders (placeholders contain no
        commas, so they need no special handling)."""
        start = self.pos
        depth = 0
        i = self.pos
        while i < self.n:
            ch = self.text[i]
            if ch == "(":
                depth += 1
            elif ch == ")":
                if depth == 0 and stop_at_paren:
                    break
                depth = max(0, depth - 1)
            elif depth == 0 and ch in ";,":
                break
            elif depth == 0 and ch == " ":
                # " and " / " or " at top level
                ahead = self.text[i:]
                if re.match(r"\s+(and|or)\s+[a-z]", ahead):
                    break
            i += 1
        seg = self.text[start:i].strip(" .,;")
        self.pos = i
        return seg

    # -- leaves ---------------------------------------------------------------
    def try_leaf(self):
        # 1. verb-phrase / interleaved templates
        leaf = self.try_specific_templates()
        if leaf is not None:
            return leaf
        # 2. generic count / sum / max / distinct templates
        leaf = self.try_aggregate_templates()
        if leaf is not None:
            return leaf
        # 3. fact-first generic
        leaf = self.try_fact_first()
        if leaf is not None:
            return leaf
        return None

    # -- value parsing --------------------------------------------------------
    def parse_value_at(self, pos, fact):
        """Parse one value starting at pos (skipping filler/space).

        Returns (value, endpos) or None.  `fact` is used to map plain
        enum words.  Quoted placeholders resolve to their exact text.
        """
        i = pos
        while i < self.n and self.text[i] in " \t":
            i += 1
        rest = self.text[i:]
        # quoted placeholder
        m = re.match(r"\x01q(\d+)\x01", rest)
        if m:
            return self.values[int(m.group(1))], i + m.end()
        # age bands said in plain words: "aged 60 or more", "18-25"
        if fact == "event.customer.age_band":
            m = re.match(r"(?:aged\s+)?(\d+)\s*-\s*(\d+)", rest)
            if m:
                return "%s-%s" % (m.group(1), m.group(2)), i + m.end()
            m = re.match(r"(?:aged\s+)?(\d+)\s+or\s+more\b", rest)
            if m:
                return m.group(1) + "+", i + m.end()
            m = re.match(r"(?:aged\s+)?(\d+)\+", rest)
            if m:
                return m.group(1) + "+", i + m.end()
        # "the number 1" / "the string <quoted>"
        m = re.match(r"the (?:number|string) ", rest)
        if m:
            j = i + m.end()
            ph = re.match(r"\x01q(\d+)\x01", self.text[j:])
            if ph:
                v = self.values[int(ph.group(1))]
                return (v if isinstance(v, str) else v), j + ph.end()
            num = re.match(r"-?\d+", self.text[j:])
            if num:
                try:
                    return int(num.group(0)), j + num.end()
                except ValueError:
                    pass
            word = re.match(r"[a-z][a-z ]*?(?=[,.;)]|\s+(?:and|or)\b|$)", self.text[j:])
            if word:
                return word.group(0).strip(), j + word.end()
            return None
        # number (incl. negative, big)
        m = re.match(r"-?\d+", rest)
        if m:
            # an age-band range like 18-25 is handled by enum mapping below;
            # here a bare leading number is an integer value, unless the
            # fact is an age band and a range follows.
            if fact == "event.customer.age_band":
                rm = re.match(r"(-?\d+)\s*-\s*(\d+)", rest)
                if rm:
                    return "%s-%s" % (rm.group(1), rm.group(2)), i + rm.end()
            try:
                return int(m.group(0)), i + m.end()
            except ValueError:
                pass
        # true / false / null
        m = re.match(r"(true|false|null)\b", rest)
        if m:
            w = m.group(1)
            return {"true": True, "false": False, "null": None}[w], i + m.end()
        # age band "60 or more"
        if fact == "event.customer.age_band":
            m = re.match(r"(\d+)\s+or\s+more\b", rest)
            if m:
                return m.group(1) + "+", i + m.end()
        # enum plain words (longest phrase first)
        if fact in _ENUM_DOMAINS:
            best = None
            for word in _ENUM_DOMAINS[fact]:
                if rest.startswith(word):
                    end = len(word)
                    # word boundary: next char must not be a letter
                    if end < len(rest) and rest[end].isalpha():
                        continue
                    if best is None or end > best[1]:
                        best = (_ENUM_DOMAINS[fact][word], end)
            if best is not None:
                return best[0], i + best[1]
        # bare word value (open-text / enum word for other facts)
        m = re.match(r"[A-Za-z][A-Za-z0-9_+./-]*", rest)
        if m:
            w = m.group(0)
            mapped = map_enum_value(fact, w)
            if mapped is not None:
                return mapped, i + m.end()
            if fact in ("event.biller_category", "event.merchant.category",
                        "event.merchant.country", "event.source_country"):
                return w.upper(), i + m.end()
            return w, i + m.end()
        return None

    def parse_value_or_ref(self, pos, fact):
        """Parse a literal value, or a reference to another fact
        ("less than the amount").  A fact reference is only taken when
        the fact phrase is followed by the end of the leaf."""
        i = pos
        while i < self.n and self.text[i] in " \t":
            i += 1
        m = match_fact(self.text, i)
        if m:
            kw, end = m
            tail = self.text[end:].lstrip()
            if tail == "" or tail[0] in ",;)" or \
                    tail.startswith("and ") or tail.startswith("or "):
                return {"$fact": kw}, end
        return self.parse_value_at(pos, fact)

    def parse_list_at(self, pos, fact):
        """Parse a value list starting at pos. Returns (values, endpos)."""
        i = pos
        while i < self.n and self.text[i] in " \t":
            i += 1
        rest = self.text[i:]
        if re.match(r"(?:an )?empty list\b", rest):
            m = re.match(r"(?:an )?empty list(?: of values)?", rest)
            return [], i + m.end()
        if rest.startswith(":"):
            i += 1
        values = []
        while True:
            while i < self.n and self.text[i] in " \t:,":
                i += 1
            if i >= self.n:
                break
            if self.text[i] in ".)":
                break
            # stop before a fresh fact phrase after a connector
            if values:
                ahead = self.text[i:]
                if match_fact(ahead, 0) is not None and i > pos:
                    # only break if we just passed a connector; the
                    # caller (list loop) handles connectors explicitly.
                    pass
            parsed = self.parse_value_at(i, fact)
            if parsed is None:
                break
            v, i = parsed
            values.append(v)
            # separator?
            save = i
            while i < self.n and self.text[i] in " \t":
                i += 1
            if i < self.n and self.text[i] == ",":
                i += 1
                while i < self.n and self.text[i] in " \t":
                    i += 1
                w = re.match(r"(and|or)\b", self.text[i:])
                if w:
                    # look ahead: if what follows is a fact phrase,
                    # the list is over (", and <fact> ...")
                    after = i + w.end()
                    if match_fact(self.text, after) is not None or after >= self.n:
                        # Peek: is the next thing a value or a fact?
                        # If the next token parses as a value AND the
                        # text after it is a connector/end, keep going;
                        # simplest robust rule: if the remainder starts
                        # with a known fact phrase, end the list.
                        nxt = self.text[after:].lstrip()
                        if match_fact(nxt, 0) is not None:
                            i = save
                            break
                    i = after
                continue
            if i < self.n:
                w = re.match(r"(and|or)\b", self.text[i:])
                if w:
                    after = i + w.end()
                    nxt = self.text[after:].lstrip()
                    if match_fact(nxt, 0) is not None:
                        break
                    i = after
                    continue
            break
        return values, i

    def parse_comparison_at(self, pos, fact):
        """Parse an operator + value starting at pos.

        Returns (op, value, endpos) or None.  Handles SS1.7 boundary
        wording, neq forms, lists, contains_any and is_missing, with
        optional units ("Taka", "minutes", "days", "ago") between the
        number and its boundary words.
        """
        i = pos
        while i < self.n and self.text[i] in " \t":
            i += 1
        # Filler after a window phrase: "... before this one/event is ..."
        m = re.match(r"(?:this one|this event)\b\s*", self.text[i:])
        if m:
            i += m.end()
        rest = self.text[i:]

        def skip_unit_ago(j):
            while True:
                while j < self.n and self.text[j] in " \t":
                    j += 1
                m = re.match(r"(?:taka|minutes?|days?|ago|times?|occasions?)\b",
                             self.text[j:])
                if not m:
                    break
                j += m.end()
            return j

        # is_missing
        m = re.match(r"(?:is\s+)?missing(?:\s+or\s+null)?\b", rest)
        if m:
            return "is_missing", None, i + m.end()
        m = re.match(r"(?:is\s+)?missing or null\b", rest)
        if m:
            return "is_missing", None, i + m.end()
        # contains_any
        m = re.match(r"(?:contains|contain)\s+any\s+of\s*(?:these\s*)?(?:,?\s+ignoring\s+case)?\s*:?\s*", rest)
        if m:
            vals, end = self.parse_list_at(i + m.end(), fact)
            return "contains_any", vals, end
        m = re.match(r"does\s+not\s+contain\s+any\s+of\s*(?:these\s*)?(?:,?\s+ignoring\s+case)?\s*:?\s*", rest)
        if m:
            # Negated contains_any is expressed by the parser as a
            # not() wrapper; here we return a marker the caller turns
            # into {"not": contains_any}.  We encode it as op
            # "not_contains_any" and translate in try_fact_first.
            vals, end = self.parse_list_at(i + m.end(), fact)
            return "not_contains_any", vals, end
        # in / not_in.  The list opener may carry a colon directly
        # ("is one of: ...") or the word "these", with or without one.
        m = re.match(r"(?:is\s+)?one\s+of\s*(?:these\s*)?:?\s*", rest)
        if m:
            vals, end = self.parse_list_at(i + m.end(), fact)
            return "in", vals, end
        m = re.match(r"(?:is\s+)?none\s+of\s*(?:these\s*)?:?\s*", rest)
        if m:
            vals, end = self.parse_list_at(i + m.end(), fact)
            return "not_in", vals, end
        m = re.match(r"(?:is\s+)?one\s+of\s+an\s+empty\s+list\b", rest)
        if m:
            return "in", [], i + m.end()
        m = re.match(r"(?:is\s+)?none\s+of\s+an\s+empty\s+list\b", rest)
        if m:
            return "not_in", [], i + m.end()
        # neq forms
        m = re.match(r"(?:is\s+)?not\s+equal\s+to\s+", rest)
        if m:
            parsed = self.parse_value_or_ref(i + m.end(), fact)
            if parsed:
                return "neq", parsed[0], parsed[1]
            return None
        m = re.match(r"(?:is\s+)?something\s+other\s+than\s+", rest)
        if m:
            parsed = self.parse_value_or_ref(i + m.end(), fact)
            if parsed:
                return "neq", parsed[0], parsed[1]
            return None
        m = re.match(r"(?:is\s+)?not\s+", rest)
        if m:
            # "is not <value>" (neq), but not "is not the case that"
            if not rest[m.end():].startswith("the case"):
                parsed = self.parse_value_or_ref(i + m.end(), fact)
                if parsed:
                    return "neq", parsed[0], parsed[1]
        # Leading copula: "was 60 minutes ago", "is 60 or more".
        m = re.match(r"(?:is|was|were)\s+", rest)
        if m:
            i += m.end()
            rest = self.text[i:]
        # boundary-before-number: more/less/at least/no more than
        m = re.match(r"(?:is\s+)?(?:more|greater)\s+than\s+", rest)
        if m:
            parsed = self.parse_value_or_ref(i + m.end(), fact)
            if parsed:
                return "gt", parsed[0], skip_unit_ago(parsed[1])
        m = re.match(r"(?:is\s+)?less\s+than\s+", rest)
        if m:
            parsed = self.parse_value_or_ref(i + m.end(), fact)
            if parsed:
                return "lt", parsed[0], skip_unit_ago(parsed[1])
        m = re.match(r"(?:is\s+)?at\s+least\s+", rest)
        if m:
            parsed = self.parse_value_or_ref(i + m.end(), fact)
            if parsed:
                return "gte", parsed[0], skip_unit_ago(parsed[1])
        m = re.match(r"(?:is\s+)?no\s+more\s+than\s+", rest)
        if m:
            parsed = self.parse_value_or_ref(i + m.end(), fact)
            if parsed:
                return "lte", parsed[0], skip_unit_ago(parsed[1])
        # "is null" -> is_missing (SS1.7: nullness is said as missing/null)
        m = re.match(r"(?:is\s+)?null\b", rest)
        if m:
            return "is_missing", None, i + m.end()
        # eq forms: is / equals / is equal to / bare value
        for pat in (r"(?:is\s+)?equals?\s+", r"(?:is\s+)?equal\s+to\s+",
                    r"(?:is\s+)?exactly\s+", r"is\s+"):
            m = re.match(pat, rest)
            if m:
                j = i + m.end()
                # number with trailing boundary words
                num = re.match(r"-?\d+", self.text[j:])
                if num:
                    k = skip_unit_ago(j + num.end())
                    tail = self.text[k:]
                    if re.match(r"or\s+more\b", tail):
                        return "gte", int(num.group(0)), k + re.match(r"or\s+more\b", tail).end()
                    if re.match(r"or\s+less\b", tail):
                        return "lte", int(num.group(0)), k + re.match(r"or\s+less\b", tail).end()
                parsed = self.parse_value_or_ref(j, fact)
                if parsed:
                    return "eq", parsed[0], parsed[1]
                return None
        # bare: "<number> or more/less" / "<value>" with no verb
        num = re.match(r"-?\d+", rest)
        if num:
            k = skip_unit_ago(i + num.end())
            tail = self.text[k:]
            if re.match(r"or\s+more\b", tail):
                return "gte", int(num.group(0)), k + re.match(r"or\s+more\b", tail).end()
            if re.match(r"or\s+less\b", tail):
                return "lte", int(num.group(0)), k + re.match(r"or\s+less\b", tail).end()
            parsed = self.parse_value_or_ref(i, fact)
            if parsed:
                return "eq", parsed[0], parsed[1]
        parsed = self.parse_value_or_ref(i, fact)
        if parsed:
            return "eq", parsed[0], parsed[1]
        return None

    # -- specific (verb-phrase / interleaved) templates -----------------------
    def try_specific_templates(self):
        rest = self.text[self.pos:]
        # --- "sent by/via/over RTGS" (rail said as a plain word) ------------
        m = re.match(
            r"(?:(?:the\s+|this\s+)?(?:transfer|payment)\s+)?(?:it\s+)?(?:is\s+|was\s+|has\s+been\s+)?sent\s+(?:by|via|over|through)\s+(npsb|beftn|rtgs|internal)\b",
            rest)
        if m:
            self.pos += m.end()
            return {"fact": "event.rail", "op": "eq",
                    "value": _RAILS[m.group(1)]}
        # --- new / confirmed payee, incl. "transfer to ..." lead-ins -----
        # counterparty.is_new / counterparty.confirmed_fraud said as
        # "a transfer to a (new) payee ...", "the customer has never
        # paid this payee before", "the payee has never been paid
        # before", and their negations ("has paid before", "is not
        # new").  A bare phrase means eq true (new) / eq false (not
        # new); an explicit comparison ("equals false") wins for the
        # positive forms.
        _PAYEE_NEW_PATS = [
            (r"(?:it is |this is |whether )?(?:a )?transfer to a new payee\b", True),
            (r"(?:it is |this is |whether )?(?:a )?transfer to a payee (?:they|this customer|the customer) ha(?:s|ve) never paid before\b", True),
            (r"(?:it is |this is |whether )?(?:a )?transfer to a payee (?:they|this customer|the customer) ha(?:s|ve) paid before\b", False),
            (r"(?:it is |this is |whether )?(?:a )?transfer to a payee (?:who|that|whom) (?:has|have) never been paid before\b", True),
            (r"(?:it is |this is |whether )?(?:a )?transfer to a payee (?:who|that|whom) (?:has|have) been paid before\b", False),
            (r"(?:the )?payee is not new\b", False),
            (r"(?:the )?payee is not a new payee\b", False),
            (r"(?:the )?customer (?:has|have) never paid (?:this |the )?payee before\b", True),
            (r"(?:the )?customer (?:has|have) paid (?:this |the )?payee before\b", False),
            (r"(?:the )?payee (?:has|have) never been paid before\b", True),
            (r"(?:the )?payee (?:has|have) been paid before\b", False),
            (r"(?:it is |this is )?(?:the )?first time (?:the customer )?(?:has|have|had)? ?(?:ever )?paid (?:this |the )?payee\b", True),
        ]
        for _pat, _val in _PAYEE_NEW_PATS:
            _m = re.match(_pat, rest)
            if _m:
                _j = self.pos + _m.end()
                _cmp = self.parse_comparison_at(_j, "counterparty.is_new")
                if _cmp is not None and _val is True:
                    self.pos = _cmp[2]
                    return {"fact": "counterparty.is_new",
                            "op": _cmp[0], "value": _cmp[1]}
                self.pos = _j
                return {"fact": "counterparty.is_new", "op": "eq",
                        "value": _val}
        _PAYEE_FRAUD_PATS = [
            r"(?:it is |this is |whether )?(?:a )?transfer to a confirmed fraudster\b",
            r"(?:it is |this is |whether )?(?:a )?transfer to a payee (?:the analysts? have |who|that)? ?confirmed (?:as )?a fraudster\b",
        ]
        for _pat in _PAYEE_FRAUD_PATS:
            _m = re.match(_pat, rest)
            if _m:
                _j = self.pos + _m.end()
                _cmp = self.parse_comparison_at(
                    _j, "counterparty.confirmed_fraud")
                if _cmp is not None:
                    self.pos = _cmp[2]
                    return {"fact": "counterparty.confirmed_fraud",
                            "op": _cmp[0], "value": _cmp[1]}
                self.pos = _j
                return {"fact": "counterparty.confirmed_fraud", "op": "eq",
                        "value": True}
        # --- minutes-since: "<event> ... <comparison> ... ago" ---------------
        ago_spans = [
            (r"(?:the )?(?:customer )?(?:latest )?sim (?:was |is |has been )?swapped\b",
             "f.mins_since_sim_swap"),
            (r"(?:the )?(?:customer )?(?:latest )?sim swap\b",
             "f.mins_since_sim_swap"),
            (r"(?:the )?(?:customer )?(?:latest )?device change\b",
             "f.mins_since_device_change"),
            (r"(?:the )?(?:customer )?device was changed\b",
             "f.mins_since_device_change"),
            (r"(?:the )?(?:customer )?device changed\b",
             "f.mins_since_device_change"),
            (r"(?:the )?(?:customer )?(?:latest )?password reset\b",
             "f.mins_since_reset"),
            (r"(?:the )?(?:customer )?(?:latest )?password was reset\b",
             "f.mins_since_reset"),
            (r"(?:the )?(?:customer )?(?:latest )?failed login\b",
             "f.mins_since_fail"),
            (r"(?:the )?(?:customer )?(?:latest )?successful login\b",
             "f.mins_since_login"),
            (r"(?:the )?(?:latest )?outgoing payment\b",
             "f.mins_since_out"),
        ]
        for pat, kw in ago_spans:
            m = re.match(pat, rest)
            if m:
                j = self.pos + m.end()
                # optional scaffolding: "was/happened", "it has been ..."
                j2 = j
                while True:
                    mm = re.match(r"\s*(?:was|happened|occurred)\b", self.text[j2:])
                    if mm:
                        j2 += mm.end()
                    else:
                        break
                cmp_ = self.parse_comparison_at(j2, kw)
                if cmp_ is not None:
                    op, val, end = cmp_
                    self.pos = end
                    return {"fact": kw, "op": op, "value": val}
        # "<N> minutes or more/less have passed since <event>"
        m = re.match(
            r"(?:(more than|less than|at least|no more than)\s+)?"
            r"(\d+)\s*minutes?\s*(or more|or less)?\s+have\s+passed\s+since\s+"
            r"(?:the )?(?:latest )?(sim swap|device change|password reset|failed login|successful login|outgoing payment)\b",
            rest)
        if m:
            prefix, num, bound, evname = m.groups()
            if prefix == "more than":
                op = "gt"
            elif prefix == "less than":
                op = "lt"
            elif prefix == "at least":
                op = "gte"
            elif prefix == "no more than":
                op = "lte"
            elif bound == "or more":
                op = "gte"
            elif bound == "or less":
                op = "lte"
            else:
                op = "eq"
            kw = {
                "sim swap": "f.mins_since_sim_swap",
                "device change": "f.mins_since_device_change",
                "password reset": "f.mins_since_reset",
                "failed login": "f.mins_since_fail",
                "successful login": "f.mins_since_login",
                "outgoing payment": "f.mins_since_out",
            }[evname]
            self.pos += m.end()
            return {"fact": kw, "op": op, "value": int(num)}
        # "it has been N minutes or more since <event>"
        m = re.match(r"it has been\s+", rest)
        if m:
            j = self.pos + m.end()
            cmp_ = self.parse_comparison_at(j, "f.mins_since_sim_swap")
            if cmp_ is not None:
                op, val, end = cmp_
                tail = self.text[end:]
                mt = re.match(r"\s*since\s+(?:the\s+)?(?:latest\s+)?(sim swap|device change|password reset|failed login|successful login|outgoing payment)\b", tail)
                if mt:
                    kw = {
                        "sim swap": "f.mins_since_sim_swap",
                        "device change": "f.mins_since_device_change",
                        "password reset": "f.mins_since_reset",
                        "failed login": "f.mins_since_fail",
                        "successful login": "f.mins_since_login",
                        "outgoing payment": "f.mins_since_out",
                    }[mt.group(1)]
                    self.pos = end + mt.end()
                    return {"fact": kw, "op": op, "value": val}
        # "<N> minutes have passed since <event>"
        m = re.match(r"(?:the\s+)?(?:number\s+of\s+)?minutes?\s+", rest)
        if m:
            pass  # handled by fact-first minutes-since patterns
        # --- failed logins: "failed to log in N or more times in W min" -----
        m = re.match(
            r"(?:the\s+)?(?:customer\s+)?(?:has\s+|have\s+|had\s+)?failed\s+to\s+log\s+in\b",
            rest)
        if m:
            j = self.pos + m.end()
            cmp_ = self.parse_comparison_at(j, "f.failed_logins_45m")
            if cmp_ is not None:
                op, val, end = cmp_
                tail = self.text[end:]
                wm = re.match(
                    r"\s*(?:times?|occasions?)?\s*(?:in\s+the\s+)?(\d+)\s*minutes?\s+before(?:\s+this(?:\s+one| event)?)?",
                    tail)
                if wm:
                    w = int(wm.group(1))
                    kw = "f.failed_25m" if w == 25 else (
                        "f.failed_logins_%dm" % w if w in (20, 30, 45, 60)
                        else _unknown_feature("failed_logins", w))
                    self.pos = end + wm.end()
                    return {"fact": kw, "op": op, "value": val}
                self.pos = end
                return {"fact": "f.failed_logins_unknown", "op": op, "value": val}
        # "N or more failed logins in the W minutes before" (fact-first form
        # where the window phrase comes between the noun and the
        # comparison, or after it) and "failed logins ... is N or more".
        m = re.match(r"(?:the\s+)?(?:number\s+of\s+)?failed\s+logins?\b", rest)
        if m:
            j = self.pos + m.end()
            seg_end = self._segment_end2(j)
            seg = self.text[j:seg_end]
            wm = re.search(r"(\d+)\s*minutes?\s+before", seg)
            key = key_from_span(seg) or "customer.id"
            if wm:
                w = int(wm.group(1))
                if key == "device_id":
                    kw = "f.dev_fail_30m" if w == 30 else _unknown_feature("dev_fail", w)
                else:
                    kw = "f.failed_25m" if w == 25 else (
                        "f.failed_logins_%dm" % w if w in (20, 30, 45, 60)
                        else _unknown_feature("failed_logins", w))
                # comparison: before the window phrase, or after it
                before = seg[:wm.start()]
                cmp_before = None
                if re.match(r"\s*(is|equals?|more than|less than|at least|no more than|-?\d|true|false|null)\b",
                            before):
                    cmp_before = self.parse_comparison_at(j, kw)
                if cmp_before is not None:
                    end = cmp_before[2]
                    wm_tail = re.match(
                        r"\s*(?:times?|occasions?)?\s*(?:in\s+the\s+)?\d+\s*minutes?\s+before(?:\s+this(?:\s+one| event)?)?",
                        self.text[end:])
                    if wm_tail:
                        end += wm_tail.end()
                    self.pos = end
                    return {"fact": kw, "op": cmp_before[0], "value": cmp_before[1]}
                cmp_after = self.parse_comparison_at(
                    self._skip_include_tail(j + wm.end()), kw)
                if cmp_after is not None:
                    self.pos = cmp_after[2]
                    return {"fact": kw, "op": cmp_after[0], "value": cmp_after[1]}
                return None
            cmp_ = self.parse_comparison_at(j, "f.failed_logins_45m")
            if cmp_ is not None:
                op, val, end = cmp_
                tail = self.text[end:]
                wm2 = re.match(
                    r"\s*(?:times?|occasions?)?\s*(?:in\s+the\s+)?(\d+)\s*minutes?\s+before(?:\s+this(?:\s+one| event)?)?",
                    tail)
                if wm2:
                    w = int(wm2.group(1))
                    kw = "f.failed_25m" if w == 25 else (
                        "f.failed_logins_%dm" % w if w in (20, 30, 45, 60)
                        else _unknown_feature("failed_logins", w))
                    self.pos = end + wm2.end()
                    return {"fact": kw, "op": op, "value": val}
                self.pos = end
                return {"fact": "f.failed_logins_unknown", "op": op, "value": val}
        # --- "the customer has failed to log in" handled above; also -------
        # "their SIM was swapped 60 minutes ago or less" (possessive) -------
        # (covered by ago_spans after normalisation: "their" is a leading
        # filler word the caller strips; also try with leading "their")
        # --- beneficiary-add minutes ----------------------------------------
        m = re.match(
            r"(?:the\s+)?(?:full\s+)?minutes?\s+(?:that\s+had\s+)?passed\s+since\s+(?:this\s+)?customer\s+last\s+added\s+(?:this\s+)?payee\s+as\s+a\s+beneficiary\b",
            rest)
        if m:
            j = self.pos + m.end()
            # comparison may precede ("60 minutes ... since") -- here the
            # phrase is the fact; comparison follows in text order only
            # in forms like "... since ... is 30 or less".  Try it.
            cmp_ = self.parse_comparison_at(j, "counterparty.mins_since_beneficiary_add")
            if cmp_ is not None:
                self.pos = cmp_[2]
                return {"fact": "counterparty.mins_since_beneficiary_add",
                        "op": cmp_[0], "value": cmp_[1]}
        m = re.match(
            r"minutes?\s+since\s+(?:this\s+)?customer\s+last\s+added\s+(?:this\s+)?payee\s+as\s+a\s+beneficiary\b",
            rest)
        if m:
            j = self.pos + m.end()
            cmp_ = self.parse_comparison_at(j, "counterparty.mins_since_beneficiary_add")
            if cmp_ is not None:
                self.pos = cmp_[2]
                return {"fact": "counterparty.mins_since_beneficiary_add",
                        "op": cmp_[0], "value": cmp_[1]}
        # "the payee was added as a beneficiary N minutes ago or less"
        m = re.match(
            r"(?:the\s+)?payee\s+was\s+added\s+as\s+a\s+beneficiary\b", rest)
        if m:
            j = self.pos + m.end()
            cmp_ = self.parse_comparison_at(j, "counterparty.mins_since_beneficiary_add")
            if cmp_ is not None:
                self.pos = cmp_[2]
                return {"fact": "counterparty.mins_since_beneficiary_add",
                        "op": cmp_[0], "value": cmp_[1]}
        return None

    # -- aggregate templates ----------------------------------------------------
    def _window_tail(self, pos):
        """Match 'in the W minutes before this (one|event)' at pos."""
        m = re.match(
            r"\s*(?:in\s+the\s+)?(\d+)\s*minutes?\s+before(?:\s+this(?:\s+one| event)?)?",
            self.text[pos:])
        if m:
            return int(m.group(1)), pos + m.end()
        return None

    def try_aggregate_templates(self):
        rest = self.text[self.pos:]

        # Form A (fact-first): "the number/count/sum/largest ... of <types>
        # ... in the W minutes before ..." then a comparison.
        m = re.match(
            r"(?:the\s+)?(number|count|total|sum|largest|maximum|biggest)\s+"
            r"(?:of\s+)?(?:the\s+)?(?:different\s+)?",
            rest)
        if m:
            kind_word = m.group(1)
            j = self.pos + m.end()
            # For distinct counts, the counted noun follows:
            # "number of different agents among ..." / "number of
            # different senders ..." / "number of different devices ..."
            seg_end = self._segment_end2(j)
            seg = self.text[j:seg_end]
            wm = re.search(r"(\d+)\s*minutes?\s+before", seg)
            if wm:
                window = int(wm.group(1))
                head = seg[:wm.start()]
                inc = includes_current(seg)
                types = classify_types(head)
                key = key_from_span(head) or key_from_span(seg)
                early = self.text[self.pos:self.pos + 80]
                # distinct kinds: the counted noun comes first in the
                # span ("different devices ...", "different customers
                # ..."), the key phrase ("same customer/device") later.
                if "different" in head or "different" in early:
                    counted = head.strip().split()
                    counted0 = counted[0] if counted else ""
                    if counted0.startswith("agent"):
                        kw = distinct_feature("agents", {"MFS_CASHOUT"}, key or "account_id", window, inc)
                        leaf_fact = kw
                    elif counted0.startswith("sender") or counted0.startswith("payer"):
                        kw = distinct_feature("senders", {"TRANSFER"}, key or "counterparty.account_id", window, inc)
                        leaf_fact = kw
                    elif counted0.startswith("customer") or counted0.startswith("people") or counted0.startswith("person"):
                        kw = distinct_feature("people", types or {"LOGIN", "TRANSFER"}, key or "device_id", window, inc)
                        leaf_fact = kw
                    elif counted0.startswith("device"):
                        kw = distinct_feature("devices", {"LOGIN"}, key or "customer.id", window, inc)
                        leaf_fact = kw
                    elif "agent" in head:
                        kw = distinct_feature("agents", {"MFS_CASHOUT"}, key or "account_id", window, inc)
                        leaf_fact = kw
                    elif "sender" in head or "payer" in head:
                        kw = distinct_feature("senders", {"TRANSFER"}, key or "counterparty.account_id", window, inc)
                        leaf_fact = kw
                    elif "customer" in head or "people" in head or "person" in head:
                        kw = distinct_feature("people", types or {"LOGIN", "TRANSFER"}, key or "device_id", window, inc)
                        leaf_fact = kw
                    elif "device" in head:
                        kw = distinct_feature("devices", {"LOGIN"}, key or "customer.id", window, inc)
                        leaf_fact = kw
                    else:
                        leaf_fact = _unknown_feature("distinct", window)
                elif kind_word in ("largest", "maximum", "biggest") or \
                        "largest" in head or "maximum" in head or "biggest" in head:
                    leaf_fact = max_feature(types, key or "account_id", window, inc)
                elif ("10000" in head and (key or "account_id") == "device_id") or \
                        "big" in head or "at least 10000" in seg or "small" in head:
                    # filtered counts: big device payments / small cards
                    if "small" in head:
                        leaf_fact = "f.small_card_10m" if window == 10 else _unknown_feature("small_card", window)
                    else:
                        leaf_fact = "f.dev_big_60m" if window == 60 else _unknown_feature("dev_big", window)
                elif ("never paid" in head or "new payee" in head or
                        "never been paid" in head) and types == {"TRANSFER"}:
                    leaf_fact = ("f.out_new_sum_90m" if window == 90
                                 else _unknown_feature("out_new_sum", window))
                elif types == {"TRANSFER", "LOGIN"} and (key or "account_id") == "customer.id":
                    leaf_fact = ("f.cust_amt_60m" if window == 60
                                 else _unknown_feature("cust_amt", window))
                elif kind_word in ("total", "sum") or "amount" in head:
                    leaf_fact = sum_feature(types, key or "account_id", window, inc)
                elif "amount" in head and kind_word in ("number", "count"):
                    leaf_fact = sum_feature(types, key or "account_id", window, inc)
                else:
                    # plain count; failed-login filter?
                    if "failed" in head or "fail" in head:
                        if types == {"LOGIN"} or not types:
                            kw = ("f.failed_25m" if window == 25 else
                                  ("f.failed_logins_%dm" % window if window in (20, 30, 45, 60)
                                   else _unknown_feature("failed_logins", window)))
                            leaf_fact = kw
                        else:
                            leaf_fact = _unknown_feature("count", window)
                    elif "small" in head:
                        leaf_fact = "f.small_card_10m" if window == 10 else _unknown_feature("small_card", window)
                    elif "big" in head or ("10000" in head and (key or "account_id") == "device_id") or "at least 10000" in seg:
                        leaf_fact = "f.dev_big_60m" if window == 60 else _unknown_feature("dev_big", window)
                    else:
                        leaf_fact = count_feature(types, key or "account_id", window, inc)
                # comparison follows the window phrase
                wpos = self._skip_include_tail(j + wm.end())
                # skip trailing "before this one" leftovers already in wm;
                # also allow "whose amount is at most 100" filters placed
                # after the window phrase -- handled by small/big above
                # only when the filter is inside head; here just parse cmp.
                cmp_ = self.parse_comparison_at(wpos, leaf_fact)
                if cmp_ is not None:
                    self.pos = cmp_[2]
                    return {"fact": leaf_fact, "op": cmp_[0], "value": cmp_[1]}
                # comparison may be expressed as "is N or more" before the
                # window phrase?  e.g. "the number of X is 2 or more in
                # the W minutes" -- only retry when the text at j really
                # starts with a comparison token, never with a noun.
                if re.match(r"(is|equals?|more than|less than|at least|no more than|-?\d|true|false|null)\b",
                            self.text[j:]):
                    cmp2 = self.parse_comparison_at(j, leaf_fact)
                    if cmp2 is not None:
                        self.pos = cmp2[2]
                        return {"fact": leaf_fact, "op": cmp2[0], "value": cmp2[1]}
                return None
            return None

        # Form B (verb-first): "<subject> (has|already) <verb> <comparison>
        # <types> ... in the W minutes before ..."
        m = re.match(
            r"(?:the\s+)?(?:this\s+)?(?:customer|account|card|device)?\s*"
            r"(?:has\s+|have\s+|had\s+)?(?:already\s+)?"
            r"(?:sent|made|performed|completed|done|received|used)\s+",
            rest)
        if m:
            j = self.pos + m.end()
            # subject key inference
            subj = rest[:m.start() + len(m.group(0))]
            cmp_ = self.parse_comparison_at(j, "f.out_count_10m")
            if cmp_ is not None:
                op, val, end = cmp_
                seg_end = self._segment_end2(end)
                seg = self.text[end:seg_end]
                wm = re.search(r"(\d+)\s*minutes?\s+before", seg)
                if wm:
                    window = int(wm.group(1))
                    head = seg[:wm.start()]
                    inc = includes_current(seg)
                    types = classify_types(head)
                    key = key_from_span(head) or key_from_span(subj)
                    if not key:
                        if "account" in subj:
                            key = "account_id"
                        elif "customer" in subj:
                            key = "customer.id"
                        elif "card" in subj:
                            key = "card_id"
                        elif "device" in subj:
                            key = "device_id"
                    if "amount" in head or "taka" in head:
                        leaf_fact = sum_feature(types, key or "account_id", window, inc)
                    elif "failed" in head:
                        leaf_fact = ("f.failed_25m" if window == 25 else
                                     ("f.failed_logins_%dm" % window if window in (20, 30, 45, 60)
                                      else _unknown_feature("failed_logins", window)))
                    else:
                        leaf_fact = count_feature(types, key or "account_id", window, inc)
                    self.pos = self._skip_include_tail(end + wm.end())
                    return {"fact": leaf_fact, "op": op, "value": val}
                # no window: unknown
                self.pos = end
                return {"fact": "f.count_unknown", "op": op, "value": val}
        return None

    def _skip_include_tail(self, pos):
        """Skip ', including this one' / 'this event' filler that can
        sit between a window phrase and the comparison."""
        m = re.match(
            r"\s*(?:this event|this one)?\s*,?\s*"
            r"(?:including (?:this (?:one|payment|transfer|event)|the current event)|"
            r"counting this (?:one|event|payment)|also counts)?\s*,?\s*",
            self.text[pos:])
        if m and m.end() > 0:
            return pos + m.end()
        return pos

    def _segment_end(self, pos):
        """End index of the current top-level segment (connector-aware)."""
        depth = 0
        i = pos
        while i < self.n:
            ch = self.text[i]
            if ch == "(":
                depth += 1
            elif ch == ")":
                if depth == 0:
                    return i
                depth -= 1
            elif depth == 0 and ch in ";,":
                return i
            elif depth == 0 and ch == " ":
                ahead = self.text[i:]
                if re.match(r"\s+(and|or)\s+[a-z]", ahead):
                    return i
            i += 1
        return self.n

    def _segment_end2(self, pos):
        """Segment end for aggregate leaves: commas inside a type list
        (with or without parentheses) do NOT end the segment; only a
        separator followed by a fresh fact/group start does."""
        depth = 0
        i = pos
        while i < self.n:
            ch = self.text[i]
            if ch == "(":
                depth += 1
            elif ch == ")":
                if depth == 0:
                    return i
                depth -= 1
            elif depth == 0 and ch == ";":
                return i
            elif depth == 0 and ch == ",":
                ahead = self.text[i + 1:]
                m = re.match(r"\s*(and|or)\s+", ahead)
                if m:
                    after = ahead[m.end():]
                    if match_fact(after, 0) is not None or \
                            re.match(r"(it is not the case|all of|any one of|both|either)\b", after):
                        return i
            elif depth == 0 and ch == " ":
                ahead = self.text[i:]
                m = re.match(r"\s+(and|or)\s+", ahead)
                if m:
                    after = ahead[m.end():]
                    if match_fact(after, 0) is not None or \
                            re.match(r"(it is not the case|all of|any one of|both|either)\b", after):
                        return i
            i += 1
        return self.n

    # -- fact-first generic -----------------------------------------------------
    def try_fact_first(self):
        self.skip_ws_fillers()
        rest = self.text[self.pos:]
        # leading "whether"
        if rest.startswith("whether "):
            self.pos += len("whether ")
            rest = self.text[self.pos:]
        matched = match_fact(self.text, self.pos)
        if matched is None:
            return None
        kw, end = matched
        # Guard: a short generic fact phrase ("the customer", "the
        # amount", ...) that is immediately followed by more noun
        # words is the prefix of a longer, unknown fact phrase
        # ("the customer's risk score ..."), not the fact itself.
        # Comparison starters, "of ...", punctuation and values are
        # legitimate continuations.
        _SHORT = {"event.customer.id", "event.account_id", "event.amount",
                  "event.card_id", "event.merchant.id", "event.device_id",
                  "event.agent_id"}
        if kw in _SHORT:
            peek = self.text[end:].lstrip()
            if peek:
                w0 = re.match(r"[a-z]+", peek)
                if w0 and w0.group(0) not in (
                        "is", "was", "were", "equals", "equal", "more",
                        "less", "at", "no", "not", "contains", "one",
                        "none", "missing", "null", "true", "false",
                        "and", "or", "of"):
                    return None
        # boolean fact used bare ("the payee is new" is a template; but
        # "geo is home" style facts may appear bare before a connector)
        cmp_ = self.parse_comparison_at(end, kw)
        if cmp_ is None:
            # bare boolean fact -> eq true
            nxt = self.text[end:].lstrip()
            if nxt == "" or nxt.startswith(",") or nxt.startswith(";") or \
                    nxt.startswith("and ") or nxt.startswith("or ") or nxt.startswith(")"):
                if kw in ("counterparty.is_new", "counterparty.confirmed_fraud",
                          "txn.geo_is_home", "event.success"):
                    self.pos = end
                    return {"fact": kw, "op": "eq", "value": True}
            return None
        op, val, endpos = cmp_
        if op == "not_contains_any":
            self.pos = endpos
            return {"not": {"fact": kw, "op": "contains_any", "value": val}}
        self.pos = endpos
        return {"fact": kw, "op": op, "value": val}

    # -- unknown-fact fallback ----------------------------------------------------
    def unknown_leaf_from_segment(self, seg):
        """Interpret a segment no template matched as one leaf whose fact
        is not in the keyword table (SS1.6 item 5: reads missing)."""
        seg = seg.strip()
        # strip leading fillers
        seg = re.sub(r"^(?:if|when|that|the|this|it is|whether)\s+", "", seg)
        # find a comparison inside the segment
        sub = ConditionParser(seg, self.values)
        # try: "<fact span> <comparison> <value>" by scanning for
        # comparison phrases
        cmp_patterns = [
            (r"\bis missing(?: or null)?\b", "is_missing", None),
            (r"\bis not equal to\b", "neq", None),
            (r"\bis something other than\b", "neq", None),
            (r"\bcontains any of these(?:,? ignoring case)?\b", "contains_any", None),
            (r"\bis one of\b", "in", None),
            (r"\bis none of\b", "not_in", None),
            (r"\bmore than\b", "gt", None),
            (r"\bless than\b", "lt", None),
            (r"\bat least\b", "gte", None),
            (r"\bno more than\b", "lte", None),
            (r"\bor more\b", "gte", None),
            (r"\bor less\b", "lte", None),
            (r"\bequals?\b", "eq", None),
            (r"\bis equal to\b", "eq", None),
            (r"\bis\b", "eq", None),
        ]
        for pat, op, _ in cmp_patterns:
            m = re.search(pat, seg)
            if m:
                fact_span = seg[:m.start()].strip(" .,")
                name = "unknown." + re.sub(r"[^a-z0-9]+", "_", fact_span).strip("_")
                if op == "is_missing":
                    return {"fact": name or "unknown.fact", "op": "is_missing", "value": None}
                # value: parse the remainder with a sub-parser
                rest = seg[m.end():].strip()
                sub2 = ConditionParser(rest, self.values)
                if op in ("in", "not_in", "contains_any"):
                    vals, _end = sub2.parse_list_at(0, name)
                    # restore quoted values inside list elements
                    vals = [_restore(str(v), self.values) if isinstance(v, str) and "\x01" in v else v for v in vals]
                    return {"fact": name or "unknown.fact", "op": op, "value": vals}
                parsed = sub2.parse_value_at(0, name)
                if parsed is not None:
                    v, _e = parsed
                    if isinstance(v, str) and "\x01" in v:
                        v = _restore(v, self.values)
                    return {"fact": name or "unknown.fact", "op": op, "value": v}
                return {"fact": name or "unknown.fact", "op": op, "value": None}
        name = "unknown." + re.sub(r"[^a-z0-9]+", "_", seg).strip("_")
        return {"fact": name or "unknown.fact", "op": "eq", "value": True}


# ---------------------------------------------------------------------------
# Rule text -> compiled rule
# ---------------------------------------------------------------------------

_DECISION_RES = [
    (re.compile(r"\b(decline|hold|approve) (?:it|this)\b"), 1),
    (re.compile(r"\b(declined|held|approved)\b"),
     None),  # mapped below
    (re.compile(r"\b(decline|hold|approve)\b"), 1),
]
_REASON_RES = [
    (re.compile(r"account takeover"), "ACCOUNT_TAKEOVER"),
    (re.compile(r"mule activity"), "MULE_ACTIVITY"),
    (re.compile(r"social engineering scam"), "SOCIAL_ENGINEERING_SCAM"),
    (re.compile(r"card testing"), "CARD_TESTING"),
    (re.compile(r"dormant reactivation"), "DORMANT_REACTIVATION"),
    (re.compile(r"no fraud reason"), "NONE"),
]


def parse_rule_text(text):
    """Return (condition, decision, reason, freeze, stop) or None."""
    if not isinstance(text, str) or not text.strip():
        return None
    norm, values = _normalise(text)

    # --- stop / continue (always said) -------------------------------------
    stop = False
    stop_found = False
    if re.search(r"(?:don'?t|do not) check any further rules", norm):
        stop, stop_found = True, True
    elif re.search(r"keep checking the rest", norm):
        stop, stop_found = False, True
    norm = re.sub(
        r"(?:,?\s*and\s+)?(?:once that matches,?\s+)?(?:don'?t|do not) check any further rules\.?",
        " ", norm)
    norm = re.sub(r"(?:,?\s*and\s+)?keep checking the rest\.?", " ", norm)
    norm = re.sub(r"\bonce that matches,?\s*", " ", norm)

    # --- freeze --------------------------------------------------------------
    freeze = "freeze the account" in norm
    norm = re.sub(r"(?:,?\s*and\s+)?freeze the account\.?", " ", norm)
    norm = re.sub(r"\s+", " ", norm).strip()

    # --- decision -------------------------------------------------------------
    decision = None
    decision_match = None
    m = re.search(r"\b(decline|hold|approve) (?:it|this)\b", norm)
    if m:
        decision_match = m
        decision = {"decline": "DECLINE", "hold": "HOLD", "approve": "APPROVE"}[m.group(1)]
    else:
        m2 = re.search(r"\b(declined|held|approved)\b", norm)
        if m2:
            decision_match = m2
            decision = {"declined": "DECLINE", "held": "HOLD", "approved": "APPROVE"}[m2.group(1)]
        else:
            m3 = re.search(r"\b(decline|hold|approve)\b", norm)
            if m3:
                decision_match = m3
                decision = {"decline": "DECLINE", "hold": "HOLD", "approve": "APPROVE"}[m3.group(1)]
    if decision is None or decision_match is None:
        return None

    # --- reason ---------------------------------------------------------------
    reason = "NONE"
    for rx, code in _REASON_RES:
        if rx.search(norm):
            reason = code
            break

    # --- isolate the condition -------------------------------------------------
    prefix = norm[:decision_match.start()]
    suffix = norm[decision_match.end():]
    pref_stripped = prefix.strip(" .,;")
    starts_with_intro = bool(re.match(r"^(if|when|whenever)\b", pref_stripped))
    intro_in_suffix = re.search(r"\b(when|whenever|if)\b", suffix)
    if intro_in_suffix and not starts_with_intro:
        cond_text = suffix[intro_in_suffix.end():]
    else:
        cond_text = prefix
    cond_text = re.sub(r"^\s*(if|when|whenever)\s+", "", cond_text.strip())
    cond_text = re.sub(r"\s*,?\s*then\s*$", "", cond_text.strip())
    cond_text = cond_text.strip(" .,;")
    # Explanatory tails ("which is always/never true") are not conditions.
    cond_text = re.sub(r",?\s*which is (?:always|never) true\b", "", cond_text)
    # outcome leaking into the condition side (two-sentence form)
    dm = re.search(r"\b(decline|hold|approve) (?:it|this)\b", cond_text)
    if dm and dm.start() > 5:
        cond_text = cond_text[:dm.start()].strip(" .,;")
    if not cond_text:
        # outcome-first, condition in a following sentence without when/if
        cond_text = suffix.strip(" .,;")
        cond_text = re.sub(r"^(this happens|this is the case|it happens)\s+", "", cond_text)
        # The suffix still carries the outcome's reason words
        # ("as an account takeover", "for the analysts"): strip them
        # (in either order, possibly repeated) so only the condition
        # reaches the condition parser.
        for _ in range(3):
            cond_text = re.sub(
                r"^(?:for the analysts\s*,?\s*|as (?:an? )?(?:account takeover|mule activity|social engineering scam|card testing|dormant reactivation)\s*,?\s*|with no fraud reason\s*,?\s*|and\s+)",
                "", cond_text).strip(" .,;")
    if not cond_text:
        return None

    # --- parse the condition ---------------------------------------------------
    parser = ConditionParser(cond_text, values)
    tree = parser.parse()
    if tree is None:
        return None
    # Restore quoted values inside the tree (placeholders survived in
    # value strings only when parse_value_at returned a raw placeholder
    # token -- it returns the real value, so nothing to restore here;
    # this is a safety net for list elements).
    tree = _restore_tree_values(tree, values)
    return (tree, decision, reason, freeze, stop)


def _restore_tree_values(node, values):
    if isinstance(node, dict):
        out = {}
        for k, v in node.items():
            if k == "value" and isinstance(v, str) and "\x01" in v:
                out[k] = _restore(v, values)
            elif k == "value" and isinstance(v, list):
                out[k] = [_restore(x, values) if isinstance(x, str) else x for x in v]
            else:
                out[k] = _restore_tree_values(v, values)
        return out
    if isinstance(node, list):
        return [_restore_tree_values(x, values) for x in node]
    return node


class CompiledRule:
    __slots__ = ("id", "priority", "enabled", "when", "decision", "reason",
                 "freeze", "stop", "fact_names")

    def __init__(self, rid, priority, enabled, when, decision, reason, freeze, stop):
        self.id = rid
        self.priority = priority
        self.enabled = enabled
        self.when = when
        self.decision = decision
        self.reason = reason
        self.freeze = freeze
        self.stop = stop
        names = {}
        if when is not None:
            collect_fact_names(when, names)
        self.fact_names = list(names.keys())


class CompiledRuleset:
    __slots__ = ("default_decision", "default_reason", "rules", "had_failure",
                 "total_failure")

    def __init__(self, default_decision, default_reason, rules,
                 had_failure=False, total_failure=False):
        self.default_decision = default_decision
        self.default_reason = default_reason
        self.rules = rules  # sorted by (priority, id), enabled only
        self.had_failure = had_failure
        # Every rule in the incoming ruleset failed to parse: per
        # Rule Language SS1.8 a failed RULES_UPDATE leaves the previous
        # ruleset in force (a SESSION_START keeps the parsed default).
        self.total_failure = total_failure

    def sorted_enabled(self):
        return self.rules


def compile_ruleset(ruleset):
    """Best-effort compile.  Never raises.  Returns CompiledRuleset or
    None when the ruleset structure itself is unusable (caller keeps
    the previous ruleset / uses the plain default)."""
    try:
        if not isinstance(ruleset, dict):
            return None
        default = ruleset.get("default") or {}
        d_dec = default.get("decision") if isinstance(default, dict) else None
        d_reason = default.get("reason") if isinstance(default, dict) else None
        if d_dec not in ("APPROVE", "HOLD", "DECLINE"):
            d_dec = "APPROVE"
        if d_reason not in ("ACCOUNT_TAKEOVER", "MULE_ACTIVITY",
                            "SOCIAL_ENGINEERING_SCAM", "CARD_TESTING",
                            "DORMANT_REACTIVATION", "NONE"):
            d_reason = "NONE"
        rules_in = ruleset.get("rules")
        if not isinstance(rules_in, list):
            return CompiledRuleset(d_dec, d_reason, [], had_failure=True)
        compiled = []
        had_failure = False
        for r in rules_in:
            if not isinstance(r, dict):
                had_failure = True
                continue
            if r.get("enabled") is False:
                continue
            parsed = parse_rule_text(r.get("text"))
            if parsed is None:
                had_failure = True
                print("rule compile failed: id=%s text=%r" %
                      (r.get("id"), r.get("text")), file=sys.stderr)
                continue
            when, decision, reason, freeze, stop = parsed
            compiled.append(CompiledRule(
                r.get("id"), r.get("priority", 0), True,
                when, decision, reason, freeze, stop))
        compiled.sort(key=lambda x: (x.priority if isinstance(x.priority, int) else 0,
                                     str(x.id)))
        total_failure = bool(rules_in) and not compiled and had_failure
        return CompiledRuleset(d_dec, d_reason, compiled,
                               had_failure=had_failure,
                               total_failure=total_failure)
    except Exception as exc:  # pragma: no cover - defensive
        print("compile_ruleset error: %r" % (exc,), file=sys.stderr)
        return None
