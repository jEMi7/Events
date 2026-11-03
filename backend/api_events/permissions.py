import hmac

from django.conf import settings
from rest_framework.permissions import BasePermission, SAFE_METHODS


class ActiveUser(BasePermission):
    """A director or an agent with an active account. What an agent may see is
    narrowed further by api_events.scope."""
    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.is_active and user.status == 'active' and user.role in ('director', 'agent'))


class Director(ActiveUser):
    def has_permission(self, request, view):
        return super().has_permission(request, view) and request.user.is_director


class DirectorWriteUserRead(ActiveUser):
    def has_permission(self, request, view):
        return super().has_permission(request, view) and (request.method in SAFE_METHODS or request.user.is_director)


class IntegrationKey(BasePermission):
    """Server-to-server calls from the Communication Centre (no user session)."""
    def has_permission(self, request, view):
        expected = settings.EVENTS_INTEGRATION_KEY
        supplied = request.headers.get('X-Integration-Key', '')
        return bool(expected) and hmac.compare_digest(supplied.encode(), expected.encode())
