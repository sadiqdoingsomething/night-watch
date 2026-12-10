"""Facts and features (Rule Language SS1.5-SS1.6, SS2 keyword table).

History = every valid, non-duplicate event already processed in this
night, in seq order, whatever decision it got.  Features are computed
from that history (plus, for the features whose definition says so,
the current event itself) before the current event is appended.
"""
from datetime import datetime, timezone

try:
    from zoneinfo import ZoneInfo
    from datetime import timedelta as _td, datetime as _dt
    _dhaka = ZoneInfo("Asia/Dhaka")
    # Bangladesh time is fixed UTC+06:00 (no DST). If the system
    # zoneinfo database is missing (slim containers), ZoneInfo may
    # load with a wrong offset or fail; verify and fall back to a
    # fixed +06:00 offset so txn.hour / calendar-day facts stay right.
    if _dt(2026, 1, 1, tzinfo=_dhaka).utcoffset() != _td(hours=6):
        raise ValueError("Asia/Dhaka offset is not +06:00")
    DHAKA = _dhaka
except Exception:  # pragma: no cover
    from datetime import timedelta
    DHAKA = timezone(timedelta(hours=6))


def parse_ts(s):
    """Parse 'YYYY-MM-DDTHH:MM:SS+06:00' to an aware datetime."""
    if not isinstance(s, str):
        return None
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt


def get_path(event, path):
    """Dotted lookup in an event dict.  Returns None when absent/null."""
    cur = event
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _cat(v):
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, (int, float)):
        return "number"
    if isinstance(v, str):
        return "string"
    if v is None:
        return "null"
    return "other"


# ---------------------------------------------------------------------------
# Feature definitions
# ---------------------------------------------------------------------------
# Each entry: keyword -> spec dict
#   types: event types counted
#   key:   path of the shared key in the current / past events
#   window: minutes or None (latest-value / mins-since features)
#   kind:  count | sum | max | distinct | latest | mins_since
#   distinct_path: for distinct, path whose values are counted
#   filter: callable(event) -> bool, extra filter on past events
#   current_counts: whether the current event also counts

_OUT_TYPES = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")


def _is_false_success(e):
    return get_path(e, "success") is False


def _is_true_success(e):
    return get_path(e, "success") is True


def _amount_at_least_10000(e):
    a = get_path(e, "amount")
    return isinstance(a, int) and not isinstance(a, bool) and a >= 10000


def _amount_at_most_100(e):
    a = get_path(e, "amount")
    return isinstance(a, int) and not isinstance(a, bool) and a <= 100


def _first_seen_missing_or_null(e):
    return get_path(e, "counterparty.first_seen") is None


_SPECS = {}


def _spec(kw, **kwds):
    _SPECS[kw] = kwds


_spec("f.agents_90m", kind="distinct", types=("MFS_CASHOUT",), key="account_id",
      window=90, distinct_path="agent_id", current_counts=True)
_spec("f.bills_20m", kind="count", types=("BILL_PAY",), key="account_id", window=20)
_spec("f.card_30m", kind="count", types=("CARD_TXN",), key="card_id", window=30)
_spec("f.card_cnt_5m", kind="count", types=("CARD_TXN",), key="card_id", window=5)
_spec("f.card_count_10m", kind="count", types=("CARD_TXN",), key="card_id", window=10)
_spec("f.card_max_120m", kind="max", types=("CARD_TXN",), key="card_id",
      window=120, current_counts=True)
_spec("f.card_max_30m", kind="max", types=("CARD_TXN",), key="card_id", window=30)
_spec("f.card_txn_15m", kind="count", types=("CARD_TXN",), key="card_id", window=15)
_spec("f.cash_count_60m", kind="count", types=("MFS_CASHOUT",), key="customer.id", window=60)
_spec("f.cash_max_45m", kind="max", types=("MFS_CASHOUT",), key="account_id", window=45)
_spec("f.cashouts_10m", kind="count", types=("MFS_CASHOUT",), key="account_id", window=10)
_spec("f.cp_senders_30m", kind="distinct", types=("TRANSFER",),
      key="counterparty.account_id", window=30, distinct_path="account_id",
      current_counts=True)
_spec("f.cust_amt_60m", kind="sum", types=("TRANSFER", "LOGIN"),
      key="customer.id", window=60)
_spec("f.dev_big_60m", kind="count", types=("TRANSFER", "MFS_CASHOUT"),
      key="device_id", window=60, filter=_amount_at_least_10000)
_spec("f.dev_fail_30m", kind="count", types=("LOGIN",), key="device_id",
      window=30, filter=_is_false_success)
_spec("f.dev_people_60m", kind="distinct", types=("LOGIN", "TRANSFER"),
      key="device_id", window=60, distinct_path="customer.id")
_spec("f.devices_60m", kind="distinct", types=("LOGIN",), key="customer.id",
      window=60, distinct_path="device_id")
_spec("f.failed_25m", kind="count", types=("LOGIN",), key="customer.id",
      window=25, filter=_is_false_success)
for _w in (20, 30, 45, 60):
    _spec("f.failed_logins_%dm" % _w, kind="count", types=("LOGIN",),
          key="customer.id", window=_w, filter=_is_false_success)
_spec("f.last_memo", kind="latest", types=("TRANSFER",), key="account_id",
      value_path="memo")
_spec("f.last_out_memo", kind="latest", types=("TRANSFER", "MFS_CASHOUT"),
      key="account_id", value_path="memo")
_spec("f.last_reset_method", kind="latest", types=("PASSWORD_RESET",),
      key="customer.id", value_path="method")
_spec("f.mins_since_device_change", kind="mins_since", types=("DEVICE_CHANGE",),
      key="customer.id")
_spec("f.mins_since_fail", kind="mins_since", types=("LOGIN",),
      key="customer.id", filter=_is_false_success)
_spec("f.mins_since_login", kind="mins_since", types=("LOGIN",),
      key="customer.id", filter=_is_true_success)
_spec("f.mins_since_out", kind="mins_since", types=_OUT_TYPES, key="account_id")
_spec("f.mins_since_reset", kind="mins_since", types=("PASSWORD_RESET",),
      key="customer.id")
_spec("f.mins_since_sim_swap", kind="mins_since", types=("SIM_SWAP",),
      key="customer.id")
_spec("f.new_device", kind="latest", types=("DEVICE_CHANGE",),
      key="customer.id", value_path="new_device_id")
_spec("f.out_cnt_60m", kind="count", types=_OUT_TYPES, key="account_id", window=60)
for _w in (10, 15, 20, 25, 30):
    _spec("f.out_count_%dm" % _w, kind="count", types=_OUT_TYPES,
          key="account_id", window=_w)
_spec("f.out_new_sum_90m", kind="sum", types=("TRANSFER",), key="account_id",
      window=90, filter=_first_seen_missing_or_null)
_spec("f.out_sum_30m_inc", kind="sum", types=_OUT_TYPES, key="account_id",
      window=30, current_counts=True)
for _w in (15, 30, 60, 90):
    _spec("f.out_sum_%dm" % _w, kind="sum", types=_OUT_TYPES,
          key="account_id", window=_w)
_spec("f.payers_60m", kind="distinct", types=("TRANSFER",),
      key="counterparty.account_id", window=60, distinct_path="account_id")
_spec("f.senders_15m", kind="distinct", types=("TRANSFER",),
      key="counterparty.account_id", window=15, distinct_path="account_id",
      current_counts=True)
_spec("f.senders_to_cp_60m", kind="distinct", types=("TRANSFER",),
      key="counterparty.account_id", window=60, distinct_path="account_id",
      current_counts=True)
_spec("f.small_card_10m", kind="count", types=("CARD_TXN",), key="card_id",
      window=10, filter=_amount_at_most_100)
_spec("f.tr_max_60m", kind="max", types=("TRANSFER",), key="account_id", window=60)


def compute_feature(keyword, event, history, current_event=None):
    """Value of a feature keyword, or None when missing/undefined.

    history: processed events in seq order (current event NOT included).
    current_event: the event being decided (== event here); used only
    for features whose definition says the current event also counts.
    """
    spec = _SPECS.get(keyword)
    if spec is None:
        return None
    key_path = spec["key"]
    key_val = get_path(event, key_path)
    if key_val is None:
        # SS1.6 item 3: no value at the key -> feature is missing.
        return None
    t = parse_ts(event.get("ts"))
    if t is None:
        return None

    def qualifies(ev, is_current=False):
        if get_path(ev, "type") not in spec["types"]:
            return False
        if get_path(ev, key_path) is None or get_path(ev, key_path) != key_val:
            return False
        f = spec.get("filter")
        if f is not None and not f(ev):
            return False
        return True

    kind = spec["kind"]
    window = spec.get("window")

    if kind in ("latest", "mins_since"):
        latest = None
        for ev in history:
            if qualifies(ev):
                latest = ev
        if latest is None:
            return None
        if kind == "latest":
            v = get_path(latest, spec["value_path"])
            return v  # None when the latest event has no such field
        lts = parse_ts(latest.get("ts"))
        if lts is None:
            return None
        return int((t - lts).total_seconds() // 60)

    # windowed features
    def in_window(ev):
        ets = parse_ts(ev.get("ts"))
        if ets is None:
            return False
        delta = (t - ets).total_seconds()
        return 0 <= delta <= window * 60

    candidates = [ev for ev in history if qualifies(ev) and in_window(ev)]
    if spec.get("current_counts") and current_event is not None:
        if qualifies(current_event):
            candidates.append(current_event)

    if kind == "count":
        return len(candidates)
    if kind == "sum":
        total = 0
        for ev in candidates:
            a = get_path(ev, "amount")
            if isinstance(a, int) and not isinstance(a, bool):
                total += a
        return total
    if kind == "max":
        best = None
        for ev in candidates:
            a = get_path(ev, "amount")
            if isinstance(a, int) and not isinstance(a, bool):
                if best is None or a > best:
                    best = a
        return best
    if kind == "distinct":
        seen = set()
        for ev in candidates:
            v = get_path(ev, spec["distinct_path"])
            if v is None:
                continue
            seen.add((_cat(v), v))
        return len(seen)
    return None


# ---------------------------------------------------------------------------
# Built-in facts (SS1.5)
# ---------------------------------------------------------------------------

def compute_builtin(keyword, event, state):
    """state: session state object exposing .available, .history,
    .confirmed_fraud.  Returns value or None (missing)."""
    if keyword == "account.balance":
        acct = get_path(event, "account_id")
        if acct is None:
            return None
        return state.available.get(acct)
    if keyword == "txn.hour":
        dt = parse_ts(event.get("ts"))
        if dt is None:
            return None
        return dt.astimezone(DHAKA).hour
    if keyword == "txn.geo_is_home":
        geo = get_path(event, "geo")
        home = get_path(event, "customer.home_geo")
        if geo is None or home is None:
            return None
        return geo == home
    if keyword == "txn.amount_pct_of_monthly_avg":
        amt = get_path(event, "amount")
        avg = get_path(event, "customer.avg_monthly_out")
        if not isinstance(amt, int) or isinstance(amt, bool):
            return None
        if not isinstance(avg, int) or isinstance(avg, bool):
            return None
        return (amt * 100) // max(1, avg)
    if keyword == "counterparty.is_new":
        if get_path(event, "type") != "TRANSFER":
            return None
        fs = get_path(event, "counterparty.first_seen")
        # first_seen key present-but-null -> True; date -> False.
        # get_path returns None for both absent and null; a TRANSFER
        # that passed validation always carries the key, so None here
        # means null -> new payee.
        cp = event.get("counterparty") or {}
        if "first_seen" not in cp:
            return None
        return fs is None
    if keyword == "counterparty.first_seen_days":
        if get_path(event, "type") != "TRANSFER":
            return None
        fs = get_path(event, "counterparty.first_seen")
        if fs is None:
            return None
        try:
            from datetime import date as _date
            y, mo, d = int(fs[0:4]), int(fs[5:7]), int(fs[8:10])
            first = _date(y, mo, d)
        except Exception:
            return None
        dt = parse_ts(event.get("ts"))
        if dt is None:
            return None
        return (dt.astimezone(DHAKA).date() - first).days
    if keyword == "counterparty.confirmed_fraud":
        if get_path(event, "type") != "TRANSFER":
            return None
        cp = get_path(event, "counterparty.account_id")
        if cp is None:
            return None
        return cp in state.confirmed_fraud
    if keyword == "counterparty.mins_since_beneficiary_add":
        if get_path(event, "type") != "TRANSFER":
            return None
        cust = get_path(event, "customer.id")
        cp = get_path(event, "counterparty.account_id")
        if cust is None or cp is None:
            return None
        t = parse_ts(event.get("ts"))
        if t is None:
            return None
        latest = None
        for ev in state.history:
            if get_path(ev, "type") != "BENEFICIARY_ADD":
                continue
            if get_path(ev, "customer.id") != cust:
                continue
            if get_path(ev, "beneficiary.account_id") != cp:
                continue
            latest = ev
        if latest is None:
            return None
        lts = parse_ts(latest.get("ts"))
        if lts is None:
            return None
        return int((t - lts).total_seconds() // 60)
    return None


BUILTIN_KEYWORDS = {
    "account.balance", "txn.hour", "txn.geo_is_home",
    "txn.amount_pct_of_monthly_avg", "counterparty.is_new",
    "counterparty.first_seen_days", "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
}
