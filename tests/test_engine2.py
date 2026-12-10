#!/usr/bin/env python3
"""End-to-end engine tests, round 2: ordering edges, verdict
consequences, include-current features, card features."""
import json
import sys
import threading
import time
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
FAILS = []
CHECKS = [0]


def post(obj):
    req = urllib.request.Request(BASE + "/decide", data=json.dumps(obj).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def check(name, cond, detail=""):
    CHECKS[0] += 1
    if not cond:
        FAILS.append("%s %s" % (name, detail))


def eq(name, got, want):
    check(name, got == want, "got %r want %r" % (got, want))


CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35",
        "account_age_days": 1000, "last_active_days": 1,
        "avg_monthly_out": 30000, "home_geo": "Rajshahi"}
CP = {"account_id": "X-1", "bank": "Other Bank", "name": "Payee", "first_seen": None}


def start(sid, rules=None, balance=100000, capacity=5, accounts=None):
    cfg = {"night_start": "2026-12-10T22:30:00+06:00",
           "night_end": "2026-12-11T04:00:00+06:00",
           "hold_capacity_per_hour": capacity, "gap_timeout_ms": 1500,
           "accounts": accounts or [{"account_id": "A-1", "customer_id": "C-1", "balance": balance}],
           "rules": rules or {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []}}
    return post({"session_id": sid, "seq": 1, "type": "SESSION_START",
                 "ts": "2026-12-10T22:30:00+06:00", "received_at": "2026-12-10T22:30:00+06:00", "config": cfg})


def ev(sid, seq, ts, **kw):
    d = {"session_id": sid, "seq": seq, "ts": ts, "received_at": ts}
    d.update(kw)
    return d


def transfer(sid, seq, ts, amount=1000, cp=None, rail="NPSB", geo="Rajshahi",
             device="D-1", memo=None, acct="A-1", cust=None):
    d = ev(sid, seq, ts, type="TRANSFER", customer=cust or CUST,
           account_id=acct, amount=amount, rail=rail, device_id=device,
           geo=geo, counterparty=cp or dict(CP))
    if memo is not None:
        d["memo"] = memo
    return d


def rule(rid, prio, text, enabled=True):
    return {"id": rid, "priority": prio, "enabled": enabled, "text": text}


def ruleset(*rules, **kw):
    return {"version": "R", "default": {"decision": kw.get("d", "APPROVE"), "reason": kw.get("r", "NONE")},
            "rules": list(rules)}


# --- session end / duplicate start -------------------------------------------
sid = "T2-END"
s, b = start(sid)
start_ev = {"session_id": sid, "seq": 1, "type": "SESSION_START",
            "ts": "2026-12-10T22:30:00+06:00", "received_at": "2026-12-10T22:30:00+06:00",
            "config": {"night_start": "2026-12-10T22:30:00+06:00", "night_end": "2026-12-11T04:00:00+06:00",
                       "hold_capacity_per_hour": 5, "gap_timeout_ms": 1500,
                       "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 100000}],
                       "rules": {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []}}}
s, b = post(start_ev)
eq("dup-start-replay", (s, b["decision"]), (200, "ACK"))
s, b = post(ev(sid, 2, "2026-12-10T22:31:00+06:00", type="SESSION_END"))
eq("session-end", b["decision"], "ACK")
s, b = post(transfer(sid, 3, "2026-12-10T22:32:00+06:00", amount=100))
eq("after-end-stale", (s, b), (409, {"error": "STALE_SEQ"}))

# --- multi-gap give-up ----------------------------------------------------------
sid = "T2-GAP"
start(sid)
res = {}
def _t(i, obj):
    res[i] = post(obj)
t = threading.Thread(target=_t, args=(8, transfer(sid, 8, "2026-12-10T22:38:00+06:00", amount=100)))
t.start()
t.join(timeout=6)
eq("multi-gap-processes", res[8][1]["decision"], "APPROVE")
for seq in (5, 6, 7):
    s, b = post(transfer(sid, seq, "2026-12-10T22:3%d:00+06:00" % seq, amount=100))
    eq("multi-gap-stale-%d" % seq, (s, b), (409, {"error": "STALE_SEQ"}))

# --- buffered duplicate joins; buffered mismatch is immediate 409 --------------
sid = "T2-BUF"
start(sid)
res = {}
t9 = threading.Thread(target=_t, args=(9, transfer(sid, 9, "2026-12-10T22:39:00+06:00", amount=100)))
# reuse _t with fresh dict
res = {}
def _t2(key, obj):
    res[key] = post(obj)
t9 = threading.Thread(target=_t2, args=("a", transfer(sid, 9, "2026-12-10T22:39:00+06:00", amount=100)))
t9.start()
time.sleep(0.2)
s, b = post(transfer(sid, 9, "2026-12-10T22:39:00+06:00", amount=101))
eq("buffered-mismatch", (s, b), (409, {"error": "PAYLOAD_MISMATCH"}))
dup = threading.Thread(target=_t2, args=("b", transfer(sid, 9, "2026-12-10T22:39:00+06:00", amount=100)))
dup.start()
time.sleep(0.1)
s, b = post(transfer(sid, 8, "2026-12-10T22:38:00+06:00", amount=100))
eq("buffered-fill", b["decision"], "APPROVE")
t9.join(); dup.join()
eq("buffered-dup-same", res["a"], res["b"])
eq("buffered-dup-decision", res["a"][1]["decision"], "APPROVE")

# --- verdict on an APPROVED transfer still confirms the payee -------------------
sid = "T2-CF2"
start(sid, rules=ruleset())
s, b = post(transfer(sid, 2, "2026-12-10T22:31:00+06:00", amount=100, cp=dict(CP, account_id="X-77")))
eq("cf2-approve", b["decision"], "APPROVE")
post(ev(sid, 3, "2026-12-10T22:32:00+06:00", type="ANALYST_VERDICT", ref_seq=2, verdict="FRAUD"))
post(ev(sid, 4, "2026-12-10T22:33:00+06:00", type="RULES_UPDATE",
         rules=ruleset(rule("R-CF", 10, "If the payee has been confirmed as a fraudster, decline it as mule activity, and don't check any further rules."))))
s, b = post(transfer(sid, 5, "2026-12-10T22:34:00+06:00", amount=100, cp=dict(CP, account_id="X-77")))
eq("cf2-confirmed", (b["decision"], b["facts"]), ("DECLINE", {"counterparty.confirmed_fraud": True}))
s, b = post(transfer(sid, 6, "2026-12-10T22:35:00+06:00", amount=100, cp=dict(CP, account_id="X-78")))
eq("cf2-other-payee", (b["decision"], b["facts"]), ("APPROVE", {"counterparty.confirmed_fraud": False}))

# --- include-current features -----------------------------------------------------
sid = "T2-INC"
start(sid, balance=200000, rules=ruleset(
    rule("R-SUM", 10, "If the sum of the amounts of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) of the same account in the 30 minutes before this event, including this payment, is more than 100000, hold it as mule activity, and keep checking the rest."),
    rule("R-SUMX", 20, "If the sum of the amounts of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) of the same account in the 30 minutes before this event is more than 100000, hold it as mule activity, and keep checking the rest."),
))
post(transfer(sid, 2, "2026-12-10T22:31:00+06:00", amount=50000))
s, b = post(transfer(sid, 3, "2026-12-10T22:35:00+06:00", amount=60000))
eq("sum-inc", (b["facts"]["f.out_sum_30m_inc"], b["facts"]["f.out_sum_30m"]),
   (110000, 50000))
eq("sum-inc-decision", b["decision"], "HOLD")

# --- senders include current ---------------------------------------------------------
sid = "T2-SND"
accts = [{"account_id": "A-1", "customer_id": "C-1", "balance": 100000},
         {"account_id": "A-2", "customer_id": "C-2", "balance": 100000}]
start(sid, accounts=accts, rules=ruleset(
    rule("R-SND", 10, "If the number of different senders among the transfers to the same payee in the 60 minutes before this event, including this one, is 2 or more, hold it as mule activity, and keep checking the rest."),
    rule("R-PAY", 20, "If the number of different senders among the transfers to the same payee in the 60 minutes before this event is 2 or more, hold it as mule activity, and keep checking the rest."),
))
cp = dict(CP, account_id="X-55")
post(transfer(sid, 2, "2026-12-10T22:31:00+06:00", amount=100, cp=cp, acct="A-1"))
c2 = dict(CUST, id="C-2")
s, b = post(transfer(sid, 3, "2026-12-10T22:32:00+06:00", amount=100, cp=cp, acct="A-2", cust=c2))
eq("senders-inc-exc", (b["facts"]["f.senders_to_cp_60m"], b["facts"]["f.payers_60m"]), (2, 1))

# --- card features + balance fact with holds -------------------------------------------
sid = "T2-CARD"
start(sid, rules=ruleset(
    rule("R-CARD", 10, "If the number of card payments of the same card in the 5 minutes before this event is 2 or more, hold it as card testing, and keep checking the rest."),
    rule("R-BAL", 20, "If what the customer could still spend from the account is 95000 or less, hold it as mule activity, and keep checking the rest."),
))
def card(sid, seq, ts, amount, card="K-1", cat="GROCERY"):
    return ev(sid, seq, ts, type="CARD_TXN", customer=CUST, account_id="A-1",
              amount=amount, card_id=card,
              merchant={"id": "M-1", "category": cat, "country": "BD"}, entry_mode="POS")
post(card(sid, 2, "2026-12-10T22:31:00+06:00", 50))
post(card(sid, 3, "2026-12-10T22:32:00+06:00", 60))
s, b = post(card(sid, 4, "2026-12-10T22:33:00+06:00", 70))
eq("card-count", (b["facts"]["f.card_cnt_5m"], b["decision"]), (2, "HOLD"))
# balance fact: 100000 - 50 - 60 - 70(held) = 99820 before seq 5... seq5 sees 99820
s, b = post(card(sid, 5, "2026-12-10T22:34:00+06:00", 5000))
eq("balance-fact-after-holds", b["facts"]["account.balance"], 99820)

# --- hour 0 / midnight ---------------------------------------------------------------
sid = "T2-HOUR"
start(sid, rules=ruleset(
    rule("R-HR", 10, "If the hour a clock in Dhaka showed is less than 1, hold it as mule activity, and keep checking the rest."),
))
s, b = post(transfer(sid, 2, "2026-12-11T00:30:00+06:00", amount=100))
eq("hour-zero", (b["facts"]["txn.hour"], b["decision"]), (0, "HOLD"))

# --- seq / field edge cases -------------------------------------------------------------
sid = "T2-EDGE"
start(sid)
d = transfer(sid, 0, "2026-12-10T22:31:00+06:00", amount=100)
s, b = post(d)
eq("seq-zero", (s, b), (400, {"error": "INVALID_FIELD"}))
d = transfer(sid, 2, "2026-12-10T22:31:00+06:00", amount=100)
d["seq"] = 2.0
s, b = post(d)
eq("seq-float", (s, b), (400, {"error": "INVALID_FIELD"}))
d = transfer(sid, 2, "2026-12-10T22:31:00+06:00", amount=100)
d["customer"] = dict(CUST, segment="ALIEN")
s, b = post(d)
eq("segment-invalid", (s, b), (400, {"error": "INVALID_FIELD"}))
d = transfer(sid, 2, "2026-12-10T22:31:00+06:00", amount=100)
d["customer"] = {k: v for k, v in CUST.items() if k != "segment"}
s, b = post(d)
eq("customer-missing-field", (s, b), (400, {"error": "MISSING_FIELD"}))
d = transfer(sid, 2, "2026-12-10T22:31:00+06:00", amount=100)
d["counterparty"] = {"account_id": "X-1", "bank": "B", "name": "N"}
s, b = post(d)
eq("first-seen-missing-key", (s, b), (400, {"error": "MISSING_FIELD"}))
d = transfer(sid, 2, "2026-12-10T22:31:00+06:00", amount=100)
d["counterparty"] = {"account_id": "X-1", "bank": "B", "name": "N", "first_seen": "2026-13-01"}
s, b = post(d)
eq("first-seen-bad-date", (s, b), (400, {"error": "INVALID_FIELD"}))
d = transfer(sid, 2, "2026-12-10T22:31:00+06:00", amount=100, memo=42)
s, b = post(d)
eq("memo-nonstring", (s, b), (400, {"error": "INVALID_FIELD"}))
d = transfer(sid, 2, "2026-12-10T22:31:00+06:00", amount=100, memo=None)
s, b = post(d)
eq("memo-null-ok", (s, b["decision"]), (200, "APPROVE"))

print("CHECKS: %d  FAILS: %d" % (CHECKS[0], len(FAILS)))
for f in FAILS:
    print("FAIL:", f)
sys.exit(1 if FAILS else 0)
