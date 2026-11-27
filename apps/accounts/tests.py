import re
from datetime import timedelta
from pathlib import Path
from smtplib import SMTPException
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from .models import DeletedAccount, User


class AccountTests(TestCase):
    email = "patient@example.org"
    password = "Patient!123"

    def setUp(self):
        cache.clear()
        self.access = ""

    def api(self, path, data=None, method="post"):
        headers = {"Authorization": "Bearer " + self.access} if self.access else {}
        return getattr(self.client, method)("/accounts/" + path, data or {}, content_type="application/json", headers=headers)

    def code(self):
        return re.search(r"[0-9]{6}", mail.outbox[-1].body).group()

    def register(self):
        return self.api("auth/register", {"email": self.email, "password": self.password})

    def login(self):
        response = self.api("auth/login", {"email": self.email, "password": self.password, "time_zone": "Asia/Hebron"})
        if response.status_code == 201:
            self.access = response.json()["access_token"]
        return response

    def activate(self):
        self.register()
        self.assertEqual(self.api("auth/verify-email", {"email": self.email, "password": self.password, "otp": self.code()}).status_code, 200)
        self.assertEqual(self.login().status_code, 201)
        User.objects.get(email=self.email).challenges.update(issued=timezone.now()-timedelta(minutes=2))

    def test_registration_activation_and_preferences(self):
        first = self.register()
        self.assertEqual(first.json(), self.register().json())
        self.assertEqual(User.objects.count(), 1)
        self.assertEqual(self.login().status_code, 401)
        code = self.code()
        self.assertNotIn(code, str(first.json()))
        self.assertEqual(self.api("auth/verify-email", {"email": self.email, "password": self.password, "otp": code}).status_code, 200)
        self.assertEqual(self.api("auth/verify-email", {"email": self.email, "password": self.password, "otp": code}).status_code, 400)
        self.login()
        headers = {"Authorization": "Bearer " + self.access}
        self.assertEqual(self.client.get("/accounts/account", headers=headers).json()["time_zone"], "Asia/Hebron")
        self.assertEqual(self.client.patch("/accounts/account", {"time_zone": "UTC"}, content_type="application/json", headers=headers).status_code, 200)
        self.assertEqual(User.objects.get().time_zone, "UTC")

    def test_activation_replaces_legacy_pending_password(self):
        self.register()
        user = User.objects.get()
        self.assertTrue(user.check_password(self.password))
        user.set_password("Legacy!123")
        user.save(update_fields=["password"])
        data = {"email": self.email, "otp": self.code()}
        self.assertEqual(self.api("auth/verify-email", data).status_code, 400)
        data["password"] = self.password
        self.assertEqual(self.api("auth/verify-email", data).status_code, 200)
        user.refresh_from_db()
        self.assertFalse(user.check_password("Legacy!123"))
        self.assertTrue(user.check_password(self.password))

    def test_failed_resend_preserves_code_and_allows_retry(self):
        self.register()
        user = User.objects.get()
        user.challenges.update(issued=timezone.now()-timedelta(minutes=2))
        original = user.challenges.get()
        with patch("apps.accounts.models.send_mail", side_effect=SMTPException("private detail")):
            with self.assertLogs("apps.accounts.models", level="WARNING") as logs:
                self.api("auth/resend-code", {"email": self.email})
        self.assertNotIn("private detail", str(logs.output))
        original.refresh_from_db()
        self.assertTrue(original.digest)
        self.api("auth/resend-code", {"email": self.email})
        self.assertEqual(len(mail.outbox), 1)
        user.challenges.update(issued=timezone.now()-timedelta(minutes=2))
        self.api("auth/resend-code", {"email": self.email})
        self.assertEqual(len(mail.outbox), 2)
        original.refresh_from_db()
        self.assertEqual(original.digest, "")

    def test_pending_cleanup_and_validation(self):
        self.assertEqual(self.api("auth/register", {"password": self.password}).status_code, 400)
        self.assertFalse(User.objects.exists())
        self.register()
        User.objects.update(date_joined=timezone.now()-timedelta(days=7))
        self.assertEqual(self.api("auth/verify-email", {"email": self.email, "password": self.password, "otp": self.code()}).status_code, 400)
        call_command("purge_pending_accounts", verbosity=0)
        self.assertFalse(User.objects.exists())

    def test_rest_registration_and_session(self):
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(client.get("/accounts/auth/csrf").status_code, 204)
        headers = {"X-CSRFToken": client.cookies["csrftoken"].value}
        credentials = {"email": self.email, "password": self.password}
        opts = {"content_type": "application/json", "headers": headers}
        self.assertEqual(client.post("/accounts/auth/register", credentials, **opts).status_code, 202)
        self.assertEqual(client.post("/accounts/auth/verify-email", {"email": self.email, "otp": self.code()}, **opts).status_code, 200)
        login = client.post("/accounts/auth/login", credentials, **opts)
        self.assertEqual(login.status_code, 201)
        headers["Authorization"] = "Bearer " + login.json()["access_token"]
        self.assertEqual(client.patch("/accounts/account", {"time_zone": "UTC"}, **opts).status_code, 200)
        self.assertEqual(client.get("/accounts/account", headers=headers).json()["time_zone"], "UTC")
        self.assertEqual(client.post("/accounts/account", {}, **opts).status_code, 405)
        self.assertEqual(client.delete(login["Location"], {}, **opts).status_code, 200)
        self.assertEqual(client.get("/accounts/account", headers=headers).status_code, 401)

    def test_lockout_boundary(self):
        self.activate()
        for _ in range(5):
            self.api("auth/login", {"email": self.email, "password": "bad"})
        self.assertEqual(self.login().status_code, 401)
        User.objects.update(locked_until=timezone.now())
        self.assertEqual(self.login().status_code, 201)
        self.assertEqual(User.objects.get().failed_logins, 0)

    def test_recovery_is_generic_and_reset_revokes_sessions(self):
        self.activate()
        r = self.api("auth/forgot-password", {"email": self.email})
        unknown = self.api("auth/forgot-password", {"email": "absent@example.org"})
        self.assertEqual(r.content, unknown.content)
        code = self.code()
        grant = self.api("auth/verify-reset-code", {"email": self.email, "otp": code}).json()["reset_token"]
        data = {"email": self.email, "reset_token": grant, "new_password": "bad"}
        self.assertEqual(self.api("auth/reset-password", data).status_code, 400)
        data["new_password"] = "Other!456"
        self.assertEqual(self.api("auth/reset-password", data).status_code, 200)
        self.assertEqual(self.api("auth/reset-password", data).status_code, 400)
        self.assertEqual(self.api("auth/refresh").status_code, 401)
        self.assertEqual(self.login().status_code, 401)

    def test_otp_limits_and_expiry(self):
        self.register()
        user = User.objects.get()
        first = self.code()
        self.api("auth/resend-code", {"email": self.email})
        self.assertEqual(len(mail.outbox), 1)
        for _ in range(5):
            self.api("auth/verify-email", {"email": self.email, "password": self.password, "otp": "wrong"})
        self.assertEqual(self.api("auth/verify-email", {"email": self.email, "password": self.password, "otp": first}).status_code, 400)
        for _ in range(5):
            user.challenges.update(issued=timezone.now()-timedelta(minutes=2))
            self.api("auth/resend-code", {"email": self.email})
        self.assertEqual(len(mail.outbox), 5)
        user.challenges.update(issued=timezone.now()-timedelta(minutes=10))
        self.assertEqual(self.api("auth/verify-email", {"email": self.email, "password": self.password, "otp": self.code()}).status_code, 400)

    def test_rotation_reuse_and_inactivity(self):
        self.activate()
        cookie = self.client.cookies["sc_refresh"]
        self.assertEqual(cookie["path"], reverse("api-auth-refresh"))
        self.assertTrue(cookie["httponly"])
        self.assertTrue(cookie["secure"])
        original = cookie.value
        self.assertEqual(RefreshToken(original)["sid"], AccessToken(self.access)["sid"])
        self.assertEqual(self.api("auth/refresh").status_code, 200)
        self.client.cookies["sc_refresh"] = original
        self.assertEqual(self.api("auth/refresh").status_code, 401)
        self.assertEqual(self.api("auth/logout", method="delete").status_code, 401)
        self.login()
        User.objects.get().token_sessions.update(last_activity=timezone.now()-timedelta(minutes=15))
        self.assertEqual(self.api("auth/refresh").status_code, 401)
        self.assertEqual(self.api("auth/logout", method="delete").status_code, 401)

    def test_background_requests_do_not_extend_idle_session(self):
        self.activate()
        session = User.objects.get().token_sessions.get()
        start = session.last_activity
        headers = {"Authorization": "Bearer " + self.access, "X-Background-Request": "1"}
        with patch("apps.accounts.models.timezone.now", return_value=start + timedelta(minutes=4)):
            self.assertEqual(self.client.get("/accounts/account", headers=headers).status_code, 200)
        for minutes in (5, 10, 14):
            with patch("apps.accounts.models.timezone.now", return_value=start + timedelta(minutes=minutes)):
                self.assertEqual(self.api("auth/refresh").status_code, 200)
        session.refresh_from_db()
        self.assertEqual(session.last_activity, start)
        with patch("apps.accounts.models.timezone.now", return_value=start + timedelta(minutes=15)):
            self.assertEqual(self.api("auth/refresh").status_code, 401)

    def test_interactive_request_updates_last_activity(self):
        self.activate()
        session = User.objects.get().token_sessions.get()
        interaction = session.last_activity + timedelta(minutes=3)
        with patch("apps.accounts.models.timezone.now", return_value=interaction):
            self.assertEqual(self.api("account", method="get").status_code, 200)
        session.refresh_from_db()
        self.assertEqual(session.last_activity, interaction)

    def test_detected_and_explicit_time_zones(self):
        credentials = {"email": self.email, "password": self.password}
        self.assertEqual(self.api("auth/register", {**credentials, "time_zone": "Unknown/Zone"}).status_code, 202)
        user = User.objects.get()
        self.assertEqual(user.time_zone, "")
        self.assertEqual(self.api("auth/verify-email", {"email": self.email, "otp": self.code()}).status_code, 200)
        self.login()
        self.assertEqual(self.api("auth/login", {**credentials, "time_zone": None}).status_code, 201)
        response = self.api("account", {"time_zone": "Unknown/Zone"}, method="patch")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["field"], "time_zone")
        user.refresh_from_db()
        self.assertEqual(user.time_zone, "Asia/Hebron")

    def test_email_and_password_changes_and_logout(self):
        self.activate()
        new_email = "new@example.org"
        self.api("account/change-email", {"new_email": new_email})
        self.assertEqual(User.objects.get().email, self.email)
        self.assertEqual(self.api("account/confirm-email", {"new_email": "typo@example.org", "otp": self.code()}).status_code, 400)
        self.assertEqual(self.api("account/confirm-email", {"new_email": new_email, "otp": self.code()}).status_code, 200)
        self.assertEqual(self.api("auth/refresh").status_code, 401)
        self.email = new_email
        self.login()
        self.assertEqual(self.api("account/change-password", {"current_password": self.password, "new_password": "Changed!123"}, method="put").status_code, 200)
        self.assertEqual(self.api("auth/logout", method="delete").status_code, 401)
        self.password = "Changed!123"
        self.login()
        self.assertEqual(self.api("auth/logout", method="delete").status_code, 200)
        self.assertEqual(self.api("auth/refresh").status_code, 401)

    def test_deletion_preserves_other_accounts(self):
        self.activate()
        other = User.objects.create_user("other@example.org")
        self.assertEqual(self.api("account/request-deletion-code").status_code, 400)
        self.assertEqual(self.api("account/request-deletion-code", {"confirm": True}).status_code, 202)
        self.assertEqual(self.api("account", {"otp": "wrong"}, method="delete").status_code, 400)
        self.assertEqual(self.api("account", {"otp": self.code()}, method="delete").status_code, 200)
        self.assertEqual(User.objects.get(), other)
        self.assertEqual(DeletedAccount.objects.count(), 1)
        self.assertEqual(self.api("auth/refresh").status_code, 401)
        self.register()
        self.assertFalse(User.objects.get(email=self.email).is_active)

    def test_public_post_requires_csrf(self):
        response = Client(enforce_csrf_checks=True).post("/accounts/auth/login", {})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["code"], "forbidden")
        self.assertEqual(self.client.get("/api/unknown").json()["code"], "not_found")

    def test_drf_rejects_missing_and_invalid_bearer_credentials(self):
        for headers in ({}, {"Authorization": "Bearer invalid"}):
            response = self.client.get("/accounts/account", headers=headers)
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.json()["code"], "unauthorized")
            self.assertEqual(response["WWW-Authenticate"], "Bearer")

    def test_invalid_json_and_public_rate_limit(self):
        for body in ("{", "[]", '{"email": [1]}'):
            response = self.client.post("/accounts/auth/resend-code", body, content_type="application/json")
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.json()["code"], "invalid_request")
        with patch("apps.accounts.views.timezone.now", return_value=timezone.now()):
            for _ in range(60):
                self.assertEqual(self.api("auth/resend-code").status_code, 202)
            response = self.api("auth/resend-code")
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.json()["code"], "rate_limited")

    def test_otp_cooldown_across_purposes(self):
        self.activate()
        self.api("auth/forgot-password", {"email": self.email})
        response = self.api("account/request-deletion-code", {"confirm": True})
        self.assertEqual(response.status_code, 429)
        self.assertEqual(len(mail.outbox), 2)

    def test_registration_requires_compliant_password(self):
        data = {"email": self.email}
        for password in (None, "too-short"):
            if password:
                data["password"] = password
            self.assertEqual(self.api("auth/register", data).status_code, 400)
        self.assertFalse(User.objects.exists())

    def test_restore_suppression_is_repeatable_and_preserves_other_users(self):
        owner = User.objects.create_user(self.email)
        other = User.objects.create_user("other@example.org")
        DeletedAccount.objects.create(owner_id=owner.pk, owner_joined=owner.date_joined)
        with TemporaryDirectory() as directory:
            ledger = Path(directory) / "deletions.json"
            call_command("dumpdata", "accounts.deletedaccount", output=str(ledger))
            DeletedAccount.objects.all().delete()  # Simulate an older isolated backup.
            for _ in range(2):
                call_command("apply_account_deletions", ledger)
        self.assertEqual(User.objects.get(), other)
        self.assertEqual(DeletedAccount.objects.get().owner_id, owner.pk)
