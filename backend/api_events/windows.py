"""When agents call.

- Confirmation calls open EVENTS_CALL_DAYS_BEFORE calendar days before the
  event (local time, from midnight). If that day is a weekend or holiday, they
  open on the working day before it instead: a Monday event opens on Friday.
  They close when the event starts.
- Optional feedback calls open when the event starts and stay open until
  EVENTS_FEEDBACK_DAYS after it ends. A feedback answer can only be recorded
  once the event has ended.
"""
import logging
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from .models import Event

logger = logging.getLogger(__name__)

CONFIRMATION = 'confirmation'
FEEDBACK = 'feedback'
CANCELLED_EVENT_STATUSES = {'canceled', 'cancelled'}


def local_zone():
    return ZoneInfo(settings.EVENTS_TIME_ZONE)


@lru_cache(maxsize=4)
def _holidays(values):
    days = set()
    for value in values:
        try:
            days.add(date.fromisoformat(value))
        except ValueError:
            logger.warning('Ignoring EVENTS_HOLIDAYS entry that is not an ISO date.')
    return frozenset(days)


def holidays():
    return _holidays(tuple(settings.EVENTS_HOLIDAYS))


def is_working_day(day):
    return day.weekday() < 5 and day not in holidays()


def confirmation_opens_at(start_at):
    zone = local_zone()
    day = start_at.astimezone(zone).date() - timedelta(days=settings.EVENTS_CALL_DAYS_BEFORE)
    while not is_working_day(day):
        day -= timedelta(days=1)
    return datetime.combine(day, time.min, tzinfo=zone)


def ended_at(event):
    return event.end_at or event.start_at


def feedback_closes_at(event):
    return ended_at(event) + timedelta(days=settings.EVENTS_FEEDBACK_DAYS)


def is_cancelled(event):
    return (event.status or '').strip().lower() in CANCELLED_EVENT_STATUSES


def phase(event, now=None):
    """'confirmation', 'feedback' or None for an event at this moment."""
    if not event.start_at or is_cancelled(event):
        return None
    now = now or timezone.now()
    if confirmation_opens_at(event.start_at) <= now < event.start_at:
        return CONFIRMATION
    if event.start_at <= now < feedback_closes_at(event):
        return FEEDBACK
    return None


def feedback_open(event, now=None):
    """A feedback answer can be recorded: the event is over and the window still open."""
    now = now or timezone.now()
    return bool(event.start_at) and not is_cancelled(event) and ended_at(event) <= now < feedback_closes_at(event)


def candidate_events(now):
    """Events whose windows could be open now; the exact check is phase()."""
    # Weekend and holiday shifts move an opening back by a few days at most.
    latest_start = now + timedelta(days=settings.EVENTS_CALL_DAYS_BEFORE + 7)
    # Long events still count from their end, so look further back than the window.
    earliest_start = now - timedelta(days=settings.EVENTS_FEEDBACK_DAYS + 31)
    return Event.objects.filter(start_at__gte=earliest_start, start_at__lte=latest_start)


def agent_event_phases(agent, now=None):
    """{event_id: phase} for the events this agent may work on right now."""
    now = now or timezone.now()
    events = candidate_events(now).filter(Q(allocate_all_agents=True) | Q(allocations__agent=agent)).distinct()
    result = {}
    for event in events:
        current = phase(event, now)
        if current:
            result[event.pk] = current
    return result
