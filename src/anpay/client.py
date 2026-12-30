from __future__ import annotations

import http.client
import json
import platform
import re
import secrets
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Mapping, Optional, Sequence
from urllib.parse import quote, urlencode, urlsplit

from ._version import VERSION
from .errors import ApiConnectionError, ApiError, InvalidRequestError, error_from_response
from .models import CheckoutSession, Refund
from .signatures import Query, ReturnResult, Webhook

#: (method, url, headers, body, timeout seconds) → (status, headers, body). Raise OSError when unreachable.
Transport = Callable[[str, str, dict[str, str], Optional[bytes], float], tuple[int, Mapping[str, str], bytes]]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The API never redirects. Following one could hand the secret key to another host."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _urllib_transport(method: str, url: str, headers: dict[str, str], body: Optional[bytes],
                      timeout: float) -> tuple[int, Mapping[str, str], bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with _opener.open(req, timeout=timeout) as res:
            return res.status, dict(res.headers), res.read()
    except urllib.error.HTTPError as e:
        with e:
            return e.code, dict(e.headers), e.read()


class CheckoutSessions:
    def __init__(self, client: "Anpay") -> None:
        self._client = client

    def create(self, *, amount: int, currency: str, description: str, return_url: str,
               cancel_url: Optional[str] = None, customer_ref: Optional[str] = None,
               customer: Optional[Mapping[str, str]] = None, metadata: Optional[Mapping[str, str]] = None,
               line_items: Optional[Sequence[Mapping[str, Any]]] = None, preferred_gateway: Optional[str] = None,
               expires_in_minutes: Optional[int] = None, idempotency_key: Optional[str] = None) -> CheckoutSession:
        """Start a checkout, then send the customer to ``session.url``.

        amount: integer minor units (150000 = LKR 1,500.00). currency: LKR or USD. return_url: allowlisted.
        customer: first_name, last_name, email, phone, address, city, country.
        line_items: ``[{name, quantity, unit_amount}]`` adding up to amount (build them with LineItems.fit()).
        Pass your own idempotency_key (for example "order-1001") so a retry never creates a second checkout.
        """
        body = {"amount": amount, "currency": currency, "description": description, "return_url": return_url,
                "cancel_url": cancel_url, "customer_ref": customer_ref, "customer": customer, "metadata": metadata,
                "line_items": line_items, "preferred_gateway": preferred_gateway,
                "expires_in_minutes": expires_in_minutes}
        return CheckoutSession(self._client.request(
            "POST", "v1/checkout-sessions", {k: v for k, v in body.items() if v is not None}, idempotency_key))

    def retrieve(self, id: str) -> CheckoutSession:
        """The authoritative state. Use it (or a webhook) before delivering an order."""
        return CheckoutSession(self._client.request("GET", f"v1/checkout-sessions/{quote(id, safe='')}"))

    def cancel(self, id: str, idempotency_key: Optional[str] = None) -> CheckoutSession:
        """Stop an unpaid checkout. A paid one raises ConflictError (refund it instead)."""
        return CheckoutSession(self._client.request(
            "POST", f"v1/checkout-sessions/{quote(id, safe='')}/cancel", {}, idempotency_key or f"cancel-{id}"))


class Refunds:
    def __init__(self, client: "Anpay") -> None:
        self._client = client

    def create(self, checkout_session_id: str, amount: Optional[int], reason: str,
               idempotency_key: Optional[str] = None) -> Refund:
        """Refund a paid checkout through the gateway that took it. amount None = everything not yet refunded.

        Pass your own idempotency_key (for example "order-1001-refund-1") so a retry never refunds twice.
        """
        body: dict[str, Any] = {"checkout_session": checkout_session_id, "reason": reason}
        if amount is not None:
            body["amount"] = amount
        return Refund(self._client.request("POST", "v1/refunds", body, idempotency_key))

    def retrieve(self, id: str) -> Refund:
        return Refund(self._client.request("GET", f"v1/refunds/{quote(id, safe='')}"))


class Gateways:
    def __init__(self, client: "Anpay") -> None:
        self._client = client

    def available(self, amount: int, currency: str, country: Optional[str] = None) -> dict[str, Any]:
        """What the customer would be offered right now for this amount, before creating a checkout."""
        query = {"amount": str(amount), "currency": currency.upper()}
        if country:
            query["country"] = country.upper()
        return self._client.request("GET", "v1/gateways/available", query=query)


class Anpay:
    """anpay API client. Server side only: it holds a secret key. Safe to share between threads.

    base_url        your anpay address
    timeout         seconds per request
    max_retries     retries on network errors, 5xx and 429, always with the same Idempotency-Key
    retry_delay     first retry delay in seconds, doubled each time
    signing_secret  the site's webhook secret: also signs every request, as anpay's high-security mode requires
    transport       your own HTTP function, for tests or a different HTTP library
    """

    def __init__(self, api_key: str, *, base_url: str, timeout: float = 30, max_retries: int = 2,
                 retry_delay: float = 0.5, signing_secret: Optional[str] = None,
                 transport: Optional[Transport] = None) -> None:
        if not re.fullmatch(r"(sk|pk|dk)_(live|test)_[0-9a-f]{48}", api_key or ""):
            raise InvalidRequestError("That does not look like an anpay API key (sk_live_…, sk_test_…).",
                                      0, "invalid_api_key")
        parts = urlsplit(base_url or "")
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise InvalidRequestError("Set base_url to your anpay address, for example https://pay.example.lk.",
                                      0, "missing_base_url")
        self.base_url = base_url.rstrip("/")
        self._key = api_key
        self._timeout = timeout
        self._max_retries = max_retries
        self._retry_delay = retry_delay
        self._signing_secret = signing_secret
        self._transport = transport or _urllib_transport
        self.checkout_sessions = CheckoutSessions(self)
        self.refunds = Refunds(self)
        self.gateways = Gateways(self)

    def __repr__(self) -> str:  # never shows the key
        return f"<Anpay {self.base_url} {'live' if self.is_live() else 'test'}>"

    def is_live(self) -> bool:
        return "_live_" in self._key

    def confirm_return(self, query: Query, webhook_secret: str) -> CheckoutSession:
        """The customer is back on your return_url: check anpay's signature, then ask anpay for the real state.

        Deliver only if ``session.is_paid()``. Raises SignatureVerificationError for a forged or expired link.
        """
        return self.checkout_sessions.retrieve(ReturnResult.verify(query, webhook_secret).session_id)

    def client_status(self, session_id: str) -> dict[str, Any]:
        """Publishable keys: just the status."""
        return self.request("GET", f"v1/client/checkout-sessions/{quote(session_id, safe='')}/status")

    @staticmethod
    def new_idempotency_key() -> str:
        return "anpay-python-" + secrets.token_hex(16)

    def request(self, method: str, path: str, body: Optional[Mapping[str, Any]] = None,
                idempotency_key: Optional[str] = None, query: Optional[Mapping[str, str]] = None) -> dict[str, Any]:
        """One API call with retries. POSTs always carry an Idempotency-Key (generated when not given)."""
        url = f"{self.base_url}/{path.lstrip('/')}" + (f"?{urlencode(query)}" if query else "")
        data = None if body is None else json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        headers = {"Authorization": f"Bearer {self._key}", "Accept": "application/json",
                   "User-Agent": f"anpay-python/{VERSION} Python/{platform.python_version()}"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        if method == "POST":
            headers["Idempotency-Key"] = idempotency_key or self.new_idempotency_key()

        attempt = 0
        while True:
            if self._signing_secret:
                headers["X-Anpay-Signature"] = Webhook.signature(self._signing_secret, data or b"")
            delay = self._retry_delay * 2 ** attempt
            try:
                status, raw_headers, raw = self._transport(method, url, dict(headers), data, self._timeout)
            except (OSError, http.client.HTTPException) as e:
                if attempt >= self._max_retries:
                    raise ApiConnectionError(f"Could not reach anpay at {self.base_url}: {e}") from e
            else:
                reply_headers = {k.lower(): v for k, v in raw_headers.items()}
                if not ((status >= 500 or status == 429) and attempt < self._max_retries):
                    return self._parse(status, reply_headers, raw)
                retry_after = reply_headers.get("retry-after", "")
                if re.fullmatch(r"[0-9]{1,9}", retry_after) and int(retry_after) > 0:
                    delay = min(int(retry_after), 30)
            attempt += 1
            if delay > 0:
                time.sleep(delay)

    @staticmethod
    def _parse(status: int, headers: Mapping[str, str], raw: bytes) -> dict[str, Any]:
        try:
            data = json.loads(raw) if raw else {}
        except ValueError:
            data = None
        if not 200 <= status < 300:
            raise error_from_response(status, data, headers.get("x-request-id"))
        if not isinstance(data, dict):
            raise ApiError("anpay sent a reply that is not JSON.", status, "invalid_response")
        return data
