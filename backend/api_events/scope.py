"""What each user may see and change.

Directors see everything. Agents see only the events allocated to them (or to
all agents) whose confirmation or feedback window is open right now, and the
people, bookings, notes, call-backs and history that belong to those events.
Every agent-facing queryset goes through here, so a hand-typed URL for any
other record returns 404.
"""
from django.db.models import Q

from . import windows
from .models import ActivityLog, CallbackTask, ContactNote, Event, EventCall, FeedbackCall, OperationalStatus, Person, Registration


def is_director(user):
    return bool(getattr(user, 'is_director', False))


def event_ids(user):
    """None for directors (no limit), otherwise the agent's open event ids."""
    if is_director(user):
        return None
    return list(windows.agent_event_phases(user).keys())


def events(user, queryset=None):
    queryset = Event.objects.all() if queryset is None else queryset
    ids = event_ids(user)
    return queryset if ids is None else queryset.filter(pk__in=ids)


def bookings(user, queryset=None):
    queryset = Registration.objects.all() if queryset is None else queryset
    ids = event_ids(user)
    return queryset if ids is None else queryset.filter(event_id__in=ids)


def people(user, queryset=None):
    queryset = Person.objects.all() if queryset is None else queryset
    ids = event_ids(user)
    return queryset if ids is None else queryset.filter(registrations__event_id__in=ids).distinct()


def statuses(user, queryset=None):
    queryset = OperationalStatus.objects.all() if queryset is None else queryset
    ids = event_ids(user)
    return queryset if ids is None else queryset.filter(booking__event_id__in=ids)


def notes(user, queryset=None):
    queryset = ContactNote.objects.all() if queryset is None else queryset
    ids = event_ids(user)
    return queryset if ids is None else queryset.filter(Q(booking__event_id__in=ids) | Q(event_id__in=ids))


def callbacks(user, queryset=None):
    queryset = CallbackTask.objects.all() if queryset is None else queryset
    ids = event_ids(user)
    return queryset if ids is None else queryset.filter(booking__event_id__in=ids)


def activities(user, queryset=None):
    queryset = ActivityLog.objects.all() if queryset is None else queryset
    ids = event_ids(user)
    return queryset if ids is None else queryset.filter(Q(booking__event_id__in=ids) | Q(event_id__in=ids))


def calls(user, queryset=None):
    queryset = EventCall.objects.all() if queryset is None else queryset
    ids = event_ids(user)
    return queryset if ids is None else queryset.filter(booking__event_id__in=ids)


def feedback(user, queryset=None):
    queryset = FeedbackCall.objects.all() if queryset is None else queryset
    ids = event_ids(user)
    return queryset if ids is None else queryset.filter(booking__event_id__in=ids)
