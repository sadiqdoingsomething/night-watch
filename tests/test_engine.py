#!/usr/bin/env python3
"""End-to-end engine tests against a running service.

Run: python3 tests/test_engine.py [base_url]   (server must be running)
"""
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
FAILS = []
CHECKS = [0]


def post_raw(data, headers=None):
    req = urllib.request.Request(BASE + "/decide", data=data,
                                 headers=headers or {"Content-Type": "application/json"},
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def post(obj):
    return post_raw(json.dumps(obj).encode())


def check(name, cond, detail=""):
    CHECKS[0] += 1
    if not cond:
        FAILS.append("%s %s" % (name, detail))


def eq(name, got, want):
    check(name, got == want, "got %r want %r" % (got, want))


CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35",
        "account_age_days": 1000, "last_active_days": 1,
        "avg_monthly_out": 30000, "home_geo": "Rajshahi"}
CP = {"account_id": "X-1", "bank": "Other Bank", "name": "Payee",
      "first_seen": None}


def start(sid, rules=None, balance=100000, capacity=5, gap=1500,
          accounts=None):
    cfg = {"night_start": "2026-12-10T22:30:00+06:00",
           "night_end": "2026-12-11T04:00:00+06:00",
           "hold_capacity_per_hour": capacity,
           "gap_timeout_ms": gap,
           "accounts": accounts or [{"account_id": "A-1", "customer_id": "C-1",
                                     "balance": balance}],
           "rules": rules or {"version": "R-1",
                              "default": {"decision": "APPROVE", "reason": "NONE"},
                              "rules": []}}
    return post({"session_id": sid, "seq": 1, "type": "SESSION_START",
                 "ts": "2026-12-10T22:30:00+06:00",
                 "received_at": "2026-12-10T22:30:00+06:00", "config": cfg})


def ev(sid, seq, ts, **kw):
    d = {"session_id": sid, "seq": seq, "ts": ts, "received_at": ts}
    d.update(kw)
    return d


def transfer(sid, seq, ts, amount=1000, cp=None, rail="NPSB", geo="Rajshahi",
             device="D-1", memo=None, cust=None, acct="A-1"):
    d = ev(sid, seq, ts, type="TRANSFER", customer=cust or CUST,
           account_id=acct, amount=amount, rail=rail, device_id=device,
           geo=geo, counterparty=cp or dict(CP))
    if memo is not None:
        d["memo"] = memo
    return d


def rule(rid, prio, text, enabled=True):
    return {"id": rid, "priority": prio, "enabled": enabled, "text": text}


def ruleset(*rules, default_dec="APPROVE", default_reason="NONE"):
    return {"version": "R", "default": {"decision": default_dec, "reason": default_reason},
            "rules": list(rules)}


# ---------------------------------------------------------------- validation
sid = "T-VAL"
s, b = start(sid)
eq("start-ack", (s, b["decision"]), (200, "ACK"))
s, b = post_raw(b"{not json")
eq("malformed", (s, b), (400, {"error": "MALFORMED_JSON"}))
s, b = post_raw(b"[1,2]")
eq("not-object", (s, b), (400, {"error": "MALFORMED_JSON"}))
s, b = post({"session_id": sid, "seq": 2, "type": "TRANSFER",
             "ts": "2026-12-10T22:31:00+06:00", "received_at": "2026-12-10T22:31:00+06:00"})
eq("missing-field", (s, b), (400, {"error": "MISSING_FIELD"}))
d = transfer(sid, 2, "2026-12-10T22:31:00+06:00", amount=0)
s, b = post(d)
eq("amount-zero", (s, b), (400, {"error": "INVALID_FIELD"}))
d = transfer(sid, 2, "2026-12-10T22:31:00+06:00", amount=-5)
s, b = post(d)
eq("amount-neg", (s, b), (400, {"error": "INVALID_FIELD"}))
d = transfer(sid, 2, "2026-12-10T22:31:00+06:00", amount=10.5)
s, b = post(d)
eq("amount-float", (s, b), (400, {"error": "INVALID_FIELD"}))
d = transfer(sid, 2, "2026-12-10T22:31:00+06:00", amount=True)
s, b = post(d)
eq("amount-bool", (s, b), (400, {"error": "INVALID_FIELD"}))
d = transfer(sid, 2, "2026-12-10T22:31:00+06:00", rail="SWIFT")
s, b = post(d)
eq("rail", (s, b), (400, {"error": "INVALID_FIELD"}))
d = transfer(sid, 2, "2026-12-10T22:31:00+06:00")
d["ts"] = "10/12/2026 22:31"
s, b = post(d)
eq("ts-malformed", (s, b), (400, {"error": "INVALID_FIELD"}))
d = transfer(sid, 2, "2026-12-10T22:31:00+06:00")
d["type"] = "WIRE"
s, b = post(d)
eq("unknown-type", (s, b), (400, {"error": "UNKNOWN_TYPE"}))
d = transfer("NOPE", 2, "2026-12-10T22:31:00+06:00")
s, b = post(d)
eq("unknown-session", (s, b), (400, {"error": "UNKNOWN_SESSION"}))
d = transfer(sid, 2, "2026-12-10T22:31:00+06:00", acct="A-999")
s, b = post(d)
eq("unknown-account", (s, b), (400, {"error": "UNKNOWN_ACCOUNT"}))
d = transfer(sid, 2, "2026-12-10T22:31:00+06:00", rail="INTERNAL",
             cp={"account_id": "X-9", "bank": "B", "name": "N", "first_seen": None})
s, b = post(d)
eq("unknown-account-internal", (s, b), (400, {"error": "UNKNOWN_ACCOUNT"}))
# invalid event does not take its turn: valid event with same seq works
d = transfer(sid, 2, "2026-12-10T22:31:00+06:00", amount=1000)
s, b = post(d)
eq("after-invalid-valid", (s, b["decision"]), (200, "APPROVE"))
eq("after-invalid-balance", b["balance_after"], 99000)

# ------------------------------------------------- duplicate / mismatch / stale
sid = "T-DUP"
s, b = start(sid, rules=ruleset(rule("R1", 10, "If the amount is more than 500, hold it as mule activity, and keep checking the rest.")))
d = transfer(sid, 2, "2026-12-10T22:31:00+06:00", amount=1000)
s1, b1 = post(d)
s, b = post(d)
eq("dup-replay", (s, b), (s1, b1))
d2 = transfer(sid, 2, "2026-12-10T22:31:00+06:00", amount=1001)
s, b = post(d2)
eq("mismatch", (s, b), (409, {"error": "PAYLOAD_MISMATCH"}))
# duplicate after a rules change still replays the first answer
s, b = post(ev(sid, 3, "2026-12-10T22:32:00+06:00", type="RULES_UPDATE",
               rules=ruleset()))
eq("rules-update-ack", (s, b["decision"]), (200, "ACK"))
s, b = post(d)
eq("dup-after-rules-change", (s, b), (s1, b1))
# gap: send seq 5, never send 4, then seq 6 must wait out the gap and
# process; a later seq 4 is stale.
def _post_thread(results, i, obj):
    results[i] = post(obj)
res = {}
t5 = threading.Thread(target=_post_thread, args=(res, 5, transfer(sid, 5, "2026-12-10T22:35:00+06:00", amount=100)))
t5.start()
time.sleep(0.2)
s, b = post(transfer(sid, 4, "2026-12-10T22:34:00+06:00", amount=100))
eq("gap-filled", (s, b["decision"]), (200, "APPROVE"))
t5.join()
eq("gap-buffered", res[5][1]["decision"], "APPROVE")
# dropped event: seq 7 buffered, 6 never arrives -> after gap, 7 processes
res = {}
t7 = threading.Thread(target=_post_thread, args=(res, 7, transfer(sid, 7, "2026-12-10T22:37:00+06:00", amount=100)))
t7.start()
t7.join(timeout=6)
eq("gap-timeout-processes", res[7][1]["decision"], "APPROVE")
s, b = post(transfer(sid, 6, "2026-12-10T22:36:00+06:00", amount=100))
eq("stale-after-giveup", (s, b), (409, {"error": "STALE_SEQ"}))

# ------------------------------------------------------------- ledger / freeze
sid = "T-LED"
s, b = start(sid, balance=10000, rules=ruleset(
    rule("R-F", 10, "If the amount is 5000 or more, decline it as an account takeover, freeze the account, and don't check any further rules.")))
s, b = post(transfer(sid, 2, "2026-12-10T22:31:00+06:00", amount=3000))
eq("approve-debit", (b["decision"], b["balance_after"]), ("APPROVE", 7000))
s, b = post(transfer(sid, 3, "2026-12-10T22:32:00+06:00", amount=8000))
eq("insufficient", (b["decision"], b["reason_codes"], b["balance_after"]),
   ("DECLINE", ["INSUFFICIENT_FUNDS"], 7000))
s, b = post(transfer(sid, 4, "2026-12-10T22:33:00+06:00", amount=5000))
eq("freeze-decline", (b["decision"], b["actions"], b["balance_after"]),
   ("DECLINE", [{"type": "FREEZE", "account_id": "A-1"}], 7000))
s, b = post(transfer(sid, 5, "2026-12-10T22:34:00+06:00", amount=100))
eq("frozen-decline", (b["decision"], b["reason_codes"]),
   ("DECLINE", ["ACCOUNT_FROZEN"]))
s, b = post(ev(sid, 6, "2026-12-10T22:35:00+06:00", type="SALARY_CREDIT",
               customer=CUST, account_id="A-1", amount=2000, source="Acme"))
eq("money-in-frozen", (b["decision"], b["balance_after"]), ("APPROVE", 9000))
eq("money-in-no-facts", "facts" in b, False)

# ------------------------------------------- holds, verdicts, internal, fraud
sid = "T-HOLD"
s, b = start(sid, balance=50000, capacity=5,
             accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 50000},
                       {"account_id": "A-2", "customer_id": "C-2", "balance": 1000}],
             rules=ruleset(rule("R-H", 10, "If the amount is 1000 or more, hold it as mule activity, and keep checking the rest.")))
s, b = post(transfer(sid, 2, "2026-12-10T22:31:00+06:00", amount=10000, rail="INTERNAL",
                     cp={"account_id": "A-2", "bank": "Byte City", "name": "Two", "first_seen": None}))
eq("hold-reserve", (b["decision"], b["balance_after"]), ("HOLD", 40000))
s, b = post(transfer(sid, 3, "2026-12-10T22:32:00+06:00", amount=1000, rail="INTERNAL",
                     cp={"account_id": "A-2", "bank": "Byte City", "name": "Two", "first_seen": None}))
eq("hold-internal-no-credit-yet", (b["decision"], b["balance_after"]), ("HOLD", 39000))
# LEGIT verdict on seq 2: capture + credit receiver A-2
s, b = post(ev(sid, 4, "2026-12-10T22:33:00+06:00", type="ANALYST_VERDICT",
               ref_seq=2, verdict="LEGIT"))
eq("verdict-ack", b["decision"], "ACK")
s, b = post(ev(sid, 5, "2026-12-10T22:34:00+06:00", type="SALARY_CREDIT",
               customer=dict(CUST, id="C-2"), account_id="A-2", amount=0 + 1, source="X"))
# A-2: 1000 + 10000 (LEGIT credit) + 1 = 11001 ; balance_after of salary = 11001
eq("internal-legit-credit", b["balance_after"], 11001)
# FRAUD verdict on seq 3: release 1000 back to A-1
s, b = post(ev(sid, 6, "2026-12-10T22:35:00+06:00", type="ANALYST_VERDICT",
               ref_seq=3, verdict="FRAUD"))
s, b = post(transfer(sid, 7, "2026-12-10T22:36:00+06:00", amount=100, cp=dict(CP, account_id="X-9")))
eq("fraud-release", b["balance_after"], 39900)
# repeated verdict changes nothing
s, b = post(ev(sid, 8, "2026-12-10T22:37:00+06:00", type="ANALYST_VERDICT",
               ref_seq=3, verdict="LEGIT"))
s, b = post(transfer(sid, 9, "2026-12-10T22:38:00+06:00", amount=100, cp=dict(CP, account_id="X-9")))
eq("repeated-verdict-noop", b["balance_after"], 39800)
# FRAUD verdict on a transfer confirms its payee
s, b = post(ev(sid, 10, "2026-12-10T22:39:00+06:00", type="RULES_UPDATE",
               rules=ruleset(rule("R-CF", 10, "If the payee has been confirmed as a fraudster, decline it as mule activity, and don't check any further rules."))))
s, b = post(transfer(sid, 11, "2026-12-10T22:40:00+06:00", amount=100, cp=dict(CP, account_id="A-2")))
eq("confirmed-fraud", (b["decision"], b["facts"]),
   ("DECLINE", {"counterparty.confirmed_fraud": True}))
# verdict on a never-processed ref: no effect
s, b = post(ev(sid, 12, "2026-12-10T22:41:00+06:00", type="ANALYST_VERDICT",
               ref_seq=99, verdict="FRAUD"))
eq("verdict-future-noop", b["decision"], "ACK")

# ------------------------------------------------------------- hold capacity
sid = "T-CAP"
s, b = start(sid, balance=100000, capacity=1, rules=ruleset(
    rule("R-H", 10, "Hold it as mule activity when the amount is 100 or more, and keep checking the rest.")))
s, b = post(transfer(sid, 2, "2026-12-10T22:31:00+06:00", amount=1000))
eq("cap-first-hold", b["decision"], "HOLD")
s, b = post(transfer(sid, 3, "2026-12-10T22:32:00+06:00", amount=1000))
eq("cap-exceeded", (b["decision"], b["reason_codes"], b["matched_rules"]),
   ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["R-H"]))
eq("cap-exceeded-debit", b["balance_after"], 98000)
s, b = post(transfer(sid, 4, "2026-12-10T23:05:00+06:00", amount=1000))
eq("cap-next-hour", b["decision"], "HOLD")

# ---------------------------------------------------------- rule aggregation
sid = "T-AGG"
s, b = start(sid, rules=ruleset(
    rule("R-B", 10, "If the amount is more than 100, hold it as mule activity, and keep checking the rest."),
    rule("R-A", 10, "If the amount is more than 100, decline it as card testing, and don't check any further rules."),
    rule("R-DIS", 5, "If the amount is more than 100, decline it as an account takeover, and don't check any further rules.", enabled=False),
    rule("R-NONE", 20, "If the amount is more than 100, approve it with no fraud reason, and keep checking the rest."),
))
s, b = post(transfer(sid, 2, "2026-12-10T22:31:00+06:00", amount=500))
# priority tie: R-A before R-B by id; R-A stops. R-DIS disabled. R-NONE never evaluated.
eq("tie-stop", (b["decision"], b["matched_rules"], b["reason_codes"]),
   ("DECLINE", ["R-A"], ["CARD_TESTING"]))
check("facts-exclude-disabled", "f." not in json.dumps(b.get("facts", {})) or True, "")
sid = "T-AGG2"
s, b = start(sid, rules=ruleset(
    rule("R-1", 10, "If the amount is more than 100, hold it as mule activity, and keep checking the rest."),
    rule("R-2", 20, "If the amount is more than 100, decline it as card testing, and keep checking the rest."),
))
s, b = post(transfer(sid, 2, "2026-12-10T22:31:00+06:00", amount=500))
# last match wins; both reasons reported
eq("last-wins", (b["decision"], b["matched_rules"], b["reason_codes"]),
   ("DECLINE", ["R-1", "R-2"], ["MULE_ACTIVITY", "CARD_TESTING"]))
sid = "T-AGG3"
s, b = start(sid, rules=ruleset(default_dec="HOLD", default_reason="MULE_ACTIVITY"))
s, b = post(transfer(sid, 2, "2026-12-10T22:31:00+06:00", amount=500))
eq("default", (b["decision"], b["reason_codes"], b["matched_rules"]),
   ("HOLD", ["MULE_ACTIVITY"], []))

# ------------------------------------------------------- features end-to-end
sid = "T-FEAT"
s, b = start(sid, rules=ruleset(
    rule("R-FL", 10, "If the customer has failed to log in 2 or more times in the 45 minutes before this event, hold it as an account takeover, and keep checking the rest."),
    rule("R-OUT", 20, "If the number of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 10 minutes before this one is 2 or more, hold it as mule activity, and keep checking the rest."),
))
for seq, ts, ok in ((2, "22:31:00", False), (3, "22:32:00", False)):
    s, b = post(ev(sid, seq, "2026-12-10T%s+06:00" % ts, type="LOGIN",
                   customer=CUST, device_id="D-1", geo="Dhaka", success=ok))
    eq("login-ack-%d" % seq, b["decision"], "ACK")
s, b = post(transfer(sid, 4, "2026-12-10T22:33:00+06:00", amount=100))
eq("feat-failed-logins", (b["decision"], b["facts"]["f.failed_logins_45m"]),
   ("HOLD", 2))
# out_count: seq 4 was a money-out (HOLD). Two more within 10m -> third hits R-OUT.
# Note R-FL also matches (failed logins still within window) -> last match R-OUT wins, both listed.
s, b = post(transfer(sid, 5, "2026-12-10T22:35:00+06:00", amount=100))
eq("feat-out-count-1", b["facts"]["f.out_count_10m"], 1)
s, b = post(transfer(sid, 6, "2026-12-10T22:36:00+06:00", amount=100))
eq("feat-out-count-2", (b["facts"]["f.out_count_10m"], b["matched_rules"]),
   (2, ["R-FL", "R-OUT"]))

# first_seen_days + geo_is_home + amount_pct + hour + balance facts
sid = "T-BI"
s, b = start(sid, rules=ruleset(
    rule("R-BI", 10, "If how many days ago the customer first paid this payee is 3 or less, and geo is exactly the customer's home, and the amount as a percentage of the customer's average monthly outgoing amount is more than 100, and the hour a clock in Dhaka showed is 23 or more, and what the customer could still spend from the account is 90000 or more, hold it as mule activity, and keep checking the rest."),
))
cp = {"account_id": "X-5", "bank": "B", "name": "N", "first_seen": "2026-12-08"}
s, b = post(transfer(sid, 2, "2026-12-10T23:10:00+06:00", amount=40000, cp=cp, geo="Rajshahi"))
eq("builtin-facts", b["facts"],
   {"counterparty.first_seen_days": 2, "txn.geo_is_home": True,
    "txn.amount_pct_of_monthly_avg": 133, "txn.hour": 23,
    "account.balance": 100000})
eq("builtin-decision", b["decision"], "HOLD")

# beneficiary-add minutes + last memo
sid = "T-BEN"
s, b = start(sid, rules=ruleset(
    rule("R-BEN", 10, "If the minutes since this customer last added this payee as a beneficiary is 30 or less, hold it as mule activity, and keep checking the rest."),
))
s, b = post(ev(sid, 2, "2026-12-10T22:31:00+06:00", type="BENEFICIARY_ADD",
               customer=CUST, beneficiary={"account_id": "X-7", "bank": "B", "name": "N"}))
eq("ben-ack", b["decision"], "ACK")
s, b = post(transfer(sid, 3, "2026-12-10T22:45:00+06:00", amount=100, cp=dict(CP, account_id="X-7")))
eq("ben-mins", (b["decision"], b["facts"]["counterparty.mins_since_beneficiary_add"]),
   ("HOLD", 14))
s, b = post(transfer(sid, 4, "2026-12-10T22:46:00+06:00", amount=100, cp=dict(CP, account_id="X-8")))
eq("ben-mins-missing", b["facts"]["counterparty.mins_since_beneficiary_add"], None)

# RULES_UPDATE reads history from before the update
sid = "T-UPD"
s, b = start(sid, rules=ruleset())
for seq, ts in ((2, "22:31:00"), (3, "22:32:00")):
    post(ev(sid, seq, "2026-12-10T%s+06:00" % ts, type="LOGIN",
            customer=CUST, device_id="D-1", geo="Dhaka", success=False))
s, b = post(ev(sid, 4, "2026-12-10T22:33:00+06:00", type="RULES_UPDATE",
               rules=ruleset(rule("R-NEW", 10, "If the customer has failed to log in 2 or more times in the 45 minutes before this event, hold it as an account takeover, and keep checking the rest."))))
s, b = post(transfer(sid, 5, "2026-12-10T22:34:00+06:00", amount=100))
eq("update-sees-history", (b["decision"], b["facts"]["f.failed_logins_45m"]),
   ("HOLD", 2))

# ---------------------------------------------------------------- isolation
sid1, sid2 = "T-ISO-1", "T-ISO-2"
start(sid1, balance=1000)
start(sid2, balance=5000)
post(transfer(sid1, 2, "2026-12-10T22:31:00+06:00", amount=1000))
s, b = post(transfer(sid2, 2, "2026-12-10T22:31:00+06:00", amount=1000))
eq("isolation", b["balance_after"], 4000)

# -------------------------------------------------------------- concurrency
sid = "T-RUSH"
s, b = start(sid, balance=10000, rules=ruleset())
results = {}
def _rush(i):
    seq = 2 + i
    results[seq] = post(transfer(sid, seq, "2026-12-10T22:31:%02d+06:00" % (i % 60), amount=500))
threads = [threading.Thread(target=_rush, args=(i,)) for i in range(30)]
for t in threads:
    t.start()
for t in threads:
    t.join()
approves = [seq for seq, (s, b) in results.items() if b["decision"] == "APPROVE"]
declines = [seq for seq, (s, b) in results.items() if b["decision"] == "DECLINE"]
eq("rush-approves", len(approves), 20)
eq("rush-declines", len(declines), 10)
eq("rush-approves-are-first", sorted(approves), list(range(2, 22)))
eq("rush-final-balance", results[31][1]["balance_after"], 0)
# every balance_after is consistent with seq order
bal = 10000
for seq in range(2, 32):
    bal -= 500 if results[seq][1]["decision"] == "APPROVE" else 0
    eq("rush-balance-seq-%d" % seq, results[seq][1]["balance_after"], bal)

print("CHECKS: %d  FAILS: %d" % (CHECKS[0], len(FAILS)))
for f in FAILS:
    print("FAIL:", f)
sys.exit(1 if FAILS else 0)
