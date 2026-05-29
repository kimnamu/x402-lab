"""
Tests. Run: .venv/bin/python -m pytest test_x402.py -v
(or plain: .venv/bin/python test_x402.py)

These exist so the claims in the writeup are checkable, not just asserted.
Each test maps to a sentence in the governance piece.
"""

from __future__ import annotations

from agent import PaymentBlocked, call_paid_api
from budget_guard import BudgetExceeded, PaymentSession, SessionExpired, to_micro
from merchant import Merchant
from wallet import Wallet, verify_payment


def test_happy_path():
    m, w = Merchant(), Wallet.create()
    data = call_paid_api(m, w, None)
    assert data["data"]["symbol"] == "ACME"
    assert m.payments_accepted == 1


def test_signature_tampering_rejected():
    """Bumping the amount down after signing invalidates the proof."""
    w = Wallet.create()
    reqs = {"scheme": "exact", "amount": "0.001", "currency": "USDC",
            "pay_to": "0xm", "resource": "/r", "nonce": "n1"}
    proof = w.sign_payment(reqs)
    assert verify_payment(proof) is True
    proof["payload"]["amount"] = "0.000"
    assert verify_payment(proof) is False


def test_replay_blocked():
    """A captured proof can't be reused — the merchant tracks nonces."""
    m, w = Merchant(), Wallet.create()
    _, body = m.handle(None)
    proof = w.sign_payment(body["accepts"])
    s1, _ = m.handle(proof)
    s2, b2 = m.handle(proof)  # same proof again
    assert s1 == 200
    assert s2 == 402 and "replay" in b2["error"]
    assert m.replays_blocked == 1


def test_budget_caps_loss():
    """$0.05 ceiling stops a 100-call runaway at call 51."""
    m, w = Merchant(), Wallet.create()
    s = PaymentSession.create("0.05", ttl_steps=10_000)
    paid = blocked = 0
    for _ in range(100):
        try:
            call_paid_api(m, w, s)
            paid += 1
        except PaymentBlocked:
            blocked += 1
    assert paid == 50 and blocked == 50
    assert s.spent_micro == to_micro("0.05")


def test_ttl_caps_time():
    """TTL stops the agent even when budget is effectively unlimited."""
    m, w = Merchant(), Wallet.create()
    s = PaymentSession.create("999.0", ttl_steps=20)
    paid = 0
    for _ in range(100):
        try:
            call_paid_api(m, w, s)
            paid += 1
        except PaymentBlocked:
            pass
    assert paid == 20


def test_failed_payment_refunds_budget():
    """Documented edge case: a payment failing after reservation must not
    permanently consume budget."""
    m, w = Merchant(), Wallet.create()
    s = PaymentSession.create("1.0", ttl_steps=10_000)
    real = w.sign_payment
    st = {"n": 0}

    def flaky(reqs):
        st["n"] += 1
        p = real(reqs)
        if st["n"] == 2:
            p["signature"] = "AAAA" + p["signature"][4:]
        return p

    w.sign_payment = flaky  # type: ignore
    ok = 0
    for _ in range(3):
        try:
            call_paid_api(m, w, s)
            ok += 1
        except RuntimeError:
            pass
    assert ok == 2
    assert s.spent_micro == to_micro("0.002")  # 2 good calls, failed one refunded


def test_money_math_is_exact():
    """Float money math drifts; we use integer micro-units."""
    total = 0
    for _ in range(1000):
        total += to_micro("0.001")
    assert total == to_micro("1.0")  # 1000 * 0.001 == 1.000 exactly


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    passed = 0
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
        passed += 1
    print(f"\n{passed}/{len(fns)} passed")
