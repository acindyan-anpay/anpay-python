"""python -m unittest discover -s tests   (no anpay server; Django/FastAPI tests are skipped when not installed)"""

import base64
import hashlib
import hmac
import importlib.util
import json
import sys
import threading
import time
import unittest
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import anpay as sdk  # noqa: E402
from anpay import Anpay, LineItems, Money, ReturnResult, Webhook  # noqa: E402

KEY = "sk_test_" + "a" * 48
SECRET = "whsec_test"
has = importlib.util.find_spec


class Fake:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append((method, url, headers, body))
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        status, payload = r
        return status, {}, b"" if payload is None else json.dumps(payload).encode()


def client(*replies, **opts):
    f = Fake(*replies)
    return Anpay(KEY, base_url="https://pay.example.lk/", transport=f, **{"retry_delay": 0, **opts}), f


def session(**over):
    return {"id": "cs_1", "status": "open", "amount": 150000, "currency": "LKR", **over}


ORDER = {"amount": 150000, "currency": "LKR", "description": "Order #1", "return_url": "https://d/return"}


def return_sig(claims, secret=SECRET):
    def b64(b):
        return base64.urlsafe_b64encode(b).rstrip(b"=").decode()
    p = b64(json.dumps(claims).encode())
    return p + "." + b64(hmac.new(secret.encode(), p.encode(), hashlib.sha256).digest())


class ClientTest(unittest.TestCase):
    def test_rejects_bad_keys_and_urls(self):
        for key, url, code in (("nope", "https://x", "invalid_api_key"), (KEY + "\n", "https://x", "invalid_api_key"),
                               (KEY, "pay.example.lk", "missing_base_url"), (KEY, "file:///x", "missing_base_url")):
            with self.assertRaises(sdk.InvalidRequestError) as c:
                Anpay(key, base_url=url)
            self.assertEqual(c.exception.code, code)
        self.assertNotIn("aaaa", repr(Anpay(KEY, base_url="https://x")))

    def test_create(self):
        anpay, f = client((201, session()))
        s = anpay.checkout_sessions.create(**ORDER, idempotency_key="order-1")
        method, url, headers, body = f.calls[0]
        self.assertEqual((method, url), ("POST", "https://pay.example.lk/v1/checkout-sessions"))
        self.assertEqual(headers["Authorization"], "Bearer " + KEY)
        self.assertEqual(headers["Idempotency-Key"], "order-1")
        self.assertEqual(json.loads(body), ORDER)  # options not given are left out
        self.assertTrue(s.is_open() and not s.is_paid())
        self.assertEqual(s.formatted_amount(), "LKR 1,500.00")

    def test_retries_keep_the_idempotency_key(self):
        anpay, f = client((503, None), OSError("down"), (201, session()))
        anpay.checkout_sessions.create(**ORDER)
        keys = {c[2]["Idempotency-Key"] for c in f.calls}
        self.assertEqual((len(f.calls), len(keys)), (3, 1))
        self.assertRegex(keys.pop(), r"^anpay-python-[0-9a-f]{32}$")
        anpay, _ = client(OSError("a"), OSError("b"), OSError("c"))
        with self.assertRaises(sdk.ApiConnectionError):
            anpay.checkout_sessions.retrieve("cs_1")

    def test_typed_errors(self):
        for status, code, cls in ((401, "x", sdk.AuthenticationError), (403, "x", sdk.PermissionDeniedError),
                                  (404, "x", sdk.NotFoundError), (409, "idempotency_conflict", sdk.IdempotencyError),
                                  (409, "already_paid", sdk.ConflictError), (422, "x", sdk.InvalidRequestError),
                                  (429, "x", sdk.RateLimitError), (500, "x", sdk.ApiError)):
            anpay, _ = client((status, {"error": {"code": code, "message": "m", "fields": {"amount": ["bad"]}}}),
                              max_retries=0)
            with self.assertRaises(sdk.ApiError) as c:
                anpay.checkout_sessions.retrieve("x")
            self.assertIs(type(c.exception), cls)
            self.assertEqual((c.exception.status, c.exception.fields), (status, {"amount": ["bad"]}))
        anpay, _ = client((404, []))  # an odd body still gives a typed error
        self.assertRaises(sdk.NotFoundError, anpay.checkout_sessions.retrieve, "x")

    def test_signed_requests_gateways_and_refunds(self):
        anpay, f = client((200, {"gateways": []}), (201, {"id": "re_1", "status": "succeeded"}), signing_secret=SECRET)
        anpay.gateways.available(150000, "lkr", "lk")
        self.assertEqual(f.calls[0][1],
                         "https://pay.example.lk/v1/gateways/available?amount=150000&currency=LKR&country=LK")
        Webhook.verify(b"", f.calls[0][2]["X-Anpay-Signature"], SECRET)
        self.assertTrue(anpay.refunds.create("cs_1", None, "Damaged").is_succeeded())
        self.assertEqual(json.loads(f.calls[1][3]), {"checkout_session": "cs_1", "reason": "Damaged"})
        Webhook.verify(f.calls[1][3], f.calls[1][2]["X-Anpay-Signature"], SECRET)

    def test_real_http(self):
        """The built-in transport: JSON over a socket, error bodies, and no redirect is followed."""
        seen = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.path)
                status = {"cs_ok": 200, "cs_no": 404, "cs_moved": 302}[self.path.rsplit("/", 1)[-1]]
                body = json.dumps(session() if status == 200 else {"error": {"code": "not_found"}}).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                if status == 302:
                    self.send_header("Location", "/stolen/cs_ok")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        srv = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        try:
            anpay = Anpay(KEY, base_url=f"http://127.0.0.1:{srv.server_port}", timeout=5, max_retries=0)
            self.assertEqual(anpay.checkout_sessions.retrieve("cs_ok").id, "cs_1")
            self.assertRaises(sdk.NotFoundError, anpay.checkout_sessions.retrieve, "cs_no")
            with self.assertRaises(sdk.ApiError) as c:
                anpay.checkout_sessions.retrieve("cs_moved")
            self.assertEqual(c.exception.status, 302)
            self.assertEqual(len(seen), 3)
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertRaises(sdk.ApiConnectionError, anpay.checkout_sessions.retrieve, "cs_ok")


class SignatureTest(unittest.TestCase):
    body = json.dumps({"id": "evt_1", "type": "checkout.paid", "created": 1, "data": session(status="paid")})

    def test_webhooks(self):
        sig = Webhook.signature(SECRET, self.body)
        for payload in (self.body, self.body.encode()):
            self.assertTrue(Webhook.construct_event(payload, sig, SECRET).session().is_paid())
        old = Webhook.signature(SECRET, self.body, int(time.time()) - 600)
        for payload, header, secret, msg in ((self.body + " ", sig, SECRET, "match"), (self.body, sig, "no", "match"),
                                             (self.body, old, SECRET, "too old"), (self.body, None, SECRET, "Missing"),
                                             (self.body, sig, "", "No webhook secret"),
                                             ("[]", Webhook.signature(SECRET, "[]"), SECRET, "not a valid")):
            with self.assertRaisesRegex(sdk.SignatureVerificationError, msg):
                Webhook.construct_event(payload, header, secret)

    def test_return_links(self):
        sig = return_sig({"sid": "cs_1", "status": "paid", "exp": int(time.time()) + 600})
        qs = f"anpay_session=cs_1&status=paid&sig={sig}"
        d = {"anpay_session": "cs_1", "status": "paid", "sig": sig}
        for q in (qs, qs.encode(), "https://d/return?" + qs, d, {k: [v] for k, v in d.items()}):
            self.assertEqual(ReturnResult.verify(q, SECRET), ReturnResult("cs_1", "paid", None))
        old = return_sig({"sid": "cs_1", "status": "paid", "exp": 1})
        for q, secret, msg in (({**d, "status": "failed"}, SECRET, "changed"), (d, "other", "match"),
                               (d, "", "match"), ({**d, "sig": "é.é"}, SECRET, "match"),
                               ({**d, "sig": old}, SECRET, "expired"), ("status=paid", SECRET, "no anpay signature")):
            with self.assertRaisesRegex(sdk.SignatureVerificationError, msg):
                ReturnResult.verify(q, secret)
        anpay, f = client((200, session(status="paid")))
        self.assertTrue(anpay.confirm_return(qs, SECRET).is_paid())
        self.assertEqual(f.calls[0][1], "https://pay.example.lk/v1/checkout-sessions/cs_1")


class MoneyTest(unittest.TestCase):
    def test_money(self):
        for amount in ("1500.5", Decimal("1500.50")):
            self.assertEqual(Money.to_minor(amount, "LKR"), 150050)
        self.assertEqual(Money.to_minor(1500, "usd"), 150000)
        self.assertEqual(Money.to_minor(Decimal("1E+3"), "LKR"), 100000)
        for bad in (("1.234", "LKR"), ("-1", "LKR"), ("1", "EUR"), ("", "LKR"), ("١", "LKR")):
            self.assertRaises(sdk.AnpayError, Money.to_minor, *bad)
        self.assertEqual(Money.to_decimal(5, "LKR"), "0.05")
        self.assertEqual(Money.to_decimal(-5, "LKR"), "-0.05")
        self.assertEqual(Money.format(123456789, "LKR"), "LKR 1,234,567.89")
        self.assertEqual(Money.format(-5, "LKR"), "LKR -0.05")

    def test_line_items(self):
        self.assertEqual(LineItems.fit([{"name": " <b>Tea</b>  pack ", "quantity": 2, "unit_amount": 500},
                                        {"name": "Free gift", "unit_amount": 0}], 1000),
                         [{"name": "Tea pack", "quantity": 2, "unit_amount": 500}])
        self.assertEqual(LineItems.fit([{"name": "A", "quantity": 3, "unit_amount": 333}], 1000)[-1],
                         {"name": "Rounding", "quantity": 1, "unit_amount": 1})
        self.assertEqual(len(LineItems.fit([{"name": "A", "unit_amount": 1200},
                                            {"name": "Discount", "unit_amount": -200}], 1000)), 2)
        for items in ([{"name": "A", "unit_amount": 900}], [], None, [{"name": "A", "unit_amount": 1.5}]):
            self.assertIsNone(LineItems.fit(items, 1000))


class FrameworkTest(unittest.TestCase):
    body = SignatureTest.body.encode()

    @unittest.skipUnless(has("django"), "django is not installed")
    def test_django(self):
        import asyncio

        from django.conf import settings
        if not settings.configured:
            settings.configure(DEFAULT_CHARSET="utf-8", ALLOWED_HOSTS=["*"])
        from django.http import HttpResponse
        from django.middleware.csrf import CsrfViewMiddleware
        from django.test import RequestFactory

        from anpay.django import anpay_webhook

        @anpay_webhook(SECRET)
        def view(request):
            return HttpResponse(request.anpay_event.id)

        @anpay_webhook(SECRET)
        async def aview(request):
            return HttpResponse(request.anpay_event.id)

        def post(secret):
            return RequestFactory(enforce_csrf_checks=True).post(
                "/hook", self.body, content_type="application/json",
                HTTP_X_ANPAY_SIGNATURE=Webhook.signature(secret, self.body))

        self.assertEqual(view(post(SECRET)).content, b"evt_1")
        self.assertEqual(view(post("no")).status_code, 400)
        self.assertEqual(view(RequestFactory().get("/hook")).status_code, 405)
        self.assertEqual(asyncio.run(aview(post(SECRET))).content, b"evt_1")
        self.assertEqual(asyncio.run(aview(post("no"))).status_code, 400)
        self.assertIsNone(CsrfViewMiddleware(view).process_view(post(SECRET), view, (), {}))

        q = RequestFactory().get("/r", {"anpay_session": "cs_1", "status": "paid", "sig": return_sig(
            {"sid": "cs_1", "status": "paid", "exp": int(time.time()) + 600})}).GET
        self.assertEqual(ReturnResult.verify(q, SECRET).session_id, "cs_1")

    @unittest.skipUnless(has("fastapi") and has("httpx"), "fastapi and httpx are not installed")
    def test_fastapi(self):
        from fastapi import Depends, FastAPI, Request
        from fastapi.testclient import TestClient

        from anpay.fastapi import anpay_webhook

        app = FastAPI()

        @app.post("/hook")
        def hook(event: sdk.Event = Depends(anpay_webhook(SECRET))):
            return {"id": event.id}

        @app.get("/return")
        def back(request: Request):
            return {"id": ReturnResult.verify(request.query_params, SECRET).session_id}

        http = TestClient(app)
        ok = http.post("/hook", content=self.body, headers={"X-Anpay-Signature": Webhook.signature(SECRET, self.body)})
        self.assertEqual((ok.status_code, ok.json()), (200, {"id": "evt_1"}))
        self.assertEqual(http.post("/hook", content=self.body).status_code, 400)
        sig = return_sig({"sid": "cs_1", "status": "paid", "exp": int(time.time()) + 600})
        self.assertEqual(http.get("/return", params={"anpay_session": "cs_1", "status": "paid", "sig": sig}).json(),
                         {"id": "cs_1"})


if __name__ == "__main__":
    unittest.main()
