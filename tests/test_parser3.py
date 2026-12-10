#!/usr/bin/env python3
"""Parser unit tests, round 3: wording variants found in the second
proofread of the Rule Language (lists with a colon, payee-newness
phrasings, outcome-first two-sentence rules, strict-type traps).
Run: python3 tests/test_parser3.py"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from nightwatch.ruleparser import compile_ruleset, eval_condition

FAILS = []


def _rs(text):
    return compile_ruleset({
        "version": "T", "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [{"id": "R1", "priority": 10, "enabled": True, "text": text}],
    })


def check(name, text, facts, want):
    rs = _rs(text)
    if not rs.rules:
        FAILS.append("%s: rule did not compile: %r" % (name, text))
        return
    got = eval_condition(rs.rules[0].when, lambda k: facts.get(k))
    if got != want:
        FAILS.append("%s: got %s want %s\n  text=%r\n  when=%r\n  facts=%r"
                     % (name, got, want, text, rs.rules[0].when, facts))


def check_tree(name, text, want_when):
    rs = _rs(text)
    if not rs.rules:
        FAILS.append("%s: rule did not compile: %r" % (name, text))
        return
    if rs.rules[0].when != want_when:
        FAILS.append("%s: tree got %r want %r\n  text=%r"
                     % (name, rs.rules[0].when, want_when, text))


def check_outcome(name, text, want):
    rs = _rs(text)
    if not rs.rules:
        FAILS.append("%s: rule did not compile: %r" % (name, text))
        return
    r = rs.rules[0]
    got = (r.decision, r.reason, r.freeze, r.stop)
    if got != want:
        FAILS.append("%s: outcome got %r want %r\n  text=%r"
                     % (name, got, want, text))


# --- lists: colon directly after "one of" / "none of" ----------------------
check("list-colon", 'If the rail is one of: "NPSB", "RTGS", hold it as mule activity, and keep checking the rest.',
      {"event.rail": "RTGS"}, True)
check("list-colon2", 'If the rail is one of: "NPSB", "RTGS", hold it as mule activity, and keep checking the rest.',
      {"event.rail": "BEFTN"}, False)
check("list-colon-single", 'If the rail is one of: "NPSB", hold it as mule activity, and keep checking the rest.',
      {"event.rail": "NPSB"}, True)
check("none-colon", 'If the rail is none of: "NPSB", "RTGS", hold it as mule activity, and keep checking the rest.',
      {"event.rail": "BEFTN"}, True)
check("none-colon2", 'If the rail is none of: "NPSB", "RTGS", hold it as mule activity, and keep checking the rest.',
      {"event.rail": "NPSB"}, False)
check("list-mixed-types", 'If the rail is one of: "NPSB", 1, hold it as mule activity, and keep checking the rest.',
      {"event.rail": "NPSB"}, True)
check("list-mixed-types2", 'If the rail is one of: "NPSB", 1, hold it as mule activity, and keep checking the rest.',
      {"event.rail": "RTGS"}, False)
check("list-mixed-types3", 'If the rail is one of: "NPSB", 1, hold it as mule activity, and keep checking the rest.',
      {"event.rail": 1}, True)
check("not-in-mixed", 'If the rail is none of: 1, 2, hold it as mule activity, and keep checking the rest.',
      {"event.rail": "NPSB"}, True)
check("contains-colon-no-these", 'If the memo contains any of: "urgent", hold it as a social engineering scam, and keep checking the rest.',
      {"event.memo": "URGENT payment"}, True)

# --- payee newness: transfer lead-ins and standalone phrasings -------------
check("new-payee-leadin", 'If it is a transfer to a new payee, hold it as an account takeover, and keep checking the rest.',
      {"counterparty.is_new": True}, True)
check("new-payee-leadin2", 'If it is a transfer to a new payee, hold it as an account takeover, and keep checking the rest.',
      {"counterparty.is_new": False}, False)
check("never-paid-customer", 'If the customer has never paid this payee before, hold it as an account takeover, and keep checking the rest.',
      {"counterparty.is_new": True}, True)
check("paid-before-customer", 'If the customer has paid this payee before, hold it as an account takeover, and keep checking the rest.',
      {"counterparty.is_new": False}, True)
check("paid-before-customer2", 'If the customer has paid this payee before, hold it as an account takeover, and keep checking the rest.',
      {"counterparty.is_new": True}, False)
check("never-been-paid", 'If the payee has never been paid before, hold it as an account takeover, and keep checking the rest.',
      {"counterparty.is_new": True}, True)
check("been-paid", 'If the payee has been paid before, hold it as an account takeover, and keep checking the rest.',
      {"counterparty.is_new": False}, True)
check("first-time-paid", 'If it is the first time the customer has paid this payee, hold it as an account takeover, and keep checking the rest.',
      {"counterparty.is_new": True}, True)
check("not-new", 'If the payee is not new, hold it as an account takeover, and keep checking the rest.',
      {"counterparty.is_new": False}, True)
check("new-eq-false", 'If whether the payee is new equals false, hold it as an account takeover, and keep checking the rest.',
      {"counterparty.is_new": False}, True)
check("confirmed-leadin", 'If it is a transfer to a confirmed fraudster, decline it as mule activity, and keep checking the rest.',
      {"counterparty.confirmed_fraud": True}, True)

# --- outcome-first, two sentences, no when/if ------------------------------
check("outcome-first-2sent", 'Decline it as an account takeover and freeze the account. The customer\'s SIM was swapped 30 minutes ago or less, and keep checking the rest.',
      {"f.mins_since_sim_swap": 10}, True)
check("outcome-first-2sent2", 'Decline it as an account takeover and freeze the account. The customer\'s SIM was swapped 30 minutes ago or less, and keep checking the rest.',
      {"f.mins_since_sim_swap": 31}, False)
check("outcome-first-2sent3", 'Hold it for the analysts as an account takeover, and keep checking the rest. The customer has failed to log in 2 or more times in the 25 minutes before this event.',
      {"f.failed_25m": 2}, True)
check_outcome("outcome-first-2sent-outcome", 'Decline it as an account takeover and freeze the account. The customer\'s SIM was swapped 30 minutes ago or less, and keep checking the rest.',
              ("DECLINE", "ACCOUNT_TAKEOVER", True, False))

# --- strict types (Rule Language SS1.4) --------------------------------------
check("neq-type-mismatch", 'If whether the payee is new is not equal to the number 1, hold it as an account takeover, and keep checking the rest.',
      {"counterparty.is_new": True}, False)
check("eq-type-mismatch", 'If whether the payee is new equals the number 1, hold it as an account takeover, and keep checking the rest.',
      {"counterparty.is_new": True}, False)
check("neq-same-type", 'If whether the payee is new is not equal to false, hold it as an account takeover, and keep checking the rest.',
      {"counterparty.is_new": True}, True)
check("gt-bool-fact", 'If whether the payee is new is more than 0, hold it as an account takeover, and keep checking the rest.',
      {"counterparty.is_new": True}, False)
check("contains-nonstring", 'If the amount contains any of these, ignoring case: "1", hold it as an account takeover, and keep checking the rest.',
      {"event.amount": 100}, False)
check("contains-empty-string", 'If the memo contains any of these, ignoring case: "", hold it as a social engineering scam, and keep checking the rest.',
      {"event.memo": "anything"}, True)
check("contains-empty-string-missing", 'If the memo contains any of these, ignoring case: "", hold it as a social engineering scam, and keep checking the rest.',
      {}, False)
check("empty-string-present", 'If the memo is "", hold it as a social engineering scam, and keep checking the rest.',
      {"event.memo": ""}, True)
check("empty-string-not-missing", 'If the memo is missing or null, hold it as a social engineering scam, and keep checking the rest.',
      {"event.memo": ""}, False)
check("unknown-fact-missing", "If the customer's risk score is missing or null, hold it as an account takeover, and keep checking the rest.",
      {}, True)
check("unknown-fact-eq", "If the customer's risk score is 5 or more, hold it as an account takeover, and keep checking the rest.",
      {}, False)
check("big-number", "If the amount is 9007199254740993 or more, hold it as mule activity, and keep checking the rest.",
      {"event.amount": 9007199254740993}, True)

# --- windows: defined vs undefined, failed-login 25m -------------------------
check_tree("unknown-window-40m", "If the account has already sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 40 minutes before this one, hold it as an account takeover, and keep checking the rest.",
           {"fact": "f.out_count_40m", "op": "gte", "value": 1})
check("failed-25m", "If the customer has failed to log in 3 or more times in the 25 minutes before this event, hold it as an account takeover, and keep checking the rest.",
      {"f.failed_25m": 3}, True)
check("failed-25m-missing", "If the customer has failed to log in 3 or more times in the 25 minutes before this event, hold it as an account takeover, and keep checking the rest.",
      {"f.failed_logins_25m": 3}, False)
check("not-group-list", 'If it is not the case that the amount is 100 Taka or more and the rail is one of: "NPSB", hold it as mule activity, and keep checking the rest.',
      {"event.amount": 50, "event.rail": "RTGS"}, True)
check("not-group-list2", 'If it is not the case that the amount is 100 Taka or more and the rail is one of: "NPSB", hold it as mule activity, and keep checking the rest.',
      {"event.amount": 500, "event.rail": "NPSB"}, False)
check("event-type", "If this event is a transfer, and the amount is 1000 Taka or more, hold it as mule activity, and keep checking the rest.",
      {"event.type": "TRANSFER", "event.amount": 1000}, True)

if __name__ == "__main__":
    if FAILS:
        print("FAILURES: %d" % len(FAILS))
        for f in FAILS:
            print(" -", f)
        sys.exit(1)
    print("test_parser3: 0 failures")
