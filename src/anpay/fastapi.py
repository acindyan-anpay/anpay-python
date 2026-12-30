"""FastAPI webhook dependency.

    from anpay import Event
    from anpay.fastapi import anpay_webhook

    @app.post("/anpay/webhook")
    def webhook(event: Event = Depends(anpay_webhook(ANPAY_WEBHOOK_SECRET))):
        ...
"""

from __future__ import annotations

from typing import Any, Callable, Coroutine

from fastapi import HTTPException, Request

from .errors import SignatureVerificationError
from .models import Event
from .signatures import DEFAULT_TOLERANCE, Webhook


def anpay_webhook(secret: str, tolerance: int = DEFAULT_TOLERANCE) -> Callable[[Request], Coroutine[Any, Any, Event]]:
    """A bad signature gets 400 and never reaches the endpoint."""

    async def dependency(request: Request) -> Event:
        try:
            return Webhook.construct_event(await request.body(), request.headers.get("x-anpay-signature"),
                                           secret, tolerance)
        except SignatureVerificationError as e:
            raise HTTPException(status_code=400, detail={"code": e.code, "message": e.message}) from e

    return dependency
