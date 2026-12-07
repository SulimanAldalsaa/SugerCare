# SugarCare API Reference

Machine-readable OpenAPI 3.0.3 specifications generated from `drf-spectacular`:

- **OpenAPI YAML:** [schema.yaml](schema.yaml)
- **OpenAPI JSON:** [schema.json](schema.json)
- **Live endpoints (`DJANGO_DEBUG=true`):**
  - OpenAPI Schema: `GET /api/schema/`
  - Swagger UI: `GET /swagger/`

---

## Global Conventions

### Authentication (`jwtAuth`)

Protected endpoints require an active patient JWT access token in the `Authorization` header:

```http
Authorization: Bearer <access>
```

- **Access token lifetime:** `5` minutes (`USER_ID_CLAIM = "sub"`).
- **Refresh token lifetime:** `7` days (`ROTATE_REFRESH_TOKENS = True`, `BLACKLIST_AFTER_ROTATION = True`, `CHECK_REVOKE_TOKEN = True`).
- Client-supplied owner identifiers (`account`, `account_id`, `user`, `user_id`) are ignored on profile, glucose write, and export creation requests, and rejected with `400` on `GET /api/glucose`.

### Content Negotiation & CORS

- Requests and responses use `application/json` (except CSV download `GET /api/exports/{export_id}/download`, which returns `text/csv; charset=utf-8`).
- When `Origin` matches `CORS_ALLOWED_ORIGINS`, responses include:
  - `Access-Control-Allow-Methods: GET, POST, PATCH, DELETE, OPTIONS`
  - `Access-Control-Allow-Headers: Authorization, Content-Type`
  - `Access-Control-Max-Age: 600`

### Rate Limiting (DRF Throttling)

Sliding-window rate limits return `429` (`code: "rate_limited"`) with `Retry-After`:

| Scope | Limit | Applies To |
| --- | --- | --- |
| `anon` | `60/min` | Unauthenticated requests (HMAC-hashed client IP) |
| `user` | `120/min` | Authenticated requests |
| `register` | `10/min` | `POST /api/auth/register` |
| `resend` | `5/min` | `POST /api/auth/resend-code` |
| `verify` | `10/min` | OTP verification endpoints |
| `login` | `10/min` | `POST /api/auth/login` |
| `logout` | `20/min` | `POST /api/auth/logout` |
| `refresh` | `30/min` | `POST /api/auth/refresh` |
| `recover` | `5/min` | `POST /api/auth/password/forgot` |
| `password_reset` | `10/min` | `POST /api/auth/password/reset` |
| `email_change` | `5/min` | `POST /api/account/email/change` |
| `password_change` | `5/min` | `POST /api/account/password/change` |
| `account_delete` | `5/min` | `POST /api/account/deletion/request` |

### Error Format

All `/api/` error responses return JSON with a stable `code` and Arabic `message`, plus `field` for field-level validation errors:

```json
{
  "code": "invalid_request",
  "message": "تاريخ النهاية يجب أن يكون مساوياً لتاريخ البداية أو بعده.",
  "field": "end_date"
}
```

| HTTP Status | `code` | Meaning |
| --- | --- | --- |
| `400` | `invalid_request` | Validation or query/payload error |
| `401` | `unauthorized` | Missing/invalid/revoked JWT or invalid credentials |
| `403` | `forbidden` | Permission denied |
| `404` | `not_found` | Resource, page, or route not found |
| `405` | `method_not_allowed` | HTTP method not supported |
| `409` | `conflict`, `profile_exists`, `duplicate_reading` | State conflict |
| `429` | `rate_limited` | Throttle or OTP issuance limit reached |
| `503` | `delivery_unavailable`, `export_unavailable` | SMTP delivery or CSV export generation failure |
| `500` | `server_error` | Unexpected server error |

### Enums

- **`GlucoseUnitEnum`:** `mg/dL`, `mmol/L`
- **`ContextEnum`:** `fasting` (`صائم`), `before-meal` (`قبل الوجبة`), `after-meal` (`بعد الوجبة`)
- **`DiabetesTypeEnum`:** `type_1` (`النوع الأول`), `type_2` (`النوع الثاني`), `gestational` (`سكري الحمل`), `unspecified` (`غير محدد`)
- **`SexEnum`:** `male` (`ذكر`), `female` (`أنثى`) (optional/nullable on writes; `""` clears)

---

## 1. Authentication & Password Recovery (`/api/auth/*`)

All `/api/auth/*` endpoints are public (`security: []`). OTP codes are 6-digit numeric strings (`^[0-9]{6}$`) with 10-minute TTL, max 5 failed attempts, 60-second cooldown, and 5 issuances/hour.

### `POST /api/auth/register`
- **operationId:** `auth_register_create` (`tag: auth`)
- **Throttle:** `register` (`10/min`)
- **Request (`Registration`):** `email` (required, string/email, max 254), `password` (required, string, max 1024), `time_zone` (optional, nullable string; invalid IANA zones fallback to `""`)
- **Responses:** `202` (`Message`), `400` (`invalid_request`), `503` (`delivery_unavailable`)

### `POST /api/auth/resend-code`
- **operationId:** `auth_resend_code_create` (`tag: auth`)
- **Throttle:** `resend` (`5/min`)
- **Request (`Email`):** `email` (required, string/email, max 254)
- **Responses:** `202` (`Message`, non-disclosing)

### `POST /api/auth/verify-email`
- **operationId:** `auth_verify_email_create` (`tag: auth`)
- **Throttle:** `verify` (`10/min`)
- **Request (`VerifyEmail`):** `email` (required), `otp` (required, `^[0-9]{6}$`)
- **Responses:** `200` (`Message`, activates pending account), `400` (`invalid_request`)

### `POST /api/auth/login`
- **operationId:** `auth_login_create` (`tag: auth`)
- **Throttle:** `login` (`10/min`); 5 consecutive failed attempts lock the account for 15 minutes
- **Request (`Login`):** `email` (required), `password` (optional/nullable string), `time_zone` (optional/nullable string)
- **Responses:** `200` (`TokenPair`: `{message, access, refresh}`), `401` (`unauthorized`)

### `POST /api/auth/refresh`
- **operationId:** `auth_refresh_create` (`tag: auth`)
- **Throttle:** `refresh` (`30/min`)
- **Request (`RefreshToken`):** `refresh` (required string)
- **Responses:** `200` (`TokenRefreshResponse`: `{access, refresh}` with rotation & blacklisting), `401` (`unauthorized`)

### `POST /api/auth/logout`
- **operationId:** `auth_logout_create` (`tag: auth`)
- **Throttle:** `logout` (`20/min`)
- **Request (`Logout`):** `refresh` (required string; blacklisted on success)
- **Responses:** `200` (`Message`), `401` (`unauthorized`)

### `POST /api/auth/password/forgot`
- **operationId:** `auth_password_forgot_create` (`tag: auth`)
- **Throttle:** `recover` (`5/min`)
- **Request (`Email`):** `email` (required)
- **Responses:** `202` (`Message`, non-disclosing)

### `POST /api/auth/password/verify-otp`
- **operationId:** `auth_password_verify_otp_create` (`tag: auth`)
- **Throttle:** `verify` (`10/min`)
- **Request (`ResetCode`):** `email` (required), `otp` (required, `^[0-9]{6}$`)
- **Responses:** `200` (`ResetToken`: `{message, reset_token}` valid for 10 minutes), `400` (`invalid_request`)

### `POST /api/auth/password/reset`
- **operationId:** `auth_password_reset_create` (`tag: auth`)
- **Throttle:** `password_reset` (`10/min`)
- **Request (`ResetPassword`):** `email` (required), `reset_token` (required, max 256), `new_password` (required, max 1024)
- **Responses:** `200` (`Message`, revokes existing refresh and access tokens), `400` (`invalid_request`)

---

## 2. Account Management (`/api/account*`)

All `/api/account*` endpoints require `jwtAuth` (`Authorization: Bearer <access>`).

### `GET /api/account`
- **operationId:** `account_retrieve` (`tag: account`)
- **Responses:** `200` (`AccountDetail`: `{message, email, time_zone}`)

### `PATCH /api/account/preferences`
- **operationId:** `account_preferences_partial_update` (`tag: account`)
- **Request (`PatchedPreferences`):** `time_zone` (optional string; valid IANA name or `""` to clear)
- **Responses:** `200` (`Message`), `400` (`invalid_request`)

### `POST /api/account/email/change`
- **operationId:** `account_email_change_create` (`tag: account`)
- **Throttle:** `email_change` (`5/min`)
- **Request (`ChangeEmail`):** `new_email` (required, string/email, max 254)
- **Responses:** `202` (`Message`, non-disclosing; keeps current email unchanged until verified)

### `POST /api/account/email/verify`
- **operationId:** `account_email_verify_create` (`tag: account`)
- **Throttle:** `verify` (`10/min`)
- **Request (`ConfirmEmail`):** `new_email` (required), `otp` (required, `^[0-9]{6}$`)
- **Responses:** `200` (`Message`, updates email and revokes tokens), `400` (`invalid_request`)

### `POST /api/account/password/change`
- **operationId:** `account_password_change_create` (`tag: account`)
- **Throttle:** `password_change` (`5/min`)
- **Request (`ChangePassword`):** `current_password` (required, max 1024), `new_password` (required, max 1024)
- **Responses:** `200` (`Message`, revokes all tokens), `400` (`invalid_request`)

### `POST /api/account/deletion/request`
- **operationId:** `account_deletion_request_create` (`tag: account`)
- **Throttle:** `account_delete` (`5/min`)
- **Request (`RequestDeletion`):** `confirm` (required boolean; must be `true`)
- **Responses:** `202` (`Message`), `400` (`invalid_request`), `429` (`rate_limited`), `503` (`delivery_unavailable`)

### `POST /api/account/deletion/verify`
- **operationId:** `account_deletion_verify_create` (`tag: account`)
- **Throttle:** `verify` (`10/min`)
- **Request (`AccountDelete`):** `otp` (required, `^[0-9]{6}$`)
- **Responses:** `200` (`Message`, permanently deletes account, profile, glucose data, exports, and revokes tokens), `400` (`invalid_request`)

---

## 3. Patient Health Profile (`/api/profile`)

Requires `jwtAuth`. Each patient owns at most one profile.

### `GET /api/profile`
- **operationId:** `profile_retrieve` (`tag: profile`)
- **Responses:** `200` (`ProfileDetail`), `404` (`not_found` if profile has not been created)

### `POST /api/profile`
- **operationId:** `profile_create` (`tag: profile`)
- **Request (`ProfileWrite`):**
  - Required: `diabetes_type` (`DiabetesTypeEnum`), `diagnosis_date` (`YYYY-MM-DD`, not in the future)
  - Optional: `date_of_birth` (`YYYY-MM-DD` nullable, not in the future), `sex` (`SexEnum`, `""`, or `null`), `height_cm` / `weight_kg` (decimal `0.01`–`999.99`, max 2 decimals, nullable), `health_notes` (string up to 5000 chars, nullable)
- **Responses:** `201` (`ProfileDetail`), `400` (`invalid_request`), `409` (`profile_exists`)

### `PATCH /api/profile`
- **operationId:** `profile_partial_update` (`tag: profile`)
- **Request (`PatchedProfileWrite`):** Any subset of `ProfileWrite` fields (`""` or `null` clears optional fields)
- **Responses:** `200` (`ProfileDetail`), `400` (`invalid_request`), `404` (`not_found`)

---

## 4. Blood Glucose & Display Preferences (`/api/glucose*`)

Requires `jwtAuth`. Values are stored in their original entered unit (`0.01`–`9999.99`, max 2 decimals) and timestamps in UTC (`event_time_utc`), with display conversion (`1 mmol/L = 18.0182 mg/dL`) applied dynamically.

### `GET /api/glucose/preferences`
- **operationId:** `glucose_preferences_retrieve` (`tag: glucose`)
- **Responses:** `200` (`GlucosePreferenceRead`: `{message, preferred_unit}` where `preferred_unit` is `GlucoseUnitEnum | null`)

### `PATCH /api/glucose/preferences`
- **operationId:** `glucose_preferences_partial_update` (`tag: glucose`)
- **Request (`PatchedGlucosePreference`):** `preferred_unit` (`GlucoseUnitEnum`: `mg/dL` or `mmol/L`)
- **Responses:** `200` (`GlucosePreferenceRead`), `400` (`invalid_request`)

### `GET /api/glucose`
- **operationId:** `glucose_list` (`tag: glucose`)
- **Query Parameters (strictly validated; unknown or duplicate parameters return `400`):**
  - `start_date` (`YYYY-MM-DD`, must be paired with `end_date`)
  - `end_date` (`YYYY-MM-DD`, must be `>= start_date` and paired with `start_date`)
  - `context` (`ContextEnum`: `fasting`, `before-meal`, `after-meal`)
  - `page` (integer)
  - `page_size` (integer, default `50`, max `50`)
- **Responses:** `200` (`GlucosePaginatedList`), `400` (`invalid_request`), `404` (`not_found` for invalid page)

### `POST /api/glucose`
- **operationId:** `glucose_create` (`tag: glucose`)
- **Request (`GlucoseMeasurementWrite`):**
  - Required: `value` (decimal `0.01`–`9999.99`, max 2 decimals), `entered_unit` (`GlucoseUnitEnum`), `context` (`ContextEnum`), `event_time` (ISO datetime string; interpreted in patient's local time zone if naive, cannot be in the future or DST-skipped)
  - Optional: `utc_offset` (nullable string, e.g. `+02:00`, for DST fall-back disambiguation), `fold` (`0` or `1`, nullable, for DST fall-back disambiguation), `confirm_duplicate` (boolean, default `false`)
- **Responses:** `201` (`GlucoseMeasurementResponse`), `400` (`invalid_request`), `409` (`duplicate_reading` when an identical reading exists and `confirm_duplicate` is `false`)

### `GET /api/glucose/{id}`
- **operationId:** `glucose_retrieve` (`tag: glucose`)
- **Path Parameter:** `id` (integer)
- **Responses:** `200` (`GlucoseMeasurementResponse`), `404` (`not_found`)

### `PATCH /api/glucose/{id}`
- **operationId:** `glucose_partial_update` (`tag: glucose`)
- **Path Parameter:** `id` (integer)
- **Request (`PatchedGlucoseMeasurementWrite`):** Partial subset of `GlucoseMeasurementWrite`
- **Responses:** `200` (`GlucoseMeasurementResponse`), `400` (`invalid_request`), `404` (`not_found`), `409` (`duplicate_reading`)

### `DELETE /api/glucose/{id}`
- **operationId:** `glucose_destroy` (`tag: glucose`)
- **Path Parameter:** `id` (integer)
- **Responses:** `200` (`GlucoseMessage`), `404` (`not_found`)

---

## 5. Dashboard & Descriptive Analytics

Requires `jwtAuth`.

### `GET /api/dashboard`
- **operationId:** `dashboard_retrieve` (`tag: dashboard`)
- **Responses:** `200` (`DashboardResponse`): returns `preferred_unit`, `empty_state`, `recent_readings` (up to 5 newest readings ordered by `-event_time_utc`, `-id`), and `summary` (`count`, `unit`, `latest_reading`, `mean_value`, and chronological `trend` when `count >= 2`, or `null` when empty)

### `GET /api/analytics`
- **operationId:** `analytics_retrieve` (`tag: analytics`)
- **Query Parameters:**
  - `start_date` (required, `YYYY-MM-DD`)
  - `end_date` (required, `YYYY-MM-DD`, `>= start_date`, max 6 calendar months)
- **Responses:** `200` (`AnalyticsResponse`: `{message, start_date, end_date, time_zone, preferred_unit, empty_state, total_readings, period_average, context_comparisons, chart}`), `400` (`invalid_request`)

---

## 6. Protected CSV Export (`/api/exports/*`)

Requires `jwtAuth`.

### `POST /api/exports/glucose-csv`
- **operationId:** `exports_glucose_csv_create` (`tag: exports`)
- **Request (`ExportCreate`):** `start_date` (required, `YYYY-MM-DD`), `end_date` (required, `YYYY-MM-DD`, `>= start_date`, max 12 calendar months)
- **Responses:**
  - `201` (`ExportCreateResponse` with `exported: true`, `export_id`, `download_url`, `file_name`, `expires_at` 15 minutes from creation)
  - `200` (`ExportCreateResponse` with `exported: false`, `record_count: 0`, `empty_state` message when no readings match)
  - `400` (`invalid_request`)
  - `503` (`export_unavailable` on file write failure)

### `GET /api/exports/{export_id}/download`
- **operationId:** `exports_glucose_csv_download` (`tag: exports`)
- **Path Parameter:** `export_id` (UUID)
- **Responses:**
  - `200` (`text/csv; charset=utf-8` with `Content-Disposition: attachment; filename="..."` and `X-Content-Type-Options: nosniff`; contains only sanitized glucose measurement columns with Arabic headers)
  - `404` (`not_found` if invalid UUID, missing, expired, or owned by another user)

---

## Regenerating the OpenAPI Files

After modifying serializers, views, or URL routes, regenerate and validate both schema files:

```powershell
python manage.py spectacular --fail-on-warn --validate --format openapi --file docs/schema.yaml
python manage.py spectacular --fail-on-warn --validate --format openapi-json --file docs/schema.json
```
