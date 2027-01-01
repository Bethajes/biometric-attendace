"""
ASGI config for config project.

It exposes the ASGI callable as a module-level variable named ``application``.
Supports both HTTP and WebSocket protocols via Django Channels.
"""

import os

from channels.auth import AuthMiddlewareStack
from channels.routing import ProtocolTypeRouter
from channels.security.websocket import AllowedHostsOriginValidator
from django.core.asgi import get_asgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

django_asgi_app = get_asgi_application()

from attendance.routing import websocket_application

application = ProtocolTypeRouter({
    'http': django_asgi_app,
    # Only pages of this site may open a live feed, and only for a signed-in
    # person with the right role (attendance/routing.py).
    'websocket': AllowedHostsOriginValidator(
        AuthMiddlewareStack(websocket_application)
    ),
})
