# Security

## Reporting a vulnerability

Please do **not** open a public issue for a security problem.

Report it privately on GitHub: open the **Security** tab of
[acindyan-anpay/anpay-python](https://github.com/acindyan-anpay/anpay-python/security) and choose **Report a vulnerability**.
Include what you found, how to reproduce it and which version you used. You will get a reply within
5 working days, and a fix is released before the details are made public.

## Supported versions

| Version | Supported |
|---|---|
| 0.1.x | Yes |

## Keeping your keys safe

- Never paste a secret key (`sk_live_…`, `sk_test_…`), a webhook secret (`whsec_…`) or customer
  details into an issue, a pull request or a log you share.
- If a key was exposed, roll it at once in the anpay client portal (Sites → your site → API keys).
- Secret keys belong on your server only, never in a browser or a mobile app.
