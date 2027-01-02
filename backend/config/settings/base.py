"""Base Django settings for SmartAttend."""

import os
import sys
import urllib.parse
from pathlib import Path
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent.parent

CSRF_TRUSTED_ORIGINS = [
    "https://biometric.agrigebeta.com",
]

CSRF_COOKIE_HTTPONLY = False  # Allows JS (document.cookie) to read 'csrftoken'
CSRF_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SECURE = True

load_dotenv()
# On the cPanel server the settings can be in this file. The application and
# the deploy script both read it here, so that they use the same database. A
# variable that is already set, for example in "Setup Python App", wins.
load_dotenv(os.path.expanduser('~/.smartattend_env'))

def get_env_bool(name, default=False):
    value = os.getenv(name)
    if value is None:
        return default
    return value.lower() in ('1', 'true', 'yes', 'on')

SECRET_KEY = os.getenv('SECRET_KEY')
if not SECRET_KEY:
    raise ImproperlyConfigured('The SECRET_KEY environment variable is not set.')

DEBUG = get_env_bool('DEBUG', False)

ALLOWED_HOSTS = ['biometric.agrigebeta.com', 'www.biometric.agrigebeta.com', 'localhost', '127.0.0.1']

def postgres_encryption(url):
    """How the connection to PostgreSQL is encrypted.

    Comes from ?sslmode= in DATABASE_URL, or else from DATABASE_SSLMODE. Without
    either, a connection without encryption is refused. A database on the same
    server may not offer it: use ?sslmode=prefer there.
    """
    query = dict(urllib.parse.parse_qsl(url.query))
    mode = query.get('sslmode') or os.getenv('DATABASE_SSLMODE') or 'require'
    known = ('disable', 'allow', 'prefer', 'require', 'verify-ca', 'verify-full')
    if mode not in known:
        raise ImproperlyConfigured(f'Unknown sslmode {mode!r}. Use one of: {", ".join(known)}.')
    options = {'sslmode': mode}
    if query.get('sslrootcert'):
        options['sslrootcert'] = query['sslrootcert']
    return options

def parse_database_url(db_url):
    if not db_url:
        raise ImproperlyConfigured('DATABASE_URL environment variable is not set.')
    if db_url.startswith('sqlite:///'):
        path = db_url[10:]
        return {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': path if path.startswith('/') else str(BASE_DIR / path),
            # A transaction takes its turn when it starts. Otherwise one that reads
            # first and writes later fails at once with "database is locked" if
            # another request wrote in between, and no waiting time helps.
            'OPTIONS': {'transaction_mode': 'IMMEDIATE', 'timeout': 20},
        }
    url = urllib.parse.urlparse(db_url)
    if url.scheme in ('postgres', 'postgresql'):
        return {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': url.path.lstrip('/'),
            'USER': urllib.parse.unquote(url.username) if url.username else '',
            'PASSWORD': urllib.parse.unquote(url.password) if url.password else '',
            'HOST': url.hostname or '',
            'PORT': str(url.port or 5432),
            'OPTIONS': postgres_encryption(url),
        }
    raise ImproperlyConfigured(f'Unsupported DATABASE_URL scheme: {url.scheme}')

def _active_database_url():
    """Tests never touch the remote/production database unless explicitly asked."""
    if 'test' in sys.argv:
        return os.getenv('TEST_DATABASE_URL', f'sqlite:///{BASE_DIR / "db.sqlite3"}')
    return os.getenv('DATABASE_URL', f'sqlite:///{BASE_DIR / "db.sqlite3"}')

DATABASES = {
    'default': parse_database_url(_active_database_url())
}

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.humanize',
    'channels',
    'rest_framework',
    'corsheaders',
    'accounts',
    'organizations',
    'attendance',
    'device_manager',
    'payroll',
    'api',
]

MIDDLEWARE = [
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'
ASGI_APPLICATION = 'config.asgi.application'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

AUTHENTICATION_BACKENDS = [
    # Refuses after repeated wrong passwords. It must stay first.
    'accounts.backends.SignInLimitBackend',
    'django.contrib.auth.backends.ModelBackend',
]

# How many proxies of our own stand between the visitor and Django. Each adds
# one entry to X-Forwarded-For. 0 means that the header is not believed.
TRUSTED_PROXY_COUNT = int(os.getenv('TRUSTED_PROXY_COUNT') or 0)

# Checked whenever a password is set: in Django admin, and by the
# createsuperuser and changepassword commands. Old passwords keep working.
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator', 'OPTIONS': {'min_length': 10}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

# The React SPA is the single login surface; Django auth redirects land there.
LOGIN_URL = '/app/login/'
LOGIN_REDIRECT_URL = '/app/'
LOGOUT_REDIRECT_URL = '/app/login/'

REDIS_URL = os.getenv('REDIS_URL', 'redis://127.0.0.1:6379/0')
CHANNEL_LAYERS = {
    'default': {
        'BACKEND': 'channels_redis.core.RedisChannelLayer',
        'CONFIG': {
            'hosts': [REDIS_URL],
        },
    },
}

REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework.authentication.SessionAuthentication',
    ],
    # A view that does not say who may use it is closed to everybody.
    'DEFAULT_PERMISSION_CLASSES': [
        'api.permissions.DenyAll',
    ],
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 20,
}

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'Africa/Addis_Ababa'
USE_I18N = True
USE_TZ = True

STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_DIRS = [BASE_DIR / 'static'] if (BASE_DIR / 'static').exists() else []

MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

WHITENOISE_USE_FINDERS = True

EMAIL_HOST = os.getenv('EMAIL_HOST', 'localhost')
EMAIL_PORT = int(os.getenv('EMAIL_PORT', '25'))
EMAIL_HOST_USER = os.getenv('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.getenv('EMAIL_HOST_PASSWORD', '')
DEFAULT_FROM_EMAIL = os.getenv('DEFAULT_FROM_EMAIL', 'webmaster@localhost')
