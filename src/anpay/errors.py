"""Everything the SDK raises extends AnpayError and has a machine-readable ``code``."""

from __future__ import annotations

from typing import Any, Mapping, Optional


class AnpayError(Exception):
    def __init__(self, message: str, code: str = "unknown") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


class ApiError(AnpayError):
    """anpay answered with an error. ``fields`` holds per-field messages."""

    def __init__(self, message: str, status: int, code: str, fields: Optional[Mapping[str, Any]] = None,
                 request_id: Optional[str] = None) -> None:
        super().__init__(message, code)
        self.status = status
        self.fields = dict(fields or {})
        self.request_id = request_id


class AuthenticationError(ApiError):
    """401: bad or revoked key, or bad request signature."""


class PermissionDeniedError(ApiError):
    """403. (Not called PermissionError, which is a Python builtin.)"""


class NotFoundError(ApiError):
    """404."""


class ConflictError(ApiError):
    """409, for example cancelling a paid session."""


class IdempotencyError(ConflictError):
    """409: the same key was used with a different request."""


class RateLimitError(ApiError):
    """429."""


class InvalidRequestError(ApiError):
    """400 or 422. See ``fields``."""


class ApiConnectionError(AnpayError):
    """anpay could not be reached (network error or timeout) after all retries."""

    def __init__(self, message: str) -> None:
        super().__init__(message, "connection_failed")


class SignatureVerificationError(AnpayError):
    """A webhook or return link that anpay did not sign, or that is too old."""

    def __init__(self, message: str) -> None:
        super().__init__(message, "signature_invalid")


_BY_STATUS = {400: InvalidRequestError, 401: AuthenticationError, 403: PermissionDeniedError, 404: NotFoundError,
              409: ConflictError, 422: InvalidRequestError, 429: RateLimitError}


def error_from_response(status: int, body: Any, request_id: Optional[str] = None) -> ApiError:
    e = body.get("error") if isinstance(body, dict) else None
    if not isinstance(e, dict):
        e = {}
    code = str(e.get("code") or "unknown")
    fields = e.get("fields")
    cls: type[ApiError] = _BY_STATUS.get(status, ApiError)
    if status == 409 and code.startswith("idempotency"):
        cls = IdempotencyError
    return cls(str(e.get("message") or f"anpay returned HTTP {status}"), status, code,
               fields if isinstance(fields, dict) else {}, request_id)
