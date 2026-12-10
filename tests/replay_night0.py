#!/usr/bin/env python3
"""Replay Night_Watch_Night_0.json against a running service.

Delivery order: the file lists deliveries in seq order, but the
"waves" entry says the out-of-order block [4, 3] is SENT in that
order, with at most 100 ms stagger (Problem Statement SS6.2).  The
grader fires a wave concurrently, so this harness does too: seq
deliveries go one at a time, ooo blocks go concurrently with 50 ms
stagger, and results are compared in seq order.
"""
import json
import sys
import threading
import time
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
PATH = sys.argv[2] if len(sys.argv) > 2 else \
    "/home/hatch/workspace/user/files/Night_Watch_Night_0.json"


def post(obj):
    req = urllib.request.Request(
        BASE + "/decide",
        data=json.dumps(obj).encode(),
        headers={"Content-Type": "application/json"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def main():
    with open(PATH) as f:
        night = json.load(f)
    deliveries = night["deliveries"]
    by_seq = {d["event"]["seq"]: d for d in deliveries}
    # Send order: seq order, except each ooo block reordered per waves.
    send_order = []
    seen = set()
    for d in deliveries:
        if d.get("wave") == "ooo":
            continue
        send_order.append(d["event"]["seq"])
    # Rebuild: walk deliveries in file order; when an ooo block starts,
    # insert the whole block in wave order at that position.
    send_order = []
    i = 0
    wave_orders = {}
    for wave in night.get("waves", []):
        if wave.get("kind") == "ooo":
            wave_orders[tuple(wave["order"])] = wave["order"]
    inserted_blocks = set()
    for d in deliveries:
        seq = d["event"]["seq"]
        if d.get("wave") == "ooo":
            blk = d.get("block", 0)
            if blk in inserted_blocks:
                continue
            inserted_blocks.add(blk)
            # find the wave whose order contains this seq
            for order in wave_orders.values():
                if seq in order:
                    send_order.append(("ooo", order))
                    break
            else:
                send_order.append(seq)
        else:
            send_order.append(seq)

    results = {}

    def send_one(seq):
        d = by_seq[seq]
        results[seq] = post(d["event"])

    for item in send_order:
        if isinstance(item, tuple):
            _, order = item
            threads = []
            for k, seq in enumerate(order):
                t = threading.Thread(target=send_one, args=(seq,))
                t.start()
                threads.append(t)
                time.sleep(0.05)
            for t in threads:
                t.join()
        else:
            send_one(item)

    fails = 0
    for d in deliveries:
        ev = d["event"]
        status, body = results[ev["seq"]]
        exp_status, exp_body = d["status"], d["body"]
        problems = []
        if status != exp_status:
            problems.append("status %s != %s" % (status, exp_status))
        for key in ("decision", "reason_codes", "matched_rules", "actions",
                    "balance_after", "facts"):
            if key in exp_body:
                if body.get(key) != exp_body[key]:
                    problems.append("%s: got %r want %r" %
                                    (key, body.get(key), exp_body[key]))
            elif key in body and key in ("balance_after", "facts"):
                problems.append("%s: unexpected %r" % (key, body.get(key)))
        if "explanation" in exp_body and not body.get("explanation"):
            problems.append("missing explanation")
        if problems:
            fails += 1
            print("SEQ %d FAIL: %s" % (ev["seq"], "; ".join(problems)))
            print("   body:", json.dumps(body))
        else:
            print("SEQ %d OK: %s" % (ev["seq"], body.get("decision")))
    print("FAILURES: %d / %d" % (fails, len(deliveries)))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
