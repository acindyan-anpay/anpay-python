# anpay for Python

The Python SDK for anpay, for your server. It works like the PHP and Node SDKs. It needs Python 3.9 or later and has no dependencies. Type hints are included.

It is not on PyPI yet, so install it from this folder:

```bash
pip install ./sdks/python
```

## Take a payment

```python
import os
from anpay import Anpay, LineItems

anpay = Anpay(os.environ["ANPAY_SECRET_KEY"], base_url="https://pay.example.lk")

session = anpay.checkout_sessions.create(
    amount=150000,                  # minor units: LKR 1,500.00
    currency="LKR",
    description="Order #1001: 2 × T-shirt",
    return_url="https://shop.example.lk/anpay/return",   # must be on the site's allowlist
    customer_ref="1001",
    customer={"first_name": "Asha", "last_name": "Perera", "email": "asha@example.com", "phone": "+94771234567"},
    # Optional: shown on anpay's checkout and receipt (never sent to a gateway). Must add up to amount,
    # so LineItems.fit() absorbs small rounding or returns None (they are left out then).
    line_items=LineItems.fit([
        {"name": "T-shirt", "quantity": 2, "unit_amount": 60000},
        {"name": "Delivery", "unit_amount": 40000},
        {"name": "Discount", "unit_amount": -10000},
    ], 150000),
    idempotency_key="order-1001",   # same key = same checkout, even if you retry
)
# redirect the customer to session.url
```

One `Anpay` client can be shared between threads. Its calls block, so in an `async` function use `await asyncio.to_thread(...)`. FastAPI endpoints written with plain `def` need nothing extra.

## When the customer comes back

```python
session = anpay.confirm_return(request.GET, ANPAY_WEBHOOK_SECRET)   # Django
if session.is_paid():
    ...   # mark order session.customer_ref paid
elif session.is_offline_pending():
    ...   # "we'll confirm once the bank slip is checked"
```

`confirm_return()` accepts Django's `request.GET`, FastAPI's `request.query_params`, Flask's `request.args`, a dict, a query string or a full URL. The return link is signed, but never treat it as proof on its own. `confirm_return()` checks the signature and then asks anpay for the real state.

## Webhooks (the reliable way to hear about payments)

**Django:**

```python
from anpay.django import anpay_webhook

@anpay_webhook(settings.ANPAY_WEBHOOK_SECRET)   # a bad signature gets 400 here; no CSRF token needed
def webhook(request):                           # async views work too
    event = request.anpay_event
    if event.type == "checkout.paid":
        session = event.session()               # session.customer_ref == "1001"
    return HttpResponse("ok")
```

**FastAPI:**

```python
from anpay import Event
from anpay.fastapi import anpay_webhook

@app.post("/anpay/webhook")
def webhook(event: Event = Depends(anpay_webhook(ANPAY_WEBHOOK_SECRET))):
    if event.type == "checkout.paid":
        session = event.session()
    return {"ok": True}
```

**Flask, or anything else.** The signature is over the **raw** body, so never verify a body that was parsed and re-encoded:

```python
from anpay import SignatureVerificationError, Webhook

@app.post("/anpay/webhook")
def webhook():
    try:
        event = Webhook.construct_event(request.get_data(), request.headers.get("X-Anpay-Signature"), ANPAY_WEBHOOK_SECRET)
    except SignatureVerificationError:
        return "bad signature", 400
    return "ok"
```

- **Repeats:** an event can arrive more than once, so store `event.id` and ignore repeats.
- **Retries:** anpay retries for about 3 days until it gets a 2xx response.

## Refunds

```python
anpay.refunds.create("cs_…", 50000, "Customer returned one item", "order-1001-refund-1")
anpay.refunds.create("cs_…", None, "Order cancelled")   # None = everything not yet refunded
```

## Other calls

```python
anpay.checkout_sessions.retrieve("cs_…")
anpay.checkout_sessions.cancel("cs_…")         # unpaid only
anpay.gateways.available(150000, "LKR")        # what the customer would be offered
Money.to_minor("1500.00", "LKR")               # 150000 (also takes int and Decimal)
Money.format(150000, "LKR")                    # "LKR 1,500.00"
```

## Errors

Everything the SDK raises extends `AnpayError` and has a `code`. API errors also have `status`, `fields` and `request_id`.

| Error | When |
|---|---|
| `InvalidRequestError` | 400 / 422. See `e.fields` for per-field messages. |
| `AuthenticationError` | 401: bad or revoked key, or bad request signature |
| `PermissionDeniedError` | 403 |
| `NotFoundError` | 404 |
| `ConflictError` | 409, for example cancelling a paid session |
| `IdempotencyError` | 409: the same key was used with a different request (a subclass of `ConflictError`) |
| `RateLimitError` | 429 |
| `ApiConnectionError` | anpay could not be reached, or the request timed out |
| `SignatureVerificationError` | A webhook or return link is forged or expired |

Network errors, 5xx and 429 responses are retried twice with back-off. POST retries always reuse the same `Idempotency-Key`.

## Options

| Option | Default | Meaning |
|---|---|---|
| `base_url` | (required) | Your anpay address |
| `timeout` | 30 | Seconds to wait on the connection |
| `max_retries` | 2 | Retries on network errors, 5xx and 429 |
| `retry_delay` | 0.5 | First delay in seconds, doubled each retry |
| `signing_secret` | none | The site's webhook secret. Set it to sign every request, which anpay's high-security mode requires. |
| `transport` | `urllib` | Your own HTTP function, for tests or another HTTP library |

**Security:** never put a secret key (`sk_…`) in a browser, mobile app or desktop app. Create checkouts on your server.

## Tests

- `python -m unittest discover -s tests` runs the unit tests (no server needed). The Django and FastAPI tests are skipped when those (and `httpx`) are not installed.
- `php artisan test --filter=PythonSdkContractTest`, run from the anpay app, runs this SDK against the real API.
