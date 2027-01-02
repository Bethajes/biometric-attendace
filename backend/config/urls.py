from django.contrib import admin
from django.urls import path, include, re_path

from api import spa

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/', include('api.urls')),
    re_path(r'^app/(?P<path>.*)$', spa.spa, name='spa'),
    re_path(r'^(?P<path>assets/.+)$', spa.asset, name='spa_asset'),
    path('favicon.svg', spa.asset, {'path': 'favicon.svg'}, name='spa_icon'),
    path('', include('attendance.urls')),
    path('devices/', include('device_manager.urls')),
    path('payroll/', include('payroll.urls')),
]
