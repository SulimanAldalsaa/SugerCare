import os
import subprocess
import sys
from pathlib import Path

from django.conf import settings
from django.http import HttpResponse
from django.middleware.security import SecurityMiddleware
from django.test import RequestFactory, SimpleTestCase, override_settings

from accounts.throttling import HashedAnonRateThrottle
from config.wsgi import application


class ProductionAndProxyTests(SimpleTestCase):
    """Verify production hardening checks, TLS proxy headers, and WSGI entry point."""

    def test_wsgi_application_is_callable(self):
        self.assertTrue(callable(application))

    @override_settings(
        ALLOWED_HOSTS=[".trycloudflare.com", "localhost", "127.0.0.1"],
        SECURE_SSL_REDIRECT=True,
        SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"),
        REST_FRAMEWORK={**settings.REST_FRAMEWORK, "NUM_PROXIES": 1},
    )
    def test_cloudflare_proxy_ssl_and_client_ip_resolution(self):
        factory = RequestFactory()
        middleware = SecurityMiddleware(lambda req: HttpResponse("ok"))

        plain_req = factory.get("/api/profile", HTTP_HOST="demo.trycloudflare.com")
        self.assertFalse(plain_req.is_secure())
        plain_resp = middleware(plain_req)
        self.assertEqual(plain_resp.status_code, 301)
        self.assertTrue(plain_resp["Location"].startswith("https://demo.trycloudflare.com/"))

        proxied_req = factory.get(
            "/api/profile",
            HTTP_HOST="demo.trycloudflare.com",
            HTTP_X_FORWARDED_PROTO="https",
            HTTP_X_FORWARDED_FOR="1.2.3.4, 198.51.100.77",
        )
        self.assertEqual(proxied_req.get_host(), "demo.trycloudflare.com")
        self.assertTrue(proxied_req.is_secure())
        self.assertEqual(middleware(proxied_req).status_code, 200)
        self.assertEqual(HashedAnonRateThrottle().get_ident(proxied_req), "198.51.100.77")

    def test_production_settings_rejects_wildcard_hosts_and_short_signing_key(self):
        base_env = {
            **os.environ,
            "DJANGO_SETTINGS_MODULE": "config.production",
            "ACCOUNT_SIGNING_KEY": "A9z_kL2_mQ7xR4_pV8nT1_wY6bC3_eF5gH0_jK9dM2qN8sP4vX7Z",
            "DJANGO_ALLOWED_HOSTS": "api.example.com",
            "DB_NAME": "sugarcare",
            "DB_USER": "sugarcare",
            "DB_PASSWORD": "strong-password",
            "DB_HOST": "127.0.0.1",
            "DB_PORT": "5432",
            "REDIS_URL": "redis://127.0.0.1:6379/1",
        }
        cwd = str(Path(settings.BASE_DIR))

        ok_proc = subprocess.run(
            [sys.executable, "manage.py", "check", "--deploy", "--fail-level", "WARNING"],
            cwd=cwd,
            env=base_env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(ok_proc.returncode, 0, msg=ok_proc.stderr + ok_proc.stdout)

        bad_host_env = {**base_env, "DJANGO_ALLOWED_HOSTS": "*"}
        bad_host_proc = subprocess.run(
            [sys.executable, "manage.py", "check"],
            cwd=cwd,
            env=bad_host_env,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(bad_host_proc.returncode, 0)

        short_key_env = {**base_env, "ACCOUNT_SIGNING_KEY": "too-short-key"}
        short_key_proc = subprocess.run(
            [sys.executable, "manage.py", "check"],
            cwd=cwd,
            env=short_key_env,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(short_key_proc.returncode, 0)
