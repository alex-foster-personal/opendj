# Polar responses captured from the real production API

Captured Thu 15 Oct 2026 with the hosted hub's own token (from Doppler), using the
same request `PolarClient.subscriptions` sends:
`GET https://api.polar.sh/v1/subscriptions/?external_customer_id=zz-capture-20261015&limit=100&page=1`.

- `subscriptions-unknown-customer.json`: the body, byte for byte (HTTP 200).

Not captured yet: a response holding a real subscription. The organization had
0 subscriptions org-wide when this was taken (`GET /v1/subscriptions/?limit=1`
answered `total_count: 0`). Capture one the day the first customer subscribes
and replay it in `test_polar_source.py` beside this one.

sha256 of `subscriptions-unknown-customer.json`: `4f4a6f004455addf0bd75759abd38555de30e469595c8d413681c3d55e9ec557` (asserted by the test).
