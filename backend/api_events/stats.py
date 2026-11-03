"""Call, outcome and feedback figures, in total and per agent.

One definition for the director's Dashboard and Reports and for each agent's
own numbers (My calls, and the Communication Centre's Today page):

- calls: Zoom calls made from Events (each press of Call), answered as Zoom
  reported it once the Communication Centre matched the call, and talk time;
- contacted / confirmed / declined: bookings whose latest call outcome was
  recorded by that person (an Undo takes it back off; a later outcome by
  someone else moves it to them);
- feedback: after-event feedback calls answered, and their average rating.

Figures are either for a set of events (Dashboard and Reports: the events in
the chosen range) or for a period of time (an agent's day and week).
"""
from datetime import datetime, time, timedelta

from django.contrib.auth import get_user_model
from django.db.models import Avg, Count, Q, Sum
from django.utils import timezone

from . import windows
from .models import EventCall, FeedbackCall, OperationalStatus

DECLINED = ('declined', 'cancelled')
LATEST_COMMENTS = 20


def percent(part, whole):
    return round(part / whole * 100, 1) if whole else 0


def _limit(queryset, event_path, time_field, events, since, until):
    if events is not None:
        queryset = queryset.filter(**{f'{event_path}__in': events})
    if since is not None:
        queryset = queryset.filter(**{f'{time_field}__gte': since})
    if until is not None:
        queryset = queryset.filter(**{f'{time_field}__lt': until})
    return queryset


def _sources(events=None, since=None, until=None):
    return (
        _limit(EventCall.objects.all(), 'booking__event', 'dialled_at', events, since, until),
        _limit(OperationalStatus.objects.filter(last_contacted_by__isnull=False), 'booking__event', 'last_contacted_at', events, since, until),
        _limit(FeedbackCall.objects.filter(called_by__isnull=False), 'booking__event', 'called_at', events, since, until),
    )


CALL_FIGURES = dict(dialled=Count('pk'), answered=Count('pk', filter=Q(result='answered')),
                    talk_seconds=Sum('duration_seconds', filter=Q(result='answered')))
OUTCOME_FIGURES = dict(contacted=Count('pk'), confirmed=Count('pk', filter=Q(attendance_intent='confirmed')),
                       declined=Count('pk', filter=Q(attendance_intent__in=DECLINED)))
FEEDBACK_FIGURES = dict(feedback=Count('pk', filter=Q(outcome='answered')), average_rating=Avg('rating', filter=Q(outcome='answered')))


def _clean(calls, outcomes, feedback):
    rating = feedback.get('average_rating')
    return {
        'dialled': calls.get('dialled') or 0, 'answered': calls.get('answered') or 0, 'talk_seconds': calls.get('talk_seconds') or 0,
        'answer_rate': percent(calls.get('answered') or 0, calls.get('dialled') or 0),
        'contacted': outcomes.get('contacted') or 0, 'confirmed': outcomes.get('confirmed') or 0, 'declined': outcomes.get('declined') or 0,
        'confirmed_rate': percent(outcomes.get('confirmed') or 0, outcomes.get('contacted') or 0),
        'feedback': feedback.get('feedback') or 0, 'average_rating': round(rating, 2) if rating is not None else None,
    }


def figures(events=None, since=None, until=None, person=None):
    calls, outcomes, feedback = _sources(events, since, until)
    if person is not None:
        calls, outcomes, feedback = calls.filter(agent=person), outcomes.filter(last_contacted_by=person), feedback.filter(called_by=person)
    return _clean(calls.aggregate(**CALL_FIGURES), outcomes.aggregate(**OUTCOME_FIGURES), feedback.aggregate(**FEEDBACK_FIGURES))


def by_person(events=None, since=None, until=None):
    """The same figures for everyone who called, recorded an outcome or took feedback, most talk time first."""
    calls, outcomes, feedback = _sources(events, since, until)
    rows = {}
    parts = ((calls, 'agent_id', CALL_FIGURES), (outcomes, 'last_contacted_by_id', OUTCOME_FIGURES), (feedback, 'called_by_id', FEEDBACK_FIGURES))
    for index, (source, key, values) in enumerate(parts):
        for row in source.values(key).annotate(**values).order_by():
            rows.setdefault(row.pop(key), [{}, {}, {}])[index] = row
    people = get_user_model().objects.in_bulk(list(rows))
    result = []
    for pk, parts in rows.items():
        user = people.get(pk)
        result.append({'id': str(pk), 'name': (user.full_name or user.email) if user else 'Former user',
                       'role': user.role if user else '', **_clean(*parts)})
    return sorted(result, key=lambda row: (-row['talk_seconds'], -row['dialled'], row['name']))


def feedback_report(events):
    """After-event feedback for these events: outcomes, the spread of ratings and the latest comments."""
    calls = FeedbackCall.objects.filter(booking__event__in=events)
    outcomes = dict(calls.values_list('outcome').annotate(count=Count('pk')).order_by())
    answered = calls.filter(outcome='answered')
    spread = dict(answered.exclude(rating__isnull=True).values_list('rating').annotate(count=Count('pk')).order_by())
    average = answered.aggregate(value=Avg('rating'))['value']
    comments = answered.exclude(comment='').select_related('booking__event', 'booking__person', 'called_by').order_by('-called_at')[:LATEST_COMMENTS]
    return {
        'answered': outcomes.get('answered', 0), 'no_answer': outcomes.get('no_answer', 0), 'declined': outcomes.get('declined', 0),
        'average_rating': round(average, 2) if average is not None else None,
        'ratings': [{'rating': rating, 'count': spread.get(rating, 0)} for rating in range(1, 6)],
        'comments': [{
            'id': str(item.pk), 'event_id': str(item.booking.event_id), 'event_name': item.booking.event.event_name,
            'person_name': item.booking.person.full_name, 'rating': item.rating, 'comment': item.comment, 'called_at': item.called_at,
            'called_by': (item.called_by.full_name or item.called_by.email) if item.called_by else '',
        } for item in comments],
    }


def my_numbers(user, now=None):
    """This person's own figures: today, this week (from Monday) and last week, in local time."""
    now = now or timezone.now()
    zone = windows.local_zone()
    today = datetime.combine(now.astimezone(zone).date(), time.min, tzinfo=zone)
    week = today - timedelta(days=today.weekday())
    return {
        'today': figures(since=today, person=user),
        'this_week': figures(since=week, person=user),
        'last_week': figures(since=week - timedelta(days=7), until=week, person=user),
    }
