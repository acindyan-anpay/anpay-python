"""The Python SDK against the real anpay API. Run by tests/Feature/PythonSdkContractTest.php, which
answers over stdin/stdout: each SDK request goes to the app in-process and comes back as the real reply.

    python tests/contract.py    (env: ANPAY_KEY, ANPAY_SECRET; only meaningful under the PHP test)

Lines out: {"type":"http",...} | {"type":"pay","session"} | {"type":"done"} | {"type":"fail","message"}
"""

import json
import os
import re
import sys
import traceback
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import anpay as sdk  # noqa: E402
from anpay import Anpay, ReturnResult, Webhook  # noqa: E402

KEY = os.environ["ANPAY_KEY"]
SECRET = os.environ["ANPAY_SECRET"]


def send(msg):
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def ask(msg):
    send(msg)
    return json.loads(sys.stdin.buffer.readline())


def bridge(method, url, headers, body, timeout):
    r = ask({"type": "http", "method": method, "url": url, "headers": headers,
             "body": None if body is None else body.decode()})
    return r["status"], dict(r["headers"] or {}), r["body"].encode()


def raises(cls, fn, code=None):
    try:
        fn()
    except cls as e:
        assert code is None or e.code == code, f"code {e.code}, expected {code}"
        return e
    raise AssertionError(f"expected {cls.__name__}")


def params(**over):
    return {"amount": 150000, "currency": "LKR", "description": "Order #1001",
            "return_url": "https://domain1.test/return", "customer_ref": "1001",
            "customer": {"first_name": "Asha", "last_name": "Perera", "email": "asha@example.com",
                         "phone": "+94771234567"}, **over}


def main():
    anpay = Anpay(KEY, base_url="http://localhost", transport=bridge, retry_delay=0)
    sessions = anpay.checkout_sessions

    # create / idempotency / retrieve / cancel
    s = sessions.create(**params(), idempotency_key="order-1001")
    assert re.match(r"cs_", s.id)
    assert s.status == "open"
    assert s.formatted_amount() == "LKR 1,500.00"
    assert "/pay/" + s.id in s.url
    assert s.livemode is False
    assert sessions.create(**params(), idempotency_key="order-1001").id == s.id, "same key, same checkout"
    raises(sdk.IdempotencyError, lambda: sessions.create(**params(amount=999), idempotency_key="order-1001"),
           "idempotency_conflict")
    assert sessions.retrieve(s.id).status == "open"
    assert sessions.cancel(s.id).status == "cancelled"

    # line items and non-ASCII text
    items = sdk.LineItems.fit([{"name": "තේ", "quantity": 2, "unit_amount": 75000}], 150000)
    li = sessions.create(**params(description="தேநீர்", line_items=items))
    assert li.description == "தேநீர்"
    assert li.line_items and li.line_items[0]["name"] == "තේ"

    # typed errors from the real API
    e = raises(sdk.InvalidRequestError, lambda: sessions.create(**params(amount=0, description="")))
    assert e.status == 422 and "amount" in e.fields
    raises(sdk.ApiError, lambda: sessions.create(**params(return_url="https://evil.example/return")), "url_not_allowed")
    raises(sdk.NotFoundError, lambda: sessions.retrieve("cs_nope"))
    stranger = Anpay("sk_test_" + "0" * 48, base_url="http://localhost", transport=bridge)
    raises(sdk.AuthenticationError, lambda: stranger.checkout_sessions.retrieve("cs_x"), "invalid_api_key")

    # what the customer would be offered
    assert len(anpay.gateways.available(150000, "LKR")["gateways"]) > 0

    # paid flow: return link, webhook, refund
    p = sessions.create(**params(), idempotency_key="order-1002")
    paid = ask({"type": "pay", "session": p.id})
    confirmed = anpay.confirm_return(paid["returnQuery"], SECRET)
    assert confirmed.is_paid()
    assert confirmed.payment["gateway"] == "simulator"
    assert confirmed.customer_ref == "1001"
    assert confirmed.receipt_url, "a paid session has a receipt link"
    raises(sdk.SignatureVerificationError,
           lambda: ReturnResult.verify(paid["returnQuery"].replace("status=paid", "status=failed"), SECRET))

    hook = paid["webhook"]
    event = Webhook.construct_event(hook["body"], hook["signature"], SECRET)
    assert event.type == "checkout.paid"
    assert event.session().id == p.id
    assert event.session().is_paid()
    raises(sdk.SignatureVerificationError, lambda: Webhook.construct_event(hook["body"], hook["signature"], "whsec_no"))

    raises(sdk.ConflictError, lambda: sessions.cancel(p.id))
    r = anpay.refunds.create(p.id, 50000, "Customer returned one item", "order-1002-refund-1")
    assert r.status == "succeeded"
    assert r.formatted_amount() == "LKR 500.00"
    assert anpay.refunds.retrieve(r.id).id == r.id
    after = sessions.retrieve(p.id)
    assert after.status == "partially_refunded"
    assert after.was_paid() and not after.is_paid()
    assert after.amount_refunded == 50000

    # high-security mode: requests signed with the site's secret
    ask({"type": "high_security"})
    raises(sdk.ApiError, lambda: sessions.create(**params()), "bad_signature")
    signed = Anpay(KEY, base_url="http://localhost", transport=bridge, signing_secret=SECRET)
    assert signed.checkout_sessions.create(**params(description="Signed තේ")).status == "open"


try:
    main()
    send({"type": "done"})
except Exception:
    send({"type": "fail", "message": traceback.format_exc()})
    sys.exit(1)
