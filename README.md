# x402-lab

A from-scratch implementation of the **x402 agent-payment flow** — the open
protocol that powers [Amazon Bedrock AgentCore Payments](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments.html)
(previewed May 2026) — built to see what a managed service hides behind
"connect a wallet and your agent transacts autonomously."

The goal isn't to reimplement AWS. It's to make the **governance questions
executable**: instead of asserting "set a budget or an agent can spend
without bound," this repo runs the runaway loop both ways and prints the
numbers.

> **Scope & honesty.** This implements the *protocol mechanics* (HTTP 402
> challenge → Ed25519-signed payment proof → verified retry) and a
> PaymentSession-style budget guard. Cryptographic signing is **real**.
> Settlement is **mocked** — no blockchain, no real funds. The signature is
> the security-relevant artifact (it authorizes "this wallet pays X to Y for
> Z"); on-chain settlement is orthogonal to the governance questions studied
> here.

## What's inside

| File | What it is |
|---|---|
| `wallet.py` | Agent wallet — real Ed25519 keypair, signs payment payloads |
| `merchant.py` | A paid API that speaks x402 (returns HTTP 402 + payment requirements) |
| `agent.py` | Client that completes the 402 handshake, with the budget guard wired in |
| `budget_guard.py` | `PaymentSession` — budget ceiling + TTL + the refund edge case |
| `experiment.py` | The runaway-spend experiment, guarded vs unguarded |
| `test_x402.py` | 7 tests; each maps to a claim in the writeup |

## Run it

```bash
python3 -m venv .venv
.venv/bin/pip install cryptography
.venv/bin/python test_x402.py        # 7/7 passing
.venv/bin/python experiment.py       # the numbers below
```

## The experiment

Same buggy/prompt-injected agent stuck in a 100-call loop against a paid API
priced at $0.001/call (a real microtransaction — below a credit card's
minimum fee, which is why x402 uses stablecoins).

| Mode | Payments | Spent | Stopped at |
|---|---|---|---|
| **No guard (PAYG)** | 100 / 100 | $0.100 | never — pays for all |
| **Budget guard ($0.05)** | 50 | $0.050 | call #51 |
| **TTL guard (20 attempts, $999 budget)** | 20 | — | call #21, on *time* not money |

Two findings worth the writeup:

1. **Budget alone is not enough.** A slow-drip agent that stays under any
   single budget can still run forever. The TTL case has a $999 ceiling it
   never touches — *time* is the limiter. You need both.

2. **"A human will notice and stop it" is not a control.** The full x402
   handshake (challenge → sign → verify) runs at **~3,500 payments/sec** on
   an M-series laptop — about **$210/minute** of autonomous spend at
   $0.001/call. The loop outruns human reaction by orders of magnitude.
   (`results.json` records the exact env + numbers from your run.)

Plus the documented edge case: a payment that **fails after** budget is
reserved must not burn the budget. `test_failed_payment_refunds_budget`
proves the refund path keeps spend exact.

## Why this exists

Written as the executable backbone for two posts on
[kimnamu.github.io](https://kimnamu.github.io):
the AgentCore Payments breakdown and the commerce-agent governance framework.
Claims in those posts that have a number behind them have *this* number.

---

*MIT-licensed code. Settlement mocked; do not use as a real payment system.*
