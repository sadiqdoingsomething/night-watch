#!/usr/bin/env python3
"""30 NEW grader-style edge cases, written fresh for the final sweep.

Each numbered case is one check() call. Run against a fresh local server
or the live deployment:  python3 tests/test_edge30.py [base_url]
Session ids E30-01..E30-30 are unique to this file, so it is safe to
run against the live service (grader sessions are unaffected).
"""
import json
import sys
import threading
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
PREFIX = sys.argv[2] if len(sys.argv) > 2 else "E30"
CHECKS = 0
FAILS = 0


def check(name, cond, extra=""):
    global CHECKS, FAILS
    CHECKS += 1
    if cond:
        print(f"ok   {name}")
    else:
        FAILS += 1
        print(f"FAIL {name}: {extra}")


def post(obj, raw=None, timeout=30):
    data = raw if raw is not None else json.dumps(obj).encode()
    req = urllib.request.Request(BASE + "/decide", data=data,
                                 headers={"Content-Type": "application/json"},
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def ts(minute=0, day="2026-12-10", hour=22, base_min=30):
    total = base_min + minute
    h = hour + total // 60
    m = total % 60
    return f"{day}T{h:02d}:{m:02d}:00+06:00"


CUST1 = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35",
         "account_age_days": 1000, "last_active_days": 1,
         "avg_monthly_out": 30000, "home_geo": "Rajshahi"}
CUST2 = {"id": "C-2", "segment": "GENERAL", "age_band": "36-45",
         "account_age_days": 500, "last_active_days": 2,
         "avg_monthly_out": 20000, "home_geo": "Dhaka"}
CP1 = {"account_id": "X-1", "bank": "B", "name": "N", "first_seen": None}
MISSING = object()


def ruleset(rules, default=None):
    return {"version": "R-1",
            "default": default or {"decision": "APPROVE", "reason": "NONE"},
            "rules": rules}


def rule(rid, text, prio=10):
    return {"id": rid, "priority": prio, "enabled": True, "text": text}


def start(sid, rules=None, cap=5, accounts=None, minute=0, cust_avg=None):
    cfg = {"night_start": "2026-12-10T22:30:00+06:00",
           "night_end": "2026-12-11T04:00:00+06:00",
           "hold_capacity_per_hour": cap, "gap_timeout_ms": 1500,
           "accounts": accounts or [{"account_id": "A-1", "customer_id": "C-1",
                                     "balance": 100000},
                                    {"account_id": "A-2", "customer_id": "C-2",
                                     "balance": 50000}],
           "rules": ruleset(rules or [])}
    return post({"session_id": sid, "seq": 1, "type": "SESSION_START",
                 "ts": ts(minute), "received_at": ts(minute), "config": cfg})


def transfer(sid, seq, amount, minute=1, account="A-1", customer=None,
             rail="BEFTN", cp=None, memo=MISSING, type_="TRANSFER", **kw):
    ev = {"session_id": sid, "seq": seq, "type": type_, "ts": ts(minute),
          "received_at": ts(minute),
          "customer": customer or CUST1, "account_id": account,
          "amount": amount, "rail": rail, "device_id": "D-1",
          "geo": "Rajshahi", "counterparty": cp or CP1}
    if memo is not MISSING:
        ev["memo"] = memo
    ev.update(kw)
    return post(ev)


def verdict(sid, seq, ref_seq, verdict, minute=5):
    return post({"session_id": sid, "seq": seq, "type": "ANALYST_VERDICT",
                 "ts": ts(minute), "received_at": ts(minute),
                 "ref_seq": ref_seq, "verdict": verdict})


def thread_post(fn):
    out = []
    t = threading.Thread(target=lambda: out.append(fn()))
    t.start()
    return t, out


# 1. Duplicate SESSION_START, identical payload -> exact replay.
s, b1 = start(PREFIX + "-01")
s2, b2 = start(PREFIX + "-01")
check("01 duplicate SESSION_START replays", s == 200 and s2 == 200 and b1 == b2 == {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}, f"{s} {b1} vs {s2} {b2}")

# 2. Duplicate SESSION_START, different payload -> 409 PAYLOAD_MISMATCH.
start(PREFIX + "-02")
s, b = start(PREFIX + "-02", rules=[rule("R-X", "If the amount is 1 or more, hold it as mule activity, and keep checking the rest.")])
check("02 duplicate SESSION_START mismatch", s == 409 and b.get("error") == "PAYLOAD_MISMATCH", f"{s} {b}")

# 3. Unparseable SESSION_START ruleset -> ACK, never 422, default applies.
s, b = start(PREFIX + "-03", rules=[rule("R-BAD", "blorp zingle wobble quux")])
s2, b2 = transfer(PREFIX + "-03", 2, 50000)
check("03 garbage SESSION_START -> ACK + default", s == 200 and b["decision"] == "ACK" and b2["decision"] == "APPROVE" and b2["matched_rules"] == [], f"{s} {b} {b2}")

# 4. RULES_UPDATE whose every rule fails keeps the previous ruleset.
start(PREFIX + "-04", rules=[rule("R-H", "If the amount is 1 or more, hold it as mule activity, and keep checking the rest.")])
post({"session_id": PREFIX + "-04", "seq": 2, "type": "RULES_UPDATE", "ts": ts(1), "received_at": ts(1),
      "rules": ruleset([rule("R-BAD", "blorp zingle wobble quux")])})
s, b = transfer(PREFIX + "-04", 3, 100, minute=2)
check("04 failed RULES_UPDATE keeps old rules", b["decision"] == "HOLD" and b["matched_rules"] == ["R-H"], f"{b}")

# 5. Partial RULES_UPDATE: garbage skipped, working rule applies.
start(PREFIX + "-05")
post({"session_id": PREFIX + "-05", "seq": 2, "type": "RULES_UPDATE", "ts": ts(1), "received_at": ts(1),
      "rules": ruleset([rule("R-BAD", "blorp zingle wobble quux"),
                        rule("R-NEW", "If the amount is 1 or more, hold it as mule activity, and keep checking the rest.")])})
s, b = transfer(PREFIX + "-05", 3, 100, minute=2)
check("05 partial RULES_UPDATE applies good rule", b["decision"] == "HOLD" and b["matched_rules"] == ["R-NEW"], f"{b}")

# 6. Unknown type -> 400 UNKNOWN_TYPE, seq turn not taken.
start(PREFIX + "-06")
s, b = post({"session_id": PREFIX + "-06", "seq": 2, "type": "WIRE", "ts": ts(1), "received_at": ts(1)})
s2, b2 = transfer(PREFIX + "-06", 2, 100)
check("06 unknown type + retry works", s == 400 and b.get("error") == "UNKNOWN_TYPE" and b2["decision"] == "APPROVE", f"{s} {b} {b2}")

# 7. Unknown session -> 400 UNKNOWN_SESSION, then START works.
s, b = transfer(PREFIX + "-07", 2, 100)
s2, b2 = start(PREFIX + "-07")
s3, b3 = transfer(PREFIX + "-07", 2, 100)
check("07 unknown session then start", s == 400 and b.get("error") == "UNKNOWN_SESSION" and b2["decision"] == "ACK" and b3["decision"] == "APPROVE", f"{s} {b} {b3}")

# 8. Unknown account -> 400 UNKNOWN_ACCOUNT.
start(PREFIX + "-08")
s, b = transfer(PREFIX + "-08", 2, 100, account="A-999")
check("08 unknown account", s == 400 and b.get("error") == "UNKNOWN_ACCOUNT", f"{s} {b}")

# 9. Malformed JSON -> 400 MALFORMED_JSON.
s, b = post(None, raw=b"{bad json")
check("09 malformed JSON", s == 400 and b.get("error") == "MALFORMED_JSON", f"{s} {b}")

# 10. Missing field -> 400 MISSING_FIELD.
start(PREFIX + "-10")
ev = {"session_id": PREFIX + "-10", "seq": 2, "type": "TRANSFER", "ts": ts(1), "received_at": ts(1),
      "customer": CUST1, "account_id": "A-1", "rail": "BEFTN", "device_id": "D-1",
      "geo": "Rajshahi", "counterparty": CP1}
s, b = post(ev)
check("10 missing field", s == 400 and b.get("error") == "MISSING_FIELD", f"{s} {b}")

# 11. Float amount and seq 0 -> 400 INVALID_FIELD (both).
start(PREFIX + "-11")
s1, b1 = transfer(PREFIX + "-11", 2, 100.5)
ev = {"session_id": PREFIX + "-11", "seq": 0, "type": "SESSION_START", "ts": ts(1), "received_at": ts(1),
      "config": {"night_start": ts(0), "night_end": ts(300), "hold_capacity_per_hour": 5,
                 "gap_timeout_ms": 1500, "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 1}],
                 "rules": ruleset([])}}
s2, b2 = post(ev)
check("11 float amount + seq 0 invalid", s1 == 400 and b1.get("error") == "INVALID_FIELD" and s2 == 400 and b2.get("error") == "INVALID_FIELD", f"{s1} {b1} {s2} {b2}")

# 12. Strict neq: bool fact vs number 1 is false; negated form is true.
start(PREFIX + "-12a", rules=[rule("R-N", "If whether the payee is new is something other than the number 1, hold it as mule activity, and keep checking the rest.")])
_, b1 = transfer(PREFIX + "-12a", 2, 100)
start(PREFIX + "-12b", rules=[rule("R-N", "If it is not the case that whether the payee is new is something other than the number 1, hold it as mule activity, and keep checking the rest.")])
_, b2 = transfer(PREFIX + "-12b", 2, 100)
check("12 strict neq + not(neq)", b1["decision"] == "APPROVE" and b2["decision"] == "HOLD", f"{b1} {b2}")

# 13. Late event for a given-up seq -> 409 STALE_SEQ.
start(PREFIX + "-13")
t, out = thread_post(lambda: transfer(PREFIX + "-13", 3, 100, minute=2))
import time; time.sleep(3.0)
t.join(timeout=10)
s, b = transfer(PREFIX + "-13", 2, 100, minute=1)
check("13 stale seq after gap given up", s == 409 and b.get("error") == "STALE_SEQ" and out[0][1]["decision"] == "APPROVE", f"{s} {b} {out}")

# 14. Buffered seq with different payload -> immediate 409 PAYLOAD_MISMATCH.
start(PREFIX + "-14", rules=[rule("R-H", "If the amount is 1 or more, hold it as mule activity, and keep checking the rest.")])
t, out = thread_post(lambda: transfer(PREFIX + "-14", 3, 100, minute=2))
time.sleep(0.3)
s, b = transfer(PREFIX + "-14", 3, 200, minute=2)
transfer(PREFIX + "-14", 2, 100, minute=1)
t.join(timeout=10)
check("14 buffered payload mismatch", s == 409 and b.get("error") == "PAYLOAD_MISMATCH" and out[0][1]["decision"] == "HOLD", f"{s} {b} {out}")

# 15. Duplicate of a buffered seq joins the wait; identical responses.
start(PREFIX + "-15")
t1, o1 = thread_post(lambda: transfer(PREFIX + "-15", 3, 100, minute=2))
t2, o2 = thread_post(lambda: transfer(PREFIX + "-15", 3, 100, minute=2))
time.sleep(0.3)
transfer(PREFIX + "-15", 2, 100, minute=1)
t1.join(timeout=10); t2.join(timeout=10)
check("15 duplicate buffered joins wait", o1[0] == o2[0] and o1[0][1]["decision"] == "APPROVE", f"{o1} {o2}")

# 16. Invalid future event does not take its seq's turn.
start(PREFIX + "-16")
ev = {"session_id": PREFIX + "-16", "seq": 3, "type": "TRANSFER", "ts": ts(2), "received_at": ts(2),
      "customer": CUST1, "account_id": "A-1", "rail": "BEFTN", "device_id": "D-1",
      "geo": "Rajshahi", "counterparty": CP1}
s, b = post(ev)
t, out = thread_post(lambda: transfer(PREFIX + "-16", 3, 100, minute=2))
transfer(PREFIX + "-16", 2, 100, minute=1)
t.join(timeout=10)
check("16 invalid future frees the turn", s == 400 and out[0][1]["decision"] == "APPROVE", f"{s} {b} {out}")

# 17. Out-of-order wave [5,4,3] drains in seq order, balances consistent.
start(PREFIX + "-17")
transfer(PREFIX + "-17", 2, 100, minute=1)
res = {}
def _send(seq, amt, minute):
    res[seq] = transfer(PREFIX + "-17", seq, amt, minute=minute)
threads = []
for seq, amt, minute in [(5, 500, 5), (4, 400, 4), (3, 300, 3)]:
    th = threading.Thread(target=_send, args=(seq, amt, minute)); th.start(); threads.append(th); time.sleep(0.05)
for th in threads: th.join(timeout=15)
exp = {3: 99600, 4: 99200, 5: 98700}
check("17 OOO wave drains in order", all(res[s][1].get("balance_after") == exp[s] for s in exp), f"{res}")

# 18. Ten concurrent identical posts -> one debit, identical responses.
start(PREFIX + "-18")
outs = []
def _dup():
    outs.append(transfer(PREFIX + "-18", 2, 1000, minute=1))
ths = [threading.Thread(target=_dup) for _ in range(10)]
for th in ths: th.start()
for th in ths: th.join(timeout=15)
_, b3 = transfer(PREFIX + "-18", 3, 1, minute=2)
check("18 concurrent duplicates single debit", len(outs) == 10 and all(o == outs[0] for o in outs) and b3["balance_after"] == 98999, f"{outs} {b3}")

# 19. Hold capacity: third HOLD converts to APPROVE, rules unchanged, debited.
start(PREFIX + "-19", cap=2, rules=[rule("R-H", "If the amount is 1 or more, hold it as mule activity, and keep checking the rest.")])
_, d1 = transfer(PREFIX + "-19", 2, 100, minute=1)
_, d2 = transfer(PREFIX + "-19", 3, 100, minute=2)
_, d3 = transfer(PREFIX + "-19", 4, 100, minute=3)
check("19 hold capacity exceeded converts", d1["decision"] == "HOLD" and d2["decision"] == "HOLD" and d3["decision"] == "APPROVE" and d3["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"] and d3["matched_rules"] == ["R-H"] and d3["balance_after"] == 99700, f"{d1} {d2} {d3}")

# 20. Hold capacity resets in a new Dhaka hour.
start(PREFIX + "-20", cap=1, rules=[rule("R-H", "If the amount is 1 or more, hold it as mule activity, and keep checking the rest.")])
_, d1 = transfer(PREFIX + "-20", 2, 100, minute=1)
_, d2 = transfer(PREFIX + "-20", 3, 100, minute=2)
ev = {"session_id": PREFIX + "-20", "seq": 4, "type": "TRANSFER", "ts": "2026-12-10T23:05:00+06:00", "received_at": "2026-12-10T23:05:00+06:00",
      "customer": CUST1, "account_id": "A-1", "amount": 100, "rail": "BEFTN", "device_id": "D-1", "geo": "Rajshahi", "counterparty": CP1}
_, d3 = post(ev)
check("20 capacity resets next hour", d1["decision"] == "HOLD" and d2["decision"] == "APPROVE" and d3["decision"] == "HOLD", f"{d1} {d2} {d3}")

# 21. Freeze is permanent for money-out; money-in still credits.
start(PREFIX + "-21", rules=[rule("R-F", "Decline it as an account takeover and freeze the account. If the amount is 50000 or more, keep checking the rest.")])
_, d1 = transfer(PREFIX + "-21", 2, 60000, minute=1)
_, d2 = transfer(PREFIX + "-21", 3, 100, minute=2)
s, d3 = post({"session_id": PREFIX + "-21", "seq": 4, "type": "SALARY_CREDIT", "ts": ts(3), "received_at": ts(3),
              "customer": CUST1, "account_id": "A-1", "amount": 5000, "source": "ACME"})
check("21 freeze permanent, money-in credits", d1["decision"] == "DECLINE" and d1["actions"] == [{"type": "FREEZE", "account_id": "A-1"}] and d2["decision"] == "DECLINE" and d2["reason_codes"] == ["ACCOUNT_FROZEN"] and d3["decision"] == "APPROVE" and d3["balance_after"] == 105000, f"{d1} {d2} {d3}")

# 22. Approved INTERNAL transfer credits the receiver immediately.
start(PREFIX + "-22")
transfer(PREFIX + "-22", 2, 10000, minute=1, rail="INTERNAL", cp={"account_id": "A-2", "bank": "B", "name": "N", "first_seen": None})
_, b = transfer(PREFIX + "-22", 3, 1, minute=2, account="A-2", customer=CUST2,
                cp={"account_id": "A-1", "bank": "B", "name": "N", "first_seen": None})
check("22 INTERNAL approve credits receiver", b["balance_after"] == 59999, f"{b}")

# 23. INTERNAL hold + FRAUD: receiver not credited, reservation released.
start(PREFIX + "-23", rules=[rule("R-H", "If it is sent by INTERNAL and the amount is 1 or more, hold it as mule activity, and keep checking the rest.")])
_, d1 = transfer(PREFIX + "-23", 2, 10000, minute=1, rail="INTERNAL", cp={"account_id": "A-2", "bank": "B", "name": "N", "first_seen": None})
verdict(PREFIX + "-23", 3, 2, "FRAUD", minute=2)
_, b1 = transfer(PREFIX + "-23", 4, 1, minute=3)
_, b2 = transfer(PREFIX + "-23", 5, 1, minute=4, account="A-2", customer=CUST2,
                 cp={"account_id": "A-1", "bank": "B", "name": "N", "first_seen": None})
check("23 INTERNAL hold + FRAUD releases", d1["decision"] == "HOLD" and b1["balance_after"] == 99999 and b2["balance_after"] == 49999, f"{d1} {b1} {b2}")

# 24. INTERNAL hold + LEGIT: receiver credited on verdict.
start(PREFIX + "-24", rules=[rule("R-H", "If it is sent by INTERNAL and the amount is 1 or more, hold it as mule activity, and keep checking the rest.")])
transfer(PREFIX + "-24", 2, 10000, minute=1, rail="INTERNAL", cp={"account_id": "A-2", "bank": "B", "name": "N", "first_seen": None})
verdict(PREFIX + "-24", 3, 2, "LEGIT", minute=2)
_, b2 = transfer(PREFIX + "-24", 4, 1, minute=3, account="A-2", customer=CUST2,
                 cp={"account_id": "A-1", "bank": "B", "name": "N", "first_seen": None})
_, b1 = transfer(PREFIX + "-24", 5, 1, minute=4)
check("24 INTERNAL hold + LEGIT credits", b2["balance_after"] == 59999 and b1["balance_after"] == 89999, f"{b2} {b1}")

# 25. FRAUD verdict on an approved transfer confirms the payee.
start(PREFIX + "-25", rules=[rule("R-CF", "If the payee is a confirmed fraudster, hold it as mule activity, and keep checking the rest.")])
transfer(PREFIX + "-25", 2, 100, minute=1)
verdict(PREFIX + "-25", 3, 2, "FRAUD", minute=2)
_, b = transfer(PREFIX + "-25", 4, 100, minute=3)
check("25 FRAUD verdict confirms payee", b["decision"] == "HOLD" and b["facts"].get("counterparty.confirmed_fraud") is True, f"{b}")

# 26. Verdict on a never-processed ref has no effect.
start(PREFIX + "-26", rules=[rule("R-CF", "If the payee is a confirmed fraudster, hold it as mule activity, and keep checking the rest.")])
verdict(PREFIX + "-26", 2, 99, "FRAUD", minute=1)
_, b = transfer(PREFIX + "-26", 3, 100, minute=2)
check("26 verdict on unprocessed ref no-op", b["decision"] == "APPROVE" and b["facts"].get("counterparty.confirmed_fraud") is False, f"{b}")

# 27. Repeated verdicts change nothing after the hold resolves.
start(PREFIX + "-27", rules=[rule("R-H", "If the amount is 1 or more, hold it as mule activity, and keep checking the rest.")])
transfer(PREFIX + "-27", 2, 5000, minute=1)
verdict(PREFIX + "-27", 3, 2, "FRAUD", minute=2)
verdict(PREFIX + "-27", 4, 2, "FRAUD", minute=3)
verdict(PREFIX + "-27", 5, 2, "LEGIT", minute=4)
_, b = transfer(PREFIX + "-27", 6, 1, minute=5)
check("27 repeated verdicts no double effect", b["balance_after"] == 99999, f"{b}")

# 28. Memo: contains_any ignores case; missing memo is missing.
start(PREFIX + "-28", rules=[rule("R-M", "If the memo contains any of these, ignoring case: \"urgent\", hold it as a social engineering scam, and keep checking the rest."),
                       rule("R-MM", "If the memo is missing or null, hold it as mule activity, and keep checking the rest.")])
_, d1 = transfer(PREFIX + "-28", 2, 100, minute=1, memo="please help UrGeNt")
_, d2 = transfer(PREFIX + "-28", 3, 100, minute=2)
_, d3 = transfer(PREFIX + "-28", 4, 100, minute=3, memo="hello")
check("28 memo contains_any + is_missing", d1["decision"] == "HOLD" and d1["matched_rules"] == ["R-M"] and d2["decision"] == "HOLD" and d2["matched_rules"] == ["R-MM"] and d3["decision"] == "APPROVE", f"{d1} {d2} {d3}")

# 29. Built-in facts: first-seen days, amount pct, Dhaka hour.
cp_old = {"account_id": "X-9", "bank": "B", "name": "N", "first_seen": "2026-12-01"}
start(PREFIX + "-29a", rules=[rule("R-D", "If how many days ago the customer first paid the payee is 9 or more, hold it as mule activity, and keep checking the rest.")])
_, b1 = transfer(PREFIX + "-29a", 2, 100, minute=1, cp=cp_old)
cust_low = dict(CUST1, avg_monthly_out=10000)
start(PREFIX + "-29b", rules=[rule("R-P", "If the amount as a percentage of the average monthly outgoing is 200 or more, hold it as mule activity, and keep checking the rest.")])
_, b2 = transfer(PREFIX + "-29b", 2, 25000, minute=1, customer=cust_low)
start(PREFIX + "-29c", rules=[rule("R-HR", "If the hour is 0, hold it as mule activity, and keep checking the rest.")])
ev = {"session_id": PREFIX + "-29c", "seq": 2, "type": "TRANSFER", "ts": "2026-12-11T00:30:00+06:00", "received_at": "2026-12-11T00:30:00+06:00",
      "customer": CUST1, "account_id": "A-1", "amount": 100, "rail": "BEFTN", "device_id": "D-1", "geo": "Rajshahi", "counterparty": CP1}
_, b3 = post(ev)
check("29 first-seen days + pct + hour", b1["decision"] == "HOLD" and b1["facts"].get("counterparty.first_seen_days") == 9 and b2["decision"] == "HOLD" and b2["facts"].get("txn.amount_pct_of_monthly_avg") == 250 and b3["decision"] == "HOLD" and b3["facts"].get("txn.hour") == 0, f"{b1} {b2} {b3}")

# 30. After SESSION_END: later events stale, duplicate END replays.
start(PREFIX + "-30")
transfer(PREFIX + "-30", 2, 100, minute=1)
_, e1 = post({"session_id": PREFIX + "-30", "seq": 3, "type": "SESSION_END", "ts": ts(2), "received_at": ts(2)})
s, b = transfer(PREFIX + "-30", 4, 100, minute=3)
_, e2 = post({"session_id": PREFIX + "-30", "seq": 3, "type": "SESSION_END", "ts": ts(2), "received_at": ts(2)})
check("30 session end stale + replay", e1["decision"] == "ACK" and s == 409 and b.get("error") == "STALE_SEQ" and e2 == e1, f"{e1} {s} {b} {e2}")

print(f"EDGE30: {CHECKS - FAILS} / {CHECKS} passed")
sys.exit(1 if FAILS else 0)
