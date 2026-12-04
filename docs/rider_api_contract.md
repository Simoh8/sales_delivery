# Rider API contract (driver app)

This is the single source of truth for the endpoints the rider app uses. If
the app and this file disagree, this file wins; if the server and this file
disagree, it's a server bug.

- **Server:** ledgerctrl on Frappe 16. Times are server time, Africa/Nairobi
  (UTC+3), formatted `YYYY-MM-DD HH:MM:SS[.ffffff]` with no offset.
- **Base path:** `{API_BASE_URL}/api/method/`, followed by the method path given for each endpoint.
- **HTTP method:** `POST` with a JSON body (`Content-Type: application/json`)
  for every endpoint below. Read endpoints also accept `GET` with query
  parameters, but use `POST` for consistency.

## 1. Envelope and errors

Frappe wraps whatever an endpoint returns in `{"message": ...}`. Every body
below is shown **in full, including that wrapper**: it is exactly what the
app receives.

### Rider endpoint errors

Every rider endpoint in sections 3–12 returns errors in one shape:

```json
{"message": {"ok": false, "error": "<code>", "message": "<human-readable text>", ...}}
```

| HTTP | `error` | Meaning | Extra fields |
|---|---|---|---|
| 403 | `forbidden` | Not your job, or the user has no active Rider Profile | — |
| 404 | `not_found` | The delivery job doesn't exist | — |
| 409 | `invalid_transition` | The action isn't allowed in the job's current status | `job` (current state) |
| 409 | `event_id_conflict` | `client_event_id` was already used for a different job or action | `job` |
| 409 | `on_delivery` | Availability change refused while holding goods | `jobs` |
| 409 | `no_customer_phone` | No phone number for the customer, so no code can be sent | — |
| 409 | `sms_unavailable` | SMS isn't set up on the server (production only) | — |
| 409 | `sms_failed` | The SMS gateway refused or failed; nothing was recorded | — |
| 409 | `otp_cooldown` | A code was sent less than 60 seconds ago | `resend_after` |
| 409 | `otp_send_limit` | 5 codes already sent for this job | — |
| 409 | `otp_not_requested` | A code was entered but none is active for this job | — |
| 409 | `otp_expired` | The code is older than 10 minutes | — |
| 409 | `otp_locked` | 5 wrong codes; a new code must be sent | `attempts_left` (0) on the attempt that locks it |
| 422 | `otp_required` | The job needs a code and none was sent | — |
| 422 | `otp_invalid` | Wrong code | `attempts_left` |
| 422 | `validation_error` | Missing or invalid parameter, reason or notes | — |

`message` is safe to show to the rider. Branch on `error`, never on `message`.
A failed request changes nothing on the server, with one exception: a wrong
delivery code is counted (section 10).

### Authentication errors (all JWT endpoints)

These come from the framework, before the endpoint runs, so they **don't**
use the shape above. Recognise them by the HTTP status.

**No `Authorization` header:** HTTP 403

```json
{"exc_type": "PermissionError", "_server_messages": "[\"{\\\"message\\\":\\\"<p>You are not permitted to access this resource. Login to access</p><div>Function <strong>ledgerctrl.ledgerctrl.api.rider_api.get_availability</strong> is not whitelisted.</div>\\\",\\\"as_table\\\":false,\\\"title\\\":\\\"Method Not Allowed\\\",\\\"indicator\\\":\\\"red\\\",\\\"raise_exception\\\":1,\\\"__frappe_exc_id\\\":\\\"…\\\"}\"]"}
```

**Invalid or expired access token:** HTTP 401

```json
{"exc_type": "AuthenticationError", "_server_messages": "[\"{\\\"message\\\":\\\"Invalid token\\\", …}\", …]"}
```

For an expired token the text is `Token has expired` (inferred from the code,
not captured).

What the app should do:
- On **401**, call `refresh_token` once and retry the request.
- If the refresh also fails, send the rider to the login screen.
- On a 403 **without** `message.ok`, the request had no token, which is an
  app bug: log the rider in again.

## 2. Auth

Send `Authorization: Bearer <access_token>` on every request except login and
refresh. Access tokens last **15 minutes** (`expires_in: 900`). Refresh tokens
last **30 days** and are **rotated**: each refresh returns a new one and
revokes the old one.

### 2.1 Login: `ledgerctrl.ledgerctrl.api.login_api.user_logn`

The method name really is spelled `user_logn`. No auth.

| Param | Type | Required | Notes |
|---|---|---|---|
| `usr` | string | yes | Email or username |
| `passwd` | string | yes | |
| `use_jwt` | bool | yes for the app | Send `true`. Without it you get legacy API keys. |
| `device_info` | string | no | Stored with the refresh token |

**200 success**
```json
{
  "message": {
    "success_key": 1,
    "message": "Login successful",
    "timestamp": "2026-12-04 14:20:00.000000",
    "data": {
      "access_token": "eyJ…",
      "refresh_token": "Xr3…",
      "token_type": "Bearer",
      "expires_in": 900,
      "username": "rider.a",
      "email": "rider.a@example.com",
      "full_name": "Rider A",
      "roles": ["Delivery Rider"],
      "last_login": "2026-12-04 14:20:00",
      "mobile_no": null,
      "phone": null,
      "language": "en",
      "site": "delivery.localhost",
      "company": "Example Ltd"
    }
  },
  "sid": "…"
}
```

**Wrong user or password.** Taken from the code, not captured. The status
code is not 401, so check `success_key`:
```json
{"message": {"success_key": 0, "message": "Invalid login details. Please try again.", "timestamp": "2026-12-04 14:20:00.000000"}}
```

### 2.2 Refresh: `ledgerctrl.ledgerctrl.api.login_api.refresh_token`

No auth.

| Param | Type | Required |
|---|---|---|
| `refresh_token_str` | string | yes |
| `device_info` | string | no |

**200**
```json
{"message": {"success_key": 1, "message": "Token refreshed successfully", "timestamp": "2026-12-04 14:35:00.000000",
  "data": {"access_token": "eyJ…", "refresh_token": "Yq9…", "token_type": "Bearer", "expires_in": 900}}}
```
Store **both** new tokens. The old refresh token no longer works.

**401** (invalid, expired or already-used refresh token; captured)
```json
{"message": {"success_key": 0, "message": "Invalid or revoked refresh token"}, "_server_messages": "[…]"}
```

### 2.3 Logout: `ledgerctrl.ledgerctrl.api.login_api.logout`

No auth is needed to revoke a single device.

| Param | Type | Required | Notes |
|---|---|---|---|
| `refresh_token_str` | string | yes (for the app) | Revokes this device's refresh token |
| `logout_all` | bool | no | With a valid access token: revoke every device |

**200**
```json
{"message": {"success_key": 1, "message": "Logged out successfully"}}
```
**401**, when there's neither a token nor a session (taken from the code):
```json
{"message": {"success_key": 0, "message": "Invalid session"}}
```

Delete the local tokens even if logout fails.

## 3. Profile: `ledgerctrl.ledgerctrl.api.rider_api.get_my_profile`

JWT required. No parameters.

**200**
```json
{"message": {"success_key": 1, "ok": true, "data": {
  "name": "RP-2026-00002", "rider_name": "Rider A", "employee": "HR-EMP-00002",
  "mobile_number": "+254700000001", "employment_status": "Active",
  "verification_status": "Verified", "default_vehicle": "KDA 123A",
  "operating_zones": ["Westlands"]}}}
```
**403**, when the user has no active Rider Profile:
```json
{"message": {"ok": false, "error": "forbidden", "message": "No active Rider Profile found for this user"}}
```

## 4. Deliveries: `ledgerctrl.ledgerctrl.api.rider_api.get_my_deliveries`

JWT required. Returns the rider's jobs: those assigned through their Rider
Profile or their driver Employee.

| Param | Type | Required | Notes |
|---|---|---|---|
| `status` | string | no | One status from section 13 |
| `limit` | int | no | Default 50, max 100 |
| `start` | int | no | Offset, default 0 |

**200** (one job shown)
```json
{"message": {"success_key": 1, "ok": true, "data": [{
  "name": "DJ-2026-00002",
  "customer": "CUST-A", "customer_name": "Retail Test Customer A",
  "customer_address": "Retail Test Customer A-Shipping",
  "address_display": "Street 1, Nairobi, Kenya",
  "customer_phone": "+254700000001", "customer_contact": "CONT-0001",
  "status": "Out for Delivery", "priority": "Normal",
  "scheduled_date": "2026-12-04", "scheduled_time": "9:30:00",
  "latitude": -1.2864, "longitude": 36.8172,
  "delivery_batch": null, "delivery_zone": null,
  "number_of_attempts": 0, "grand_total": 1000.0, "payment_status": "Unpaid",
  "estimated_distance": 3.5,
  "delivery_note": "MAT-DN-2026-00004",
  "failure_reason": null,
  "creation": "2026-12-04 08:00:00.123456",
  "completed_at": null,
  "assigned_at": "2026-12-04 09:00:12.000000",
  "accepted_at": "2026-12-04 09:05:40.000000",
  "out_for_delivery_at": "2026-12-04 09:20:03.000000",
  "arrived_at": null,
  "delivered_at": null,
  "failed_at": null,
  "returned_at": null,
  "cancelled_at": null,
  "allowed_actions": ["arrive", "fail"],
  "otp_required": true,
  "items": [{"parent": "DJ-2026-00002", "item_code": "X", "item_name": "Retail Test Item",
             "qty": 2.0, "uom": "Nos", "rate": 500.0, "amount": 1000.0}]
}]}}
```

- `estimated_distance` is in **km**.
- `latitude`/`longitude` of `0, 0` mean "no coordinates".
- Each lifecycle timestamp (`assigned_at` … `cancelled_at`) is server time, or
  `null` until that step happens.
- `completed_at` is the same as `delivered_at`. It's kept for the current app;
  use `delivered_at` in new code.
- `allowed_actions` is what `get_lifecycle_meta` gives for the job's status.
- `otp_required`: whether completing this job needs the customer's code right
  now. It's `false` when Delivery Settings doesn't require codes, or when a
  dispatcher has allowed this arrival to complete without one (section 11).

Errors: 403 `forbidden` (same body as section 3).

## 5. Availability: `ledgerctrl.ledgerctrl.api.rider_api.get_availability`

JWT required. No parameters.

**200** (captured)
```json
{"message": {"success_key": 1, "ok": true, "data": {
  "status": "Available",
  "last_updated": "2026-12-04 11:46:43.297855",
  "last_seen": "2026-12-04 11:46:43.297855",
  "current_delivery_job": null}}}
```

| Field | Meaning |
|---|---|
| `status` | `Available` \| `Busy` \| `On Break` \| `Offline` (show `Offline` as **"Off duty"**). With no record yet, the status is `Offline`. (`Unavailable` can appear on old records; treat it like Off duty.) |
| `last_updated` | When the availability record was last touched (`null` if none) |
| `last_seen` | Newest of `last_updated` and the rider's latest GPS log |
| `current_delivery_job` | The job that made the rider Busy, else `null` |

Errors: 403 `forbidden`.

## 6. Set availability: `ledgerctrl.ledgerctrl.api.rider_api.set_availability`

JWT required.

| Param | Type | Required | Notes |
|---|---|---|---|
| `status` | string | yes | `Available`, `On Break` or `Offline` |
| `lat`, `lng` | number | no | If omitted, the last known location is kept |
| `notes` | string | no | |

**Rules**
1. Only `Available`, `On Break` and `Offline` can be set. **`Busy` is never
   set by hand**: the server sets it when a job goes Out for Delivery and
   clears it when the job ends. `Unavailable` can't be set either.
2. **While the rider holds a job that is Out for Delivery or Arrived, every
   change is refused with 409 `on_delivery`, including going `Available`**,
   so a rider can never appear free mid-delivery.
3. **A Failed job also blocks every change (`On Break`, `Offline` and
   `Available`) until it is Returned**, because the goods are still with the
   rider. It uses the same 409 `on_delivery` body and lists the jobs.
4. Assigned or Accepted jobs don't block anything: no goods have been picked
   up yet.

**200**: the same `data` as `get_availability`, after the change:
```json
{"message": {"success_key": 1, "ok": true, "data": {
  "status": "On Break", "last_updated": "2026-12-04 14:30:01.120044",
  "last_seen": "2026-12-04 14:30:01.120044", "current_delivery_job": null}}}
```

**409 `on_delivery`**
```json
{"message": {"ok": false, "error": "on_delivery",
  "message": "Availability can't be changed while a delivery is in progress (DJ-2026-00010: Out for Delivery, DJ-2026-00011: Failed). It changes automatically when the delivery ends.",
  "jobs": [{"name": "DJ-2026-00010", "status": "Out for Delivery"},
           {"name": "DJ-2026-00011", "status": "Failed"}]}}
```

**422 `validation_error`**, for Busy, Unavailable or any other value (captured):
```json
{"message": {"ok": false, "error": "validation_error", "message": "Availability can only be set to Available, On Break, Offline"}}
```
**422**, when `status` is missing:
```json
{"message": {"ok": false, "error": "validation_error", "message": "status is required"}}
```
Errors: 403 `forbidden`.

## 7. Lifecycle metadata: `ledgerctrl.ledgerctrl.api.rider_api.get_lifecycle_meta`

JWT required. No parameters.

This is how the app gets the lifecycle rules instead of hard-coding them.
Fetch it at login (and on app start) and drive the action buttons from
`allowed_actions[job.status]`. It's derived from the server's transition
table, so it always matches what `submit_job_event` accepts.

**200** (captured)
```json
{"message": {"success_key": 1, "ok": true, "data": {
  "statuses": ["Pending Dispatch", "Assigned", "Accepted", "Out for Delivery", "Arrived",
               "Delivered", "Partially Delivered", "Failed", "Returned", "Cancelled"],
  "terminal_statuses": ["Delivered", "Partially Delivered", "Returned", "Cancelled"],
  "actions": {"accept": "Accepted", "reject": "Pending Dispatch", "start": "Out for Delivery",
              "arrive": "Arrived", "fail": "Failed", "return": "Returned"},
  "allowed_actions": {"Pending Dispatch": [], "Assigned": ["accept", "reject"], "Accepted": ["start"],
                      "Out for Delivery": ["arrive", "fail"], "Arrived": ["fail"], "Delivered": [],
                      "Partially Delivered": [], "Failed": ["return"], "Returned": [], "Cancelled": []},
  "pod_outcomes": {"Arrived": ["Delivered", "Partially Delivered"]},
  "requirements": {"accept": {}, "reject": {"reason": "required (free text)"}, "start": {}, "arrive": {},
                   "fail": {"reason": "one of failure_reasons", "notes": "required when reason is Other"},
                   "return": {}},
  "failure_reasons": ["Customer unavailable", "Customer rejected delivery", "Wrong address",
                      "Damaged goods", "Other"],
  "timestamps": ["assigned_at", "accepted_at", "out_for_delivery_at", "arrived_at",
                 "delivered_at", "failed_at", "returned_at", "cancelled_at"],
  "completion": {"from": ["Arrived"], "outcomes": ["Delivered", "Partially Delivered"],
                 "otp_required": true, "otp_length": 6, "otp_ttl_seconds": 600,
                 "resend_cooldown_seconds": 60, "max_sends": 5, "max_attempts": 5,
                 "requires": {"recipient_name": "required"}}}}}
```

`pod_outcomes`: **Delivered** and **Partially Delivered** are reached only
through proof of delivery (`submit_proof_of_delivery`, section 10), never
through `submit_job_event`. On an Arrived job, show a "Deliver" button that
opens the completion flow (section 11) alongside `fail`.

`completion`: the rules for that flow. `otp_required` here is the site
setting; use each job's `otp_required` from `get_my_deliveries` to decide
whether to ask for a code, because a dispatcher can waive it for one job.

Errors: 403 `forbidden`.

## 8. Lifecycle action: `ledgerctrl.ledgerctrl.api.rider_api.submit_job_event`

JWT required. Applies one rider action to one of the rider's own jobs.

| Param | Type | Required | Notes |
|---|---|---|---|
| `delivery_job` | string | yes | e.g. `DJ-2026-00002` |
| `action` | string | yes | `accept`, `reject`, `start`, `arrive`, `fail` or `return` |
| `client_event_id` | string | yes | A UUID the app generates **once per tap** and reuses on every retry |
| `device_time` | string | no | ISO-8601 when the rider tapped, **with offset**, e.g. `2026-12-04T10:00:00+03:00` (`Z` works). Without an offset it's taken as Nairobi time. Stored for audit; the server's own time drives the timestamps. |
| `lat`, `lng` | number | no | Where the rider was |
| `reason` | string | `reject`: yes; `fail`: yes | `reject`: free text. `fail`: one of `failure_reasons`. |
| `notes` | string | `fail` with reason `Other`: yes | |

**Idempotency**
- Sending the same `client_event_id` again (same job and action) returns 200
  with the original `event_id` and `duplicate: true`. Nothing is applied
  twice, so it's safe to retry on timeouts or replay an offline queue.
- Reusing a `client_event_id` for a different job or action returns 409
  `event_id_conflict`.

**200**
```json
{"message": {"ok": true,
  "job": {"name": "DJ-2026-00002", "status": "Accepted",
          "timestamps": {"assigned_at": "2026-12-04 09:00:12.000000", "accepted_at": "2026-12-04 09:05:40.000000",
                         "out_for_delivery_at": null, "arrived_at": null, "delivered_at": null,
                         "failed_at": null, "returned_at": null, "cancelled_at": null}},
  "event_id": "DE-2026-00042",
  "duplicate": false}}
```
**200 replay**: the same body with `"duplicate": true` and the original
`event_id`.

**409 `invalid_transition`**, when the action isn't allowed in the current
status (captured). `job` holds the current state, so refresh the UI from it:
```json
{"message": {"ok": false, "error": "invalid_transition", "message": "Can't arrive a delivery that is Assigned",
  "job": {"name": "DJ-2026-00002", "status": "Assigned",
          "timestamps": {"assigned_at": null, "accepted_at": null, "out_for_delivery_at": null, "arrived_at": null,
                         "delivered_at": null, "failed_at": null, "returned_at": null, "cancelled_at": null}}}}
```

**409 `event_id_conflict`**
```json
{"message": {"ok": false, "error": "event_id_conflict",
  "message": "client_event_id 3f1c…e9 was already used for a different action",
  "job": {"name": "DJ-2026-00002", "status": "Accepted", "timestamps": {"…": "…"}}}}
```

**403 `forbidden`**, for another rider's job (captured):
```json
{"message": {"ok": false, "error": "forbidden", "message": "Not authorized for this delivery"}}
```

**404 `not_found`** (captured):
```json
{"message": {"ok": false, "error": "not_found", "message": "Delivery Job DJ-2026-99999 not found"}}
```

**422 `validation_error`**: the possible messages (the first two captured):

| Cause | `message` |
|---|---|
| Missing parameters (names the ones missing) | `Missing required parameter(s): delivery_job, action, client_event_id` |
| `reject` without a reason | `A reason is required to reject a delivery` |
| Unknown action | `Unknown action fly. Use one of: accept, reject, start, arrive, fail, return` |
| `fail` without a listed reason | `A failure reason is required: Customer unavailable, Customer rejected delivery, Wrong address, Damaged goods, Other` |
| `fail` with `Other` and no notes | `Notes are required when the failure reason is Other` |
| Bad `device_time` | `device_time must be an ISO-8601 date-time` |

```json
{"message": {"ok": false, "error": "validation_error", "message": "A reason is required to reject a delivery"}}
```

After a successful `reject`, the job goes back to Pending Dispatch and is no
longer the rider's, so it drops out of `get_my_deliveries`.

## 9. Send the delivery code: `ledgerctrl.ledgerctrl.api.rider_api.request_delivery_otp`

JWT required. Only for the rider's own job, and only while it is **Arrived**.

The server generates a 6-digit code and texts it to the customer's phone (the
same number as `customer_phone` in `get_my_deliveries`). The customer reads it
to the rider, who enters it in `submit_proof_of_delivery`.
- **Expiry:** a code is valid for **10 minutes**.
- **Resending:** wait **60 seconds** between sends; at most **5 sends** per job.
  Each new code replaces the previous one.
- **Never returned:** the code is never in any response. The server stores
  only a keyed hash of it.

| Param | Type | Required | Notes |
|---|---|---|---|
| `delivery_job` | string | yes | |
| `client_event_id` | string | yes | A UUID per tap. Resending the same ID returns the first result without sending another SMS. |

**200**
```json
{"message": {"success_key": 1, "ok": true, "sent_to": "+2547****123", "channel": "sms",
  "expires_at": "2026-12-04 14:32:10.123456", "resend_after": "2026-12-04 14:23:10.123456",
  "sends_left": 4, "duplicate": false}}
```
- `sent_to`: the masked phone number, to show the rider ("Code sent to +2547****123").
- `resend_after`: enable the "Resend code" button from this time.
- `channel`: `sms`, or `developer_console` on a development server without SMS,
  where the code appears on the Delivery Job form for dispatchers instead.
- A replay with the same `client_event_id` returns the same body with
  `"duplicate": true`.

**Errors**

| HTTP | Body |
|---|---|
| 409 | `{"message": {"ok": false, "error": "invalid_transition", "message": "A delivery code can only be sent once the rider has arrived (this delivery is Out for Delivery)", "job": {"name": "DJ-2026-00002", "status": "Out for Delivery", "timestamps": {…}}}}` |
| 409 | `{"message": {"ok": false, "error": "no_customer_phone", "message": "The customer has no phone number, so no code can be sent. Ask the dispatcher."}}` |
| 409 | `{"message": {"ok": false, "error": "sms_unavailable", "message": "SMS isn't set up, so the delivery code can't be sent. Ask the dispatcher."}}` |
| 409 | `{"message": {"ok": false, "error": "sms_failed", "message": "The delivery code couldn't be sent by SMS. Try again or ask the dispatcher."}}` |
| 409 | `{"message": {"ok": false, "error": "otp_cooldown", "message": "Wait 42 seconds before sending the code again.", "resend_after": "2026-12-04 14:23:10.123456"}}` |
| 409 | `{"message": {"ok": false, "error": "otp_send_limit", "message": "The delivery code has been sent 5 times already. Ask the dispatcher."}}` |
| 409 | `{"message": {"ok": false, "error": "event_id_conflict", "message": "client_event_id 3f1c…e9 was already used for a different action", "job": {…}}}` |
| 403 | `{"message": {"ok": false, "error": "forbidden", "message": "Not authorized for this delivery"}}` |
| 404 | `{"message": {"ok": false, "error": "not_found", "message": "Delivery Job DJ-2026-99999 not found"}}` |
| 422 | `{"message": {"ok": false, "error": "validation_error", "message": "Missing required parameter(s): client_event_id"}}` |

For `no_customer_phone`, `sms_unavailable`, `sms_failed` and `otp_send_limit`,
tell the rider to call the dispatcher, who can allow completion without a
code (section 11).

## 10. Complete the delivery: `ledgerctrl.ledgerctrl.api.delivery_ops_api.submit_proof_of_delivery`

JWT required. Only for the rider's own job, and only while it is **Arrived**.
This is the only way to reach Delivered or Partially Delivered. It records a
Proof of Delivery and moves the job to `outcome`. It never changes the
Delivery Note.

| Param | Type | Required | Notes |
|---|---|---|---|
| `delivery_job` | string | yes | |
| `client_event_id` | string | yes | A UUID per tap, reused on retries. (`idempotency_key` is accepted as the old name.) |
| `recipient_name` | string | yes | Who received the goods |
| `outcome` | string | no | `Delivered` (default) or `Partially Delivered`. For Partially Delivered, say what was left in `notes`; item quantities come later. |
| `otp` | string | when the job's `otp_required` is true | The 6-digit code the customer read out |
| `recipient_phone` | string | no | |
| `notes` | string | no | |
| `lat`, `lng` | number | no | Where the rider was |
| `device_time` | string | no | ISO-8601 with offset, as in `submit_job_event` |
| `customer_signature`, `delivery_photograph` | string | no | File URLs. Accepted now; the upload flow comes in the next part of Feature J. |

How the server checks the delivery, in this order:
1. **A dispatcher allowed this arrival without a code:** the delivery is
   recorded as `Dispatcher override`, and `otp` is ignored.
2. **`otp` was sent:** it must match the latest code, unexpired and not locked.
3. **No `otp`:** if codes are required, `otp_required`; otherwise the delivery
   is recorded as `Not required`.

**200**
```json
{"message": {"success_key": 1, "ok": true,
  "job": {"name": "DJ-2026-00002", "status": "Delivered",
          "timestamps": {"assigned_at": "2026-12-04 09:00:12.000000", "accepted_at": "2026-12-04 09:05:40.000000",
                         "out_for_delivery_at": "2026-12-04 09:20:03.000000", "arrived_at": "2026-12-04 14:18:55.000000",
                         "delivered_at": "2026-12-04 14:24:31.000000", "failed_at": null,
                         "returned_at": null, "cancelled_at": null}},
  "event_id": "DE-2026-00051", "duplicate": false, "pod": "POD-2026-00007",
  "verification_method": "OTP", "job_status": "Delivered"}}
```
`verification_method` is `OTP`, `Dispatcher override` or `Not required`.
`job_status` repeats `job.status` for older callers.

**200 replay:** the same `client_event_id` returns the original `pod` and
`event_id` with `"duplicate": true`. Nothing is recorded twice.

**Errors**

| HTTP | Body |
|---|---|
| 422 | `{"message": {"ok": false, "error": "otp_invalid", "message": "That code is wrong. 3 attempts left.", "attempts_left": 3}}` |
| 422 | `{"message": {"ok": false, "error": "otp_required", "message": "Enter the delivery code the customer received."}}` |
| 409 | `{"message": {"ok": false, "error": "otp_expired", "message": "The delivery code has expired. Send a new code."}}` |
| 409 | `{"message": {"ok": false, "error": "otp_locked", "message": "Too many wrong codes. Send a new code.", "attempts_left": 0}}` (later tries: the same without `attempts_left`) |
| 409 | `{"message": {"ok": false, "error": "otp_not_requested", "message": "Send a delivery code to the customer first."}}` |
| 409 | `{"message": {"ok": false, "error": "invalid_transition", "message": "Proof of delivery can only be submitted once the rider has arrived (this delivery is Out for Delivery)", "job": {…}}}` |
| 409 | `{"message": {"ok": false, "error": "event_id_conflict", "message": "client_event_id 3f1c…e9 was already used for a different action", "job": {…}}}` |
| 403 | `{"message": {"ok": false, "error": "forbidden", "message": "Not authorized for this delivery"}}` |
| 404 | `{"message": {"ok": false, "error": "not_found", "message": "Delivery Job not found"}}` |
| 422 | `{"message": {"ok": false, "error": "validation_error", "message": "Missing required parameter(s): recipient_name"}}` |
| 422 | `{"message": {"ok": false, "error": "validation_error", "message": "outcome must be one of: Delivered, Partially Delivered"}}` |

- **Wrong codes:** each one counts, even though the request fails. The 5th
  wrong code locks it (`otp_locked`), and the rider must send a new one
  (section 9).
- **Expired or locked:** offer "Send new code".

## 11. Completion flow

**With a code** (the job's `otp_required` is true):
1. The job is **Arrived** (`submit_job_event` with `arrive`).
2. The rider taps **Send code**. The app calls `request_delivery_otp` and
   shows "Code sent to +2547****123", plus a **Resend** button that's disabled
   until `resend_after`.
3. The customer reads the 6-digit code from their SMS to the rider.
4. The rider enters the code and the recipient's name and taps **Delivered**
   (or **Partially delivered** with notes). The app calls
   `submit_proof_of_delivery` with `otp`.
5. On `otp_invalid`, show `attempts_left`. On `otp_expired` or `otp_locked`,
   go back to step 2. Success returns the Delivered job.

**Without a code** (the job's `otp_required` is false):
- **Why it's false:** codes aren't required on this server, or a dispatcher
  allowed this arrival to complete without one. The dispatcher does that in
  the Command Center ("Allow without code", with a reason), for example
  because the customer has no phone or SMS isn't arriving.
- **What the app does:** skip steps 2–3 and call `submit_proof_of_delivery`
  without `otp`. The Proof of Delivery records the dispatcher and the reason.
- **Refreshing the flag:** after the rider calls the dispatcher, refresh
  `get_my_deliveries` to pick up `otp_required: false` for the job.
- **Scope of an override:** it applies to the current arrival only. If the
  delivery fails and is attempted again, a new code or a new override is
  needed.

**Retired:** `delivery_note_events.close_delivery_note_with_otp` always
returns `409 {"message": {"ok": false, "error": "deprecated", "message": "Delivery codes are now sent per delivery. Use rider_api.request_delivery_otp and delivery_ops_api.submit_proof_of_delivery."}}`.

## 12. Location ping: `ledgerctrl.ledgerctrl.api.rider_api.update_location`

Out of scope for Feature E. It's documented here so the GPS feature uses the
same contract. JWT required.

| Param | Type | Required | Notes |
|---|---|---|---|
| `lat`, `lng` | number | yes | |
| `accuracy`, `speed` | number | no | metres, km/h |
| `delivery_job` | string | no | Only while that job is Out for Delivery or Arrived |

- Without `delivery_job`, it updates the rider's last location only. It never
  changes availability (a rider with no record gets an Off duty record that
  holds the location).
- With `delivery_job`, it also writes a GPS log for that job.

**200**
```json
{"message": {"success_key": 1, "ok": true, "gps_logged": true}}
```
Errors:
- **403** `forbidden`, `Not authorized for this delivery`.
- **404** `not_found`.
- **409** `invalid_transition`, `GPS is only recorded while a delivery is Out for Delivery or Arrived (this one is Assigned)`, with `job`.

## 13. Statuses

| Status | Meaning | Rider holds goods? |
|---|---|---|
| Pending Dispatch | Waiting for a rider | — |
| Assigned | Given to a rider, not accepted yet | no |
| Accepted | Rider accepted | no |
| Out for Delivery | Rider left with the goods | yes |
| Arrived | Rider at the customer | yes |
| Delivered | Proof of delivery taken (terminal) | — |
| Partially Delivered | POD with part of the order (terminal) | — |
| Failed | Attempt failed; goods still with the rider | yes |
| Returned | Goods back at the store (terminal) | — |
| Cancelled | Cancelled by a dispatcher (terminal) | — |

## 14. Action → status

| Action | From | To | Needs |
|---|---|---|---|
| `accept` | Assigned | Accepted | — |
| `reject` | Assigned | Pending Dispatch | `reason` (free text) |
| `start` | Accepted | Out for Delivery | — |
| `arrive` | Out for Delivery | Arrived | — |
| `fail` | Out for Delivery, Arrived | Failed | `reason` from `failure_reasons`; `notes` if `Other` |
| `return` | Failed | Returned | — |
| *(proof of delivery)* | Arrived | Delivered / Partially Delivered | `submit_proof_of_delivery` (section 10); the customer's code when required |

Dispatchers, not the app, handle unassigning (Assigned or Accepted back to
Pending Dispatch), cancelling, and re-dispatching a Failed job. When that
happens, the next `get_my_deliveries` shows it, and any action the rider
sends gets 409 `invalid_transition` (or 403 once the job is no longer
theirs).
