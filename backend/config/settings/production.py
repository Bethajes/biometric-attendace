import warnings

from .base import *

if not os.getenv('DATABASE_URL'):
    # To become an error, once it is known which database the live site uses.
    warnings.warn(
        'DATABASE_URL is not set, so the records are in backend/db.sqlite3, inside the code folder. '
        'An update of the code can damage that file. Set DATABASE_URL: see docs/cpanel-deployment.md.'
    )

DEBUG = False
CORS_ALLOW_ALL_ORIGINS = False

ALLOWED_HOSTS = ["localhost", "127.0.0.1", "biometric.agrigebeta.com", "www.biometric.agrigebeta.com"]

if ALLOWED_HOSTS:
    CSRF_TRUSTED_ORIGINS = [
        f"https://{host}" if not host.startswith(("http://", "https://")) else host.rstrip('/')
        for host in ALLOWED_HOSTS
        if host
    ]
else:
    CSRF_TRUSTED_ORIGINS = []

SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_SSL_REDIRECT = get_env_bool('SECURE_SSL_REDIRECT', True)
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_REFERRER_POLICY = 'same-origin'

# Shared cPanel hosts rarely run Redis; the in-memory channel layer keeps
# device-event handling working under WSGI. Opt into Redis explicitly via
# USE_REDIS_CHANNEL_LAYER=true (needed only for multi-process ASGI setups).
if not get_env_bool('USE_REDIS_CHANNEL_LAYER', False):
    CHANNEL_LAYERS = {
        'default': {
            'BACKEND': 'channels.layers.InMemoryChannelLayer',
        }
    }

# Passenger serves everything same-origin from one Django process:
# /app/* (React build), /api, /admin, /static (whitenoise), /media.
# The deploy script builds the web app into dist-live, which git ignores.
# Without it, use the build that is in the repository.
_web_app = BASE_DIR.parent / 'frontend' / 'dist-live'
if not (_web_app / 'index.html').is_file():
    _web_app = BASE_DIR.parent / 'frontend' / 'dist'
SPA_DIST_DIR = os.getenv('SPA_DIST_DIR') or str(_web_app)

# Compress static assets at collectstatic time (no manifest — avoids 500s
# when a release lands before collectstatic completes).
# NOTE: Django ≥5.1 requires the STORAGES dict (STATICFILES_STORAGE is gone).
STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'whitenoise.storage.CompressedStaticFilesStorage'},
}
