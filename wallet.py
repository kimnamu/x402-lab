"""
Minimal agent wallet — real Ed25519 keypair + signing.

This is the piece AgentCore Payments hides behind "connect a Coinbase CDP
wallet or Stripe Privy wallet." Underneath, an agent payment is a signed
authorization over the payment requirements the merchant returned in its
HTTP 402 response. We implement that signing here so we can see exactly
what an agent commits to when it "pays."

NOTE: settlement is mocked. We produce a real cryptographic signature over
the payment payload (the part that actually matters for authorization and
non-repudiation), but we do NOT broadcast anything to a blockchain. No real
funds move. The signature proves "this wallet authorized paying X to Y for
resource Z at time T" — which is the security-relevant artifact.
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _unb64(s: str) -> bytes:
    return base64.b64decode(s.encode("ascii"))


def canonical(payload: dict) -> bytes:
    """Deterministic bytes for a payload so signer and verifier agree.

    Sorting keys matters: if the agent signs {"a":1,"b":2} but the verifier
    hashes {"b":2,"a":1}, signatures fail for no good reason. x402-style
    flows pin a canonical encoding for exactly this.
    """
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


@dataclass
class Wallet:
    """An agent's wallet. Holds the signing key; can sign payment payloads."""

    _sk: Ed25519PrivateKey
    address: str  # public-key fingerprint, stands in for an on-chain address

    @classmethod
    def create(cls) -> "Wallet":
        sk = Ed25519PrivateKey.generate()
        pk_raw = sk.public_key().public_bytes_raw()
        address = "0x" + _b64(pk_raw)[:16].lower().replace("/", "0").replace("+", "0")
        return cls(_sk=sk, address=address)

    @property
    def public_key_b64(self) -> str:
        return _b64(self._sk.public_key().public_bytes_raw())

    def sign_payment(self, requirements: dict) -> dict:
        """Sign a merchant's payment requirements → an x402-style payment proof.

        `requirements` is what the merchant put in its 402 response: how much,
        to which address, for which resource, with a nonce so the proof can't
        be replayed.
        """
        payload = {
            "scheme": requirements["scheme"],
            "amount": requirements["amount"],
            "currency": requirements["currency"],
            "pay_to": requirements["pay_to"],
            "resource": requirements["resource"],
            "nonce": requirements["nonce"],
            "from": self.address,
        }
        sig = self._sk.sign(canonical(payload))
        return {
            "payload": payload,
            "signature": _b64(sig),
            "public_key": self.public_key_b64,
        }


def verify_payment(proof: dict) -> bool:
    """Merchant side: verify the agent's signature over the payment payload.

    Returns True only if the signature is valid for the claimed public key
    over the exact payload. Any tampering (amount bumped down, pay_to swapped)
    invalidates it.
    """
    try:
        pk = Ed25519PublicKey.from_public_bytes(_unb64(proof["public_key"]))
        pk.verify(_unb64(proof["signature"]), canonical(proof["payload"]))
        return True
    except Exception:
        return False


if __name__ == "__main__":
    # Smoke test: sign and verify, then show tampering is caught.
    w = Wallet.create()
    reqs = {
        "scheme": "exact",
        "amount": "0.001",
        "currency": "USDC",
        "pay_to": "0xmerchant000feed",
        "resource": "/v1/market-data",
        "nonce": "abc123",
    }
    proof = w.sign_payment(reqs)
    print("wallet address:", w.address)
    print("verify (untampered):", verify_payment(proof))

    tampered = json.loads(json.dumps(proof))
    tampered["payload"]["amount"] = "0.000"  # try to pay less
    print("verify (amount tampered):", verify_payment(tampered))
