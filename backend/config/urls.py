"""URL configuration.

There is no Django admin site: nobody signs in to Events with a password.
Everyone enters through a one-time pass from the Communication Centre.
"""
from django.urls import include, path

urlpatterns = [
    path('api/v1/', include('api_events.urls')),
]
