#!/usr/bin/env python3
"""Parser unit tests: spoken rule -> compiled condition, evaluated
against hand-built facts.  Run: python3 tests/test_parser.py"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from nightwatch.ruleparser import compile_ruleset, eval_condition

FAILS = []


def check(name, text, facts, want):
    rs = compile_ruleset({
        "version": "T", "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [{"id": "R1", "priority": 10, "enabled": True, "text": text}],
    })
    if not rs.rules:
        FAILS.append("%s: rule did not compile: %r" % (name, text))
        return
    got = eval_condition(rs.rules[0].when, lambda k: facts.get(k))
    if got != want:
        FAILS.append("%s: got %s want %s\n  text=%r\n  when=%r\n  facts=%r"
                     % (name, got, want, text, rs.rules[0].when, facts))


def check_outcome(name, text, want_dec, want_reason, want_freeze, want_stop):
    rs = compile_ruleset({
        "version": "T", "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [{"id": "R1", "priority": 10, "enabled": True, "text": text}],
    })
    if not rs.rules:
        FAILS.append("%s: rule did not compile: %r" % (name, text))
        return
    r = rs.rules[0]
    got = (r.decision, r.reason, r.freeze, r.stop)
    if got != (want_dec, want_reason, want_freeze, want_stop):
        FAILS.append("%s: outcome got %r want %r\n  text=%r"
                     % (name, got, (want_dec, want_reason, want_freeze, want_stop), text))


# --- Night 0 rules, both wordings -------------------------------------------
check("night0-r1", "If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee they have never paid before, and on top of both of those either the amount is 50000 Taka or more or the account has already sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one, then decline it as an account takeover, freeze the account, and don't check any further rules.",
      {"f.mins_since_sim_swap": 15, "counterparty.is_new": True,
       "event.amount": 15000, "f.out_count_10m": 0}, False)
check("night0-r1b", "If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee they have never paid before, and on top of both of those either the amount is 50000 Taka or more or the account has already sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one, then decline it as an account takeover, freeze the account, and don't check any further rules.",
      {"f.mins_since_sim_swap": 15, "counterparty.is_new": True,
       "event.amount": 60000, "f.out_count_10m": 0}, True)
check("night0-r2", "Decline it as an account takeover and freeze the account when three things come together: the customer's latest SIM swap was 60 minutes ago or less, it's a transfer to a payee this customer has never paid before, and either the amount is at least 50000 Taka or this account already made at least 1 outgoing payment (a transfer, MFS cash-out, card payment or bill payment) in the 10 minutes before this one. Once that matches, don't check any further rules.",
      {"f.mins_since_sim_swap": 61, "counterparty.is_new": True,
       "event.amount": 60000, "f.out_count_10m": 5}, False)
check("night0-r2b", "Decline it as an account takeover and freeze the account when three things come together: the customer's latest SIM swap was 60 minutes ago or less, it's a transfer to a payee this customer has never paid before, and either the amount is at least 50000 Taka or this account already made at least 1 outgoing payment (a transfer, MFS cash-out, card payment or bill payment) in the 10 minutes before this one. Once that matches, don't check any further rules.",
      {"f.mins_since_sim_swap": 60, "counterparty.is_new": True,
       "event.amount": 100, "f.out_count_10m": 1}, True)
check("night0-r3", "If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their SIM was swapped 60 minutes ago or less, hold it for the analysts as an account takeover, and keep checking the rest.",
      {"f.failed_logins_45m": 2, "f.mins_since_sim_swap": 15}, True)
check("night0-r3b", "If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their SIM was swapped 60 minutes ago or less, hold it for the analysts as an account takeover, and keep checking the rest.",
      {"f.failed_logins_45m": 1, "f.mins_since_sim_swap": 15}, False)

# --- operators ----------------------------------------------------------------
check("gt", "If the amount is more than 1000, decline it as mule activity, and keep checking the rest.",
      {"event.amount": 1000}, False)
check("gt2", "If the amount is more than 1000, decline it as mule activity, and keep checking the rest.",
      {"event.amount": 1001}, True)
check("lt", "If the amount is less than 100, hold it as card testing, and keep checking the rest.",
      {"event.amount": 99}, True)
check("lte", "If the amount is 100 or less, hold it as card testing, and keep checking the rest.",
      {"event.amount": 100}, True)
check("gte-atleast", "If the amount is at least 100, hold it as card testing, and keep checking the rest.",
      {"event.amount": 100}, True)
check("lte-nomore", "If the amount is no more than 100, hold it as card testing, and keep checking the rest.",
      {"event.amount": 101}, False)
check("eq-str", 'If the memo is "Cash", decline it as a social engineering scam, and keep checking the rest.',
      {"event.memo": "Cash"}, True)
check("eq-str-case", 'If the memo is "Cash", decline it as a social engineering scam, and keep checking the rest.',
      {"event.memo": "cash"}, False)
check("neq", 'If the memo is not equal to "Cash", decline it as a social engineering scam, and keep checking the rest.',
      {"event.memo": "Cash"}, False)
check("neq2", 'If the memo is something other than "Cash", decline it as a social engineering scam, and keep checking the rest.',
      {"event.memo": "Gift"}, True)
check("type-mismatch", "If whether the payee is new equals the number 1, decline it as an account takeover, and keep checking the rest.",
      {"counterparty.is_new": True}, False)
check("type-mismatch-str", 'If the amount equals the string "7000", decline it as mule activity, and keep checking the rest.',
      {"event.amount": 7000}, False)
check("bool-eq", "If whether the payee is new equals true, decline it as an account takeover, and keep checking the rest.",
      {"counterparty.is_new": True}, True)
check("missing", "If the memo is missing or null, hold it as a social engineering scam, and keep checking the rest.",
      {"event.memo": None}, True)
check("missing2", "If the memo is missing or null, hold it as a social engineering scam, and keep checking the rest.",
      {"event.memo": "hi"}, False)
check("missing-fact-unknown", "If the customer's risk score is missing or null, hold it as mule activity, and keep checking the rest.",
      {}, True)
check("neq-missing-false", 'If the memo is not equal to "Cash", decline it as a social engineering scam, and keep checking the rest.',
      {"event.memo": None}, False)

# --- lists / contains -----------------------------------------------------------
check("in", 'If the rail is one of NPSB, RTGS, hold it as mule activity, and keep checking the rest.',
      {"event.rail": "RTGS"}, True)
check("in2", 'If the rail is one of NPSB, RTGS, hold it as mule activity, and keep checking the rest.',
      {"event.rail": "BEFTN"}, False)
check("not-in", 'If the merchant country is none of these: "BD", hold it as card testing, and keep checking the rest.',
      {"event.merchant.country": "IN"}, True)
check("not-in2", 'If the merchant country is none of these: "BD", hold it as card testing, and keep checking the rest.',
      {"event.merchant.country": "BD"}, False)
check("in-empty", 'If the rail is one of an empty list of values, which is never true, hold it as mule activity, and keep checking the rest.',
      {"event.rail": "RTGS"}, False)
check("contains", 'If the memo contains any of these, ignoring case: "urgent", "OTP", hold it as a social engineering scam, and keep checking the rest.',
      {"event.memo": "URGENT: send OTP now"}, True)
check("contains2", 'If the memo contains any of these, ignoring case: "urgent", "OTP", hold it as a social engineering scam, and keep checking the rest.',
      {"event.memo": "hello friend"}, False)
check("contains-nonstring", 'If the memo contains any of these, ignoring case: "urgent", hold it as a social engineering scam, and keep checking the rest.',
      {"event.memo": None}, False)

# --- grouping / negation ---------------------------------------------------------
check("not-group", "If it is not the case that both the amount is more than 1000 and the rail is RTGS, approve it with no fraud reason, and keep checking the rest.",
      {"event.amount": 500, "event.rail": "RTGS"}, True)
check("not-group2", "If it is not the case that both the amount is more than 1000 and the rail is RTGS, approve it with no fraud reason, and keep checking the rest.",
      {"event.amount": 2000, "event.rail": "RTGS"}, False)
check("all-of", "If all of these: the amount is more than 1000, the rail is RTGS, hold it as mule activity, and keep checking the rest.",
      {"event.amount": 2000, "event.rail": "RTGS"}, True)
check("any-of", "If any one of these: the amount is more than 1000, the rail is RTGS, hold it as mule activity, and keep checking the rest.",
      {"event.amount": 10, "event.rail": "RTGS"}, True)
check("all-empty", "If all of an empty list of conditions are met, which is always true, approve it with no fraud reason, and keep checking the rest.",
      {}, True)
check("any-empty", "If any one of an empty list of conditions is met, which is never true, hold it as mule activity, and keep checking the rest.",
      {}, False)
check("either-or", "If either the amount is more than 1000 or the rail is RTGS, hold it as mule activity, and keep checking the rest.",
      {"event.amount": 10, "event.rail": "NPSB"}, False)
check("both-and", "If both the amount is more than 1000 and the rail is RTGS, hold it as mule activity, and keep checking the rest.",
      {"event.amount": 2000, "event.rail": "RTGS"}, True)

# --- built-ins ----------------------------------------------------------------------
check("balance", "If what the customer could still spend from the account is less than 5000, decline it as an account takeover, and keep checking the rest.",
      {"account.balance": 4999}, True)
check("hour", "If the hour a clock in Dhaka showed is 2 or more, hold it as mule activity, and keep checking the rest.",
      {"txn.hour": 3}, True)
check("hour2", "If the hour a clock in Dhaka showed is less than 2, hold it as mule activity, and keep checking the rest.",
      {"txn.hour": 3}, False)
check("geo-home", "If geo is exactly the customer's home, hold it as mule activity, and keep checking the rest.",
      {"txn.geo_is_home": True}, True)
check("pct", "If the amount as a percentage of the customer's average monthly outgoing amount is more than 200, hold it as mule activity, and keep checking the rest.",
      {"txn.amount_pct_of_monthly_avg": 250}, True)
check("first-seen-days", "If how many days ago the customer first paid this payee is less than 7, hold it as mule activity, and keep checking the rest.",
      {"counterparty.first_seen_days": 3}, True)
check("confirmed", "If the payee has been confirmed as a fraudster, decline it as mule activity, freeze the account, and don't check any further rules.",
      {"counterparty.confirmed_fraud": True}, True)
check("mins-benef", "If the minutes since this customer last added this payee as a beneficiary is 30 or less, hold it as mule activity, and keep checking the rest.",
      {"counterparty.mins_since_beneficiary_add": 10}, True)
check("mins-benef-missing", "If the minutes since this customer last added this payee as a beneficiary is missing or null, hold it as mule activity, and keep checking the rest.",
      {"counterparty.mins_since_beneficiary_add": None}, True)

# --- enums in plain words -------------------------------------------------------------
check("segment", "If the customer's segment is elderly, hold it as a social engineering scam, and keep checking the rest.",
      {"event.customer.segment": "ELDERLY"}, True)
check("segment2", "If the customer's segment is elderly, hold it as a social engineering scam, and keep checking the rest.",
      {"event.customer.segment": "STUDENT"}, False)
check("ageband", "If the customer's age band is aged 60 or more, hold it as a social engineering scam, and keep checking the rest.",
      {"event.customer.age_band": "60+"}, True)
check("rail-words", "If it was sent by RTGS, hold it as mule activity, and keep checking the rest.",
      {"event.rail": "RTGS"}, True)
check("entry-mode", "If how the card was used is online, hold it as card testing, and keep checking the rest.",
      {"event.entry_mode": "ONLINE"}, True)
check("type-word", "If this event is a transfer, hold it as mule activity, and keep checking the rest.",
      {"event.type": "TRANSFER"}, True)
check("neg-num", "If the amount is more than -5, hold it as mule activity, and keep checking the rest.",
      {"event.amount": 0}, True)

# --- features, fact-first forms ---------------------------------------------------------
check("out-count-factfirst", "If the number of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 10 minutes before this one is 1 or more, hold it as mule activity, and keep checking the rest.",
      {"f.out_count_10m": 1}, True)
check("out-count-factfirst2", "If the number of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 10 minutes before this one is 1 or more, hold it as mule activity, and keep checking the rest.",
      {"f.out_count_10m": 0}, False)
check("card-count", "If the number of card payments of the same card in the 30 minutes before this event is 3 or more, hold it as card testing, and keep checking the rest.",
      {"f.card_30m": 3}, True)
check("card-count-5", "If the number of card payments of the same card in the 5 minutes before this event is 2 or more, hold it as card testing, and keep checking the rest.",
      {"f.card_cnt_5m": 2}, True)
check("sum", "If the sum of the amounts of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) of the same account in the 60 minutes before this event is more than 100000, hold it as mule activity, and keep checking the rest.",
      {"f.out_sum_60m": 100001}, True)
check("max", "If the largest amount among the card payments of the same card in the 120 minutes before this event, including this one, is more than 5000, hold it as card testing, and keep checking the rest.",
      {"f.card_max_120m": 6000}, True)
check("distinct-agents", "If the number of different agents among the MFS cash-outs of the same account in the 90 minutes before this event, including this one, is 3 or more, hold it as mule activity, and keep checking the rest.",
      {"f.agents_90m": 3}, True)
check("senders-inc", "If the number of different senders among the transfers to the same payee in the 60 minutes before this event, including this one, is 2 or more, hold it as mule activity, and keep checking the rest.",
      {"f.senders_to_cp_60m": 2}, True)
check("senders-exc", "If the number of different senders among the transfers to the same payee in the 60 minutes before this event is 2 or more, hold it as mule activity, and keep checking the rest.",
      {"f.payers_60m": 2}, True)
check("mins-sim-factfirst", "If the minutes since the latest SIM swap is 60 or less, hold it as an account takeover, and keep checking the rest.",
      {"f.mins_since_sim_swap": 60}, True)
check("mins-reset", "If the minutes since the latest password reset is less than 30, hold it as an account takeover, and keep checking the rest.",
      {"f.mins_since_reset": 29}, True)
check("mins-out", "If the minutes since the latest outgoing payment is 5 or less, hold it as mule activity, and keep checking the rest.",
      {"f.mins_since_out": 5}, True)
check("last-memo", 'If the memo of the latest transfer is "Cash", hold it as a social engineering scam, and keep checking the rest.',
      {"f.last_memo": "Cash"}, True)
check("last-reset", 'If the method of the latest password reset is "SMS_OTP", hold it as an account takeover, and keep checking the rest.',
      {"f.last_reset_method": "SMS_OTP"}, True)
check("new-device", 'If the new device of the latest device change is "D-99", hold it as an account takeover, and keep checking the rest.',
      {"f.new_device": "D-99"}, True)
check("failed-25", "If the number of failed logins of the same customer in the 25 minutes before this event is 2 or more, hold it as an account takeover, and keep checking the rest.",
      {"f.failed_25m": 2}, True)
check("dev-fail", "If the number of failed logins of the same device in the 30 minutes before this event is 2 or more, hold it as an account takeover, and keep checking the rest.",
      {"f.dev_fail_30m": 2}, True)
check("small-card", "If the number of small card payments of the same card in the 10 minutes before this event is 3 or more, hold it as card testing, and keep checking the rest.",
      {"f.small_card_10m": 3}, True)
check("undefined-feature", "If the number of outgoing payments in the 40 minutes before this event is 1 or more, hold it as mule activity, and keep checking the rest.",
      {}, False)
check("undefined-fact", "If the customer's risk score is 5 or more, hold it as mule activity, and keep checking the rest.",
      {}, False)
check("bills", "If the number of bill payments of the same account in the 20 minutes before this event is 2 or more, hold it as mule activity, and keep checking the rest.",
      {"f.bills_20m": 2}, True)
check("cash-max", "If the largest amount among the MFS cash-outs of the same account in the 45 minutes before this event is more than 20000, hold it as mule activity, and keep checking the rest.",
      {"f.cash_max_45m": 21000}, True)

# --- outcomes ------------------------------------------------------------------------------
check_outcome("outcome-hold", "If the amount is more than 1000, hold it for the analysts as mule activity, and keep checking the rest.",
              "HOLD", "MULE_ACTIVITY", False, False)
check_outcome("outcome-decline-freeze-stop", "Decline it as an account takeover and freeze the account when the amount is more than 1000. Once that matches, don't check any further rules.",
              "DECLINE", "ACCOUNT_TAKEOVER", True, True)
check_outcome("outcome-approve-none", "Approve it with no fraud reason when the amount is less than 100, and keep checking the rest.",
              "APPROVE", "NONE", False, False)
check_outcome("outcome-dormant", "If the customer was last active 365 days ago or more, decline it as a dormant reactivation, and don't check any further rules.",
              "DECLINE", "DORMANT_REACTIVATION", False, True)
check_outcome("outcome-card", "Hold it for the analysts as card testing when the amount is 100 or less, and keep checking the rest.",
              "HOLD", "CARD_TESTING", False, False)
check_outcome("outcome-scam", "If the memo contains any of these, ignoring case: \"gift\", hold it as a social engineering scam, and keep checking the rest.",
              "HOLD", "SOCIAL_ENGINEERING_SCAM", False, False)

print("FAILS: %d" % len(FAILS))
for f in FAILS:
    print("---\n" + f)
sys.exit(1 if FAILS else 0)
