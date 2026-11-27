"""Django configuration for the inventory application."""
import os
from pathlib import Path
import json


def parse_bool(value):
    """Parse environment flags using the former strtobool values."""
    value = value.lower()
    if value in ("y", "yes", "t", "true", "on", "1"):
        return True
    if value in ("n", "no", "f", "false", "off", "0"):
        return False
    raise ValueError(f"invalid truth value {value!r}")


def cron_schedule(line):
    """A Celery beat schedule from a cron line: minute hour day-of-month month day-of-week."""
    from celery.schedules import crontab
    minute, hour, day_of_month, month_of_year, day_of_week = line.split()
    return crontab(minute=minute, hour=hour, day_of_month=day_of_month, month_of_year=month_of_year,
                   day_of_week=day_of_week)


def with_scheme(url):
    """Address settings may be given as a bare domain ("inventar.zam.haus"); HTTPS is meant then."""
    url = url.strip()
    return url if not url or "://" in url else f"https://{url}"


# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/4.0/howto/static-files/
STATIC_ROOT = os.path.join(BASE_DIR, "data", "static")
STATIC_URL = "static/"
# Media files (e.g., uploads by users)
MEDIA_ROOT = os.path.join(BASE_DIR, "data", "media")
MEDIA_URL = "media/"
# Development: an installation (e.g. https://inventar.zam.haus) whose photos, public documents and thumbnails are
# loaded when missing here, with DEBUG on (inventory/remote_media.py, docs/data-export.md). Empty: off.
MEDIA_REMOTE_URL = with_scheme(os.getenv("MEDIA_REMOTE_URL", ""))
# Text detection model for OCR on photos (inventory/text_recognition.py); part of the Docker image. Without it,
# Tesseract reads whole photos, with more garbage.
OCR_TEXT_DETECTION_MODEL = os.getenv("OCR_TEXT_DETECTION_MODEL", "/opt/ocr/text_detection_ppocrv3.onnx")
STORAGES = {
    # Part of every thumbnail's file name: changing it renames all thumbnails (inventory/remote_media.py).
    "default": {"BACKEND": "inventory.remote_media.MediaStorage"},
    # Static URLs carry ?v=<content hash>, so browsers load changed files at once (inventory/static_versions.py).
    "staticfiles": {"BACKEND": "inventory.static_versions.VersionedStaticFilesStorage"},
}


# Quick-start development settings - unsuitable for production
# See https://docs.djangoproject.com/en/4.0/howto/deployment/checklist/

# For production, overwrite in local_settings.py
# generate using this code:
# import random, string
# "".join(random.choices([c for c in string.printable if c not in "\t\n\r\x0b\x0c], k=64))
SECRET_KEY = os.getenv("SECRET_KEY", None)

# For deployment, set to False in local_settings.py
DEBUG = parse_bool(os.getenv("DEBUG", "false"))
ADMINS = json.loads(os.getenv("ADMINS", "[]"))
# The SMTP server the error mails to ADMINS and the logbook notifications go through, and their senders.
EMAIL_HOST = os.getenv("EMAIL_HOST", "localhost")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "25"))
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = parse_bool(os.getenv("EMAIL_USE_TLS", "false"))
SERVER_EMAIL = os.getenv("SERVER_EMAIL", "root@localhost")
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", SERVER_EMAIL)
# Seconds a page waits for the SMTP server (problem reports are sent while the user waits).
EMAIL_TIMEOUT = int(os.getenv("EMAIL_TIMEOUT", "10"))
# Where reports from "Report a problem" go (inventory/problem_reports.py): comma-separated addresses, by default
# the ADMINS. Without any address the menu entry is not shown.
PROBLEM_REPORT_EMAILS = [address.strip() for address in os.getenv("PROBLEM_REPORT_EMAILS", "").split(",")
                         if address.strip()]
# Reports per address (IP) and window in seconds, against floods from outside; counted per worker process.
PROBLEM_REPORT_LIMIT = int(os.getenv("PROBLEM_REPORT_LIMIT", "5"))
PROBLEM_REPORT_WINDOW = int(os.getenv("PROBLEM_REPORT_WINDOW", "3600"))


def app_version():
    """The running version for problem reports: APP_VERSION, the file VERSION (ops/update.sh writes it before building
    the image, which has no .git), else git."""
    if os.getenv("APP_VERSION"):
        return os.getenv("APP_VERSION")
    if (BASE_DIR / "VERSION").exists():
        return (BASE_DIR / "VERSION").read_text().strip()
    if not (BASE_DIR / ".git").exists():
        return ""
    import subprocess
    try:
        return subprocess.run(["git", "-C", str(BASE_DIR), "describe", "--always", "--dirty"], capture_output=True,
                              text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


APP_VERSION = app_version()

# The inventory's main address (also in printed location labels); a bare domain means HTTPS. Every other domain
# name redirects here, keeping path and query (imzam/canonical_host.py); label ID
# resolver hosts redirect to LABEL_ID_RESOLVER_URL instead. Never redirected: IP
# addresses, localhost and *.localhost. CANONICAL_HOST_REDIRECT=false turns it off.
# DEFAULT_DOMAIN is the former name of the variable.
DEFAULT_URL = with_scheme(os.getenv("DEFAULT_URL") or os.getenv("DEFAULT_DOMAIN") or "https://inventar.zam.haus")
CANONICAL_HOST_REDIRECT = parse_bool(os.getenv("CANONICAL_HOST_REDIRECT", "true"))
# Earlier addresses of the inventory, found on old location labels: they redirect like
# every other domain, and scans of their URLs are still recognised.
DOMAIN_ALIASES = [
    with_scheme(url) for url in os.getenv("DOMAIN_ALIASES", "https://inv.zam.haus").split(",") if url.strip()
]

# label IDs: hosts that serve only the QR resolver (they behave like DEFAULT_URL/id/).
# Each must also be in ALLOWED_HOSTS. i.localhost / id.localhost help local testing.
LABEL_ID_RESOLVER_HOSTS = [
    host.strip()
    for host in os.getenv("LABEL_ID_RESOLVER_HOSTS", "i.zam.haus,id.zam.haus,i.localhost,id.localhost").split(",")
    if host.strip()
]
# Where resolver hosts redirect to; defaults to DEFAULT_URL.
LABEL_ID_INVENTORY_BASE = with_scheme(os.getenv("LABEL_ID_INVENTORY_BASE", "")) or None
# The main resolver address: the other resolver hosts redirect there, except label scans,
# which go straight on to the inventory (see imzam/canonical_host.py).
LABEL_ID_RESOLVER_URL = with_scheme(os.getenv("LABEL_ID_RESOLVER_URL", "https://id.zam.haus/"))
# Base URL in the QR codes of label IDs (uppercased for the QR alphanumeric mode). Only
# https://i.zam.haus/ fits QR version 1; longer bases (local testing) make the codes larger.
LABEL_ID_BASE_URL = with_scheme(os.getenv("LABEL_ID_BASE_URL", "https://i.zam.haus/"))
# The name users see for label IDs (UI, labels); code and database say "label ID".
LABEL_ID_NAME = os.getenv("LABEL_ID_NAME", "ZAMid")
# How many label scans and web form entries are kept per label ID (see inventory/label_ids/access.py).
LABEL_ID_ACCESS_KEEP = int(os.getenv("LABEL_ID_ACCESS_KEEP", "5"))

SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

# https://docs.djangoproject.com/en/4.0/ref/settings/#std:setting-ALLOWED_HOSTS
allowed_hosts = os.getenv("ALLOWED_HOSTS", ".localhost,127.0.0.1,[::1]")
ALLOWED_HOSTS = list(map(str.strip, allowed_hosts.split(",")))

# Application definition

INSTALLED_APPS = [
    "inventory.apps.InventoryConfig",
    "dal",#django-autocomplete-light
    "dal_select2",
    "django.contrib.admin",
    "django.contrib.auth",
    "mozilla_django_oidc",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "crispy_forms",
    "crispy_bootstrap5",
    "django_bootstrap5",
    "extra_views",
    "computedfields",
    "accounts",
    "label_printing.apps.LabelPrintingConfig",
    "sorl.thumbnail",
    # Results of test devices into the logbooks (docs/test-equipment.md); the inventory never imports it.
    "test_equipment.apps.TestEquipmentConfig",
]

# Bootstrap is vendored (see its README there) instead of loaded from a CDN, so pages
# work without third parties; update the hashes together with the files.
BOOTSTRAP5 = {
    "css_url": {
        "url": "/static/inventory/vendor/bootstrap/bootstrap.min.css",
        "integrity": "sha384-sRIl4kxILFvY47J16cr9ZwB07vP4J8+LH7qKQnuqkuIAvNWLzeN8tE5YBujZqJLB",
    },
    "javascript_url": {
        "url": "/static/inventory/vendor/bootstrap/bootstrap.bundle.min.js",
        "integrity": "sha384-FKyoEForCGlyvwx9Hj09JcYn3nv7wiPVlz7YYwJrWVcXK/BmnVDxM+D2scQbITxI",
    },
}

CRISPY_ALLOWED_TEMPLATE_PACKS = "bootstrap5"
CRISPY_TEMPLATE_PACK = "bootstrap5"

# Add these settings after INSTALLED_APPS

SELECT2_CACHE_BACKEND = "default"
SELECT2_JS = ''
SELECT2_CSS = ''
SELECT2_I18N_AVAILABLE_LANGUAGES = ['de', 'en']
COMPUTEDFIELDS_ALLOW_RECURSION = True

MIDDLEWARE = [
    # /healthz for healthchecks; first, before host validation and redirects.
    "imzam.health.HealthCheckMiddleware",
    "django.middleware.security.SecurityMiddleware",
    # Redirects other domains to DEFAULT_URL / LABEL_ID_RESOLVER_URL; before routing by host.
    "imzam.canonical_host.CanonicalHostMiddleware",
    # Routes i.zam.haus / id.zam.haus to the label ID resolver; before CommonMiddleware.
    "inventory.label_ids.middleware.ResolverHostMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "inventory.actor.CurrentActorMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    # Renews the SSO login on page navigations (mozilla_django_oidc's SessionRefresh).
    'accounts.auth.NavigationSessionRefresh',
    'imzam.local_network.LocalNetworkMiddleware',
]

ROOT_URLCONF = "imzam.urls"
# The page of a failed form check (CSRF): the error pages are in inventory/errors.py.
CSRF_FAILURE_VIEW = "inventory.errors.csrf_failure"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / 'templates'],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "django.template.context_processors.static",
                "django.template.context_processors.media",
                "inventory.favicon.favicon_context",
                "accounts.context_processors.local_network",
                "accounts.context_processors.login",
                "inventory.label_ids.naming.context",
                "inventory.link_scanner.scan_hosts",
                "inventory.problem_reports.context",
            ],
        },
    },
]

WSGI_APPLICATION = "imzam.wsgi.application"

# Database
# https://docs.djangoproject.com/en/4.0/ref/settings/#databases

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.getenv("POSTGRES_DB", "django"),
        "USER": os.getenv("POSTGRES_USER", "django"),
        "PASSWORD": os.getenv("POSTGRES_PASSWORD", "password"),
        "HOST": os.getenv("POSTGRES_HOST", "db"),
        "PORT": os.getenv("POSTGRES_PORT", "5432"),
    }
}


# ================================================================
# OpenID and Athentication Configuration
# ================================================================

AUTH_USER_MODEL = "accounts.User"

# Password validation
# https://docs.djangoproject.com/en/4.0/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

AUTHENTICATION_BACKENDS = (
    'django.contrib.auth.backends.ModelBackend',
    'accounts.auth.CustomOidcAuthenticationBackend',
)

# Log in through OIDC (SSO)? Unset: yes if OIDC_RP_CLIENT_SECRET is configured, otherwise
# Django's own login (local development, or running without an SSO system).
OIDC_ENABLED = parse_bool(os.environ["OIDC_ENABLED"]) if os.getenv("OIDC_ENABLED") else None

OIDC_RP_CLIENT_ID = os.getenv('OIDC_RP_CLIENT_ID', 'inv.zam.haus')
OIDC_RP_CLIENT_SECRET = os.getenv('OIDC_RP_CLIENT_SECRET')
OIDC_OP_AUTHORIZATION_ENDPOINT = os.getenv(
    'OIDC_OP_AUTHORIZATION_ENDPOINT',
    'https://sso.zam.haus/realms/ZAM/protocol/openid-connect/auth')
OIDC_OP_TOKEN_ENDPOINT = os.getenv(
    'OIDC_OP_TOKEN_ENDPOINT',
    'https://sso.zam.haus/realms/ZAM/protocol/openid-connect/token')
OIDC_OP_USER_ENDPOINT = os.getenv(
    'OIDC_OP_USER_ENDPOINT',
    'https://sso.zam.haus/realms/ZAM/protocol/openid-connect/userinfo')
OIDC_OP_LOGOUT_URL = os.getenv(
    'OIDC_OP_LOGOUT_URL',
    'https://sso.zam.haus/realms/ZAM/protocol/openid-connect/logout?redirect_uri={}')
if OIDC_OP_LOGOUT_URL:
    OIDC_OP_LOGOUT_URL_METHOD = 'accounts.auth.provider_logout'
OIDC_RP_SIGN_ALGO = 'RS256'
OIDC_OP_JWKS_ENDPOINT = os.getenv(
    'OIDC_OP_JWKS_ENDPOINT',
    'https://sso.zam.haus/realms/ZAM/protocol/openid-connect/certs')
LOGIN_REDIRECT_URL = '/'
ALLOW_LOGOUT_GET_METHOD = True
LOGOUT_REDIRECT_URL = '/'
OIDC_CLAIM_REFERENCE_KEY = os.getenv("OIDC_CLAIM_REFERENCE_KEY", 'ldap_id')
OIDC_CLAIM_USERNAME_KEY = os.getenv("OIDC_CLAIM_USERNAME_KEY", 'preferred_username')
LOGIN_URL = '/oidc/authenticate'
OIDC_CALLBACK_CLASS = 'accounts.auth.TolerantCallbackView'

OIDC_ADMIN_GROUPS = list(map(
    str.strip,
    os.getenv("OIDC_ADMIN_GROUPS", 'Admin, InventoryAdmin').split(',')))

OIDC_STAFF_GROUPS = list(map(
    str.strip,
    os.getenv("OIDC_ADMIN_GROUPS", 'Admin, InventoryAdmin').split(',')))

# Internationalization
# https://docs.djangoproject.com/en/4.0/topics/i18n/

LANGUAGE_CODE = "de-DE"
TIME_ZONE = "Europe/Berlin"
USE_I18N = True
USE_TZ = True


LANGUAGES = [
    ("en", "English"),
    ("de", "German"),
]

# Default primary key field type
# https://docs.djangoproject.com/en/4.0/ref/settings/#default-auto-field

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ================================================================
# Label printing (docs/label-printing.md)
# ================================================================

# Celery broker (e.g. redis://redis:6379/0). Without one, print jobs for network printers run
# right away in the request (development); see below.
CELERY_BROKER_URL = os.getenv("CELERY_BROKER_URL", "")
CELERY_TASK_DEFAULT_QUEUE = "default"
CELERY_TASK_ROUTES = {"label_printing.tasks.*": {"queue": "label_printing"},
                      "inventory.tasks.*": {"queue": "ocr"}}  # text recognition on new photos
CELERY_WORKER_HIJACK_ROOT_LOGGER = False
# Celery beat (the worker's --beat): every this many seconds, network printers due for a status check are asked
# (Printer.status_interval). A tick the worker could not take in time (printing, stopped) is dropped, not piled up.
PRINT_STATUS_TICK = int(os.getenv("PRINT_STATUS_TICK", "15"))
CELERY_BEAT_SCHEDULE = {
    "label-printing-printer-status": {"task": "label_printing.tasks.check_network_printers",
                                      "schedule": PRINT_STATUS_TICK, "options": {"expires": PRINT_STATUS_TICK}},
}
CELERY_TIMEZONE = TIME_ZONE
# A job not picked up within this many seconds is not printed any more (the user has moved on).
PRINT_JOB_MAX_AGE = int(os.getenv("PRINT_JOB_MAX_AGE", "120"))
# A job being printed for longer than this without a result counts as failed.
PRINT_JOB_LEASE = int(os.getenv("PRINT_JOB_LEASE", "180"))
# A print agent that has not asked for jobs for this long is offline.
PRINT_AGENT_OFFLINE_AFTER = int(os.getenv("PRINT_AGENT_OFFLINE_AFTER", "30"))
PRINT_MAX_COPIES = int(os.getenv("PRINT_MAX_COPIES", "20"))
# A label asked for while no printer can print it waits this many seconds for one (printer back, tape changed).
PRINT_WAIT_MAX = int(os.getenv("PRINT_WAIT_MAX", "300"))
# Printers a print agent may report (new ones are created inactive, for an admin to check).
PRINT_AGENT_MAX_PRINTERS = int(os.getenv("PRINT_AGENT_MAX_PRINTERS", "20"))

# Local network: requests from these sources make logged-in users members of LOCAL_GROUP_NAME
# (imzam/local_network.py). Hostnames (all A records), IP addresses, or CIDR networks.
# The ZAM_LOCAL_* variables are the former names and still work.
LOCAL_NETWORK_SOURCES = [
    source.strip()
    for source in (os.getenv("LOCAL_NETWORK_SOURCES") or os.getenv("ZAM_LOCAL_SOURCES") or "das.zam.haus").split(",")
    if source.strip()
]
LOCAL_NETWORK_DNS_CACHE_SECONDS = int(
    os.getenv("LOCAL_NETWORK_DNS_CACHE_SECONDS") or os.getenv("ZAM_LOCAL_DNS_CACHE_SECONDS") or "60")
# Proxies in front of the app whose X-Forwarded-For entries are believed (imzam/client_ip.py): the client is the
# first address from the right that is none of these. Default: loopback and private networks (nginx, and HAProxy in
# front of it). A proxy with a public address must be added, else every request seems to come from it.
TRUSTED_PROXIES = [
    source.strip() for source in os.getenv(
        "TRUSTED_PROXIES", "127.0.0.0/8,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,fc00::/7").split(",")
    if source.strip()
]
# Shown next to members' names and in label ID accesses, e.g. "(ZAM)", "at ZAM".
LOCAL_NETWORK_NAME = os.getenv("LOCAL_NETWORK_NAME", "ZAM")
# The locally managed group of members (existing databases have "ZAM-local").
LOCAL_GROUP_NAME = os.getenv("LOCAL_GROUP_NAME", "ZAM-local")

# Change log (docs/change-log.md): how many of the last changes item, asset and location pages show, and
# the group that also sees who made them (given inventory.view_changelog_actor by migration inventory.0046).
CHANGE_LOG_SHOWN = int(os.getenv("CHANGE_LOG_SHOWN", "5"))
CHANGE_LOG_ACTOR_GROUP = os.getenv("CHANGE_LOG_ACTOR_GROUP", "Aktive")

# Logbook (docs/logbook.md): inspection duties due within this many days count as coming up (asset pages,
# digest), and who is notified about assets nobody is responsible for (addresses separated by commas).
LOGBOOK_DUE_SOON_DAYS = int(os.getenv("LOGBOOK_DUE_SOON_DAYS", "30"))
LOGBOOK_FALLBACK_EMAIL = os.getenv("LOGBOOK_FALLBACK_EMAIL", "")
# The topic of the inspection duty a new asset gets when it is an electrical device with a mains plug (asked when
# it is created; logbook.start_inspection_duty).
LOGBOOK_ELECTRICAL_TOPIC = os.getenv("LOGBOOK_ELECTRICAL_TOPIC", "DGUV V3")
# When the digest of new entries and what is due goes out (Celery beat; failures and defects go out right away), as a
# cron line in local time: minute hour day-of-month month day-of-week.
LOGBOOK_DIGEST_CRONTAB = os.getenv("LOGBOOK_DIGEST_CRONTAB", "0 7 * * 1")
CELERY_BEAT_SCHEDULE["logbook-digest"] = {"task": "inventory.logbook.send_digest",
                                          "schedule": cron_schedule(LOGBOOK_DIGEST_CRONTAB)}
# Test devices (docs/test-equipment.md): their passwords by the name a device names (TestDevice.secret_name), as
# JSON, e.g. TEST_EQUIPMENT_SECRETS='{"benning": "…"}'; never kept in the database. How often devices that fetch
# regularly are asked for new results (cron line, local time), and who is told about results that need someone
# (unmatched or to be checked; default: LOGBOOK_FALLBACK_EMAIL; addresses separated by commas).
TEST_EQUIPMENT_SECRETS = json.loads(os.getenv("TEST_EQUIPMENT_SECRETS", "{}") or "{}")
TEST_EQUIPMENT_FETCH_CRONTAB = os.getenv("TEST_EQUIPMENT_FETCH_CRONTAB", "*/10 * * * *")
TEST_EQUIPMENT_REPORT_EMAIL = os.getenv("TEST_EQUIPMENT_REPORT_EMAIL", "") or LOGBOOK_FALLBACK_EMAIL
CELERY_BEAT_SCHEDULE["test-equipment-fetch"] = {"task": "test_equipment.tasks.fetch_all",
                                                "schedule": cron_schedule(TEST_EQUIPMENT_FETCH_CRONTAB)}
# Embedded images no Markdown text refers to any more (docs/markdown.md), at night.
CELERY_BEAT_SCHEDULE["markdown-unused-images"] = {"task": "inventory.markdown.remove_unused_images",
                                                  "schedule": cron_schedule("30 3 * * *")}


# sorl-thumbnail's store, content with thumbnails whose source is not here (inventory/remote_media.py).
THUMBNAIL_KVSTORE = "inventory.remote_media.ThumbnailKVStore"
# Per process. Django's default keeps 300 entries, fewer than the thumbnails of one large location page
# (sorl-thumbnail's key-value store): they pushed each other out and were read from the database every time.
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                      "OPTIONS": {"MAX_ENTRIES": int(os.getenv("CACHE_MAX_ENTRIES", "20000"))}}}



# ================================================================
# Maps (docs/maps.md)
# ================================================================

# Floor plans and positions of locations and assets (the maps app). Optional: it needs GDAL, GEOS and PROJ,
# and SpatiaLite or PostGIS as database; without it the inventory runs on plain SQLite or PostgreSQL.
MAPS_ENABLED = parse_bool(os.getenv("MAPS_ENABLED", "false"))
# Metric coordinate system for sizes, rotations and aligning plans; positions are stored in WGS84.
# EPSG:25832 is ETRS89 / UTM zone 32N (Germany west of 12° E).
MAPS_LOCAL_SRID = int(os.getenv("MAPS_LOCAL_SRID", "25832"))
# Where the map starts when a level has nothing on it yet: [latitude, longitude, zoom].
MAPS_START = json.loads(os.getenv("MAPS_START", "[49.5975, 11.0040, 17]"))
# Where GeoDjango finds the libraries, if not on the default library path (e.g. MacPorts: /opt/local/lib/…).
GDAL_LIBRARY_PATH = os.getenv("GDAL_LIBRARY_PATH")
GEOS_LIBRARY_PATH = os.getenv("GEOS_LIBRARY_PATH")
SPATIALITE_LIBRARY_PATH = os.getenv("SPATIALITE_LIBRARY_PATH")

# Overwrite default settings with local_settings.py configuration
if not os.getenv("IGNORE_LOCAL_SETTINGS", False):
    try:
        from .local_settings import *
    except ImportError:
        pass

# No broker: Celery runs tasks at once, in the calling process (unless local_settings decides).
if "CELERY_TASK_ALWAYS_EAGER" not in globals():
    CELERY_TASK_ALWAYS_EAGER = not CELERY_BROKER_URL
CELERY_TASK_EAGER_PROPAGATES = True
if not CELERY_BROKER_URL:
    CELERY_BROKER_URL = "memory://localhost/"  # in-process, never used by eager tasks

if MAPS_ENABLED:
    # MAPS_ENABLED=1 in .env reaches every container; GDAL only the images built with docker-compose.maps.yml.
    import ctypes.util
    if not GDAL_LIBRARY_PATH and not ctypes.util.find_library("gdal"):
        from django.core.exceptions import ImproperlyConfigured
        raise ImproperlyConfigured(
            "MAPS_ENABLED is set, but GDAL is missing. Docker: build the images with docker-compose.maps.yml "
            "(ops/update.sh does that when .env has MAPS_ENABLED=1), or set MAPS_ENABLED=0. See docs/maps.md.")
    INSTALLED_APPS = [*INSTALLED_APPS, "django.contrib.gis", "maps.apps.MapsConfig"]
    _SPATIAL_ENGINES = {"django.db.backends.postgresql": "django.contrib.gis.db.backends.postgis",
                        "django.db.backends.sqlite3": "django.contrib.gis.db.backends.spatialite"}
    for _database in DATABASES.values():
        _database["ENGINE"] = _SPATIAL_ENGINES.get(_database["ENGINE"], _database["ENGINE"])

if OIDC_ENABLED is None:
    OIDC_ENABLED = bool(OIDC_RP_CLIENT_SECRET)
if not OIDC_ENABLED:
    AUTHENTICATION_BACKENDS = tuple(b for b in AUTHENTICATION_BACKENDS if b != 'accounts.auth.CustomOidcAuthenticationBackend')
    MIDDLEWARE = [m for m in MIDDLEWARE if m != 'accounts.auth.NavigationSessionRefresh']
    LOGIN_URL = 'login'


# ================================================================
# Logging
# ================================================================

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
        },
    },
    'root': {
        'handlers': ['console'],
        'level': 'WARNING',
    },
    'loggers': {
        'mozilla_django_oidc': {
            'handlers': ['console'],
            'level': 'WARNING'
        },
    },
}
