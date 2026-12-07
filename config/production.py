"""HTTPS deployment settings. Set DJANGO_SETTINGS_MODULE=config.production."""
from django.core.exceptions import ImproperlyConfigured

from .settings import *

DEBUG = False

if not os.getenv("DJANGO_ALLOWED_HOSTS") or not ALLOWED_HOSTS or "*" in ALLOWED_HOSTS:
    raise ImproperlyConfigured("Configure DJANGO_ALLOWED_HOSTS with the deployment hostnames.")
if len(ACCOUNT_SIGNING_KEY) < 32:
    raise ImproperlyConfigured("ACCOUNT_SIGNING_KEY must be at least 32 characters in production.")

SECURE_SSL_REDIRECT = True
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"

# Stateless Bearer-JWT API only (no SessionAuthentication or auth cookies).
SILENCED_SYSTEM_CHECKS = ["security.W003"]
