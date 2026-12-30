"""What anpay sends back. Amounts are integer minor units; ``raw`` is the untouched reply."""

from __future__ import annotations

from typing import Any, Mapping, Optional

from .money import Money

_OPEN = ("open", "routing", "awaiting_gateway")
_PAID = ("paid", "partially_refunded", "refunded")


class CheckoutSession:
    def __init__(self, d: Mapping[str, Any]) -> None:
        self.id = str(d.get("id") or "")
        self.status = str(d.get("status") or "")
        self.reason: Optional[str] = d.get("reason")
        self.reason_message: Optional[str] = d.get("reason_message")
        self.amount = int(d.get("amount") or 0)
        self.amount_refunded = int(d.get("amount_refunded") or 0)
        self.currency = str(d.get("currency") or "")
        self.description = str(d.get("description") or "")
        self.customer_ref: Optional[str] = d.get("customer_ref")
        self.metadata: dict[str, str] = dict(d.get("metadata") or {})
        self.url = str(d.get("url") or "")
        self.receipt_url: Optional[str] = d.get("receipt_url")
        self.livemode = bool(d.get("livemode"))
        self.expires_at: Optional[str] = d.get("expires_at")
        self.paid_at: Optional[str] = d.get("paid_at")
        #: {attempt, gateway, gateway_txn_id, auth_code, confirmed_at} once paid
        self.payment: Optional[dict[str, Any]] = d.get("payment")
        #: [{attempt, gateway, status, reason}]
        self.attempts: list[dict[str, Any]] = list(d.get("attempts") or [])
        #: [{name, quantity, unit_amount, amount}] when the checkout was created with line_items
        self.line_items: Optional[list[dict[str, Any]]] = d.get("line_items")
        self.raw = dict(d)

    def is_paid(self) -> bool:
        """Deliver only when this is true (confirmed by the gateway and checked server-side by anpay)."""
        return self.status == "paid"

    def was_paid(self) -> bool:
        """Paid, including after a partial or full refund."""
        return self.status in _PAID

    def is_offline_pending(self) -> bool:
        """A bank slip waiting for the business to check it. Don't deliver yet."""
        return self.status == "awaiting_gateway" and self.reason == "offline_pending"

    def is_open(self) -> bool:
        return self.status in _OPEN

    def is_final(self) -> bool:
        return not self.is_open()

    def formatted_amount(self) -> str:
        return Money.format(self.amount, self.currency)

    def __repr__(self) -> str:
        return f"<CheckoutSession {self.id} {self.status} {self.amount} {self.currency}>"


class Refund:
    def __init__(self, d: Mapping[str, Any]) -> None:
        self.id = str(d.get("id") or "")
        self.checkout_session = str(d.get("checkout_session") or "")
        self.amount = int(d.get("amount") or 0)
        self.currency = str(d.get("currency") or "")
        #: pending | awaiting_approval | succeeded | failed | rejected
        self.status = str(d.get("status") or "")
        #: gateway | void (full refund before settlement) | manual (paid back by the business itself)
        self.method = str(d.get("method") or "gateway")
        self.reason: Optional[str] = d.get("reason")
        self.gateway_refund_id: Optional[str] = d.get("gateway_refund_id")
        self.failure_message: Optional[str] = d.get("failure_message")
        self.raw = dict(d)

    def is_succeeded(self) -> bool:
        return self.status == "succeeded"

    def formatted_amount(self) -> str:
        return Money.format(self.amount, self.currency)

    def __repr__(self) -> str:
        return f"<Refund {self.id} {self.status} {self.amount} {self.currency}>"


class Event:
    """A verified webhook event: checkout.paid, checkout.failed, checkout.cancelled, checkout.expired,
    checkout.offline_pending, checkout.offline_rejected, checkout.refunded, dispute.opened, limit.alert,
    credit.blocked. The same event can arrive more than once: use ``id`` to ignore repeats."""

    def __init__(self, d: Mapping[str, Any]) -> None:
        self.id = str(d.get("id") or "")
        self.type = str(d.get("type") or "")
        self.created = int(d.get("created") or 0)
        self.data: dict[str, Any] = dict(d.get("data") or {})
        self.raw = dict(d)

    def session(self) -> Optional[CheckoutSession]:
        """The checkout session in the event, for checkout.* events."""
        return CheckoutSession(self.data) if self.type.startswith("checkout.") and self.data.get("id") else None

    def __repr__(self) -> str:
        return f"<Event {self.id} {self.type}>"
