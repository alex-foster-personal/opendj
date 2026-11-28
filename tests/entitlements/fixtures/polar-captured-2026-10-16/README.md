# Polar customer-session response captured from the real production API

Captured Fri 16 Oct 2026 with the hosted hub's own token (from Doppler), sending exactly
what `PolarClient.customer_portal_url` sends:
`POST https://api.polar.sh/v1/customer-sessions/` with body
`{"external_customer_id": "zz-capture-20261016"}` and header `Polar-Version: 2026-10`.

- `customer-session-unknown-customer.json`: the body, byte for byte (HTTP 422).

Polar validated the request and refused only the value ("Customer does not exist."),
which proves the path, method, field name and version header are what Polar expects.
That is what an owner who never subscribed gets, and the hub maps it to 409
`SYNC_BILLING_NO_CUSTOMER`.

Not captured yet: a successful session (`customer_portal_url`). The organization has
no customers, and creating one in production to capture it was not done. The positive
path runs in `test_live_sandbox_round_trip` once a Polar sandbox org exists, and should
be captured here the day the first customer subscribes.

sha256 of `customer-session-unknown-customer.json`:
`7ad5013b04986543e27775db004df1dfd76f2c9d4e7b13d9eebcac6d5689f391` (asserted by the test).

## Polar's published subscriptions contract, as facts

`polar-subscriptions-contract.json` records, in our own structure, the facts this module
depends on, read Fri 16 Oct 2026 from Polar's API description
(https://polar.sh/docs/openapi.json, 2,691,391 bytes, sha256
`b5fafab90f8de4ef5cd839217229b934b6ff8862614055e6010dc03d5f8d15d7`, API version `2026-04`)
and its API changelog (https://polar.sh/docs/changelog/api). Neither document is copied
(third-party content rules R1, R4, R5, R12): the file holds field names and types, whether
each is always sent, the subscription status values, the list and pagination field names, and
which areas changed from `2026-04` to `2026-10` (license keys and webhook endpoints, not
subscriptions). `PolarClient` sends `Polar-Version: 2026-10`; production answers both.

It stands in for a real successful subscriptions answer until one can be captured: the
production organization has no subscriber and no sandbox organization exists. The tests check
the module and the suite's hand-written subscriptions against it, and fail if
`POLAR_API_VERSION` moves without the next version being read the same way.

sha256 of `polar-subscriptions-contract.json`:
`3ea1dee3c641877fef85ff17094c7f9c8b4a5ca5470627620030280c464ff114` (asserted by the test).
