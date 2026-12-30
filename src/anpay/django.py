"""Django webhook view decorator (sync and async views).

    from anpay.django import anpay_webhook

    @anpay_webhook(settings.ANPAY_WEBHOOK_SECRET)
    def webhook(request):
        event = request.anpay_event
        ...
        return HttpResponse("ok")
"""

from __future__ import annotations

import functools
import inspect
from typing import Any, Callable, Optional

from django.http import HttpRequest, HttpResponseNotAllowed, JsonResponse

from .errors import SignatureVerificationError
from .signatures import DEFAULT_TOLERANCE, Webhook


def anpay_webhook(secret: str,
                  tolerance: int = DEFAULT_TOLERANCE) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """POST only. A bad signature gets 400 and never reaches the view. The view needs no CSRF token or login:
    the signature takes their place."""

    def check(request: HttpRequest) -> Optional[Any]:
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        try:
            event = Webhook.construct_event(request.body, request.headers.get("X-Anpay-Signature"), secret, tolerance)
        except SignatureVerificationError as e:
            return JsonResponse({"error": {"code": e.code, "message": e.message}}, status=400)
        setattr(request, "anpay_event", event)
        return None

    def decorate(view: Callable[..., Any]) -> Callable[..., Any]:
        wrapper: Callable[..., Any]
        if inspect.iscoroutinefunction(view):
            @functools.wraps(view)
            async def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> Any:
                return check(request) or await view(request, *args, **kwargs)
        else:
            @functools.wraps(view)
            def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> Any:
                return check(request) or view(request, *args, **kwargs)
        setattr(wrapper, "csrf_exempt", True)
        setattr(wrapper, "login_required", False)  # Django 5.1+ LoginRequiredMiddleware
        return wrapper

    return decorate
