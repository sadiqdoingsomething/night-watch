"""Session state, out-of-order handling and the decision pipeline.

Pipeline (Problem Statement SS10.2), in order:
  1. money in: credit, APPROVE/NONE, no rules
  2. frozen account: DECLINE/ACCOUNT_FROZEN
  3. funds: DECLINE/INSUFFICIENT_FUNDS
  4. rule engine (Rule Language SS1)
  5. hold capacity: HOLD -> APPROVE/HOLD_CAPACITY_EXCEEDED
  6. freeze: final DECLINE + any matched DECLINE rule with freeze
  7. apply money effect, set balance_after, store response

Out-of-order handling (SS6/SS6.2):
  Events are processed strictly in seq order per session.  A future
  event is buffered and its handler waits (at most gap_timeout_ms
  from when the gap was first seen) for the missing seq(s).  If the
  gap is not filled in time, the missing seqs are given up (later
  arrivals get 409 STALE_SEQ) and buffered events are processed in
  seq order.  A duplicate (same seq, same payload) replays the stored
  response even if the rules have changed since.  An invalid event
  (400) changes no state, is not stored and does not take its seq's
  turn.  All per-session work is serialised on one condition so
  concurrent rushes for one account can never double-spend.
"""
import copy
import json
import sys
import threading
import time

from . import features as feat
from .features import get_path, parse_ts, DHAKA
from .ruleparser import compile_ruleset, eval_condition, collect_fact_names
from .validation import (ValError, validate_envelope, validate_event_fields)

MONEY_OUT = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
MONEY_IN = {"SALARY_CREDIT", "REMITTANCE_IN"}
MONEY_EVENTS = MONEY_OUT | MONEY_IN
FRAUD_REASONS = {"ACCOUNT_TAKEOVER", "MULE_ACTIVITY",
                 "SOCIAL_ENGINEERING_SCAM", "CARD_TESTING",
                 "DORMANT_REACTIVATION"}


class FactComputer:
    """Resolves any fact keyword for one event, with caching."""

    def __init__(self, session, event):
        self.session = session
        self.event = event
        self.cache = {}

    def get(self, keyword):
        if keyword in self.cache:
            return self.cache[keyword]
        if keyword.startswith("event."):
            v = get_path(self.event, keyword[len("event."):])
            self.cache[keyword] = v
            return v
        if keyword in feat.BUILTIN_KEYWORDS:
            v = feat.compute_builtin(keyword, self.event, self.session)
            self.cache[keyword] = v
            return v
        if keyword.startswith("f."):
            v = feat.compute_feature(keyword, self.event,
                                     self.session.history,
                                     current_event=self.event)
            self.cache[keyword] = v
            return v
        # Anything the keyword table does not define reads missing
        # (Rule Language SS1.4/SS1.6 item 5).
        self.cache[keyword] = None
        return None


class Session:
    def __init__(self, session_id, config, ruleset):
        self.session_id = session_id
        self.config = config
        self.cond = threading.Condition(threading.Lock())
        self.expected = 1
        self.processed = {}    # seq -> (status, body)
        self.payloads = {}     # seq -> event dict (processed + buffered)
        self.buffered = {}     # seq -> event dict
        self.given_up = set()
        self.history = []      # processed events in seq order
        self.accounts = {}
        self.available = {}
        for a in config.get("accounts") or []:
            self.accounts[a["account_id"]] = a
            self.available[a["account_id"]] = a["balance"]
        self.hold_capacity = max(0, config.get("hold_capacity_per_hour") or 0)
        self.gap_timeout_ms = config.get("gap_timeout_ms") or 1500
        if self.gap_timeout_ms < 0:
            self.gap_timeout_ms = 0
        self.gap_deadline = None
        self.ruleset = ruleset
        self.frozen = set()
        self.confirmed_fraud = set()
        self.hold_records = {}  # seq -> {account_id, amount, receiver, open}
        self.hold_counts = {}   # (date, hour) -> final HOLDs
        self.ended = False


_SESSIONS = {}
_SESSIONS_LOCK = threading.Lock()


def _default_ruleset():
    return compile_ruleset({
        "version": "fallback",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [],
    })


def _ack_body():
    return {"decision": "ACK", "reason_codes": ["NONE"],
            "matched_rules": [], "actions": []}


def _fmt_value(v):
    if v is True:
        return "true"
    if v is False:
        return "false"
    if v is None:
        return "null"
    return str(v)


class Engine:
    # ------------------------------------------------------------------
    # Entry point: raw request body -> (status, body)
    # ------------------------------------------------------------------
    def handle(self, raw):
        try:
            obj = json.loads(raw)
        except Exception:
            return 400, {"error": "MALFORMED_JSON"}
        if not isinstance(obj, dict):
            return 400, {"error": "MALFORMED_JSON"}
        try:
            etype = validate_envelope(obj)
        except ValError as e:
            return 400, {"error": e.code}

        session_id = obj["session_id"]
        seq = obj["seq"]

        # SESSION_START for a brand-new session creates it.
        with _SESSIONS_LOCK:
            session = _SESSIONS.get(session_id)
            if session is None and etype == "SESSION_START":
                try:
                    validate_event_fields(obj)
                except ValError as e:
                    return 400, {"error": e.code}
                config = obj["config"]
                ruleset = compile_ruleset(config.get("rules"))
                if ruleset is None:
                    ruleset = _default_ruleset()
                session = Session(session_id, config, ruleset)
                _SESSIONS[session_id] = session
        if session is None:
            return 400, {"error": "UNKNOWN_SESSION"}

        with session.cond:
            # Session already ended: only replays survive.
            if session.ended:
                if seq in session.processed:
                    return self._replay(session, seq, obj)
                return 409, {"error": "STALE_SEQ"}
            # Duplicate / mismatch / stale, by seq identity.
            if seq in session.processed:
                return self._replay(session, seq, obj)
            if seq in session.given_up or seq < session.expected:
                return 409, {"error": "STALE_SEQ"}
            if seq in session.buffered:
                if session.payloads.get(seq) == obj:
                    return self._wait_for(session, seq)
                return 409, {"error": "PAYLOAD_MISMATCH"}
            # Field validation: an invalid event changes no state,
            # is not stored and does not take its seq's turn.
            try:
                validate_event_fields(obj)
            except ValError as e:
                return 400, {"error": e.code}
            # Unknown account (money events only).
            if etype in MONEY_EVENTS:
                if obj.get("account_id") not in session.accounts:
                    return 400, {"error": "UNKNOWN_ACCOUNT"}
                if etype == "TRANSFER" and obj.get("rail") == "INTERNAL":
                    cp = (obj.get("counterparty") or {}).get("account_id")
                    if cp not in session.accounts:
                        return 400, {"error": "UNKNOWN_ACCOUNT"}
            if seq == session.expected:
                self._process(session, obj)
                self._drain(session)
                session.cond.notify_all()
                return self._stored(session, seq)
            # Future event: buffer and wait for the gap to fill.
            session.buffered[seq] = obj
            session.payloads[seq] = obj
            if session.gap_deadline is None:
                session.gap_deadline = (time.monotonic() +
                                        session.gap_timeout_ms / 1000.0)
            return self._wait_for(session, seq)

    def _replay(self, session, seq, obj):
        if session.payloads.get(seq) == obj:
            status, body = session.processed[seq]
            return status, copy.deepcopy(body)
        return 409, {"error": "PAYLOAD_MISMATCH"}

    def _stored(self, session, seq):
        status, body = session.processed[seq]
        return status, copy.deepcopy(body)

    # ------------------------------------------------------------------
    # Waiting / giving up / draining (caller holds session.cond)
    # ------------------------------------------------------------------
    def _wait_for(self, session, seq):
        while seq not in session.processed:
            now = time.monotonic()
            dl = session.gap_deadline
            if dl is None:
                dl = now + session.gap_timeout_ms / 1000.0
                session.gap_deadline = dl
            remaining = dl - now
            if remaining <= 0:
                self._give_up_and_drain(session)
                session.cond.notify_all()
                if seq in session.processed:
                    break
                continue
            session.cond.wait(timeout=remaining)
        return self._stored(session, seq)

    def _give_up_and_drain(self, session):
        if session.buffered:
            lo = min(session.buffered)
            for s in range(session.expected, lo):
                session.given_up.add(s)
            session.expected = lo
        self._drain(session)

    def _drain(self, session):
        while session.expected in session.buffered:
            ev = session.buffered.pop(session.expected)
            self._process(session, ev)
            session.cond.notify_all()
        if session.buffered:
            session.gap_deadline = (time.monotonic() +
                                    session.gap_timeout_ms / 1000.0)
        else:
            session.gap_deadline = None

    # ------------------------------------------------------------------
    # Processing one event, in seq order (caller holds session.cond)
    # ------------------------------------------------------------------
    def _process(self, session, event):
        seq = event["seq"]
        etype = event["type"]
        session.payloads[seq] = event
        if etype == "SESSION_START":
            body = _ack_body()
            status = 200
        elif etype == "RULES_UPDATE":
            new_ruleset = compile_ruleset(event.get("rules"))
            # SS1.8: a ruleset whose every rule fails to compile leaves
            # the previous ruleset in force; a partial compile replaces.
            if new_ruleset is not None and not new_ruleset.total_failure:
                session.ruleset = new_ruleset
            body = _ack_body()
            status = 200
        elif etype == "SESSION_END":
            session.ended = True
            body = _ack_body()
            status = 200
        elif etype == "ANALYST_VERDICT":
            self._apply_verdict(session, event)
            body = _ack_body()
            status = 200
        elif etype in MONEY_IN:
            body = self._process_money_in(session, event)
            status = 200
        elif etype in MONEY_OUT:
            body = self._process_money_out(session, event)
            status = 200
        else:
            body = _ack_body()
            status = 200
        session.history.append(event)
        session.processed[seq] = (status, body)
        session.expected = seq + 1
        return status, body

    def _process_money_in(self, session, event):
        acct = event["account_id"]
        amount = event["amount"]
        session.available[acct] = session.available.get(acct, 0) + amount
        return {
            "decision": "APPROVE",
            "reason_codes": ["NONE"],
            "matched_rules": [],
            "actions": [],
            "balance_after": session.available[acct],
            "explanation": "APPROVE: money in credited; no rules evaluated.",
        }

    def _process_money_out(self, session, event):
        acct = event["account_id"]
        amount = event["amount"]
        bal_before = session.available.get(acct, 0)

        # Step 2: frozen account.
        if acct in session.frozen:
            return {
                "decision": "DECLINE",
                "reason_codes": ["ACCOUNT_FROZEN"],
                "matched_rules": [],
                "actions": [],
                "balance_after": bal_before,
                "explanation": "DECLINE by pipeline (ACCOUNT_FROZEN): "
                               "the account is frozen.",
            }
        # Step 3: funds.
        if bal_before < amount:
            return {
                "decision": "DECLINE",
                "reason_codes": ["INSUFFICIENT_FUNDS"],
                "matched_rules": [],
                "actions": [],
                "balance_after": bal_before,
                "explanation": "DECLINE by pipeline (INSUFFICIENT_FUNDS): "
                               "available balance %d is less than amount %d."
                               % (bal_before, amount),
            }

        # Step 4: rule engine.
        ruleset = session.ruleset
        facts = FactComputer(session, event)
        # Facts to echo: every built-in / feature an enabled rule reads.
        fact_names = {}
        for rule in ruleset.sorted_enabled():
            for name in rule.fact_names:
                fact_names[name] = True
        facts_out = {}
        for name in fact_names:
            facts_out[name] = facts.get(name)

        matched = []
        decision = ruleset.default_decision
        reason = ruleset.default_reason
        for rule in ruleset.sorted_enabled():
            if eval_condition(rule.when, facts.get):
                matched.append(rule)
                decision = rule.decision
                reason = rule.reason
                if rule.stop:
                    break

        if matched:
            reasons = []
            for r in matched:
                if r.reason not in reasons:
                    reasons.append(r.reason)
            fraud = [r for r in reasons if r in FRAUD_REASONS]
            reason_codes = fraud if fraud else ["NONE"]
        else:
            reason_codes = [ruleset.default_reason]
        matched_ids = [r.id for r in matched]

        # Step 5: hold capacity (per Dhaka-clock hour of the event).
        capacity_note = ""
        if decision == "HOLD":
            dt = parse_ts(event.get("ts"))
            hour_key = (dt.astimezone(DHAKA).date(), dt.astimezone(DHAKA).hour) \
                if dt is not None else None
            used = session.hold_counts.get(hour_key, 0)
            if used >= session.hold_capacity:
                decision = "APPROVE"
                reason_codes = ["HOLD_CAPACITY_EXCEEDED"]
                capacity_note = " Hold capacity exceeded, converted to APPROVE."
            # (capacity is consumed below, only for final HOLDs)

        # Step 6: freeze.
        actions = []
        freeze_note = ""
        if decision == "DECLINE":
            if any(r.decision == "DECLINE" and r.freeze for r in matched):
                actions = [{"type": "FREEZE", "account_id": acct}]
                session.frozen.add(acct)
                freeze_note = " Account frozen."

        # Step 7: apply and store.
        if decision == "APPROVE":
            session.available[acct] = bal_before - amount
            if event["type"] == "TRANSFER" and event.get("rail") == "INTERNAL":
                receiver = event["counterparty"]["account_id"]
                session.available[receiver] = \
                    session.available.get(receiver, 0) + amount
        elif decision == "HOLD":
            session.available[acct] = bal_before - amount
            receiver = None
            if event["type"] == "TRANSFER" and event.get("rail") == "INTERNAL":
                receiver = event["counterparty"]["account_id"]
            session.hold_records[event["seq"]] = {
                "account_id": acct, "amount": amount,
                "receiver": receiver, "open": True,
            }
            dt = parse_ts(event.get("ts"))
            if dt is not None:
                hour_key = (dt.astimezone(DHAKA).date(),
                            dt.astimezone(DHAKA).hour)
                session.hold_counts[hour_key] = \
                    session.hold_counts.get(hour_key, 0) + 1
        # DECLINE changes nothing.

        if matched:
            expl = "%s by %s (%s); facts: %s.%s%s" % (
                decision, ", ".join(matched_ids), ", ".join(reason_codes),
                ", ".join("%s=%s" % (k, _fmt_value(v))
                          for k, v in facts_out.items()),
                capacity_note, freeze_note)
        else:
            expl = "%s by default (%s); facts: %s.%s%s" % (
                decision, ", ".join(reason_codes),
                ", ".join("%s=%s" % (k, _fmt_value(v))
                          for k, v in facts_out.items()),
                capacity_note, freeze_note)
        return {
            "decision": decision,
            "reason_codes": reason_codes,
            "matched_rules": matched_ids,
            "actions": actions,
            "balance_after": session.available.get(acct, 0),
            "facts": facts_out,
            "explanation": expl,
        }

    # ------------------------------------------------------------------
    # Analyst verdicts (SS10.4)
    # ------------------------------------------------------------------
    def _apply_verdict(self, session, event):
        ref = event.get("ref_seq")
        verdict = event.get("verdict")
        ref_event = None
        for ev in session.history:
            if ev.get("seq") == ref:
                ref_event = ev
                break
        if ref_event is None:
            return
        hold = session.hold_records.get(ref)
        if hold is not None and hold.get("open"):
            if verdict == "FRAUD":
                session.available[hold["account_id"]] = \
                    session.available.get(hold["account_id"], 0) + hold["amount"]
                hold["open"] = False
            elif verdict == "LEGIT":
                hold["open"] = False
                if hold.get("receiver"):
                    session.available[hold["receiver"]] = \
                        session.available.get(hold["receiver"], 0) + hold["amount"]
        # A FRAUD verdict on a TRANSFER confirms its payee as a
        # fraudster, whatever was decided (including a hold already
        # resolved LEGIT, or a non-hold decision).  Set-addition makes
        # a repeated FRAUD verdict a no-op, as SS10.4 requires.
        if verdict == "FRAUD" and ref_event.get("type") == "TRANSFER":
            cp = (ref_event.get("counterparty") or {}).get("account_id")
            if cp is not None:
                session.confirmed_fraud.add(cp)


ENGINE = Engine()
