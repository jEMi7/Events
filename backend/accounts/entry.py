"""One-time entry passes issued by the Communication Centre.

A pass is a Django-signed, timestamped JSON payload:

    {"sub": <CC auth_user id>, "email": ..., "name": ..., "role": "director" | "agent",
     "jti": <random id>, "next": <optional path such as "/events/<uuid>">}

The Communication Centre creates it with
``signing.dumps(payload, key=EVENTS_ENTRY_SECRET, salt=SALT, compress=True)``.
Events accepts it for PASS_MAX_AGE seconds, once.
"""
import re
import secrets
from datetime import timedelta

from django.conf import settings
from django.core import signing
from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import EntryPassUse, User

SALT = 'kbc.events.entry'
PASS_MAX_AGE = 60
ROLES = (User.Role.DIRECTOR, User.Role.AGENT)
SAFE_NEXT = re.compile(r'^/(?!/)[A-Za-z0-9/_\-?=&.%]*$')


class InvalidPass(Exception):
    """The pass is missing, forged, expired, malformed or already used.

    ``reason`` is a short code the sign-in page can show; it never contains
    pass contents.
    """
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def issue_pass(cc_user_id, email, name, role, next_path=''):
    """Create a pass. The Communication Centre does the same with the shared secret."""
    payload = {'sub': cc_user_id, 'email': email, 'name': name, 'role': role, 'jti': secrets.token_urlsafe(24)}
    if next_path:
        payload['next'] = next_path
    return signing.dumps(payload, key=entry_secret(), salt=SALT, compress=True)


def entry_secret():
    if not settings.EVENTS_ENTRY_SECRET:
        raise InvalidPass('not_configured')
    return settings.EVENTS_ENTRY_SECRET


def read_pass(token):
    if not token or len(token) > 4096:
        raise InvalidPass('missing')
    try:
        data = signing.loads(token, key=entry_secret(), salt=SALT, max_age=PASS_MAX_AGE)
    except signing.SignatureExpired:
        raise InvalidPass('expired') from None
    except signing.BadSignature:
        raise InvalidPass('invalid') from None
    if not isinstance(data, dict):
        raise InvalidPass('invalid')
    sub, email, role, jti = data.get('sub'), data.get('email'), data.get('role'), data.get('jti')
    if not isinstance(sub, int) or isinstance(sub, bool) or sub <= 0:
        raise InvalidPass('invalid')
    if not isinstance(email, str) or '@' not in email or len(email) > 254:
        raise InvalidPass('invalid')
    if role not in ROLES:
        raise InvalidPass('invalid')
    if not isinstance(jti, str) or not 16 <= len(jti) <= 64:
        raise InvalidPass('invalid')
    name = data.get('name') if isinstance(data.get('name'), str) else ''
    next_path = data.get('next') if isinstance(data.get('next'), str) else ''
    return {
        'cc_user_id': sub,
        'email': email.strip().lower(),
        'name': name.strip()[:255],
        'role': role,
        'jti': jti,
        'next': next_path if SAFE_NEXT.match(next_path or '') else '/',
    }


@transaction.atomic
def redeem_pass(token):
    """Check the pass, mark it used and return the up-to-date user."""
    data = read_pass(token)
    try:
        with transaction.atomic():
            EntryPassUse.objects.create(jti=data['jti'])
    except IntegrityError:
        raise InvalidPass('used') from None
    # Passes live for a minute; keep a day of history and drop the rest.
    EntryPassUse.objects.filter(used_at__lt=timezone.now() - timedelta(days=1)).delete()
    try:
        with transaction.atomic():
            user = upsert_user(data['cc_user_id'], data['email'], data['name'], data['role'])
    except IntegrityError:
        # The email already belongs to a different Communication Centre id
        # (for example a recreated account); a director must reconcile it.
        raise InvalidPass('account_conflict') from None
    if not user.is_active or user.status != User.Status.ACTIVE:
        raise InvalidPass('suspended')
    return user, data['next']


def upsert_user(cc_user_id, email, name, role):
    """Match on the Communication Centre id, falling back to the email address."""
    user = (
        User.objects.select_for_update().filter(cc_user_id=cc_user_id).first()
        or User.objects.select_for_update().filter(email__iexact=email, cc_user_id__isnull=True).first()
    )
    if user is None:
        user = User(cc_user_id=cc_user_id, email=email)
        user.set_unusable_password()
    user.cc_user_id, user.email, user.role = cc_user_id, email, role
    user.full_name = name or user.full_name or email
    # The Communication Centre just vouched for this person, so a suspension
    # left by the agent sync (see directory.py) no longer applies.
    user.status = User.Status.ACTIVE
    user.is_staff = False
    user.save()
    return user
