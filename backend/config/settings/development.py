from .base import *

DEBUG = True
CORS_ALLOW_ALL_ORIGINS = True
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "biometric.agrigebeta.com", "www.biometric.agrigebeta.com"]

CSRF_TRUSTED_ORIGINS = [
    "https://biometric.agrigebeta.com",
]

CSRF_COOKIE_HTTPONLY = False  # Allows JS (document.cookie) to read 'csrftoken'
CSRF_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SECURE = True

# The Vite dev server (http://localhost:5173) proxies API calls to Django,
# so browser POSTs arrive with Origin: http://localhost:5173. Django 4+
# rejects any POST whose Origin is not explicitly trusted, which broke
# enrollment/login from the SPA.
CSRF_TRUSTED_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:8000",
    "http://127.0.0.1:8000",
]

# Development may use the local SQLite database by default.
DATABASES = DATABASES
