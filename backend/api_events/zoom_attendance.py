"""Who attended each event, from Zoom's participant report.

The Communication Centre holds the Zoom credentials, as it does for calls:

1. Each sync, Events lists the events whose report it still needs
   (``meetings_to_check``, in the sync response): ended at least an hour ago,
   with a Zoom link, not yet fetched (or due the next-day refresh, or a retry).
2. The Communication Centre finds that day's occurrence of the meeting, reads
   every participant row (Zoom's "Meeting and webinar history" > Participants)
   and posts it to ``integration/zoom-attendance/`` (``apply_reports``).
3. Here the rows are joined per person (rejoins and second devices are one
   person, waiting-room time is left out), matched to a booking by email, then
   by name, and each booking is marked attended (in the meeting at all) or
   absent. Under SHORT_STAY_MINUTES (minutes rounded up as Zoom's own report
   shows them) is still attended, flagged ``short`` for the pages to warn about.
   A mark a person set by hand is never changed. Joiners with a staff email
   (EVENTS_STAFF_EMAIL_DOMAINS) are the host or colleagues, never attendees.

``rematch`` runs step 3 again on the joiners already stored (management command
rematch_zoom_attendance), so a matching change reaches events read before it.

Rows that match no booking stay listed on the event for a director to link.
"""
import re
from collections import Counter
import unicodedata
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Prefetch, Q
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from . import services
from .keys import parse_instant
from .models import (
    ActualAttendance, AttendanceSource, Event, Registration, ZoomAttendanceCheck, ZoomCheckStatus, ZoomMatch, ZoomParticipant,
)
from .worklist import INACTIVE_BOOKING_STATUSES

# Anyone who joined attended; a stay shorter than this is shown with a warning.
SHORT_STAY_MINUTES = 10
# Zoom's report is ready shortly after a meeting ends; first asked 10 minutes after the scheduled end, and read once
# more the next day (late joiners, an overrun, the cloud recording).
FIRST_CHECK_AFTER = timedelta(minutes=10)
REFRESH_AFTER = timedelta(hours=24)
# A meeting Zoom cannot find yet (its report not ready) is asked about again every RETRY_EVERY (each worker cycle)
# until GIVE_UP_AFTER; a refusal until LOOKBACK.
RETRY_EVERY = timedelta(minutes=5)
GIVE_UP_AFTER = timedelta(days=3)
LOOKBACK = timedelta(days=14)
# Events without an end time are taken to last this long.
DEFAULT_LENGTH = timedelta(hours=3)
CHECK_LIMIT = 10
MAX_ROWS = 5000
# zoom.us/j/<id>, /w/<id> (webinar), /wc/join/<id>, /s/<id> (host start link), on any Zoom subdomain.
RECORDING_URL = re.compile(r'^https://(?:[a-z0-9-]+\.)*zoom\.us/', re.IGNORECASE)
MEETING_ID = re.compile(r'^https://(?:[a-z0-9-]+\.)*zoom\.us/(?:j|w|s|wc/join|wc)/(\d{9,12})(?:[/?#]|$)', re.IGNORECASE)


def meeting_id(url):
    match = MEETING_ID.match(str(url or '').strip())
    return match.group(1) if match else ''


def event_meeting_id(event, bookings=None):
    """The Zoom meeting the event ran on: the one most of its active bookings link to (the link attendees were sent),
    else the event's own. The event keeps the first link it was synced with, so a link changed later reaches only
    the bookings. A tie keeps the event's own link when it is among the most common."""
    bookings = event.registrations.all() if bookings is None else bookings
    counts = Counter(meeting_id(b.meeting_url) for b in bookings
                     if (b.booking_status or '').strip().lower() not in INACTIVE_BOOKING_STATUSES)
    counts.pop('', None)
    own = meeting_id(event.meeting_url)
    if not counts:
        return own
    top = max(counts.values())
    return own if counts.get(own) == top else counts.most_common(1)[0][0]


def event_end(event):
    return event.end_at or (event.start_at + DEFAULT_LENGTH if event.start_at else None)


def is_due(event, check, now):
    end = event_end(event)
    if not end or now < end + FIRST_CHECK_AFTER:
        return False
    if check is None:
        return True
    if check.status == ZoomCheckStatus.FETCHED:
        return now >= end + REFRESH_AFTER and (check.fetched_at is None or check.fetched_at < end + REFRESH_AFTER)
    if check.checked_at > now - RETRY_EVERY:
        return False
    # A refusal (a missing scope, a changed secret) is ours to fix, so it is retried for the whole LOOKBACK; a meeting
    # Zoom does not know is given up after GIVE_UP_AFTER.
    return check.status == ZoomCheckStatus.FAILED or now < end + GIVE_UP_AFTER


def meetings_to_check(now=None):
    """[{event_id, meeting_id, start_at, end_at}] for the Communication Centre to read from Zoom."""
    now = now or timezone.now()
    links = Prefetch('registrations', queryset=Registration.objects.only('event_id', 'meeting_url', 'booking_status'))
    events = (Event.objects.filter(Q(meeting_url__gt='') | Q(registrations__meeting_url__gt=''))
              .filter(start_at__gte=now - LOOKBACK, start_at__lte=now - FIRST_CHECK_AFTER).distinct()
              .select_related('zoom_check').prefetch_related(links).order_by('start_at'))
    due = []
    for event in events:
        meeting = event_meeting_id(event)
        check = getattr(event, 'zoom_check', None)
        # A link corrected after a read means a different meeting: read it again, once the event is due at all.
        moved = check is not None and check.meeting_id and check.meeting_id != meeting
        if meeting and (is_due(event, check, now) or (moved and is_due(event, None, now))):
            due.append({'event_id': str(event.pk), 'meeting_id': meeting, 'start_at': event.start_at.isoformat(),
                        'end_at': event_end(event).isoformat()})
        if len(due) == CHECK_LIMIT:
            break
    return due


# --- The report, joined per person -------------------------------------------------------------------------------

def normalise_name(value):
    text = unicodedata.normalize('NFKD', str(value or '')).encode('ascii', 'ignore').decode().lower()
    return ' '.join(re.sub(r'[^a-z0-9]+', ' ', text).split())


def _text(value, limit):
    return value.strip()[:limit] if isinstance(value, str) else ''


def _rows(value):
    """The well-formed participant rows Zoom gave (name or email, and a join time)."""
    if not isinstance(value, list):
        raise ValidationError({'participants': '"participants" must be a list.'})
    rows = []
    for item in value[:MAX_ROWS]:
        if not isinstance(item, dict):
            continue
        name, email = _text(item.get('name'), 255), _text(item.get('user_email'), 255).lower()
        join = parse_instant(item['join_time']) if isinstance(item.get('join_time'), str) else None
        leave = parse_instant(item['leave_time']) if isinstance(item.get('leave_time'), str) else None
        if not (name or email) or join is None:
            continue
        if leave is not None and leave < join:
            leave = join
        duration = item.get('duration')
        rows.append({
            'name': name, 'email': email, 'join': join, 'leave': leave,
            'seconds': duration if isinstance(duration, int) and not isinstance(duration, bool) and duration >= 0 else None,
            'waiting_room': item.get('status') == 'in_waiting_room',
            'internal': item['internal_user'] if isinstance(item.get('internal_user'), bool) else None,
        })
    return rows


def minutes(seconds):
    """Whole minutes, rounded up as Zoom's participant report shows them (9 min 52 s is 10)."""
    return -(-seconds // 60)


def staff_email(email):
    domain = email.rsplit('@', 1)[1].lower() if '@' in (email or '') else ''
    return bool(domain) and domain in settings.EVENTS_STAFF_EMAIL_DOMAINS


def identity(row):
    return f"email:{row['email']}" if row['email'] else f"name:{normalise_name(row['name'])}"


def union_seconds(sessions):
    """Seconds covered by the sessions' join-to-leave spans, overlaps counted once; waiting-room time left out."""
    spans = sorted((parse_instant(item['join']), parse_instant(item['leave'])) for item in sessions
                   if not item.get('waiting_room') and item.get('join') and item.get('leave'))
    total, current_start, current_end = 0, None, None
    for start, end in spans:
        if start is None or end is None:
            continue
        if current_end is None or start > current_end:
            if current_end is not None:
                total += (current_end - current_start).total_seconds()
            current_start, current_end = start, end
        else:
            current_end = max(current_end, end)
    if current_end is not None:
        total += (current_end - current_start).total_seconds()
    return int(total)


def people(rows):
    """Rows joined per person: {identity_key: {name, email, guest, first_join_at, last_leave_at, seconds, sessions}}."""
    grouped = {}
    for row in rows:
        key = identity(row)
        if key in ('name:', 'email:'):
            continue
        person = grouped.setdefault(key, {'name': '', 'email': row['email'], 'guest': None, 'sessions': []})
        person['name'] = person['name'] or row['name']
        if row['internal'] is not None:
            # Anyone in the account (the host, colleagues) is not a guest, whichever device they used.
            person['guest'] = (person['guest'] is not False) and not row['internal']
        person['sessions'].append({'join': row['join'].isoformat(), 'leave': row['leave'].isoformat() if row['leave'] else None,
                                   'seconds': row['seconds'], 'waiting_room': row['waiting_room']})
    for person in grouped.values():
        if staff_email(person['email']):
            person['guest'] = False
        person['sessions'].sort(key=lambda item: item['join'])
        joins = [parse_instant(item['join']) for item in person['sessions']]
        leaves = [parse_instant(item['leave']) for item in person['sessions'] if item['leave']]
        person['first_join_at'] = min(joins)
        person['last_leave_at'] = max(leaves) if leaves else None
        person['seconds'] = union_seconds(person['sessions'])
    return grouped


# --- Matching and marking ----------------------------------------------------------------------------------------

def _unique(index, key, booking):
    if key:
        index.setdefault(key, set()).add(booking.pk)


def email_local(email):
    """The part before @, when long enough to name one person (not info@, hr@)."""
    local = email.split('@', 1)[0] if '@' in (email or '') else ''
    return local if len(local) >= 5 else ''


def shortened(zoom_tokens, booking_tokens):
    """A Zoom name that shortens the booked one: "Feyi A" for "Feyisetan Asedeko", "Antje" for "Antje Heldt".
    The first word must start the booked first name (3+ letters, or 4+ alone); a last word must start the booked
    last name."""
    if not zoom_tokens or not booking_tokens or len(zoom_tokens) > len(booking_tokens):
        return False
    first = zoom_tokens[0]
    if len(first) < (4 if len(zoom_tokens) == 1 else 3) or not booking_tokens[0].startswith(first):
        return False
    return len(zoom_tokens) == 1 or (len(booking_tokens) > 1 and booking_tokens[-1].startswith(zoom_tokens[-1]))


def matcher(bookings):
    """A function from a joiner (email, name) to (booking id, how). Only a match to exactly one booking counts, in
    this order: the same email; the same email before the @ (another provider); the same name, in any order; a
    shortened name."""
    by_email, by_local, by_name, by_tokens, names = {}, {}, {}, {}, []
    for booking in bookings:
        _unique(by_email, booking.person.email_normalised, booking)
        _unique(by_local, email_local(booking.person.email_normalised), booking)
        name = normalise_name(booking.person.full_name)
        _unique(by_name, name, booking)
        _unique(by_tokens, ' '.join(sorted(name.split())), booking)
        names.append((booking.pk, name.split()))

    def match(email, name):
        email = (email or '').lower()
        if email and len(by_email.get(email, ())) == 1:
            return next(iter(by_email[email])), ZoomMatch.EMAIL
        local = email_local(email)
        if local and len(by_local.get(local, ())) == 1:
            return next(iter(by_local[local])), ZoomMatch.EMAIL
        name = normalise_name(name)
        for index, key in ((by_name, name), (by_tokens, ' '.join(sorted(name.split())))):
            if key and len(index.get(key, ())) == 1:
                return next(iter(index[key])), ZoomMatch.NAME
        candidates = {pk for pk, tokens in names if shortened(name.split(), tokens)}
        if len(candidates) == 1:
            return next(iter(candidates)), ZoomMatch.NAME
        return None, ZoomMatch.NONE
    return match


def assign(participant, match):
    """Match a joiner to a booking, unless a director linked it; the host and staff are never matched."""
    if participant.match == ZoomMatch.MANUAL:
        return
    if participant.guest is False:
        participant.booking_id, participant.match = None, ZoomMatch.NONE
    else:
        participant.booking_id, participant.match = match(participant.email, participant.name)


def inactive(booking):
    return (booking.booking_status or '').strip().lower() in INACTIVE_BOOKING_STATUSES


def booking_seconds(participants):
    return union_seconds([session for participant in participants for session in participant.sessions])


def mark(booking_ids, event):
    """Attended (in the meeting at all) or absent, for each booking whose mark is not a person's.
    Only once the event's report was fetched. Returns how many marks changed."""
    check = ZoomAttendanceCheck.objects.filter(event=event).first()
    if not check or check.status != ZoomCheckStatus.FETCHED:
        return 0
    changed = 0
    linked = {}
    for participant in ZoomParticipant.objects.filter(event=event, booking_id__in=booking_ids):
        linked.setdefault(participant.booking_id, []).append(participant)
    for booking in Registration.objects.filter(pk__in=booking_ids, event=event).order_by('pk'):
        seconds = booking_seconds(linked.get(booking.pk, []))
        if not seconds and inactive(booking):
            continue
        attendance = ActualAttendance.ATTENDED if seconds > 0 else ActualAttendance.ABSENT
        with transaction.atomic():
            state = services.locked_status(booking)
            if state.attendance_source == AttendanceSource.MANUAL:
                continue
            if state.actual_attendance == attendance and state.attendance_source == AttendanceSource.ZOOM:
                continue
            before = services.snapshot(state)
            state.actual_attendance, state.attendance_source = attendance, AttendanceSource.ZOOM
            services.save_state(state, None, 'attendance_from_zoom', before,
                                {'attendance': attendance, 'previous': before['actual_attendance'], 'minutes': minutes(seconds)})
        changed += 1
    return changed


# --- What the Communication Centre posts -------------------------------------------------------------------------

def apply_reports(reports, now=None):
    """Store the Communication Centre's reads. Unknown events and malformed entries are skipped. Returns
    {'applied': n, 'marked': n}."""
    if not isinstance(reports, list):
        raise ValidationError({'reports': '"reports" must be a list.'})
    now = now or timezone.now()
    applied = marked = 0
    for item in reports:
        if not isinstance(item, dict) or item.get('status') not in ZoomCheckStatus.values:
            continue
        try:
            event = Event.objects.filter(pk=uuid.UUID(str(item.get('event_id')))).first()
        except ValueError:
            continue
        if event is None:
            continue
        marked += _apply(event, item, now)
        applied += 1
    return {'applied': applied, 'marked': marked}


@transaction.atomic
def _apply(event, item, now):
    event = Event.objects.select_for_update().get(pk=event.pk)
    check = ZoomAttendanceCheck.objects.filter(event=event).first() or ZoomAttendanceCheck(event=event)
    check.meeting_id = _text(item.get('meeting_id'), 20) or event_meeting_id(event)
    check.checked_at, check.attempts = now, check.attempts + 1
    check.message = _text(item.get('message'), 500)
    if item['status'] != ZoomCheckStatus.FETCHED:
        # A failed re-read keeps the participants fetched before.
        if check.status != ZoomCheckStatus.FETCHED:
            check.status = item['status']
        check.save()
        return 0
    rows = _rows(item.get('participants'))
    check.status, check.fetched_at = ZoomCheckStatus.FETCHED, now
    check.meeting_uuid = _text(item.get('meeting_uuid'), 64)
    check.meeting_started_at = parse_instant(item['meeting_started_at']) if isinstance(item.get('meeting_started_at'), str) else None
    recording = _text(item.get('recording_url'), 2048)
    # Only a Zoom https link prefills the recording email; a later read without one keeps the link found before.
    if recording and RECORDING_URL.match(recording):
        check.recording_url, check.recording_passcode = recording, _text(item.get('recording_passcode'), 64)
    found = people(rows)
    check.participants = len(found)
    check.save()
    return _store(event, found)


def _store(event, found):
    bookings = list(event.registrations.select_related('person'))
    match = matcher(bookings)
    existing = {participant.identity_key: participant for participant in ZoomParticipant.objects.filter(event=event)}
    touched = {participant.booking_id for participant in existing.values() if participant.booking_id}
    for key, person in found.items():
        participant = existing.pop(key, None) or ZoomParticipant(event=event, identity_key=key)
        for field in ('name', 'email', 'guest', 'first_join_at', 'last_leave_at', 'seconds', 'sessions'):
            setattr(participant, field, person[field])
        assign(participant, match)
        participant.save()
        if participant.booking_id:
            touched.add(participant.booking_id)
    # People no longer in the report are dropped, unless a director linked them.
    ZoomParticipant.objects.filter(pk__in=[participant.pk for participant in existing.values() if participant.match != ZoomMatch.MANUAL]).delete()
    return mark(touched | {booking.pk for booking in bookings}, event)


@transaction.atomic
def rematch(event):
    """Match the event's stored joiners again with the current rules (links a director made stay) and mark the
    bookings again. Returns how many marks changed; 0 when the event's report was never fetched."""
    event = Event.objects.select_for_update().get(pk=event.pk)
    bookings = list(event.registrations.select_related('person'))
    match = matcher(bookings)
    for participant in ZoomParticipant.objects.filter(event=event):
        if staff_email(participant.email):
            participant.guest = False
        assign(participant, match)
        participant.save()
    return mark({booking.pk for booking in bookings}, event)


# --- Directors linking a joiner by hand --------------------------------------------------------------------------

@transaction.atomic
def link(participant, booking, actor):
    """Link a joiner to a booking of the same event (or unlink with None), then mark the bookings involved again."""
    participant = ZoomParticipant.objects.select_for_update().get(pk=participant.pk)
    if booking is not None and booking.event_id != participant.event_id:
        raise ValidationError({'booking_id': 'This booking is for another event.'})
    previous = participant.booking_id
    participant.booking = booking
    participant.match = ZoomMatch.MANUAL if booking else ZoomMatch.NONE
    participant.linked_by = actor
    participant.save()
    affected = {pk for pk in (previous, booking.pk if booking else None) if pk}
    for pk in affected:
        target = Registration.objects.get(pk=pk)
        services.log(target, actor, 'zoom_participant_linked' if target.pk == participant.booking_id else 'zoom_participant_unlinked',
                     {'participant_id': str(participant.pk), 'name': participant.name, 'email': participant.email})
    mark(affected, participant.event)
    return participant


# --- What the pages show ------------------------------------------------------------------------------------------

def booking_summary(participants):
    """A booking's time in the meeting across every joiner linked to it; None when nobody was."""
    participants = list(participants)
    if not participants:
        return None
    seconds = booking_seconds(participants)
    joins = [participant.first_join_at for participant in participants if participant.first_join_at]
    leaves = [participant.last_leave_at for participant in participants if participant.last_leave_at]
    return {
        'minutes': minutes(seconds), 'seconds': seconds, 'short': minutes(seconds) < SHORT_STAY_MINUTES,
        'first_join_at': min(joins).isoformat() if joins else None,
        'last_leave_at': max(leaves).isoformat() if leaves else None,
        'joined_as': [{'name': participant.name, 'email': participant.email, 'match': participant.match} for participant in participants],
        'sessions': sorted((session for participant in participants for session in participant.sessions), key=lambda item: item['join']),
    }


def participant_row(participant):
    return {
        'id': str(participant.pk), 'name': participant.name, 'email': participant.email, 'guest': participant.guest,
        'first_join_at': participant.first_join_at.isoformat() if participant.first_join_at else None,
        'last_leave_at': participant.last_leave_at.isoformat() if participant.last_leave_at else None,
        'minutes': minutes(participant.seconds), 'short': minutes(participant.seconds) < SHORT_STAY_MINUTES,
        'sessions': participant.sessions,
        'booking_id': str(participant.booking_id) if participant.booking_id else None,
        'booking_name': participant.booking.person.full_name if participant.booking_id else None,
        'match': participant.match,
    }


def event_report(event):
    """The event's Zoom check and every joiner, for the event page."""
    check = ZoomAttendanceCheck.objects.filter(event=event).first()
    participants = ZoomParticipant.objects.filter(event=event).select_related('booking__person')
    return {
        'meeting_id': event_meeting_id(event),
        'short_minutes': SHORT_STAY_MINUTES,
        'check': None if check is None else {
            'status': check.status, 'message': check.message, 'participants': check.participants,
            'checked_at': check.checked_at.isoformat(), 'fetched_at': check.fetched_at.isoformat() if check.fetched_at else None,
            'meeting_started_at': check.meeting_started_at.isoformat() if check.meeting_started_at else None,
        },
        'participants': [participant_row(participant) for participant in participants],
    }
