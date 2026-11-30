"""The reminder emails n8n sent for an event, per booking (the event page's Emails & Reminders tab).

The n8n "Eventbrite Events" workflow sends two reminders by Gmail and stamps each on its own row in
``eventbrite_attendees``: ``reminder_day_before_sent_at`` (the previous London calendar day) and
``reminder_two_hours_sent_at`` (two hours before the start). Only when each was sent is kept, not the email itself.
A booking's rows are found by its Eventbrite attendee id, or by its email on the event's London date (one person
booked through two Eventbrite accounts has two rows); the latest stamp of each kind counts.
"""
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import Q
from django.db.models.functions import Lower

from .models import EventbriteAttendee

KINDS = (
    ('day_before', 'Day-before reminder', 'reminder_day_before_sent_at'),
    ('two_hours', '2-hour reminder', 'reminder_two_hours_sent_at'),
)


def _iso(value):
    return value.isoformat() if value else None


def event_reminders(event):
    bookings = list(event.registrations.select_related('person', 'status').order_by('person__full_name'))
    day = event.start_at.astimezone(ZoneInfo(settings.EVENTS_TIME_ZONE)).date() if event.start_at else None
    ids = {booking.source_attendee_id for booking in bookings if booking.source_attendee_id}
    emails = {booking.person.email_normalised for booking in bookings if booking.person.email_normalised}
    query = Q(eventbrite_attendee_id__in=ids)
    if day and emails:
        query |= Q(event_date=day, email_lower__in=emails)
    rows = list(EventbriteAttendee.objects.annotate(email_lower=Lower('attendee_email')).filter(query)) if ids or emails else []

    by_id, by_email = {}, {}
    for row in rows:
        if row.eventbrite_attendee_id:
            by_id.setdefault(row.eventbrite_attendee_id, []).append(row)
        if row.attendee_email and row.event_date == day:
            by_email.setdefault(row.attendee_email.strip().lower(), []).append(row)

    result = []
    for booking in bookings:
        own = {row.pk: row for row in by_id.get(booking.source_attendee_id, []) + by_email.get(booking.person.email_normalised, [])}
        entry = {'booking_id': str(booking.pk), 'name': booking.person.full_name, 'email': booking.person.email,
                 'booking_status': booking.booking_status, 'found': bool(own)}
        for key, _, field in KINDS:
            stamps = [getattr(row, field) for row in own.values() if getattr(row, field)]
            entry[f'{key}_sent_at'] = _iso(max(stamps)) if stamps else None
        result.append(entry)
    return {
        'kinds': [{'key': key, 'label': label, 'sent': sum(1 for entry in result if entry[f'{key}_sent_at'])} for key, label, _ in KINDS],
        'bookings': result,
    }
