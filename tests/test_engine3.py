#!/usr/bin/env python3
"""End-to-end engine tests, round 3: verdict confirm-after-LEGIT,
RULES_UPDATE total-failure fallback, Dhaka hour, hour-boundary
capacity, frozen money-in, INTERNAL hold verdicts, session-end
staleness.  Run: python3 tests/test_engine3.py [base_url]"""
import json
import os
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
FAILS = []
CHECKS = [0]


def post(obj):
    req = urllib.request.Request(BASE + "/decide",
                                 data=json.dumps(obj).encode(),
                                 headers={"Content-Type": "application/json"},
                                 method="POST")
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
CP = {"account_id": "X-1", "bank": "Other Bank", "name": "Payee",
      "first_seen": None}


def start(sid, rules=None, balance=100000, capacity=5, gap=1500,
          accounts=None, night_start="2026-12-10T22:30:00+06:00"):
    cfg = {"night_start": night_start,
           "night_end": "2026-12-11T04:00:00+06:00",
           "hold_capacity_per_hour": capacity,
           "gap_timeout_ms": gap,
           "accounts": accounts or [{"account_id": "A-1", "customer_id": "C-1",
                                     "balance": balance}],
           "rules": rules or {"version": "R-1",
                              "default": {"decision": "APPROVE", "reason": "NONE"},
                              "rules": []}}
    return post({"session_id": sid, "seq": 1, "type": "SESSION_START",
                 "ts": night_start, "received_at": night_start, "config": cfg})


def ev(sid, seq, ts, **kw):
    d = {"session_id": sid, "seq": seq, "ts": ts, "received_at": ts}
    d.update(kw)
    return d


def transfer(sid, seq, ts, amount=1000, cp=None, rail="NPSB", geo="Rajshahi",
             device="D-1", acct="A-1"):
    return ev(sid, seq, ts, type="TRANSFER", customer=CUST, account_id=acct,
              amount=amount, rail=rail, device_id=device, geo=geo,
              counterparty=cp or dict(CP))


def verdict(sid, seq, ts, ref, verdict):
    return ev(sid, seq, ts, type="ANALYST_VERDICT", ref_seq=ref,
              verdict=verdict)


HOLD_BIG = {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [{"id": "R-H", "priority": 10, "enabled": True,
                       "text": "If the amount is 500 Taka or more, hold it for the analysts as an account takeover, and keep checking the rest."}]}
CONFIRMED_RULE = {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"},
                  "rules": [{"id": "R-CF", "priority": 10, "enabled": True,
                             "text": "If the payee is a confirmed fraudster, decline it as mule activity, and keep checking the rest."}]}

# --- 1. FRAUD verdict after LEGIT still confirms the payee ---------------
s, b = start("T3-verdict", rules=CONFIRMED_RULE)
eq("v-start", (s, b["decision"]), (200, "ACK"))
# seq 2: transfer to X-9, held by an update? Use RULES_UPDATE to a HOLD
# ruleset first, so the transfer holds and LEGIT captures it.
s, b = post(ev("T3-verdict", 2, "2026-12-10T22:35:00+06:00",
               type="RULES_UPDATE", rules=HOLD_BIG))
eq("v-update", (s, b["decision"]), (200, "ACK"))
s, b = post(transfer("T3-verdict", 3, "2026-12-10T22:36:00+06:00",
                     amount=5000, cp={"account_id": "X-9", "bank": "B",
                                      "name": "N", "first_seen": None}))
eq("v-hold", b["decision"], "HOLD")
s, b = post(verdict("T3-verdict", 4, "2026-12-10T22:37:00+06:00", 3, "LEGIT"))
eq("v-legit", b["decision"], "ACK")
s, b = post(verdict("T3-verdict", 5, "2026-12-10T22:38:00+06:00", 3, "FRAUD"))
eq("v-fraud-after-legit", b["decision"], "ACK")
# restore the confirmed-fraud ruleset, then a transfer to X-9 declines
s, b = post(ev("T3-verdict", 6, "2026-12-10T22:39:00+06:00",
               type="RULES_UPDATE", rules=CONFIRMED_RULE))
eq("v-update2", (s, b["decision"]), (200, "ACK"))
s, b = post(transfer("T3-verdict", 7, "2026-12-10T22:40:00+06:00",
                     amount=100, cp={"account_id": "X-9", "bank": "B",
                                     "name": "N", "first_seen": None}))
eq("v-confirmed-decline", b["decision"], "DECLINE")
eq("v-confirmed-fact", b["facts"].get("counterparty.confirmed_fraud"), True)

# --- 2. RULES_UPDATE whose every rule fails keeps the old ruleset --------
s, b = start("T3-update-fail", rules=HOLD_BIG)
eq("uf-start", (s, b["decision"]), (200, "ACK"))
s, b = post(transfer("T3-update-fail", 2, "2026-12-10T22:35:00+06:00", amount=900))
eq("uf-hold-before", b["decision"], "HOLD")
garbage = {"version": "R-X", "default": {"decision": "APPROVE", "reason": "NONE"},
           "rules": [{"id": "R-BAD", "priority": 10, "enabled": True,
                      "text": "Blah blah nothing parseable here at all."}]}
s, b = post(ev("T3-update-fail", 3, "2026-12-10T22:36:00+06:00",
               type="RULES_UPDATE", rules=garbage))
eq("uf-ack", (s, b["decision"]), (200, "ACK"))
s, b = post(transfer("T3-update-fail", 4, "2026-12-10T22:37:00+06:00", amount=900))
eq("uf-hold-after", b["decision"], "HOLD")
# partial compile replaces: one bad rule + one good DECLINE rule
mixed = {"version": "R-Y", "default": {"decision": "APPROVE", "reason": "NONE"},
         "rules": [{"id": "R-BAD", "priority": 5, "enabled": True,
                    "text": "Blah blah nothing parseable here at all."},
                   {"id": "R-D", "priority": 10, "enabled": True,
                    "text": "If the amount is 100 Taka or more, decline it as card testing, and keep checking the rest."}]}
s, b = post(ev("T3-update-fail", 5, "2026-12-10T22:38:00+06:00",
               type="RULES_UPDATE", rules=mixed))
eq("uf-ack2", (s, b["decision"]), (200, "ACK"))
s, b = post(transfer("T3-update-fail", 6, "2026-12-10T22:39:00+06:00", amount=900))
eq("uf-decline-after-partial", b["decision"], "DECLINE")
eq("uf-matched", b["matched_rules"], ["R-D"])

# --- 3. Dhaka hour: 00:30 is hour 0, 01:30 is hour 1 ----------------------
from nightwatch.features import DHAKA
from datetime import datetime, timedelta
check("dhaka-offset", datetime(2026, 1, 1, tzinfo=DHAKA).utcoffset() == timedelta(hours=6),
      "DHAKA offset is %r" % (datetime(2026, 1, 1, tzinfo=DHAKA).utcoffset(),))
hour_rules = {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"},
              "rules": [{"id": "R-HR", "priority": 10, "enabled": True,
                         "text": "If the hour a clock in Dhaka showed is 0, hold it for the analysts as an account takeover, and keep checking the rest."}]}
s, b = start("T3-hour", rules=hour_rules)
eq("hr-start", (s, b["decision"]), (200, "ACK"))
s, b = post(transfer("T3-hour", 2, "2026-12-11T00:30:00+06:00", amount=100))
eq("hr-midnight-hold", b["decision"], "HOLD")
eq("hr-fact", b["facts"].get("txn.hour"), 0)
s, b = post(transfer("T3-hour", 3, "2026-12-11T01:30:00+06:00", amount=100))
eq("hr-1am-approve", b["decision"], "APPROVE")
eq("hr-fact1", b["facts"].get("txn.hour"), 1)

# --- 4. Hold capacity resets at the Dhaka hour boundary -------------------
s, b = start("T3-capacity", rules=HOLD_BIG, capacity=1, balance=100000)
eq("cap-start", (s, b["decision"]), (200, "ACK"))
s, b = post(transfer("T3-capacity", 2, "2026-12-10T22:45:00+06:00", amount=1000))
eq("cap-first-hold", b["decision"], "HOLD")
s, b = post(transfer("T3-capacity", 3, "2026-12-10T22:50:00+06:00", amount=1000))
eq("cap-converted", b["decision"], "APPROVE")
eq("cap-converted-reason", b["reason_codes"], ["HOLD_CAPACITY_EXCEEDED"])
eq("cap-converted-matched", b["matched_rules"], ["R-H"])
s, b = post(transfer("T3-capacity", 4, "2026-12-10T23:05:00+06:00", amount=1000))
eq("cap-next-hour-hold", b["decision"], "HOLD")

# --- 5. Money in is credited into a frozen account -------------------------
freeze_rules = {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [{"id": "R-F", "priority": 10, "enabled": True,
                           "text": "If the amount is 500 Taka or more, decline it as an account takeover, freeze the account, and don't check any further rules."}]}
s, b = start("T3-frozen-in", rules=freeze_rules, balance=1000)
eq("fi-start", (s, b["decision"]), (200, "ACK"))
s, b = post(transfer("T3-frozen-in", 2, "2026-12-10T22:35:00+06:00", amount=600))
eq("fi-freeze", b["actions"], [{"type": "FREEZE", "account_id": "A-1"}])
s, b = post(transfer("T3-frozen-in", 3, "2026-12-10T22:36:00+06:00", amount=100))
eq("fi-frozen-decline", b["reason_codes"], ["ACCOUNT_FROZEN"])
s, b = post(ev("T3-frozen-in", 4, "2026-12-10T22:37:00+06:00",
               type="SALARY_CREDIT", customer=CUST, account_id="A-1",
               amount=5000, source="Employer"))
eq("fi-credit-decision", b["decision"], "APPROVE")
eq("fi-credit-balance", b["balance_after"], 6000)

# --- 6. INTERNAL hold: LEGIT credits receiver, FRAUD releases --------------
accts = [{"account_id": "A-1", "customer_id": "C-1", "balance": 10000},
         {"account_id": "A-2", "customer_id": "C-2", "balance": 0}]
s, b = start("T3-internal", rules=HOLD_BIG, accounts=accts)
eq("in-start", (s, b["decision"]), (200, "ACK"))
cp2 = {"account_id": "A-2", "bank": "Byte City Bank", "name": "Self2",
       "first_seen": "2026-01-01"}
s, b = post(transfer("T3-internal", 2, "2026-12-10T22:35:00+06:00", amount=4000,
                     rail="INTERNAL", cp=cp2))
eq("in-hold", b["decision"], "HOLD")
eq("in-hold-bal", b["balance_after"], 6000)
s, b = post(verdict("T3-internal", 3, "2026-12-10T22:36:00+06:00", 2, "LEGIT"))
eq("in-legit", b["decision"], "ACK")
# Drop the HOLD rule, then A-2 holds exactly the credited 4000.
s, b = post(ev("T3-internal", 4, "2026-12-10T22:37:00+06:00",
               type="RULES_UPDATE",
               rules={"version": "R-0", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []}))
eq("in-update", (s, b["decision"]), (200, "ACK"))
s, b = post(ev("T3-internal", 5, "2026-12-10T22:38:00+06:00",
               type="BILL_PAY", customer=dict(CUST, id="C-2"),
               account_id="A-2", amount=4000, biller_category="ELECTRICITY"))
eq("in-receiver-credit", b["decision"], "APPROVE")
eq("in-receiver-bal", b["balance_after"], 0)
# Second night: FRAUD releases the reservation back to the sender.
s, b = start("T3-internal2", rules=HOLD_BIG, accounts=accts)
s, b = post(transfer("T3-internal2", 2, "2026-12-10T22:35:00+06:00", amount=4000,
                     rail="INTERNAL", cp=cp2))
eq("in2-hold", b["decision"], "HOLD")
s, b = post(verdict("T3-internal2", 3, "2026-12-10T22:36:00+06:00", 2, "FRAUD"))
s, b = post(transfer("T3-internal2", 4, "2026-12-10T22:37:00+06:00", amount=400))
eq("in2-released", b["decision"], "APPROVE")
eq("in2-released-bal", b["balance_after"], 9600)

# --- 7. SESSION_END: duplicates replay, new events are stale ---------------
s, b = start("T3-end")
eq("end-start", (s, b["decision"]), (200, "ACK"))
s, dup = post({"session_id": "T3-end", "seq": 1, "type": "SESSION_START",
               "ts": "2026-12-10T22:30:00+06:00",
               "received_at": "2026-12-10T22:30:00+06:00",
               "config": {"night_start": "2026-12-10T22:30:00+06:00",
                          "night_end": "2026-12-11T04:00:00+06:00",
                          "hold_capacity_per_hour": 5, "gap_timeout_ms": 1500,
                          "accounts": [{"account_id": "A-1", "customer_id": "C-1",
                                        "balance": 100000}],
                          "rules": {"version": "R-1",
                                    "default": {"decision": "APPROVE", "reason": "NONE"},
                                    "rules": []}}})
eq("end-dup-start", (s, dup), (200, b))
s, b = post(ev("T3-end", 2, "2026-12-10T22:35:00+06:00", type="SESSION_END"))
eq("end-ack", (s, b["decision"]), (200, "ACK"))
end_body = b
s, b = post(transfer("T3-end", 3, "2026-12-10T22:36:00+06:00", amount=100))
eq("end-stale", (s, b), (409, {"error": "STALE_SEQ"}))
s, b2 = post(ev("T3-end", 2, "2026-12-10T22:35:00+06:00", type="SESSION_END"))
eq("end-dup-replay", (s, b2), (200, end_body))

# --- 8. Colon list rule end-to-end -------------------------------------------
list_rules = {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"},
              "rules": [{"id": "R-L", "priority": 10, "enabled": True,
                         "text": 'If the rail is one of: "NPSB", "RTGS", hold it as mule activity, and keep checking the rest.'}]}
s, b = start("T3-list", rules=list_rules)
s, b = post(transfer("T3-list", 2, "2026-12-10T22:35:00+06:00", amount=100, rail="RTGS"))
eq("list-hold", b["decision"], "HOLD")
s, b = post(transfer("T3-list", 3, "2026-12-10T22:36:00+06:00", amount=100, rail="BEFTN"))
eq("list-approve", b["decision"], "APPROVE")

if __name__ == "__main__":
    if FAILS:
        print("FAILURES: %d / %d checks" % (len(FAILS), CHECKS[0]))
        for f in FAILS:
            print(" -", f)
        sys.exit(1)
    print("test_engine3: %d checks, 0 fails" % CHECKS[0])
