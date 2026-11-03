import logging
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth import get_user_model, login, logout
from django.http import HttpResponseRedirect
from django.middleware.csrf import get_token
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect
from rest_framework import viewsets
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from api_events.permissions import ActiveUser
from .entry import InvalidPass, redeem_pass
from .serializers import UserSerializer

User = get_user_model()
logger = logging.getLogger(__name__)


class PublicAuthView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'auth'


@method_decorator(csrf_protect, name='dispatch')
class CsrfView(PublicAuthView):
    def get(self, request):
        return Response({'csrfToken': get_token(request)})


class AuthConfigView(PublicAuthView):
    def get(self, request):
        return Response({'sign_in_url': settings.COMMUNICATION_CENTRE_URL})


class EnterView(PublicAuthView):
    """The only way in: the Communication Centre's button links here with a pass."""

    def get(self, request):
        try:
            user, next_path = redeem_pass(request.query_params.get('pass', ''))
        except InvalidPass as problem:
            logger.info('Entry pass refused: %s', problem.reason)
            return HttpResponseRedirect(f'{settings.FRONTEND_BASE_URL}/signed-out?{urlencode({"reason": problem.reason})}')
        login(request, user, backend='django.contrib.auth.backends.ModelBackend')
        return HttpResponseRedirect(f'{settings.FRONTEND_BASE_URL}{next_path}')


@method_decorator(csrf_protect, name='dispatch')
class LogoutView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        logout(request)
        return Response(status=204)


class MeView(APIView):
    permission_classes = [ActiveUser]

    def get(self, request):
        return Response(UserSerializer(request.user).data)


class UserViewSet(viewsets.ReadOnlyModelViewSet):
    """Staff list: call-back owners for everyone, allocation for directors.
    Roles come from the Communication Centre, so nothing here is editable."""
    queryset = User.objects.all().order_by('full_name', 'email')
    serializer_class = UserSerializer
    permission_classes = [ActiveUser]

    def get_queryset(self):
        queryset = super().get_queryset()
        for field in ('role', 'status'):
            value = self.request.query_params.get(field)
            if value:
                queryset = queryset.filter(**{field: value})
        return queryset
