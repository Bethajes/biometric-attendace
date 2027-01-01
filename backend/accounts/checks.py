"""Checked by every ``manage.py`` command, so also by the deploy script."""

import hashlib

from django.conf import settings
from django.core import checks

# SHA-256 of the key that stood in .env.example until January 2027.
PUBLISHED_KEYS = {'4fdc1a0b9ab81c6c7cb957e000545ef3d4003eddd135506768e5d71c69aad7b0'}


@checks.register(checks.Tags.security)
def secret_key_is_secret(app_configs, **kwargs):
    if hashlib.sha256(settings.SECRET_KEY.encode()).hexdigest() not in PUBLISHED_KEYS:
        return []
    return [(checks.Warning if settings.DEBUG else checks.Error)(
        'SECRET_KEY is the example from the repository, so everybody can read it.',
        hint='Make a new one: python -c "import secrets; print(secrets.token_urlsafe(50))". '
             'Everybody has to sign in again after the change.',
        id='accounts.E001',
    )]
