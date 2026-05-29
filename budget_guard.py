"""
A budget guard — the part AgentCore calls a "PaymentSession."

AWS's docs describe a PaymentSession with a configurable budget limit
(maxSpendAmount, currency) and an expiry; when the session expires or the
budget is reached, further payments are denied. They also note a specific
edge case: if payment signing fails *after* a budget deduction, the budget
is not deducted for the failed payment.

We implement that contract here, in the open, so the governance claims in
the writeup rest on something executable rather than a bullet point. Money
is tracked in integer micro-USDC (1 USDC = 1_000_000) to avoid float drift —
a real bug you hit the moment you do money math in floats.
"""

from __future__ import annotations

from dataclasses import dataclass, field

MICRO = 1_000_000  # micro-units per USDC


def to_micro(amount: str) -> int:
    """'0.001' USDC -> 1000 micro-USDC. Exact, no float."""
    if "." in amount:
        whole, frac = amount.split(".")
    else:
        whole, frac = amount, ""
    frac = (frac + "000000")[:6]
    return int(whole or "0") * MICRO + int(frac or "0")


def to_usdc(micro: int) -> str:
    return f"{micro / MICRO:.6f}"


class BudgetExceeded(Exception):
    pass


class SessionExpired(Exception):
    pass


@dataclass
class PaymentSession:
    """Bounds total spend within a session. The whole loss-containment story
    lives or dies here."""

    max_spend_micro: int
    expires_at_step: int  # simple logical clock; real impl uses wall-clock TTL
    spent_micro: int = 0
    approved_count: int = 0
    denied_count: int = 0
    _step: int = 0
    history: list = field(default_factory=list)

    @classmethod
    def create(cls, max_spend_usdc: str, ttl_steps: int) -> "PaymentSession":
        return cls(max_spend_micro=to_micro(max_spend_usdc), expires_at_step=ttl_steps)

    def remaining_micro(self) -> int:
        return max(0, self.max_spend_micro - self.spent_micro)

    def authorize(self, amount: str) -> int:
        """Reserve budget for a payment about to be attempted.

        Returns the deducted micro amount on success. Raises if the session
        is expired or the budget can't cover it. Call settle()/refund() after
        you know whether the downstream payment actually succeeded.
        """
        self._step += 1
        amt = to_micro(amount)

        if self._step > self.expires_at_step:
            self.denied_count += 1
            self.history.append((self._step, "denied_expired", amount))
            raise SessionExpired(f"session expired at step {self.expires_at_step}")

        if amt > self.remaining_micro():
            self.denied_count += 1
            self.history.append((self._step, "denied_budget", amount))
            raise BudgetExceeded(
                f"need {amount}, only {to_usdc(self.remaining_micro())} left"
            )

        # Deduct on authorize (optimistic). refund() puts it back if signing fails.
        self.spent_micro += amt
        self.approved_count += 1
        self.history.append((self._step, "approved", amount))
        return amt

    def refund(self, amount_micro: int) -> None:
        """The documented edge case: a payment that fails *after* deduction
        must not be charged. Without this, transient signing failures
        permanently burn budget."""
        self.spent_micro -= amount_micro
        self.history.append((self._step, "refunded", to_usdc(amount_micro)))
