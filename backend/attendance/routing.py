from channels.db import database_sync_to_async
from channels.routing import URLRouter
from channels.security.websocket import WebsocketDenier
from django.urls import re_path

from api.permissions import HR_TEAM, resolve_role

from . import consumers

websocket_urlpatterns = [
    re_path(r'ws/devices/(?P<device_id>\d+)/$', consumers.DeviceEventConsumer.as_asgi()),
    re_path(r'ws/enrollment/(?P<enrollment_id>\d+)/$', consumers.EnrollmentProgressConsumer.as_asgi()),
    re_path(r'ws/device-dashboard/$', consumers.DeviceDashboardConsumer.as_asgi()),
    re_path(r'ws/dashboard-live/$', consumers.DashboardLiveActivityConsumer.as_asgi()),
]


class RoleGate:
    """Refuse a live feed to anyone without one of ``roles``.

    It stands in front of every feed, so a new one is closed to visitors too.
    """

    def __init__(self, app, roles):
        self.app = app
        self.roles = roles

    async def __call__(self, scope, receive, send):
        role = await database_sync_to_async(resolve_role)(scope.get('user'))
        app = self.app if role in self.roles else WebsocketDenier()
        return await app(scope, receive, send)


websocket_application = RoleGate(URLRouter(websocket_urlpatterns), HR_TEAM)
