"""Agent list from the Communication Centre.

Directors allocate events to agents who may never have opened Events yet, so
the Communication Centre's worker sends its active specialists with every
sync (POST /api/v1/integration/sync/, see api_events/views.py):

    {"agents": [{"id": 12, "email": "...", "name": "...", "zoom_phone_number": "+44..."}, ...]}

"id" is the Communication Centre auth_user id; "zoom_phone_number" is the line
the agent's Zoom calls are dialled from. Agents missing from the list
are suspended until a new entry pass says otherwise. Directors are never
changed here.
"""
import logging

from django.db import IntegrityError, transaction

from .entry import upsert_user
from .models import User

logger = logging.getLogger(__name__)


class InvalidAgentList(Exception):
    pass


def parse_agents(payload):
    """[(cc_user_id, email, name, zoom_line)] from the posted list; malformed entries are skipped."""
    from api_events.keys import normalize_phone
    if not isinstance(payload, list):
        raise InvalidAgentList('"agents" must be a list.')
    valid = []
    for agent in payload:
        if not isinstance(agent, dict):
            continue
        cc_id, email = agent.get('id'), agent.get('email')
        if isinstance(cc_id, int) and not isinstance(cc_id, bool) and cc_id > 0 and isinstance(email, str) and '@' in email:
            name = agent.get('name') if isinstance(agent.get('name'), str) else ''
            line = normalize_phone(agent.get('zoom_phone_number')) if isinstance(agent.get('zoom_phone_number'), str) else ''
            valid.append((cc_id, email.strip().lower()[:254], name.strip()[:255], line))
    return valid


@transaction.atomic
def sync_agents(agents):
    """Apply the Communication Centre's active agents. Returns the number synced."""
    if not agents:
        # An empty list is far more likely a fault than every agent leaving at
        # once; suspending everyone would stop all calling.
        logger.warning('The Communication Centre sent no agents; nobody was suspended.')
        return 0
    seen = set()
    for cc_id, email, name, line in agents:
        existing = User.objects.filter(cc_user_id=cc_id).first()
        if existing and existing.role == User.Role.DIRECTOR:
            # A director who also has a Zoom line keeps it for their own calls.
            if existing.zoom_phone_number != line:
                User.objects.filter(pk=existing.pk).update(zoom_phone_number=line)
            seen.add(cc_id)
            continue
        try:
            with transaction.atomic():
                user = upsert_user(cc_id, email, name, User.Role.AGENT)
                if user.zoom_phone_number != line:
                    User.objects.filter(pk=user.pk).update(zoom_phone_number=line)
        except IntegrityError:
            # Same email under a different Communication Centre id; leave it for a director.
            logger.warning('Agent %s was not synced: its email belongs to another account.', cc_id)
            continue
        seen.add(cc_id)
    User.objects.filter(role=User.Role.AGENT, status=User.Status.ACTIVE).exclude(cc_user_id__in=seen).update(status=User.Status.SUSPENDED)
    return len(seen)
