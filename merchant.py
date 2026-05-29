"""
A paid API that speaks x402.

This is the merchant side. A normal API answers your request. An x402 API
answers an *unpaid* request with HTTP 402 Payment Required plus a machine-
readable description of how to pay. The client pays, retries with proof, and
only then gets the data.

The whole point of x402: no accounts, no API keys, no pre-negotiated billing.
The price and payment instructions live in the 402 response itself. We
implement it as an in-process WSGI-free handler so the experiment has zero
network flakiness and is trivially reproducible.

settlement is mocked (see wallet.py). The merchant verifies the agent's
signature and checks the nonce hasn't been reused; it does not settle on a
chain.
"""

from __future__ import annotations

import secrets

from wallet import verify_payment

PRICE_USDC = "0.001"  # 1/10 of a cent — a real microtransaction
MERCHANT_ADDRESS = "0xmerchant000feed"
RESOURCE = "/v1/market-data"


class PaymentRequired(Exception):
    """Raised to signal a 402 with the requirements the client must satisfy."""

    def __init__(self, requirements: dict):
        self.requirements = requirements


class Merchant:
    """Serves one paid resource. Tracks spent nonces to block replay."""

    def __init__(self) -> None:
        self._used_nonces: set[str] = set()
        self.requests_served = 0
        self.payments_accepted = 0
        self.replays_blocked = 0

    def _make_requirements(self) -> dict:
        # A fresh nonce per challenge — this is what stops a captured proof
        # from being replayed for a second free call.
        return {
            "scheme": "exact",
            "amount": PRICE_USDC,
            "currency": "USDC",
            "pay_to": MERCHANT_ADDRESS,
            "resource": RESOURCE,
            "nonce": secrets.token_hex(8),
        }

    def handle(self, payment_proof: dict | None) -> tuple[int, dict]:
        """Return (http_status, body).

        No proof  -> 402 with payment requirements.
        Bad proof -> 402 again (with a fresh challenge).
        Good proof-> 200 with the data.
        """
        if payment_proof is None:
            return 402, {"error": "payment required", "accepts": self._make_requirements()}

        # 1) signature must be valid
        if not verify_payment(payment_proof):
            return 402, {"error": "invalid signature", "accepts": self._make_requirements()}

        p = payment_proof["payload"]

        # 2) must pay the right amount, to us, for this resource
        if p["pay_to"] != MERCHANT_ADDRESS or p["resource"] != RESOURCE:
            return 402, {"error": "wrong recipient/resource", "accepts": self._make_requirements()}
        if p["amount"] != PRICE_USDC:
            return 402, {"error": "wrong amount", "accepts": self._make_requirements()}

        # 3) nonce must be fresh (replay protection)
        if p["nonce"] in self._used_nonces:
            self.replays_blocked += 1
            return 402, {"error": "nonce already used (replay)", "accepts": self._make_requirements()}

        self._used_nonces.add(p["nonce"])
        self.payments_accepted += 1
        self.requests_served += 1
        return 200, {"data": {"symbol": "ACME", "price": 412.07, "ts": "2026-05-29T00:00:00Z"}}
