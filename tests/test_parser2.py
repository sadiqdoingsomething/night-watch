#!/usr/bin/env python3
"""Parser unit tests, round 2: more desk wordings."""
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


# outcome-first, two-sentence stop
check("two-sentence", "Decline it as an account takeover and freeze the account. If the amount is more than 1000, don't check any further rules.",
      {"event.amount": 2000}, True)
check("outcome-when", "Hold it for the analysts as mule activity when the amount is more than 1000, and keep checking the rest.",
      {"event.amount": 999}, False)
check("neg-leaf", "If it is not the case that the amount is 50000 or more, approve it with no fraud reason, and keep checking the rest.",
      {"event.amount": 100}, True)
check("neg-leaf2", "If it is not the case that the amount is 50000 or more, approve it with no fraud reason, and keep checking the rest.",
      {"event.amount": 60000}, False)
check("nested-any-in-all", "If all of these: the amount is more than 100, either the rail is RTGS or the rail is NPSB, hold it as mule activity, and keep checking the rest.",
      {"event.amount": 200, "event.rail": "NPSB"}, True)
check("nested-any-in-all2", "If all of these: the amount is more than 100, either the rail is RTGS or the rail is NPSB, hold it as mule activity, and keep checking the rest.",
      {"event.amount": 200, "event.rail": "BEFTN"}, False)
check("quoted-and", 'If the memo is "fish and chips", hold it as a social engineering scam, and keep checking the rest.',
      {"event.memo": "fish and chips"}, True)
check("quoted-comma-list", 'If the memo contains any of these, ignoring case: "urgent, now", "otp", hold it as a social engineering scam, and keep checking the rest.',
      {"event.memo": "URGENT, NOW please"}, True)
check("sum-inc-payment", "If the sum of the amounts of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) of the same account in the 30 minutes before this event, including this payment, is more than 100000, hold it as mule activity, and keep checking the rest.",
      {"f.out_sum_30m_inc": 100001}, True)
check("sum-exc", "If the sum of the amounts of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) of the same account in the 30 minutes before this event is more than 100000, hold it as mule activity, and keep checking the rest.",
      {"f.out_sum_30m": 100001}, True)
check("cp-senders-30", "If the number of different senders among the transfers to the same payee in the 30 minutes before this event, including this one, is 3 or more, hold it as mule activity, and keep checking the rest.",
      {"f.cp_senders_30m": 3}, True)
check("senders-15", "If the number of different senders among the transfers to the same payee in the 15 minutes before this event, including this one, is 2 or more, hold it as mule activity, and keep checking the rest.",
      {"f.senders_15m": 2}, True)
check("devices", "If the number of different devices used in the logins of the same customer in the 60 minutes before this event is 3 or more, hold it as an account takeover, and keep checking the rest.",
      {"f.devices_60m": 3}, True)
check("dev-people", "If the number of different customers who used the same device to log in or transfer in the 60 minutes before this event is 2 or more, hold it as an account takeover, and keep checking the rest.",
      {"f.dev_people_60m": 2}, True)
check("cash-count-cust", "If the number of MFS cash-outs of the same customer in the 60 minutes before this event is 2 or more, hold it as mule activity, and keep checking the rest.",
      {"f.cash_count_60m": 2}, True)
check("out-new-sum", "If the sum of the amounts of the transfers of the same account to payees this customer has never paid before in the 90 minutes before this event is more than 50000, hold it as mule activity, and keep checking the rest.",
      {"f.out_new_sum_90m": 60000}, True)
check("tr-max", "If the largest amount among the transfers of the same account in the 60 minutes before this event is more than 40000, hold it as mule activity, and keep checking the rest.",
      {"f.tr_max_60m": 50000}, True)
check("cust-amt", "If the total amount of the transfers and logins of the same customer in the 60 minutes before this event is more than 90000, hold it as mule activity, and keep checking the rest.",
      {"f.cust_amt_60m": 95000}, True)
check("dev-big", "If the number of transfers or MFS cash-outs of the same device whose amount is at least 10000 in the 60 minutes before this event is 2 or more, hold it as an account takeover, and keep checking the rest.",
      {"f.dev_big_60m": 2}, True)
check("card-max-30", "If the largest amount among the card payments of the same card in the 30 minutes before this event is more than 5000, hold it as card testing, and keep checking the rest.",
      {"f.card_max_30m": 6000}, True)
check("last-out-memo", 'If the memo of the latest outgoing payment is "Cash", hold it as a social engineering scam, and keep checking the rest.',
      {"f.last_out_memo": "Cash"}, True)
check("mins-login", "If the minutes since the latest successful login is 10 or less, hold it as an account takeover, and keep checking the rest.",
      {"f.mins_since_login": 10}, True)
check("mins-fail", "If the minutes since the latest failed login is 10 or less, hold it as an account takeover, and keep checking the rest.",
      {"f.mins_since_fail": 11}, False)
check("mins-device", "If the customer's device was changed 30 minutes ago or less, hold it as an account takeover, and keep checking the rest.",
      {"f.mins_since_device_change": 30}, True)
check("ago-gt", "If the SIM was swapped more than 60 minutes ago, approve it with no fraud reason, and keep checking the rest.",
      {"f.mins_since_sim_swap": 61}, True)
check("ago-atleast", "If the SIM was swapped at least 60 minutes ago, approve it with no fraud reason, and keep checking the rest.",
      {"f.mins_since_sim_swap": 60}, True)
check("been-since", "If it has been 30 minutes or more since the SIM swap, approve it with no fraud reason, and keep checking the rest.",
      {"f.mins_since_sim_swap": 30}, True)
check("passed-since", "If 30 minutes or more have passed since the password reset, approve it with no fraud reason, and keep checking the rest.",
      {"f.mins_since_reset": 45}, True)
check("first-seen-missing", "If the date on which this customer first paid this payee is missing or null, hold it as mule activity, and keep checking the rest.",
      {"event.counterparty.first_seen": None}, True)
check("merchant-contains", 'If what the merchant sells contains any of these, ignoring case: "crypto", hold it as card testing, and keep checking the rest.',
      {"event.merchant.category": "CRYPTO_EXCHANGE"}, True)
check("biller-in", 'If what kind of bill is one of ELECTRICITY, GAS, hold it as mule activity, and keep checking the rest.',
      {"event.biller_category": "GAS"}, True)
check("method-eq", 'If how the password was reset is "CALL_CENTER", hold it as an account takeover, and keep checking the rest.',
      {"event.method": "CALL_CENTER"}, True)
check("geo-eq", 'If where this event was made is "Dhaka", hold it as mule activity, and keep checking the rest.',
      {"event.geo": "Dhaka"}, True)
check("home-geo-eq", 'If the customer usual city is "Rajshahi", hold it as mule activity, and keep checking the rest.',
      {"event.customer.home_geo": "Rajshahi"}, True)
check("segment-list", "If the customer segment is one of ELDERLY, STUDENT, hold it as a social engineering scam, and keep checking the rest.",
      {"event.customer.segment": "STUDENT"}, True)
check("not-in-rail", "If the rail is none of NPSB, BEFTN, hold it as mule activity, and keep checking the rest.",
      {"event.rail": "RTGS"}, True)
check("amount-pct-fact", "If the amount expressed as a percentage of the average monthly outgoing is 200 or more, hold it as mule activity, and keep checking the rest.",
      {"txn.amount_pct_of_monthly_avg": 200}, True)
check("balance-avail", "If the available balance is less than the amount, decline it as an account takeover, and keep checking the rest.",
      {"account.balance": 100, "event.amount": 200}, True)
check("sim-swap-was", "If the customer SIM swap was 15 minutes ago or less, hold it as an account takeover, and keep checking the rest.",
      {"f.mins_since_sim_swap": 15}, True)
check("dormant-days", "If the days since the customer was last active is 365 or more, decline it as a dormant reactivation, and don't check any further rules.",
      {"event.customer.last_active_days": 400}, True)
check("acct-age", "If the account age in days is less than 30, hold it as mule activity, and keep checking the rest.",
      {"event.customer.account_age_days": 10}, True)
check("avg-out", "If the average monthly outgoing amount is 0, hold it as mule activity, and keep checking the rest.",
      {"event.customer.avg_monthly_out": 0}, True)
check("verdict-fact", "If the verdict is FRAUD, hold it as mule activity, and keep checking the rest.",
      {"event.verdict": "FRAUD"}, True)
check("success-false", "If whether the login worked is false, hold it as an account takeover, and keep checking the rest.",
      {"event.success": False}, True)

print("FAILS: %d" % len(FAILS))
for f in FAILS:
    print("---\n" + f)
sys.exit(1 if FAILS else 0)
