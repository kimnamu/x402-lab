"""
An agent that pays for what it calls.

This is the client side of x402, plus the budget guard wired in. The flow is
the three steps the x402 spec compresses the old 5-step payment dance into:

    1. request the resource  -> get 402 + requirements
    2. authorize against the session budget, then sign the requirements
    3. retry with the proof   -> get 200 + data

The budget guard sits *between* steps 1 and 2. That placement is the entire
governance lever: an agent can want to pay, but the session decides whether
it may. Take the guard out (PAYG mode) and the agent will pay for anything,
forever — which is exactly the runaway we measure in experiment.py.
"""

from __future__ import annotations

from budget_guard import BudgetExceeded, PaymentSession, SessionExpired
from merchant import Merchant
from wallet import Wallet


class PaymentBlocked(Exception):
    pass


def call_paid_api(
    merchant: Merchant,
    wallet: Wallet,
    session: PaymentSession | None,
    *,
    log: list | None = None,
) -> dict:
    """Call the merchant's paid endpoint, paying via x402 if challenged.

    If `session` is None, the agent is in pay-as-you-go mode: no budget
    ceiling, no expiry. This is the unguarded baseline.
    """
    # Step 1: unpaid request -> expect 402
    status, body = merchant.handle(None)
    if status == 200:
        return body  # free endpoint, nothing to pay

    requirements = body["accepts"]
    amount = requirements["amount"]

    # Budget gate (skipped entirely in PAYG mode)
    reserved = None
    if session is not None:
        try:
            reserved = session.authorize(amount)
        except (BudgetExceeded, SessionExpired) as e:
            if log is not None:
                log.append(("blocked", str(e)))
            raise PaymentBlocked(str(e)) from e

    # Step 2: sign the requirements
    proof = wallet.sign_payment(requirements)

    # Step 3: retry with proof
    status, body = merchant.handle(proof)
    if status != 200:
        # Payment failed after we reserved budget -> refund (documented edge case)
        if session is not None and reserved is not None:
            session.refund(reserved)
        raise RuntimeError(f"payment failed: {body.get('error')}")

    if log is not None:
        log.append(("paid", amount))
    return body
