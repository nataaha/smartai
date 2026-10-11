"""Superset configuration for SmartAI: embedded dashboards and single sign-on
from the SmartAI app (`smartai_superset`). Everything comes from the environment
(`docker/docker-compose-superset.yaml`)."""

import copy
import os

from flask_appbuilder.security.manager import AUTH_REMOTE_USER

from smartai_superset import SmartAISecurityManager


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


SECRET_KEY = os.environ["SUPERSET_SECRET_KEY"]
SQLALCHEMY_DATABASE_URI = _env(
    "SUPERSET_DATABASE_URI", "postgresql+psycopg2://superset:superset@superset-db:5432/superset"
)

# ── sign-in: only through the SmartAI app ─────────────────────────────────────
CUSTOM_SECURITY_MANAGER = SmartAISecurityManager
AUTH_TYPE = AUTH_REMOTE_USER
AUTH_USER_REGISTRATION = False
SMARTAI_APP_URL = _env("SMARTAI_APP_URL", "http://localhost:5173")
SMARTAI_INTERNAL_URL = _env("SMARTAI_INTERNAL_URL", "http://host.containers.internal:5000")
SMARTAI_SSO_CLIENT_ID = _env("SMARTAI_SSO_CLIENT_ID", "superset")
SMARTAI_SSO_CLIENT_SECRET = os.environ["SMARTAI_SSO_CLIENT_SECRET"]

# ── way back to the app: the navbar logo links to it ──────────────────────────
from superset.config import THEME_DARK as _THEME_DARK, THEME_DEFAULT as _THEME_DEFAULT  # noqa: E402

LOGO_TARGET_PATH = SMARTAI_APP_URL
LOGO_TOOLTIP = _env("SMARTAI_APP_NAME", "SmartAI") + ": back to the app"
LOGO_RIGHT_TEXT = _env("SMARTAI_APP_NAME", "SmartAI")
THEME_DEFAULT = copy.deepcopy(_THEME_DEFAULT)
THEME_DEFAULT["token"]["brandLogoHref"] = SMARTAI_APP_URL
if _THEME_DARK is not None:
    THEME_DARK = copy.deepcopy(_THEME_DARK)
    THEME_DARK.setdefault("token", {})["brandLogoHref"] = SMARTAI_APP_URL

# ── embedding (guest tokens minted by the SmartAI API) ────────────────────────
FEATURE_FLAGS = {"EMBEDDED_SUPERSET": True, "DASHBOARD_RBAC": True}
GUEST_ROLE_NAME = _env("SUPERSET_GUEST_ROLE", "Gamma")
GUEST_TOKEN_JWT_SECRET = os.environ["GUEST_TOKEN_JWT_SECRET"]
GUEST_TOKEN_JWT_EXP_SECONDS = int(_env("GUEST_TOKEN_JWT_EXP_SECONDS", "300"))

# The app's origins may frame Superset (CSP `frame-ancestors` takes precedence
# over X-Frame-Options in browsers).
APP_ORIGINS = [origin.strip() for origin in _env("SMARTAI_APP_ORIGINS", SMARTAI_APP_URL).split(",") if origin.strip()]
from superset.config import TALISMAN_CONFIG as _TALISMAN_DEFAULT  # noqa: E402

TALISMAN_ENABLED = True
TALISMAN_CONFIG = copy.deepcopy(_TALISMAN_DEFAULT)
TALISMAN_CONFIG.setdefault("content_security_policy", {})["frame-ancestors"] = ["'self'", *APP_ORIGINS]
TALISMAN_CONFIG["force_https"] = _env("SUPERSET_FORCE_HTTPS", "false").lower() == "true"

# ── cache (Valkey) ─────────────────────────────────────────────────────────────
_CACHE_URL = _env("SUPERSET_CACHE_URL", "redis://superset-cache:6379/0")
CACHE_CONFIG = {"CACHE_TYPE": "RedisCache", "CACHE_DEFAULT_TIMEOUT": 300, "CACHE_KEY_PREFIX": "superset_", "CACHE_REDIS_URL": _CACHE_URL}
DATA_CACHE_CONFIG = {**CACHE_CONFIG, "CACHE_KEY_PREFIX": "superset_data_"}
FILTER_STATE_CACHE_CONFIG = {**CACHE_CONFIG, "CACHE_KEY_PREFIX": "superset_filter_"}
EXPLORE_FORM_DATA_CACHE_CONFIG = {**CACHE_CONFIG, "CACHE_KEY_PREFIX": "superset_explore_"}

# Behind the reverse proxy that terminates TLS.
ENABLE_PROXY_FIX = True
