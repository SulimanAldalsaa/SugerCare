import os
from datetime import timedelta
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

ACCOUNT_SIGNING_KEY = os.environ["ACCOUNT_SIGNING_KEY"]
SECRET_KEY = ACCOUNT_SIGNING_KEY

DEBUG = os.getenv("DJANGO_DEBUG", "false").lower() == "true"

ALLOWED_HOSTS = [host.strip() for host in os.getenv("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,[::1]").split(",") if host.strip()]
CORS_ALLOWED_ORIGINS = [origin.strip() for origin in os.getenv("CORS_ALLOWED_ORIGINS", "").split(",") if origin.strip()]

_proxy_ssl_header = os.getenv("DJANGO_SECURE_PROXY_SSL_HEADER", "").strip()
if _proxy_ssl_header:
    _parts = [part.strip() for part in _proxy_ssl_header.split(",")]
    if len(_parts) != 2 or not all(_parts):
        raise ImproperlyConfigured("DJANGO_SECURE_PROXY_SSL_HEADER must be formatted as 'HEADER_NAME,value'.")
    SECURE_PROXY_SSL_HEADER = (_parts[0], _parts[1])

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "rest_framework",
    "rest_framework_simplejwt",
    "rest_framework_simplejwt.token_blacklist",
    "drf_spectacular",
    "accounts",
    "profile",
    "glucose",
    "dashboard",
    "analytics",
    "exports",
]

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ),
    "DEFAULT_PERMISSION_CLASSES": (
        "rest_framework.permissions.IsAuthenticated",
    ),
    "DEFAULT_THROTTLE_CLASSES": (
        "accounts.throttling.HashedAnonRateThrottle",
        "accounts.throttling.PatientUserRateThrottle",
        "accounts.throttling.HashedScopedRateThrottle",
    ),
    "DEFAULT_THROTTLE_RATES": {
        "anon": "60/min",
        "user": "120/min",
        "login": "10/min",
        "register": "10/min",
        "resend": "5/min",
        "verify": "10/min",
        "recover": "5/min",
        "password_reset": "10/min",
        "refresh": "30/min",
        "logout": "20/min",
        "email_change": "5/min",
        "password_change": "5/min",
        "account_delete": "5/min",
    },
    "DEFAULT_RENDERER_CLASSES": (
        "rest_framework.renderers.JSONRenderer",
    ),
    "DEFAULT_PARSER_CLASSES": (
        "rest_framework.parsers.JSONParser",
    ),
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "EXCEPTION_HANDLER": "accounts.views.api_exception_handler",
    "NUM_PROXIES": int(os.getenv("TRUSTED_PROXY_COUNT", "0")),
}

SPECTACULAR_SETTINGS = {
    "TITLE": "SugarCare API",
    "DESCRIPTION": "Personal diabetes self-monitoring REST API for SugarCare (accounts, health profile, blood glucose tracking, dashboard, descriptive analytics, and protected CSV exports).",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "SCHEMA_PATH_PREFIX": r"/api/",
    "TAGS": [
        {"name": "auth", "description": "Registration, OTP verification, JWT authentication, and password recovery."},
        {"name": "account", "description": "Authenticated patient account details, preferences, email/password changes, and deletion."},
        {"name": "profile", "description": "Owner-isolated patient health profile management."},
        {"name": "glucose", "description": "Blood glucose measurements, history filtering, and preferred display-unit settings."},
        {"name": "dashboard", "description": "Dashboard summary with recent readings, mean, and trend."},
        {"name": "analytics", "description": "Descriptive line-chart series, period average, and context comparisons."},
        {"name": "exports", "description": "Time-limited protected CSV export generation and download."},
    ],
    "ENUM_NAME_OVERRIDES": {
        "GlucoseUnitEnum": "glucose.models.GlucoseUnit.choices",
    },
    "SWAGGER_UI_SETTINGS": {
        "deepLinking": True,
        "persistAuthorization": True,
        "displayRequestDuration": True,
        "filter": True,
        "docExpansion": "list",
    },
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=5),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "CHECK_REVOKE_TOKEN": True,
    "USER_AUTHENTICATION_RULE": "accounts.models.is_patient_active",
    "USER_ID_CLAIM": "sub",
}

TEMPLATES = [{"BACKEND": "django.template.backends.django.DjangoTemplates", "APP_DIRS": True}]

MIDDLEWARE = [
    "accounts.middleware.cors_middleware",
    "accounts.middleware.json_api_errors",
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ["DB_NAME"],
        "USER": os.environ["DB_USER"],
        "PASSWORD": os.environ["DB_PASSWORD"],
        "HOST": os.environ["DB_HOST"],
        "PORT": os.environ["DB_PORT"],
        "CONN_MAX_AGE": 60,
        "CONN_HEALTH_CHECKS": True,
    }
}
_db_sslmode = os.getenv("DB_SSLMODE", "").strip()
if _db_sslmode:
    DATABASES["default"]["OPTIONS"] = {"sslmode": _db_sslmode}

REDIS_URL = os.environ["REDIS_URL"].strip()
if not REDIS_URL:
    raise ImproperlyConfigured("REDIS_URL must be configured.")
CACHES = {"default": {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": REDIS_URL}}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
    {"NAME": "accounts.models.AccountPasswordValidator"},
]

LANGUAGE_CODE = "ar"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AUTH_USER_MODEL = "accounts.User"

EMAIL_HOST = os.getenv("EMAIL_HOST", "localhost")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "25"))
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = os.getenv("EMAIL_USE_TLS", "false").lower() == "true"
EMAIL_USE_SSL = os.getenv("EMAIL_USE_SSL", "false").lower() == "true"
if EMAIL_USE_TLS and EMAIL_USE_SSL:
    raise ImproperlyConfigured("EMAIL_USE_TLS and EMAIL_USE_SSL are mutually exclusive.")
EMAIL_TIMEOUT = 5
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", "sugarcare@localhost")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"standard": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "standard"}},
    "loggers": {
        "django": {"handlers": ["console"], "level": "WARNING"},
        "accounts": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "profile": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "glucose": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "dashboard": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "analytics": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "exports": {"handlers": ["console"], "level": "INFO", "propagate": False},
    },
}

EXPORT_TEMP_DIR = os.getenv("EXPORT_TEMP_DIR", "").strip()
