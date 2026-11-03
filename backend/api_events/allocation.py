"""Event allocation for the Communication Centre's director page.

The director allocates events in the Communication Centre (its Director page,
"Event allocation"), which reads and saves them here through the integration
endpoints. People are named by their Communication Centre id (``cc_user_id``).
An event with no agent is seen by no agent until a director allocates it.
"""
import uuid
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts.entry import upsert_user
from . import services, windows, worklist
from .models import ActivityLog, Event, EventAllocation

DEFAULT_DAYS = 60
MAX_DAYS = 180
MAX_CHANGES = 500
HISTORY_ROWS = 50


class AllocationError(Exception):
    pass


class AllocationConflict(AllocationError):
    """Someone changed these events' allocation after the page loaded."""

    def __init__(self, events):
        super().__init__('The allocation changed since the page loaded.')
        self.events = events


def board_events(now, days):
    """Events still to be called about: not yet started (up to ``days`` ahead) or still in their feedback window."""
    # Long events still count from their end, so look further back than the feedback window.
    events = Event.objects.filter(start_at__gte=now - timedelta(days=settings.EVENTS_FEEDBACK_DAYS + 31),
                                  start_at__lte=now + timedelta(days=days)).order_by('start_at', 'id')
    return [event for event in events if not windows.is_cancelled(event) and windows.feedback_closes_at(event) > now]


def allocated(events):
    """{event pk: sorted Communication Centre ids allocated to it}."""
    result = {event.pk: [] for event in events}
    rows = EventAllocation.objects.filter(event__in=events, agent__cc_user_id__isnull=False).values_list('event_id', 'agent__cc_user_id')
    for event_id, cc_user_id in rows:
        result[event_id].append(cc_user_id)
    return {pk: sorted(ids) for pk, ids in result.items()}


def board(now=None, days=DEFAULT_DAYS):
    now = now or timezone.now()
    events = board_events(now, days)
    counts = worklist.counts_by_event([event.pk for event in events])
    agents_of = allocated(events)
    User = get_user_model()
    agents = User.objects.filter(role='agent', cc_user_id__isnull=False).order_by('full_name', 'email')
    names = {user.pk: user.full_name or user.email for user in User.objects.filter(cc_user_id__isnull=False)}
    # Activity rows keep agent ids as strings.
    cc_ids = {str(pk): cc_user_id for pk, cc_user_id in User.objects.filter(cc_user_id__isnull=False).values_list('pk', 'cc_user_id')}

    def side(value):
        value = value or {}
        return {'all_agents': bool(value.get('all_agents')),
                'agent_ids': sorted(cc_ids[str(pk)] for pk in value.get('agent_ids') or [] if str(pk) in cc_ids)}

    history = []
    for row in ActivityLog.objects.filter(action='allocation_updated').select_related('event').order_by('-created_at')[:HISTORY_ROWS]:
        history.append({
            'id': row.pk, 'event_name': row.event.event_name if row.event else '', 'created_at': row.created_at,
            'actor': names.get(row.actor_id, ''), 'reason': (row.detail or {}).get('reason', ''),
            'before': side(row.previous_value), 'after': side(row.next_value),
        })
    return {
        'days': days,
        'agents': [{'id': user.cc_user_id, 'name': user.full_name or user.email, 'email': user.email,
                    'active': user.is_active and user.status == 'active'} for user in agents],
        'events': [{
            'event_id': str(event.pk), 'event_name': event.event_name, 'location': event.location,
            'start_at': event.start_at, 'end_at': event.end_at,
            'calls_open_at': windows.confirmation_opens_at(event.start_at),
            'phase': windows.phase(event, now),
            'booked': counts[event.pk]['booked'], 'to_call': counts[event.pk]['to_call'],
            'all_agents': event.allocate_all_agents, 'agent_ids': agents_of[event.pk],
        } for event in events],
        'history': history,
    }


def _cc_id_list(value, label):
    if not isinstance(value, list) or len(value) > MAX_CHANGES:
        raise AllocationError(f'{label} must be a list of Communication Centre ids.')
    try:
        ids = [int(item) for item in value if not isinstance(item, bool)]
    except (TypeError, ValueError):
        raise AllocationError(f'{label} must be a list of Communication Centre ids.') from None
    if len(ids) != len(value) or len(set(ids)) != len(ids):
        raise AllocationError(f'{label} must be a list of distinct Communication Centre ids.')
    return sorted(ids)


def parse_changes(raw):
    if not isinstance(raw, list) or not raw:
        raise AllocationError('Send at least one change.')
    if len(raw) > MAX_CHANGES:
        raise AllocationError(f'Send at most {MAX_CHANGES} changes at a time.')
    changes, seen = [], set()
    for item in raw:
        if not isinstance(item, dict) or not isinstance(item.get('all_agents'), bool):
            raise AllocationError('Each change needs event_id, all_agents and agent_ids.')
        try:
            event_id = str(uuid.UUID(str(item.get('event_id'))))
        except ValueError:
            raise AllocationError('One or more events do not exist.') from None
        if event_id in seen:
            raise AllocationError('Each event may appear once.')
        seen.add(event_id)
        expected = item.get('expected')
        if not isinstance(expected, dict) or not isinstance(expected.get('all_agents'), bool):
            raise AllocationError('Each change needs the allocation it replaces (expected).')
        changes.append({
            'event_id': event_id, 'all_agents': item['all_agents'],
            'agent_ids': _cc_id_list(item.get('agent_ids', []), 'agent_ids'),
            'expected': {'all_agents': expected['all_agents'], 'agent_ids': _cc_id_list(expected.get('agent_ids', []), 'expected.agent_ids')},
        })
    return changes


@transaction.atomic
def apply(actor_data, raw_changes, reason=''):
    """Save a batch from the Communication Centre. All or nothing: an unknown event or agent, or an event whose
    allocation changed since the page loaded, saves none of it."""
    changes = parse_changes(raw_changes)
    if not isinstance(actor_data, dict):
        raise AllocationError('Say which director made the change.')
    try:
        actor_id = int(actor_data.get('id'))
    except (TypeError, ValueError):
        raise AllocationError('Say which director made the change.') from None
    email = str(actor_data.get('email') or '').strip().lower()
    if not email:
        raise AllocationError('The director needs an email address.')
    try:
        with transaction.atomic():
            actor = upsert_user(actor_id, email, str(actor_data.get('name') or '').strip()[:255], 'director')
    except IntegrityError:
        raise AllocationError('That email belongs to a different Communication Centre account in Events.') from None

    events = {str(event.pk): event for event in Event.objects.select_for_update().filter(pk__in=[c['event_id'] for c in changes])}
    if len(events) != len(changes):
        raise AllocationError('One or more events do not exist.')
    wanted = {pk for change in changes for pk in change['agent_ids']}
    User = get_user_model()
    agents = {user.cc_user_id: user for user in User.objects.filter(cc_user_id__in=wanted, role='agent')}
    if set(agents) != wanted:
        raise AllocationError('Every allocated person must be an agent the Communication Centre has sent.')

    current = allocated(list(events.values()))
    conflicts = [events[c['event_id']].event_name for c in changes
                 if c['expected'] != {'all_agents': events[c['event_id']].allocate_all_agents, 'agent_ids': current[events[c['event_id']].pk]}]
    if conflicts:
        raise AllocationConflict(conflicts)

    changed = 0
    for change in changes:
        event = events[change['event_id']]
        if change['expected'] == {'all_agents': change['all_agents'], 'agent_ids': change['agent_ids']}:
            continue
        services.set_allocation(event, actor, change['all_agents'], [agents[pk].pk for pk in change['agent_ids']], reason=reason)
        changed += 1
    return changed
