import re
from datetime import timedelta
from smtplib import SMTPException
from unittest.mock import patch

from django.conf import settings
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework_simplejwt.token_blacklist.models import OutstandingToken
from rest_framework_simplejwt.tokens import RefreshToken

from .models import User, VerificationCode, digest, reset_key


class AccountTests(TestCase):
    email = "patient@example.org"
    password = "SugarCare!98"

    def setUp(self):
        cache.clear()
        self.access = ""
        self.refresh = ""

    def api(self, path, data=None, method="post", headers=None):
        req_headers = dict(headers or {})
        if self.access and "Authorization" not in req_headers:
            req_headers["Authorization"] = "Bearer " + self.access
        return getattr(self.client, method)("/api/" + path, data if data is not None else {}, content_type="application/json", headers=req_headers)

    def code(self):
        return re.search(r"[0-9]{6}", mail.outbox[-1].body).group()

    def register(self, email=None, password=None):
        return self.api("auth/register", {"email": email or self.email, "password": password or self.password})

    def login(self):
        response = self.api("auth/login", {"email": self.email, "password": self.password, "time_zone": "Asia/Hebron"})
        if response.status_code == 200:
            payload = response.json()
            self.access = payload["access"]
            self.refresh = payload["refresh"]
        return response

    def activate(self):
        self.register()
        self.assertEqual(self.api("auth/verify-email", {"email": self.email, "otp": self.code()}).status_code, 200)
        self.assertEqual(self.login().status_code, 200)
        User.objects.get(email=self.email).challenges.update(issued=timezone.now() - timedelta(minutes=2))

    def test_registration_activation_and_preferences(self):
        first = self.register()
        self.assertEqual(first.json(), self.register().json())
        self.assertEqual(User.objects.count(), 1)
        self.assertEqual(self.login().status_code, 401)
        code = self.code()
        self.assertNotIn(code, str(first.json()))
        self.assertEqual(self.api("auth/verify-email", {"email": self.email, "otp": code}).status_code, 200)
        self.assertEqual(self.api("auth/verify-email", {"email": self.email, "otp": code}).status_code, 400)
        self.login()
        headers = {"Authorization": "Bearer " + self.access}
        account_data = self.client.get("/api/account", headers=headers).json()
        self.assertEqual(account_data["time_zone"], "Asia/Hebron")
        self.assertIn("message", account_data)
        self.assertEqual(self.client.patch("/api/account/preferences", {"time_zone": "UTC"}, content_type="application/json", headers=headers).status_code, 200)
        self.assertEqual(User.objects.get().time_zone, "UTC")
        self.assertEqual(self.client.patch("/api/account/preferences", {"time_zone": ""}, content_type="application/json", headers=headers).status_code, 200)
        self.assertEqual(User.objects.get().time_zone, "")

    def test_activation_works_with_email_and_otp_only(self):
        self.register()
        response = self.api("auth/verify-email", {"email": self.email, "otp": self.code()})
        self.assertEqual(response.status_code, 200)
        user = User.objects.get()
        self.assertTrue(user.is_active)
        self.assertFalse(user.pending_registration)
        self.assertEqual(self.login().status_code, 200)

    def test_failed_resend_preserves_code_and_allows_retry(self):
        self.register()
        user = User.objects.get()
        user.challenges.update(issued=timezone.now() - timedelta(minutes=2))
        original = user.challenges.get()
        with patch("apps.accounts.models.send_mail", side_effect=SMTPException("private detail")):
            with self.assertLogs("apps.accounts.models", level="WARNING") as logs:
                self.api("auth/resend-code", {"email": self.email})
        self.assertNotIn("private detail", str(logs.output))
        original.refresh_from_db()
        self.assertTrue(original.digest)
        self.api("auth/resend-code", {"email": self.email})
        self.assertEqual(len(mail.outbox), 1)
        user.challenges.update(issued=timezone.now() - timedelta(minutes=2))
        self.api("auth/resend-code", {"email": self.email})
        self.assertEqual(len(mail.outbox), 2)
        original.refresh_from_db()
        self.assertEqual(original.digest, "")

    def test_registration_rolls_back_on_smtp_failure(self):
        with patch("apps.accounts.models.send_mail", side_effect=SMTPException("smtp down")):
            with self.assertLogs("apps.accounts.models", level="WARNING"):
                response = self.register()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["code"], "delivery_unavailable")
        self.assertFalse(User.objects.exists())
        self.assertEqual(self.register().status_code, 202)
        self.assertEqual(User.objects.count(), 1)

    def test_pending_cleanup_and_validation(self):
        missing = self.api("auth/register", {"password": self.password})
        self.assertEqual(missing.status_code, 400)
        self.assertEqual(missing.json()["field"], "email")
        self.assertFalse(User.objects.exists())
        self.register()
        User.objects.update(date_joined=timezone.now() - timedelta(days=7))
        self.assertEqual(self.api("auth/verify-email", {"email": self.email, "otp": self.code()}).status_code, 400)
        call_command("cleanup_accounts", verbosity=0)
        self.assertFalse(User.objects.exists())

    def test_register_reclaims_expired_pending_and_handles_case_and_active(self):
        self.register(email="Patient@Example.org")
        user = User.objects.get()
        self.assertEqual(user.email, "patient@example.org")
        user.date_joined = timezone.now() - timedelta(days=7)
        user.save(update_fields=["date_joined"])
        self.assertEqual(self.register(password="AnotherPass!9").status_code, 202)
        user = User.objects.get()
        self.assertTrue(user.check_password("AnotherPass!9"))
        self.assertEqual(self.api("auth/verify-email", {"email": self.email, "otp": self.code()}).status_code, 200)
        # Re-registering active or staff email remains generic without creating duplicates.
        User.objects.create_superuser("admin@example.org", "AdminPass!98")
        self.assertEqual(self.register(email=self.email).status_code, 202)
        self.assertEqual(self.register(email="admin@example.org").status_code, 202)
        self.assertEqual(User.objects.count(), 2)

    def test_stateless_jwt_registration_and_logout(self):
        credentials = {"email": self.email, "password": self.password}
        self.assertEqual(self.client.post("/api/auth/register", credentials, content_type="application/json").status_code, 202)
        self.assertEqual(self.client.post("/api/auth/verify-email", {"email": self.email, "otp": self.code()}, content_type="application/json").status_code, 200)
        login = self.client.post("/api/auth/login", credentials, content_type="application/json")
        self.assertEqual(login.status_code, 200)
        tokens = login.json()
        bearer = {"Authorization": "Bearer " + tokens["access"]}
        self.assertEqual(self.client.patch("/api/account/preferences", {"time_zone": "UTC"}, content_type="application/json", headers=bearer).status_code, 200)
        self.assertEqual(self.client.get("/api/account", headers=bearer).json()["time_zone"], "UTC")
        self.assertEqual(self.client.post("/api/account", {}, content_type="application/json", headers=bearer).status_code, 405)
        self.assertEqual(self.client.post("/api/auth/logout", {"refresh": tokens["refresh"]}, content_type="application/json").status_code, 200)
        self.assertEqual(self.client.post("/api/auth/refresh", {"refresh": tokens["refresh"]}, content_type="application/json").status_code, 401)
        self.assertEqual(self.client.post("/api/auth/logout", {"refresh": tokens["refresh"]}, content_type="application/json").status_code, 401)

    def test_lockout_boundary(self):
        self.activate()
        for _ in range(5):
            self.api("auth/login", {"email": self.email, "password": "bad"})
        self.assertEqual(self.login().status_code, 401)
        self.assertEqual(self.api("auth/login", {"email": self.email, "password": "x" * 2000}).status_code, 401)
        User.objects.update(locked_until=timezone.now())
        self.assertEqual(self.login().status_code, 200)
        self.assertEqual(User.objects.get().failed_logins, 0)

    def test_recovery_is_generic_and_reset_revokes_tokens(self):
        self.activate()
        r = self.api("auth/password/forgot", {"email": self.email})
        unknown = self.api("auth/password/forgot", {"email": "absent@example.org"})
        self.assertEqual(r.content, unknown.content)
        code = self.code()
        grant = self.api("auth/password/verify-otp", {"email": self.email, "otp": code}).json()["reset_token"]
        data = {"email": self.email, "reset_token": grant, "new_password": "bad"}
        self.assertEqual(self.api("auth/password/reset", data).status_code, 400)
        data["new_password"] = "Other!456"
        self.assertEqual(self.api("auth/password/reset", data).status_code, 200)
        self.assertEqual(self.api("auth/password/reset", data).status_code, 400)
        self.assertEqual(self.api("auth/refresh", {"refresh": self.refresh}).status_code, 401)
        self.assertEqual(self.api("account", method="get").status_code, 401)
        self.assertEqual(self.login().status_code, 401)

    def test_reset_token_expiry_measured_from_verification(self):
        self.activate()
        self.api("auth/password/forgot", {"email": self.email})
        user = User.objects.get()
        challenge = user.challenges.filter(purpose="recover").get()
        challenge.issued = timezone.now() - timedelta(minutes=9)
        challenge.save(update_fields=["issued"])
        grant = self.api("auth/password/verify-otp", {"email": self.email, "otp": self.code()}).json()["reset_token"]
        self.assertEqual(cache.get(reset_key(user.pk)), digest(grant))
        # Even though original OTP is >10m old, grant remains valid independently until cache expiry.
        challenge.issued = timezone.now() - timedelta(minutes=15)
        challenge.save(update_fields=["issued"])
        self.assertEqual(
            self.api("auth/password/reset", {"email": self.email, "reset_token": grant, "new_password": "ValidReset!9"}).status_code,
            200,
        )
        self.assertIsNone(cache.get(reset_key(user.pk)))
        # Issuing a newer recover OTP invalidates an unused prior grant.
        user.challenges.update(issued=timezone.now() - timedelta(minutes=2))
        self.api("auth/password/forgot", {"email": self.email})
        prior_grant = self.api("auth/password/verify-otp", {"email": self.email, "otp": self.code()}).json()["reset_token"]
        user.challenges.update(issued=timezone.now() - timedelta(minutes=2))
        self.api("auth/password/forgot", {"email": self.email})
        self.assertIsNone(cache.get(reset_key(user.pk)))
        self.assertEqual(
            self.api("auth/password/reset", {"email": self.email, "reset_token": prior_grant, "new_password": "ValidReset!10"}).status_code,
            400,
        )
        # Expired or evicted cache entry rejects password reset.
        expiring_grant = self.api("auth/password/verify-otp", {"email": self.email, "otp": self.code()}).json()["reset_token"]
        cache.delete(reset_key(user.pk))
        self.assertEqual(
            self.api("auth/password/reset", {"email": self.email, "reset_token": expiring_grant, "new_password": "ValidReset!10"}).status_code,
            400,
        )

    def test_otp_limits_and_expiry(self):
        base_time = 1_700_000_000.0
        with patch("rest_framework.throttling.SimpleRateThrottle.timer", return_value=base_time):
            self.register()
            user = User.objects.get()
            first = self.code()
            self.api("auth/resend-code", {"email": self.email})
            self.assertEqual(len(mail.outbox), 1)
            # Empty or malformed OTP does not consume attempts.
            self.assertEqual(self.api("auth/verify-email", {"email": self.email, "otp": ""}).status_code, 400)
            self.assertEqual(user.challenges.get().attempts, 0)
            for _ in range(5):
                self.api("auth/verify-email", {"email": self.email, "otp": "000000"})
            self.assertEqual(self.api("auth/verify-email", {"email": self.email, "otp": first}).status_code, 400)
        for step in range(1, 6):
            user.challenges.update(issued=timezone.now() - timedelta(minutes=2))
            with patch("rest_framework.throttling.SimpleRateThrottle.timer", return_value=base_time + step * 120):
                self.api("auth/resend-code", {"email": self.email})
        self.assertEqual(len(mail.outbox), 5)
        user.challenges.update(issued=timezone.now() - timedelta(minutes=10))
        with patch("rest_framework.throttling.SimpleRateThrottle.timer", return_value=base_time + 720):
            self.assertEqual(self.api("auth/verify-email", {"email": self.email, "otp": self.code()}).status_code, 400)

    def test_refresh_rotation_and_reuse_rejected(self):
        self.activate()
        first_refresh = self.refresh
        refreshed = self.api("auth/refresh", {"refresh": first_refresh})
        self.assertEqual(refreshed.status_code, 200)
        rotated = refreshed.json()
        self.assertIn("access", rotated)
        self.assertIn("refresh", rotated)
        self.assertNotEqual(rotated["refresh"], first_refresh)
        # Reusing rotated refresh token is rejected by blacklist.
        self.assertEqual(self.api("auth/refresh", {"refresh": first_refresh}).status_code, 401)
        # Subsequent refresh with the newly rotated token succeeds.
        self.assertEqual(self.api("auth/refresh", {"refresh": rotated["refresh"]}).status_code, 200)
        # Missing refresh returns 400; invalid token returns 401.
        missing = self.api("auth/refresh", {})
        self.assertEqual(missing.status_code, 400)
        self.assertEqual(missing.json()["field"], "refresh")
        self.assertEqual(self.api("auth/refresh", {"refresh": "invalid"}).status_code, 401)
        # Deactivated user cannot refresh an existing token.
        User.objects.filter(email=self.email).update(is_active=False)
        self.assertEqual(self.api("auth/refresh", {"refresh": rotated["refresh"]}).status_code, 401)

    def test_detected_and_explicit_time_zones(self):
        credentials = {"email": self.email, "password": self.password}
        self.assertEqual(self.api("auth/register", {**credentials, "time_zone": "Unknown/Zone"}).status_code, 202)
        user = User.objects.get()
        self.assertEqual(user.time_zone, "")
        self.assertEqual(self.api("auth/verify-email", {"email": self.email, "otp": self.code()}).status_code, 200)
        self.login()
        self.assertEqual(self.api("auth/login", {**credentials, "time_zone": None}).status_code, 200)
        response = self.api("account/preferences", {"time_zone": "Unknown/Zone"}, method="patch")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["field"], "time_zone")
        user.refresh_from_db()
        self.assertEqual(user.time_zone, "Asia/Hebron")

    def test_email_and_password_changes_and_logout(self):
        self.activate()
        bad_email = self.api("account/email/change", {"new_email": "bad"})
        self.assertEqual(bad_email.status_code, 400)
        self.assertEqual(bad_email.json()["field"], "new_email")
        new_email = "new@example.org"
        # Expired pending registration does not block email change.
        pending = User.objects.create_user(new_email, pending_registration=True)
        User.objects.filter(pk=pending.pk).update(date_joined=timezone.now() - timedelta(days=7))
        self.assertEqual(self.api("account/email/change", {"new_email": new_email}).status_code, 202)
        self.assertEqual(User.objects.get(pk=User.objects.get(email=self.email).pk).email, self.email)
        bad_confirm = self.api("account/email/verify", {"new_email": "typo@example.org", "otp": self.code()})
        self.assertEqual(bad_confirm.status_code, 400)
        self.assertEqual(bad_confirm.json()["field"], "otp")
        self.assertEqual(self.api("account/email/verify", {"new_email": new_email, "otp": self.code()}).status_code, 200)
        self.assertEqual(self.api("auth/refresh", {"refresh": self.refresh}).status_code, 401)
        self.email = new_email
        self.login()
        bad_pw = self.api("account/password/change", {"current_password": "wrong", "new_password": "Changed!123"})
        self.assertEqual(bad_pw.status_code, 400)
        self.assertEqual(bad_pw.json()["field"], "current_password")
        self.assertEqual(self.api("account/password/change", {"current_password": self.password, "new_password": "Changed!123"}).status_code, 200)
        self.assertEqual(self.api("account", method="get").status_code, 401)
        self.assertEqual(self.api("auth/refresh", {"refresh": self.refresh}).status_code, 401)
        self.password = "Changed!123"
        self.login()
        self.assertEqual(self.api("auth/logout", {"refresh": self.refresh}).status_code, 200)
        self.assertEqual(self.api("auth/refresh", {"refresh": self.refresh}).status_code, 401)

    def test_deletion_preserves_other_accounts_and_supports_post(self):
        self.activate()
        other = User.objects.create_user("other@example.org")
        missing_confirm = self.api("account/deletion/request")
        self.assertEqual(missing_confirm.status_code, 400)
        self.assertEqual(missing_confirm.json()["field"], "confirm")
        with patch("apps.accounts.models.send_mail", side_effect=SMTPException("down")):
            with self.assertLogs("apps.accounts.models", level="WARNING"):
                self.assertEqual(self.api("account/deletion/request", {"confirm": True}).status_code, 503)
        User.objects.get(email=self.email).challenges.update(issued=timezone.now() - timedelta(minutes=2))
        self.assertEqual(self.api("account/deletion/request", {"confirm": True}).status_code, 202)
        self.assertEqual(self.api("account", {"otp": "000000"}, method="delete").status_code, 405)
        bad_del = self.api("account/deletion/verify", {"otp": "000000"})
        self.assertEqual(bad_del.status_code, 400)
        self.assertEqual(bad_del.json()["field"], "otp")
        self.assertEqual(self.api("account/deletion/verify", {"otp": self.code()}).status_code, 200)
        self.assertEqual(User.objects.get(), other)
        self.assertEqual(self.api("account", method="get").status_code, 401)
        self.assertEqual(self.api("auth/refresh", {"refresh": self.refresh}).status_code, 401)
        self.register()
        self.assertFalse(User.objects.get(email=self.email).is_active)

    def test_drf_rejects_missing_and_invalid_bearer_credentials(self):
        for headers in ({}, {"Authorization": "Bearer invalid"}):
            response = self.client.get("/api/account", headers=headers)
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.json()["code"], "unauthorized")
            self.assertIn("Bearer", response["WWW-Authenticate"])
        self.assertEqual(self.client.get("/api/unknown").json()["code"], "not_found")

    def test_invalid_json_and_public_rate_limit(self):
        for body in ("{", "[]", '{"email": [1]}'):
            response = self.client.post("/api/auth/resend-code", body, content_type="application/json")
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.json()["code"], "invalid_request")
        self.assertEqual(self.client.post("/api/auth/refresh", data="", content_type="application/json").status_code, 400)
        cache.clear()
        burst_time = 1_700_000_059.0
        with patch("rest_framework.throttling.SimpleRateThrottle.timer", return_value=burst_time):
            for _ in range(5):
                self.assertEqual(self.api("auth/resend-code", {"email": self.email}).status_code, 202)
            response = self.api("auth/resend-code", {"email": self.email})
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.json()["code"], "rate_limited")
        self.assertIn("Retry-After", response)
        # Crossing the calendar minute boundary does not reset DRF's sliding window.
        with patch("rest_framework.throttling.SimpleRateThrottle.timer", return_value=burst_time + 2):
            self.assertEqual(self.api("auth/resend-code", {"email": self.email}).status_code, 429)
        with patch("rest_framework.throttling.SimpleRateThrottle.timer", return_value=burst_time + 61):
            self.assertEqual(self.api("auth/resend-code", {"email": self.email}).status_code, 202)

    @override_settings(REST_FRAMEWORK={**settings.REST_FRAMEWORK, "NUM_PROXIES": 1})
    def test_proxy_client_ip_and_scoped_throttling(self):
        now = 1_700_000_000.0
        with patch("rest_framework.throttling.SimpleRateThrottle.timer", return_value=now):
            for idx in range(10):
                resp = self.api(
                    "auth/login",
                    {"email": self.email, "password": "bad"},
                    headers={"X-Forwarded-For": f"9.9.9.{idx}, 198.51.100.10"},
                )
                self.assertEqual(resp.status_code, 401)
            blocked = self.api(
                "auth/login",
                {"email": self.email, "password": "bad"},
                headers={"X-Forwarded-For": "9.9.9.99, 198.51.100.10"},
            )
            self.assertEqual(blocked.status_code, 429)
            self.assertIn("Retry-After", blocked)
            self.assertIsNotNone(cache.get(f"throttle_login_{digest('198.51.100.10')}"))
            self.assertIsNone(cache.get("throttle_login_198.51.100.10"))
            # Different IP behind same proxy is unaffected, and different scope is unaffected.
            other_ip = self.api(
                "auth/login",
                {"email": self.email, "password": "bad"},
                headers={"X-Forwarded-For": "198.51.100.11"},
            )
            self.assertEqual(other_ip.status_code, 401)
            self.assertEqual(
                self.api(
                    "auth/refresh",
                    {"refresh": "invalid"},
                    headers={"X-Forwarded-For": "198.51.100.10"},
                ).status_code,
                401,
            )

    def test_authenticated_user_and_password_change_throttling(self):
        self.activate()
        now = 1_700_000_000.0
        with patch("rest_framework.throttling.SimpleRateThrottle.timer", return_value=now):
            for _ in range(5):
                resp = self.api("account/password/change", {"current_password": "wrong", "new_password": "Changed!123"})
                self.assertEqual(resp.status_code, 400)
            blocked = self.api(
                "account/password/change",
                {"current_password": "wrong", "new_password": "Changed!123"},
                headers={"X-Forwarded-For": "203.0.113.9"},
            )
            self.assertEqual(blocked.status_code, 429)
            self.assertEqual(blocked.json()["code"], "rate_limited")
            self.assertIn("Retry-After", blocked)
            self.assertEqual(self.api("account", method="get").status_code, 200)
        with override_settings(
            REST_FRAMEWORK={
                **settings.REST_FRAMEWORK,
                "DEFAULT_THROTTLE_RATES": {**settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"], "user": "2/min"},
            }
        ):
            cache.clear()
            with patch("rest_framework.throttling.SimpleRateThrottle.timer", return_value=now):
                self.assertEqual(self.api("account", method="get").status_code, 200)
                self.assertEqual(self.api("account", method="get").status_code, 200)
                self.assertEqual(self.api("account", method="get").status_code, 429)

    @override_settings(CORS_ALLOWED_ORIGINS=["https://app.sugarcare.example"])
    def test_cors_preflight_and_allowlist(self):
        preflight = self.client.options(
            "/api/auth/login",
            headers={
                "Origin": "https://app.sugarcare.example",
                "Access-Control-Request-Method": "POST",
            },
        )
        self.assertEqual(preflight.status_code, 204)
        self.assertEqual(preflight["Access-Control-Allow-Origin"], "https://app.sugarcare.example")
        self.assertIn("DELETE", preflight["Access-Control-Allow-Methods"])
        self.assertNotIn("Access-Control-Allow-Credentials", preflight)

        delete_preflight = self.client.options(
            "/api/glucose/1",
            headers={
                "Origin": "https://app.sugarcare.example",
                "Access-Control-Request-Method": "DELETE",
            },
        )
        self.assertEqual(delete_preflight.status_code, 204)
        self.assertIn("DELETE", delete_preflight["Access-Control-Allow-Methods"])

        untrusted = self.client.post(
            "/api/auth/resend-code",
            {"email": self.email},
            content_type="application/json",
            headers={"Origin": "https://evil.example"},
        )
        self.assertEqual(untrusted.status_code, 202)
        self.assertNotIn("Access-Control-Allow-Origin", untrusted)

    def test_otp_cooldown_across_purposes(self):
        self.activate()
        self.api("auth/password/forgot", {"email": self.email})
        response = self.api("account/deletion/request", {"confirm": True})
        self.assertEqual(response.status_code, 429)
        self.assertEqual(len(mail.outbox), 2)

    def test_registration_requires_compliant_password(self):
        for password in (None, "too-short", "lowercase1!", "UPPERCASE1!", "NoDigits!!", "NoSpecial12", "Patient!123", "Password1!"):
            data = {"email": self.email}
            if password is not None:
                data["password"] = password
            response = self.api("auth/register", data)
            self.assertEqual(response.status_code, 400, msg=f"Accepted weak password: {password!r}")
        self.assertFalse(User.objects.exists())

    def test_cleanup_accounts_command(self):
        now = timezone.now()
        old_pending = User.objects.create_user("pending@example.org", pending_registration=True)
        User.objects.filter(pk=old_pending.pk).update(date_joined=now - timedelta(days=8))
        active = User.objects.create_user("active@example.org", self.password, is_active=True)
        live_refresh = RefreshToken.for_user(active)
        expired_refresh = RefreshToken.for_user(active)
        OutstandingToken.objects.filter(jti=expired_refresh["jti"]).update(expires_at=now - timedelta(minutes=1))
        VerificationCode.objects.create(user=active, purpose="recover", target=active.email, digest="")
        VerificationCode.objects.filter(user=active).update(issued=now - timedelta(days=2))

        call_command("cleanup_accounts", verbosity=0)
        self.assertFalse(User.objects.filter(pk=old_pending.pk).exists())
        self.assertFalse(OutstandingToken.objects.filter(jti=expired_refresh["jti"]).exists())
        self.assertTrue(OutstandingToken.objects.filter(jti=live_refresh["jti"]).exists())
        self.assertFalse(VerificationCode.objects.filter(user=active).exists())

    def test_openapi_schema_generation_and_docs_visibility(self):
        from drf_spectacular.generators import SchemaGenerator

        schema = SchemaGenerator().get_schema(request=None, public=True)
        paths = schema["paths"]
        self.assertIn("/api/auth/login", paths)
        self.assertIn("/api/auth/refresh", paths)
        self.assertIn("/api/account/preferences", paths)
        self.assertIn("/api/account/deletion/verify", paths)
        self.assertNotIn("delete", paths["/api/account"])
        account_props = schema["components"]["schemas"]["AccountDetail"]["properties"]
        self.assertIn("message", account_props)
        self.assertIn("jwtAuth", schema["components"]["securitySchemes"])
        self.assertNotIn("basicAuth", schema["components"]["securitySchemes"])
