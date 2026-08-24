"""cPanel Phusion Passenger entrypoint for SmartAttend.

Passenger imports this module's ``application`` callable. Register the
Python App in cPanel with:
  Application root:  <repo>/backend
  Startup file:      passenger_wsgi.py
"""

import os
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Add backend directory to path
sys.path.insert(0, BASE_DIR)

# Deterministic CWD: .env discovery (python-dotenv) and relative sqlite
# DATABASE_URL paths both depend on where the process starts.
os.chdir(BASE_DIR)

# Self-activate the project virtualenv when cPanel created one next to the
# app (harmless no-op if Passenger already runs the venv interpreter).
_venv_candidates = [
    os.path.join(os.path.dirname(BASE_DIR), 'virtualenv'),
    os.path.join(BASE_DIR, 'venv'),
]
for _venv in _venv_candidates:
    _site = os.path.join(_venv, 'lib')
    if not os.path.isdir(_site):
        continue
    for _py in sorted(os.listdir(_site)):
        _packages = os.path.join(_site, _py, 'site-packages')
        if os.path.isdir(_packages):
            sys.path.insert(0, _packages)
            os.environ.setdefault('VIRTUAL_ENV', _venv)
            break
    break

# Set default settings module
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings.production')

from django.core.wsgi import get_wsgi_application

application = get_wsgi_application()
