"""HTTPS deployment settings. Set DJANGO_SETTINGS_MODULE=config.production."""
from django.core.exceptions import ImproperlyConfigured

from .settings import *

DEBUG = False
if not os.getenv("DJANGO_ALLOWED_HOSTS") or not ALLOWED_HOSTS or "*" in ALLOWED_HOSTS:
    raise ImproperlyConfigured("Configure DJANGO_ALLOWED_HOSTS with the deployment hostnames.")

SECURE_SSL_REDIRECT = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_HSTS_SECONDS = 3600
