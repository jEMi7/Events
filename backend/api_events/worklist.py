"""Who has calls to make, for which events, and how many are left.

Used by the agents' "My calls" page, the Communication Centre's Today page and
the director summary, so all three always agree.
"""
from datetime import timedelta

from django.conf import settings
from django.db.models import Avg, Count, Q, Sum
from django.utils import timezone

from . import windows
from .models import Event, EventCall, FeedbackCall, Registration

# Eventbrite attendee states that mean "nobody to call any more".
INACTIVE_BOOKING_STATUSES = ('not attending', 'deleted', 'cancelled', 'canceled', 'refunded', 'transferred')
PENDING_INTENTS = ('not_contacted', 'maybe', 'no_answer', 'call_back')


def active_bookings(queryset=None):
    queryset = Registration.objects.all() if queryset is None else queryset
    inactive = Q()
    for status in INACTIVE_BOOKING_STATUSES:
        inactive |= Q(booking_status__iexact=status)
    return queryset.exclude(inactive)


def counts_by_event(event_ids):
    rows = active_bookings(Registration.objects.filter(event_id__in=event_ids)).values('event_id').annotate(
        booked=Count('pk'),
        to_call=Count('pk', filter=Q(status__attendance_intent__in=PENDING_INTENTS)),
        confirmed=Count('pk', filter=Q(status__attendance_intent='confirmed')),
        declined=Count('pk', filter=Q(status__attendance_intent__in=('declined', 'cancelled'))),
        attended=Count('pk', filter=Q(status__actual_attendance='attended')),
        absent=Count('pk', filter=Q(status__actual_attendance='absent')),
        feedback_recorded=Count('pk', filter=Q(feedback__isnull=False)),
    )
    empty = dict(booked=0, to_call=0, confirmed=0, declined=0, attended=0, absent=0, feedback_recorded=0)
    result = {pk: dict(empty) for pk in event_ids}
    for row in rows:
        result[row.pop('event_id')] = row
    return result


def event_phases(user, now):
    if user.is_director:
        return {event.pk: current for event in windows.candidate_events(now) if (current := windows.phase(event, now))}
    return windows.agent_event_phases(user, now)


def tasks_for(user, now=None):
    """The open confirmation and feedback work this user can see, soonest first."""
    now = now or timezone.now()
    phases = event_phases(user, now)
    events = Event.objects.filter(pk__in=phases).annotate(agent_count=Count('allocations')).order_by('start_at', 'id')
    counts = counts_by_event(list(phases))
    tasks = []
    for event in events:
        current = phases[event.pk]
        tasks.append({
            'event_id': str(event.pk),
            'event_name': event.event_name,
            'start_at': event.start_at,
            'end_at': event.end_at,
            'meeting_url': event.meeting_url,
            'phase': current,
            # Confirmation calls are the day's required task; feedback calls are optional.
            'required': current == windows.CONFIRMATION,
            'calls_open_at': windows.confirmation_opens_at(event.start_at),
            'feedback_open': windows.feedback_open(event, now),
            'feedback_closes_at': windows.feedback_closes_at(event),
            'allocation': {'all_agents': event.allocate_all_agents, 'agents': event.agent_count},
            'path': f'/events/{event.pk}',
            **counts[event.pk],
        })
    return tasks


def percent(part, whole):
    return round(part / whole * 100, 1) if whole else 0


def call_stats(since):
    """Zoom calls made from Events since then: in total and per agent (answered as Zoom reported it)."""
    calls = EventCall.objects.filter(dialled_at__gte=since)
    figures = dict(dialled=Count('pk'), answered=Count('pk', filter=Q(result='answered')), talk_seconds=Sum('duration_seconds', filter=Q(result='answered')))
    total = calls.aggregate(**figures)
    by_agent = calls.values('agent__full_name').annotate(**figures).order_by('-talk_seconds', 'agent__full_name')
    clean = lambda row: {'dialled': row['dialled'], 'answered': row['answered'], 'talk_seconds': row['talk_seconds'] or 0,
                         'answer_rate': percent(row['answered'], row['dialled'])}
    return {**clean(total), 'by_agent': [{'name': row['agent__full_name'], **clean(row)} for row in by_agent]}


def director_summary(now=None):
    """The small figures shown on the Communication Centre director overview."""
    now = now or timezone.now()
    upcoming = [event for event in Event.objects.filter(start_at__gte=now, start_at__lt=now + timedelta(days=7)) if not windows.is_cancelled(event)]
    upcoming_counts = counts_by_event([event.pk for event in upcoming])
    booked = sum(c['booked'] for c in upcoming_counts.values())
    confirmed = sum(c['confirmed'] for c in upcoming_counts.values())
    contacted = booked - sum(c['to_call'] for c in upcoming_counts.values())

    open_now = [event for event in windows.candidate_events(now) if windows.phase(event, now) == windows.CONFIRMATION]
    open_counts = counts_by_event([event.pk for event in open_now])
    unallocated = [event for event in open_now if not event.allocate_all_agents and not event.allocations.exists()]

    finished = [event for event in Event.objects.filter(start_at__lt=now).order_by('-start_at')[:20] if windows.ended_at(event) <= now and not windows.is_cancelled(event)]
    last_event = None
    if finished:
        event = finished[0]
        stats = counts_by_event([event.pk])[event.pk]
        last_event = {
            'event_id': str(event.pk), 'event_name': event.event_name, 'start_at': event.start_at,
            'booked': stats['booked'], 'attended': stats['attended'], 'absent': stats['absent'],
            'show_up_rate': percent(stats['attended'], stats['attended'] + stats['absent']),
        }

    recent_feedback = FeedbackCall.objects.filter(called_at__gte=now - timedelta(days=30), outcome='answered')
    feedback = recent_feedback.aggregate(count=Count('pk'), average_rating=Avg('rating'))

    return {
        'upcoming_7_days': {
            'events': len(upcoming), 'booked': booked,
            'contacted_rate': percent(contacted, booked), 'confirmed_rate': percent(confirmed, booked),
        },
        'calls_open_now': [
            {'event_id': str(event.pk), 'event_name': event.event_name, 'start_at': event.start_at,
             'to_call': open_counts[event.pk]['to_call'], 'booked': open_counts[event.pk]['booked']}
            for event in sorted(open_now, key=lambda e: e.start_at)
        ],
        'unallocated_events': [{'event_id': str(event.pk), 'event_name': event.event_name, 'start_at': event.start_at} for event in unallocated],
        'last_event': last_event,
        'feedback_30_days': {
            'answered': feedback['count'],
            'average_rating': round(feedback['average_rating'], 2) if feedback['average_rating'] is not None else None,
        },
        'feedback_window_days': settings.EVENTS_FEEDBACK_DAYS,
        'calls_7_days': call_stats(now - timedelta(days=7)),
    }
