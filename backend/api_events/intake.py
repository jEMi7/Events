"""Turns the rows n8n writes into events, people and bookings.

n8n fills eventbrite_events and eventbrite_attendees (see
N8N_DATABASE_HANDOVER.md). This job reads the rows changed since its last run
and creates or updates Event, Person and Registration records; a new booking
also gets a blank call-status row. Staff-owned records — call outcomes, notes,
call-backs, feedback, allocation and history — are never touched.

It runs when the Communication Centre's worker calls
POST /api/v1/integration/sync/ (every cycle, about every five minutes).
"""
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from .keys import event_key, parse_instant, person_key
from .models import AppSetting, Event, EventbriteAttendee, EventbriteEvent, Person, Registration, SyncRun

STATE_KEY = 'eventbrite_intake'
SOURCE = 'eventbrite_intake'
ORIGIN = 'eventbrite'
# Re-read a little before the last watermark: a row stamped by a transaction
# that committed late must not be skipped. Re-reading a row is harmless.
OVERLAP = timedelta(minutes=10)


def _since(state, key):
    value = parse_instant(state.get(key, ''))
    return value - OVERLAP if value else None


def _changed(model, since):
    rows = model.objects.order_by('updated_at', 'id')
    return list(rows.filter(updated_at__gt=since) if since else rows)


def _text(value, limit=None):
    value = (value or '').strip()
    return value[:limit] if limit else value


def import_new_rows():
    """Process changed intake rows. Returns the SyncRun that records the result."""
    setting = AppSetting.objects.filter(key=STATE_KEY).first()
    state = dict(setting.value) if setting else {}
    event_rows = _changed(EventbriteEvent, _since(state, 'events_after'))
    attendee_rows = _changed(EventbriteAttendee, _since(state, 'attendees_after'))
    run = SyncRun.objects.create(source=SOURCE, events_read=len(event_rows), attendees_read=len(attendee_rows))
    counters = {'events_upserted': 0, 'people_upserted': 0, 'bookings_upserted': 0, 'skipped_rows': 0}
    skipped = []
    try:
        with transaction.atomic():
            now = timezone.now()
            events = {}
            for row in event_rows:
                event = _save_event(row, now)
                if event is None:
                    counters['skipped_rows'] += 1
                    skipped.append({'table': 'eventbrite_events', 'id': row.pk, 'reason': 'no event key'})
                    continue
                events[event.master_event_key] = event
            counters['events_upserted'] = len(events)
            people, bookings = set(), set()
            for row in attendee_rows:
                result = _save_attendee(row, events, now)
                if isinstance(result, str):
                    counters['skipped_rows'] += 1
                    skipped.append({'table': 'eventbrite_attendees', 'id': row.pk, 'reason': result})
                    continue
                person, booking = result
                people.add(person.pk)
                bookings.add(booking.pk)
            counters['people_upserted'], counters['bookings_upserted'] = len(people), len(bookings)
            if event_rows:
                state['events_after'] = max(row.updated_at for row in event_rows).isoformat()
            if attendee_rows:
                state['attendees_after'] = max(row.updated_at for row in attendee_rows).isoformat()
            AppSetting.objects.update_or_create(key=STATE_KEY, defaults={'value': state})
    except Exception:
        run.status, run.finished_at = 'failed', timezone.now()
        run.error_message = 'The Eventbrite intake failed and its changes were rolled back.'
        run.save()
        raise
    run.status, run.finished_at = 'success', timezone.now()
    run.detail = {'skipped': skipped[:50]}
    for key, value in counters.items():
        setattr(run, key, value)
    run.save()
    return run


def _find_event(key, start, source_event_id, rename=False):
    """The event this key names. Otherwise, at the same start: the event that already holds this Eventbrite event id
    (it was renamed in Eventbrite), or for a key without a name the only event then. ``rename`` (event rows, which
    carry the current name) moves a renamed event's key, so its bookings and staff work stay with it."""
    event = Event.objects.filter(master_event_key=key).first()
    if event or not start:
        return event
    same_start = Event.objects.filter(start_at=start)
    if source_event_id:
        event = same_start.filter(Q(source_event_id=source_event_id) | Q(registrations__source_event_id=source_event_id)).distinct().first()
    if event is None and '|' not in key:
        only = list(same_start[:2])
        event = only[0] if len(only) == 1 else None
    if event and rename:
        event.master_event_key = key
        event.save(update_fields=['master_event_key', 'updated_at'])
    return event


def _save_event(row, now):
    # Name and start, so two events at the same time stay apart. n8n keys this table by the start alone, so the
    # name comes from the row unless the key carries one (as attendee keys do).
    raw = row.master_event_key or ''
    key = event_key(raw.rpartition('|')[0] or row.event_name, raw, row.start_at.isoformat() if row.start_at else '')
    if not key:
        return None
    start = row.start_at or parse_instant(key)
    end = row.end_at if row.end_at and start and row.end_at >= start else None
    event = _find_event(key, start, _text(row.eventbrite_event_id), rename=bool(row.event_name)) or Event(master_event_key=key)
    for field, value in (('source_event_id', _text(row.eventbrite_event_id)), ('event_name', _text(row.event_name, 512) or 'Untitled event'),
                         ('description', _text(row.description)), ('start_at', start), ('end_at', end),
                         ('timezone', _text(row.timezone, 80)), ('status', _text(row.status, 80)),
                         ('data_origin', ORIGIN), ('last_synced_at', now)):
        setattr(event, field, value)
    event.save()
    return event


def _event_for_attendee(row, events, now):
    # n8n writes attendee keys as "<name>|<start>", the name being the one it chose for a course sold through several
    # accounts (the row's own event_name is that account's title), so the key's name comes first.
    raw = row.master_event_key or ''
    key = event_key(raw.rpartition('|')[0] or row.event_name, raw)
    if not key:
        return None
    start = parse_instant(key)
    event = events.get(key) or _find_event(key, start, _text(row.eventbrite_event_id))
    if event is None:
        # The attendee arrived before its event row; n8n's next run fills in the rest.
        event = Event.objects.create(
            master_event_key=key, event_name=_text(row.event_name, 512) or 'Untitled event',
            source_event_id=_text(row.eventbrite_event_id), start_at=start,
            data_origin=ORIGIN, last_synced_at=now,
        )
    events[key] = event
    return event


def _save_attendee(row, events, now):
    """Returns (person, booking), or a short reason when the row is skipped."""
    event = _event_for_attendee(row, events, now)
    if event is None:
        return 'no event key'
    email = _text(row.attendee_email, 254)
    fields = {'email': email, 'source_attendee_id': _text(row.eventbrite_attendee_id), 'full_name': _text(row.attendee_name), 'phone': _text(row.phone)}
    identity = person_key(fields)
    if not identity:
        return 'no email, attendee id, name or phone'

    defaults = {'data_origin': ORIGIN, 'last_synced_at': now}
    for field, value in (('full_name', _text(row.attendee_name, 255)), ('first_name', _text(row.first_name, 255)),
                         ('phone', _text(row.phone, 80)), ('job_title', _text(row.job_title, 255)),
                         ('source_attendee_id', fields['source_attendee_id'])):
        if value:
            defaults[field] = value
    # An email already held by another person record would break uniqueness;
    # keep the booking and leave the address with its existing owner.
    if email and '@' in email and not Person.objects.filter(email__iexact=email).exclude(identity_key=identity).exists():
        defaults['email'] = email
    person, _ = Person.objects.update_or_create(identity_key=identity, defaults=defaults)

    if row.zoom_link and not event.meeting_url:
        event.meeting_url = _text(row.zoom_link, 2048)
        event.save(update_fields=['meeting_url', 'updated_at'])

    source_fields = {
        'booking_status': _text(row.booking_status, 80),
        'source_event_id': _text(row.eventbrite_event_id),
        'source_attendee_id': fields['source_attendee_id'],
        'source_account': _text(row.source_account),
        'meeting_url': _text(row.zoom_link, 2048),
        'data_origin': ORIGIN,
        'last_synced_at': now,
    }
    # One booking per person per event, even when two Eventbrite accounts sold it.
    booking = Registration.objects.filter(event=event, person=person).first()
    if booking:
        for field, value in source_fields.items():
            setattr(booking, field, value)
        booking.save()
        return person, booking
    booking_key = _text(row.attendee_unique_key or row.attendee_dedupe_key, 1024).lower()
    if Registration.objects.filter(booking_key=booking_key).exists():
        booking_key = _text(row.attendee_dedupe_key, 1024).lower()
    try:
        with transaction.atomic():
            booking = Registration.objects.create(booking_key=booking_key, event=event, person=person, **source_fields)
    except IntegrityError:
        return 'booking key already belongs to another booking'
    return person, booking
