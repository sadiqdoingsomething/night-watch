# Night Watch — RUET CSE Fest 2K27 · Byte City AI Hackathon · Mission 01

A real-time fraud rule engine for the fictional Byte City Bank. It exposes
exactly the two endpoints in the problem statement, applies the risk desk's
spoken-English rules exactly as written, keeps every balance right under
concurrent rushes, and puts messy (late / duplicated / out-of-order)
deliveries back in order.

## Endpoints

| Method | Path      | Behaviour |
|--------|-----------|-----------|
| GET    | `/health` | `{"status": "ok"}` with HTTP 200 |
| POST   | `/decide` | One event in (JSON), one decision out (JSON) |

No other endpoints, no callbacks, no polling. State is kept per
`session_id`; nothing carries over from one night to another.

## Quick start

```bash
python3 app.py            # listens on 0.0.0.0:8000 (or $PORT)
curl -s localhost:8000/health
```

No third-party dependencies: Python 3.10+ standard library only, so the
service starts in well under a second and there is nothing to install.
Docker: `docker build -t night-watch . && docker run -p 8000:8000 night-watch`.

## Tech stack

- Python 3, standard library only (`http.server.ThreadingHTTPServer`)
- In-memory per-session state, serialised on one condition variable per
  session (see `nightwatch/engine.py`)
- Hand-written rule compiler: no LLM or external API is needed at request
  time, so decisions are deterministic and fast

## AI tools used

An AI coding assistant (Muse) was used to write and review this code during
the build window, as allowed by the rulebook. The rule compiler, feature
engine, ledger and ordering logic are all hand-written code in this
repository; no model is called at runtime and no rule text is sent anywhere.

## How it works

### Layout

```
app.py                    HTTP layer (stdlib ThreadingHTTPServer)
nightwatch/
  ruleparser.py           spoken English -> exact conditions (§1)
  features.py             built-in facts + f.* features (§1.5/§1.6, §2)
  validation.py           request validation (§7/§8.4)
  engine.py               sessions, ordering, pipeline, ledger (§6/§10)
tests/
  test_parser.py          rule-wording unit tests
  test_parser2.py         more wordings (aggregates, negation, enums)
  test_parser3.py         round-3 wordings (list colons, payee newness,
                          outcome-first two-sentence rules, strict types)
  replay_night0.py        replays Night_Watch_Night_0.json, incl. its OOO wave
  test_engine.py          validation, duplicates, holds, verdicts, rush
  test_engine2.py         ordering edges, consequences, features
  test_engine3.py         verdict-after-LEGIT, failed ruleset update,
                          Dhaka hour, capacity boundaries, INTERNAL holds
```

Run everything (starts a scratch server, runs all suites):

```bash
./run_tests.sh
```

### Rule compiler (`ruleparser.py`)

Each rule `text` is parsed in three steps, following Rule Language §1.7:

1. **Outcome** — decision (`decline it` / `hold it` / `approve it`), fraud
   family (`as an account takeover`, … / `with no fraud reason`), freeze
   (`freeze the account`) and stop (`don't check any further rules` /
   `keep checking the rest`) are extracted with fixed wordings; the
   condition is isolated whether the outcome comes first or last.
2. **Structure** — a recursive-descent parser over grouping words:
   `both … and …`, `either … or …`, `all of these: …`, `any one of
   these: …`, `three things come together: …`, parentheses, and
   `it is not the case that …`. Parentheses and quoted strings are
   respected when splitting lists.
3. **Leaves** — every fact is linked to the keyword table: event fields,
   built-ins (`account.balance`, `txn.hour`, `txn.geo_is_home`,
   `txn.amount_pct_of_monthly_avg`, `counterparty.*`) and all `f.*`
   features, including the interleaved verb forms the desk uses
   (`failed to log in 2 or more times in the 45 minutes before`,
   `SIM was swapped 60 minutes ago or less`, `already sent 1 or more
   outgoing payments … in the 10 minutes before`). Operators follow
   §1.4 exactly: boundary wording (`X or more` = gte, `at least X` =
   gte, `more than X` = gt, `X or less` = lte, `no more than X` = lte),
   `is one of` / `is none of`, `contains any of these, ignoring case`,
   `is missing or null`, `is not equal to` / `is something other than`,
   numbers in digits (including negatives and >32-bit), quoted open-text
   values kept exactly, plain-word enum values (`elderly` → `ELDERLY`,
   `sent by RTGS` → `RTGS`, `aged 60 or more` → `60+`), and typed values
   (`the number 1` vs `the string "7000"`). A phrase the keyword table
   does not define compiles to a leaf that always reads missing
   (§1.6 item 5) — it is never computed by hand. Features whose window
   is not defined (e.g. a 40-minute out-count) likewise read missing.

Evaluation follows §1.3/§1.4: strict types (booleans are not numbers),
missing/null/type-mismatched facts make a leaf false for every operator
except `is_missing`, and a surrounding `not` flips that false to true.
`contains_any` uses Unicode NFC + lower-casing on both sides.

Rules are evaluated in `(priority, id)` order. The last matching rule
decides; `stop` ends evaluation. `matched_rules` lists every matched
rule in evaluation order, and `reason_codes` lists their distinct fraud
reasons in order (`NONE` only when no fraud reason was matched); the
ruleset default is used when nothing matches. Disabled rules are
skipped completely, including from `facts`.

**422 policy.** The expected answer to `SESSION_START` / `RULES_UPDATE`
is always the ACK (§1.8: a 422 is never expected), so this service
never returns 422: a rule whose text cannot be parsed is skipped
(best-effort) and the rest of the ruleset still runs; a `RULES_UPDATE`
whose every rule fails to parse leaves the previous ruleset in force
(§1.8). Compilation failures are logged to stderr.

### Features (`features.py`)

History is every valid, non-duplicate event already processed in the
night, in `seq` order, whatever decision it got — including events from
before the `RULES_UPDATE` whose rule first reads the feature. Windows
are `[t − W, t]` inclusive on `ts`. "The current event also counts"
features include the current event when it qualifies; all others do
not. A feature whose key is absent on the current event is missing
(not 0). Distinct counts treat values of different JSON types as
different. `counterparty.first_seen_days` counts calendar days in
Dhaka; minutes-since features are whole minutes, rounded down.

### Decision pipeline (`engine.py`, §10.2)

1. Money in: credit, `APPROVE`/`NONE`, no rules — even into a frozen
   account. 2. Frozen: `DECLINE`/`ACCOUNT_FROZEN`. 3. Funds:
   `DECLINE`/`INSUFFICIENT_FUNDS`. 4. Rule engine. 5. Hold capacity:
   a `HOLD` past that Dhaka-clock hour's capacity becomes `APPROVE` /
   `HOLD_CAPACITY_EXCEEDED` (matched rules unchanged, capacity not
   consumed). 6. Freeze: final `DECLINE` + any matched `DECLINE` rule
   with freeze → one `FREEZE` action, frozen for the rest of the night.
   7. Apply: `APPROVE` debits (an approved `INTERNAL` transfer credits
   the receiver at once), `HOLD` reserves, `DECLINE` changes nothing.

`facts` carries exactly the built-in facts and features the enabled
rules read, in first-appearance order, `null` when missing — never
`event.*` fields, never disabled rules' facts. `explanation` is a
human-readable summary of the decision and facts (not scored).

Analyst verdicts (§10.4): a `HOLD` still open is released on `FRAUD`
and captured on `LEGIT` (an `INTERNAL` hold credits the receiver only
on `LEGIT`). A `FRAUD` verdict on a `TRANSFER` confirms its payee
(`counterparty.confirmed_fraud`) whatever was decided; a repeated
verdict changes nothing. Verdicts on never-processed, given-up, future
or non-money events have no effect.

### Messy delivery (§6)

Per session, events are processed strictly in `seq` order under one
condition variable, so concurrent rushes for one account are
serialised and can never double-spend. A future event is buffered and
its handler waits up to `gap_timeout_ms` from when the gap was first
seen; if the missing seq(s) do not arrive, they are given up (later
arrivals get `409 STALE_SEQ`) and buffered events are processed in
order. A duplicate (same `seq`, same payload) replays the stored
response even if the rules changed since; a different payload for a
known `seq` gets `409 PAYLOAD_MISMATCH`. Invalid events (`400`) change
no state, are not stored, and do not take their seq's turn, so the
grader's valid retry for that seq still works. Sessions run
concurrently and are fully isolated.

Validation order (§8.4): malformed JSON → envelope → unknown type →
unknown session → duplicate/stale/mismatch → per-type fields →
unknown account. Timestamps must match
`YYYY-MM-DDTHH:MM:SS+06:00` exactly; amounts must be positive
integers (booleans rejected); `first_seen`'s key is required but may
be `null`; `memo` may be absent or `null`; unlisted fields are
ignored; `received_at` is never used for ordering or rules.

## Deploying (for the submission form)

The grader needs a public **HTTPS** base URL that stays up until the
evaluation window ends, plus this repository. Two free-tier options:

**Render** (recommended): create a Web Service from this repo —
`render.yaml` is included (Docker, health check `/health`). Render
sets `$PORT` automatically; keep the service on the free plan and do
not redeploy after submitting.

**Railway / Fly.io**: same `Dockerfile` works (`fly launch` /
Railway's Docker deploy). Any host that runs the container and gives
it a public HTTPS URL is fine — the grader only sees HTTP.

Local check before submitting:

```bash
./run_tests.sh
PORT=8000 python3 app.py   # then: curl localhost:8000/health
```

Submit the base URL (no trailing path), this GitHub repository, and
the explanation video through the official form before 10:00 PM.
Do not change the deployment after the deadline.

## Known judgement calls

Where the documents leave a reading open, this service does:

- **Multiple matching rules:** the last matching rule decides; all
  matched rules and their distinct reasons are reported (§1.2 stop
  semantics only make sense if a later rule can still decide).
- **422:** never emitted; best-effort compilation instead (§1.8).
- **`f.out_sum_30m_inc` / `senders_to_cp_60m` / `cp_senders_30m` /
  `senders_15m` / `agents_90m` / `card_max_120m`:** the "current event
  also counts" variants are recognised by wording such as
  `including this one/payment`, `counting this event`, `also counts`;
  without it, the excluding variant is used — the two variants would
  otherwise have identical texts.
