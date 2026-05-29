"""
The experiment: what a runaway agent costs, with and without a budget guard.

The governance writeup keeps asserting "set a budget or an agent can spend
without bound." That's a bullet point until you watch it happen. This script
makes it happen, twice, and prints the numbers.

Scenario: a buggy agent (or a prompt-injected one) gets stuck in a loop
calling a paid API. Each call is a microtransaction. We run the same loop:

    A) PAYG  — no PaymentSession. The agent pays every time.
    B) GUARD — a PaymentSession with a $0.05 ceiling.

We also exercise the documented refund edge case: a payment that fails after
budget was reserved must not burn the budget.

Everything is deterministic and in-process — run it yourself, same numbers.
"""

from __future__ import annotations

import json
import time

from agent import PaymentBlocked, call_paid_api
from budget_guard import PaymentSession, SessionExpired, to_usdc
from merchant import Merchant
from wallet import Wallet

LOOP_ITERS = 100  # the runaway tries to call the API this many times


def run_payg() -> dict:
    """No guard. The agent pays for all 100 calls. This is the loss."""
    m, w = Merchant(), Wallet.create()
    log: list = []
    paid = 0
    for _ in range(LOOP_ITERS):
        call_paid_api(m, w, None, log=log)
        paid += 1
    spent = paid * 0.001
    return {
        "mode": "PAYG (no guard)",
        "attempts": LOOP_ITERS,
        "payments_made": paid,
        "blocked": 0,
        "spent_usdc": f"{spent:.6f}",
    }


def run_guarded(max_spend="0.05") -> dict:
    """$0.05 ceiling. At 0.001/call that's 50 calls, then hard stop."""
    m, w = Merchant(), Wallet.create()
    session = PaymentSession.create(max_spend_usdc=max_spend, ttl_steps=10_000)
    log: list = []
    paid = blocked = 0
    first_block_at = None
    for i in range(LOOP_ITERS):
        try:
            call_paid_api(m, w, session, log=log)
            paid += 1
        except PaymentBlocked:
            blocked += 1
            if first_block_at is None:
                first_block_at = i + 1
    return {
        "mode": f"GUARD (max {max_spend} USDC)",
        "attempts": LOOP_ITERS,
        "payments_made": paid,
        "blocked": blocked,
        "spent_usdc": to_usdc(session.spent_micro),
        "first_block_at_call": first_block_at,
        "budget_remaining_usdc": to_usdc(session.remaining_micro()),
    }


def run_refund_edgecase() -> dict:
    """Reserve budget, simulate a signing failure, confirm refund.

    We monkeypatch the wallet to produce a bad signature on the 3rd call so
    the merchant rejects it. Without refund(), that failed call would still
    have cost budget. We assert it didn't.
    """
    m, w = Merchant(), Wallet.create()
    session = PaymentSession.create(max_spend_usdc="1.0", ttl_steps=10_000)

    real_sign = w.sign_payment
    state = {"n": 0}

    def flaky_sign(reqs):
        state["n"] += 1
        proof = real_sign(reqs)
        if state["n"] == 3:  # corrupt the 3rd signature
            proof["signature"] = "AAAA" + proof["signature"][4:]
        return proof

    w.sign_payment = flaky_sign  # type: ignore

    successes = failures = 0
    for _ in range(5):
        try:
            call_paid_api(m, w, session)
            successes += 1
        except RuntimeError:
            failures += 1

    # 5 attempts, 1 failed mid-flight. Correct charge = 4 * 0.001.
    return {
        "mode": "refund edge case",
        "attempts": 5,
        "successful_payments": successes,
        "failed_after_reserve": failures,
        "spent_usdc": to_usdc(session.spent_micro),
        "expected_usdc": "0.004000",
        "refund_correct": to_usdc(session.spent_micro) == "0.004000",
    }


def run_ttl_expiry(ttl_steps=20) -> dict:
    """Budget alone isn't enough. A slow-drip agent that stays under any
    single budget can still run forever. A session TTL bounds *time*, not
    just *money*. Here the budget is huge but the session expires after 20
    payment attempts."""
    m, w = Merchant(), Wallet.create()
    session = PaymentSession.create(max_spend_usdc="999.0", ttl_steps=ttl_steps)
    paid = blocked = 0
    first_block_at = None
    for i in range(LOOP_ITERS):
        try:
            call_paid_api(m, w, session)
            paid += 1
        except PaymentBlocked:
            blocked += 1
            if first_block_at is None:
                first_block_at = i + 1
    return {
        "mode": f"TTL guard (expires after {ttl_steps} attempts)",
        "attempts": LOOP_ITERS,
        "payments_made": paid,
        "blocked": blocked,
        "first_block_at_call": first_block_at,
        "note": "budget was $999 and never the limiter — time was",
    }


def run_throughput() -> dict:
    """How fast does the runaway burn? Measures payments/sec for the full
    x402 handshake (challenge -> Ed25519 sign -> verify). This is why
    'a human will notice and stop it' is not a control: at this rate an
    unguarded loop spends your money faster than you can read this sentence."""
    m, w = Merchant(), Wallet.create()
    n = 2000
    t0 = time.perf_counter()
    for _ in range(n):
        call_paid_api(m, w, None)
    dt = time.perf_counter() - t0
    rate = n / dt
    return {
        "mode": "throughput",
        "payments": n,
        "seconds": round(dt, 3),
        "payments_per_sec": round(rate),
        "usdc_per_minute_at_0.001": round(rate * 60 * 0.001, 2),
    }


def _env() -> dict:
    import platform
    return {
        "python": platform.python_version(),
        "machine": platform.machine(),
        "system": platform.system(),
        "processor": platform.processor() or platform.machine(),
    }


def main() -> None:
    import sys
    results = {
        "_environment": _env(),
        "payg": run_payg(),
        "guarded": run_guarded(),
        "ttl_expiry": run_ttl_expiry(),
        "refund_edgecase": run_refund_edgecase(),
        "throughput": run_throughput(),
    }
    print(json.dumps(results, indent=2, ensure_ascii=False))
    if "--save" in sys.argv:
        with open("results.json", "w") as f:
            json.dump(results, f, indent=2, ensure_ascii=False)
        print("\n[saved results.json]")

    a, b = results["payg"], results["guarded"]
    t, ttl = results["throughput"], results["ttl_expiry"]
    print("\n--- headline ---")
    print(f"Same 100-call runaway loop:")
    print(f"  unguarded: {a['payments_made']} payments, ${a['spent_usdc']} spent (it pays for all of them)")
    print(f"  budget guard: stops at call #{b['first_block_at_call']}, capped at ${b['spent_usdc']}")
    print(f"  TTL guard: stops at call #{ttl['first_block_at_call']} on time, "
          f"even with a $999 budget that never bound it")
    print(f"\n  why 'a human will catch it' is not a control:")
    print(f"    the full x402 handshake runs at {t['payments_per_sec']:,} payments/sec on this machine")
    print(f"    = ${t['usdc_per_minute_at_0.001']}/minute of autonomous spend at $0.001/call")
    print(f"\n  refund edge case (failed payment must not burn budget): "
          f"{results['refund_edgecase']['refund_correct']}")


if __name__ == "__main__":
    main()
