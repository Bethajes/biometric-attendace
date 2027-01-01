"""Slow down password guessing.

Every wrong password is stored in the database, because the site runs in
several processes that share nothing else. A sign-in is refused, without even
looking at the password, while one of ``LIMITS`` is reached. It opens again by
itself when the oldest failures are old enough.

The first two limits count one username from one network address. So somebody
who guesses from outside blocks only themselves, and the real person can still
sign in from the office. The last two are far higher, and stop an attack that
uses many addresses or many usernames.

The API and the Django admin both sign in through ``django.contrib.auth``, so
both are covered: ``accounts.backends.SignInLimitBackend`` stands first in
``AUTHENTICATION_BACKENDS``.
"""

import ipaddress
import logging
import math
import unicodedata
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.signals import user_logged_in, user_login_failed
from django.utils import timezone
from django.utils.crypto import salted_hmac

logger = logging.getLogger('accounts')

#: What is counted together, how many failures, within how long.
LIMITS = [
    (('username_hash', 'address'), 5, timedelta(minutes=15)),
    (('username_hash', 'address'), 20, timedelta(hours=24)),
    (('username_hash',), 100, timedelta(hours=24)),
    (('address',), 100, timedelta(minutes=15)),
]
KEEP_FOR = max(window for _fields, _count, window in LIMITS)


def client_address(request):
    """Network address of the visitor.

    ``X-Forwarded-For`` is written by the proxies in front of the site, but the
    visitor can send one too. So only the last ``TRUSTED_PROXY_COUNT`` entries
    are believed, and none by default.
    """
    address = request.META.get('REMOTE_ADDR', '')
    forwarded = [part.strip() for part in request.META.get('HTTP_X_FORWARDED_FOR', '').split(',') if part.strip()]
    hops = settings.TRUSTED_PROXY_COUNT
    if hops and forwarded:
        address = forwarded[-min(hops, len(forwarded))]
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return 'unknown'
    if ip.version == 6:
        if ip.ipv4_mapped:
            return str(ip.ipv4_mapped)
        # One IPv6 visitor usually owns a whole /64 network.
        return str(ipaddress.ip_network((ip, 64), strict=False).network_address)
    return str(ip)


def _keys(request, username):
    name = unicodedata.normalize('NFKC', str(username)).strip().casefold()
    return {
        'username_hash': salted_hmac('accounts.SignInFailure', name, algorithm='sha256').hexdigest(),
        'address': client_address(request),
    }


def seconds_to_wait(request, username):
    """Seconds until this username may be tried again from here, or 0."""
    from .models import SignInFailure

    keys = _keys(request, username)
    now = timezone.now()
    wait = 0
    for fields, allowed, window in LIMITS:
        failures = SignInFailure.objects.filter(
            created_at__gt=now - window, **{field: keys[field] for field in fields},
        ).order_by('-created_at').values_list('created_at', flat=True)
        # The failure that must become too old before another try is allowed.
        blocking = failures[allowed - 1:allowed].first()
        if blocking:
            wait = max(wait, math.ceil((blocking + window - now).total_seconds()))
    return wait


def wait_message(seconds):
    minutes = math.ceil(seconds / 60)
    if minutes < 60:
        when = f'{minutes} minute{"" if minutes == 1 else "s"}'
    else:
        hours = math.ceil(minutes / 60)
        when = f'{hours} hour{"" if hours == 1 else "s"}'
    return f'Too many failed sign-in attempts. Try again in {when}.'


def _record_failure(sender, credentials, request=None, **kwargs):
    from .models import SignInFailure

    username = credentials.get('username')
    if request is None or username is None or seconds_to_wait(request, username):
        # Not a visitor, or refused without looking at the password. Counting a
        # refused try would keep the door shut for ever.
        return
    now = timezone.now()
    SignInFailure.objects.filter(created_at__lt=now - KEEP_FOR).delete()
    user = get_user_model().objects.filter(username=username).first()
    keys = _keys(request, username)
    SignInFailure.objects.create(user=user, created_at=now, **keys)
    if seconds_to_wait(request, username):
        logger.warning(
            'Sign-in paused after repeated failures: user id %s, address %s',
            user.pk if user else 'unknown', keys['address'],
        )


def _forget_failures(sender, request, user, **kwargs):
    from .models import SignInFailure

    if request is not None:
        SignInFailure.objects.filter(**_keys(request, user.get_username())).delete()


def connect():
    user_login_failed.connect(_record_failure, dispatch_uid='accounts.record_failure')
    user_logged_in.connect(_forget_failures, dispatch_uid='accounts.forget_failures')
