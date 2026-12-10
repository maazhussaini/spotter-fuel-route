"""Django settings for the fuel route API.

The API is stateless: stations live in memory and results in the cache, so no
database is needed. Every tunable is an environment variable with a sensible default.
"""

import os
from pathlib import Path

from django.core.management.utils import get_random_secret_key

BASE_DIR = Path(__file__).resolve().parent.parent

# Off unless explicitly enabled. The app keeps no sessions or signed data, so a random
# per-process key is safe when none is configured (set DJANGO_SECRET_KEY in production anyway).
DEBUG = os.environ.get("DJANGO_DEBUG", "0") == "1"
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY") or get_random_secret_key()
ALLOWED_HOSTS = os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.staticfiles",
    "rest_framework",
    "routing",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.gzip.GZipMiddleware",
    "django.middleware.common.CommonMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": ["django.template.context_processors.request"]},
    },
]

DATABASES = {}

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = False
USE_TZ = True
STATIC_URL = "static/"

REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"]
    + (["rest_framework.renderers.BrowsableAPIRenderer"] if DEBUG else []),
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": [],
    "UNAUTHENTICATED_USER": None,
    # Per-client-IP limit. Behind a proxy, also set NUM_PROXIES so the real IP is used.
    "DEFAULT_THROTTLE_CLASSES": ["rest_framework.throttling.AnonRateThrottle"],
    "DEFAULT_THROTTLE_RATES": {"anon": os.environ.get("API_RATE_LIMIT", "60/min")},
    "NUM_PROXIES": int(os.environ["NUM_PROXIES"]) if os.environ.get("NUM_PROXIES") else None,
}

# --- Fuel route API -----------------------------------------------------------
VEHICLE_RANGE_MILES = float(os.environ.get("VEHICLE_RANGE_MILES", 500))
VEHICLE_MPG = float(os.environ.get("VEHICLE_MPG", 10))
# Stations are placed at their city's centroid, so allow a few miles either side.
CORRIDOR_MILES = float(os.environ.get("CORRIDOR_MILES", 10))
START_WINDOW_MILES = float(os.environ.get("START_WINDOW_MILES", 30))
# Each extra stop must save at least this much to be worth it (never added to the
# reported fuel cost). 0 gives the strictly cheapest plan, however many stops it takes.
STOP_PENALTY_USD = float(os.environ.get("STOP_PENALTY_USD", 15))
MAX_GEOJSON_POINTS = int(os.environ.get("MAX_GEOJSON_POINTS", 1500))

OSRM_URL = os.environ.get("OSRM_URL", "https://router.project-osrm.org")
NOMINATIM_URL = os.environ.get("NOMINATIM_URL", "https://nominatim.openstreetmap.org/search")
HTTP_USER_AGENT = os.environ.get("HTTP_USER_AGENT", "fuel-route-api/1.0 (Django coding assessment)")
# Fail fast on a dead host (connect), but give a long route time to come back (read).
EXTERNAL_CONNECT_TIMEOUT_SECONDS = float(os.environ.get("EXTERNAL_CONNECT_TIMEOUT_SECONDS", 3))
EXTERNAL_READ_TIMEOUT_SECONDS = float(os.environ.get("EXTERNAL_READ_TIMEOUT_SECONDS", 10))
ROUTE_CACHE_SECONDS = int(os.environ.get("ROUTE_CACHE_SECONDS", 60 * 60 * 24))
GEOCODE_CACHE_SECONDS = int(os.environ.get("GEOCODE_CACHE_SECONDS", 60 * 60 * 24 * 30))

# Redis when REDIS_URL is set: one cache shared by every worker and server, which is also
# what makes the per-route lock and the Nominatim rate limit global. Local memory otherwise.
REDIS_URL = os.environ.get("REDIS_URL")
CACHES = {
    "default": (
        {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": REDIS_URL,
            "TIMEOUT": ROUTE_CACHE_SECONDS,
            "KEY_PREFIX": "fuelroute",
        }
        if REDIS_URL
        else {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "TIMEOUT": ROUTE_CACHE_SECONDS,
            "OPTIONS": {"MAX_ENTRIES": 2000},
        }
    )
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "loggers": {"routing": {"handlers": ["console"], "level": os.environ.get("LOG_LEVEL", "INFO")}},
}
