"""Webhook and return-link signature checks."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
from dataclasses import dataclass
from typing import Any, Mapping, Optional, Union
from urllib.parse import parse_qsl

from .errors import SignatureVerificationError
from .models import Event

DEFAULT_TOLERANCE = 300

RawBody = Union[bytes, str]
Query = Union[str, bytes, Mapping[str, Any]]


def _bytes(value: RawBody) -> bytes:
    return value.encode() if isinstance(value, str) else bytes(value)


def _hmac(secret: str, data: bytes) -> "hmac.HMAC":
    return hmac.new(secret.encode(), data, hashlib.sha256)


class Webhook:
    """Header: ``X-Anpay-Signature: t=<unix time>,v1=<hex HMAC-SHA256 of "<t>.<raw body>">``.

    Always verify the RAW body (Django ``request.body``, FastAPI ``await request.body()``, Flask
    ``request.get_data()``), never parsed and re-encoded JSON.
    """

    @staticmethod
    def signature(secret: str, payload: RawBody, timestamp: Optional[int] = None) -> str:
        """Build a signature header. Used for signed API requests and in tests."""
        t = int(time.time()) if timestamp is None else timestamp
        return f"t={t},v1={_hmac(secret, b'%d.' % t + _bytes(payload)).hexdigest()}"

    @staticmethod
    def verify(payload: RawBody, signature_header: Optional[str], secret: str,
               tolerance: int = DEFAULT_TOLERANCE) -> None:
        if not secret:
            raise SignatureVerificationError("No webhook secret configured.")
        m = re.search(r"t=([0-9]{1,15}),v1=([a-f0-9]{64})", signature_header or "")
        if not m:
            raise SignatureVerificationError("Missing or malformed X-Anpay-Signature header.")
        if tolerance > 0 and abs(time.time() - int(m[1])) > tolerance:
            raise SignatureVerificationError("The webhook signature is too old (or the server clock is wrong).")
        if not hmac.compare_digest(_hmac(secret, m[1].encode() + b"." + _bytes(payload)).hexdigest(), m[2]):
            raise SignatureVerificationError("The webhook signature does not match.")

    @staticmethod
    def construct_event(payload: RawBody, signature_header: Optional[str], secret: str,
                        tolerance: int = DEFAULT_TOLERANCE) -> Event:
        """Verify, then parse. Raises SignatureVerificationError."""
        Webhook.verify(payload, signature_header, secret, tolerance)
        try:
            data = json.loads(payload)
        except ValueError:
            data = None
        if not isinstance(data, dict) or not data.get("id") or not data.get("type"):
            raise SignatureVerificationError("The webhook body is not a valid anpay event.")
        return Event(data)


@dataclass(frozen=True)
class ReturnResult:
    """The customer coming back to your return_url:
    ``?anpay_session=cs_…&status=paid|failed|cancelled|expired|offline_pending&reason=…&sig=…``

    The signature proves anpay sent them, but a return is never proof of payment on its own: use
    ``anpay.confirm_return()``, which also asks anpay for the real state.
    """

    session_id: str
    status: str
    reason: Optional[str] = None

    @staticmethod
    def verify(query: Query, webhook_secret: str) -> "ReturnResult":
        """``query``: Django ``request.GET``, FastAPI ``request.query_params``, Flask ``request.args``,
        a dict, a query string or a full URL."""
        q = _params(query)
        parts = q.get("sig", "").split(".")
        if len(parts) != 2 or not all(parts):
            raise SignatureVerificationError("The return link has no anpay signature.")
        payload, mac = parts
        if not webhook_secret or not hmac.compare_digest(
                base64.urlsafe_b64encode(_hmac(webhook_secret, payload.encode()).digest()).rstrip(b"="), mac.encode()):
            raise SignatureVerificationError("The return link signature does not match.")
        try:
            claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        except ValueError:
            claims = None
        if not isinstance(claims, dict) or int(claims.get("exp") or 0) < time.time():
            raise SignatureVerificationError("The return link has expired.")
        if q.get("anpay_session") != claims.get("sid") or q.get("status") != claims.get("status"):
            raise SignatureVerificationError("The return link was changed.")
        return ReturnResult(str(claims["sid"]), str(claims["status"]), claims.get("reason"))


def _params(query: Query) -> dict[str, str]:
    if isinstance(query, bytes):
        query = query.decode("utf-8", "replace")
    if isinstance(query, str):
        return dict(parse_qsl(query.split("?", 1)[-1].split("#", 1)[0], keep_blank_values=True))
    out = {}
    for k in query:
        v = query[k]
        if isinstance(v, (list, tuple)):  # urllib.parse.parse_qs()
            v = v[0] if v else None
        if v is not None:
            out[str(k)] = str(v)
    return out
