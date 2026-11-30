"""Email an event's recording to the people who booked it.

1. A director opens "Email the recording" on the event (``draft``): the booked people with an email, all ticked
   except bookings cancelled in Eventbrite, a default subject and message, and the Zoom recording link when the
   Communication Centre found one (it can be pasted or changed).
2. Send (``queue``) saves the wording and one row per person, ``queued``. An address gets an event's recording once;
   a failed or record-only (dry run) copy can be sent again.
3. Events holds no mail credentials. Each Communication Centre cycle takes the queued copies from the sync response
   (``to_send``), sends them from its Microsoft 365 mailbox (CALLCENTRE_MAIL_SENDER) in the college email template,
   and posts each result to ``integration/recording-emails/`` (``apply_results``): sent, failed, or dry_run when its
   email sending is switched to record-only.
"""
import uuid
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import URLValidator, validate_email
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from . import services
from .keys import parse_instant
from .models import RecordingEmail, RecordingEmailRecipient, RecordingEmailStatus, ZoomAttendanceCheck
from .worklist import INACTIVE_BOOKING_STATUSES

SUBJECT_MAX, MESSAGE_MAX = 180, 5000
SEND_LIMIT = 60
# A copy in these states does not stop the address being sent the recording again.
BLOCKS_NOTHING = (RecordingEmailStatus.FAILED, RecordingEmailStatus.DRY_RUN)
HTTPS = URLValidator(schemes=['https'])


def _when(event):
    if not event.start_at:
        return ''
    local = event.start_at.astimezone(ZoneInfo(settings.EVENTS_TIME_ZONE))
    return f'{local:%A} {local.day} {local:%B %Y}'


def defaults(event):
    when = _when(event)
    subject = f'Recording: {event.event_name}'[:SUBJECT_MAX]
    message = (f'Thank you for booking {event.event_name}{" on " + when if when else ""}.\n\n'
               'The recording is now available, so you can watch it, or watch it again, whenever suits you. '
               'Use the button below to open it.\n\n'
               'If you have any questions about the course, please get in touch with the college.')
    return subject, message


def _valid_email(address):
    try:
        validate_email(address)
        return True
    except DjangoValidationError:
        return False


def _inactive(booking):
    return (booking.booking_status or '').strip().lower() in INACTIVE_BOOKING_STATUSES


def _last_copies(event):
    """address -> its latest copy for this event."""
    latest = {}
    for copy in RecordingEmailRecipient.objects.filter(event=event).order_by('updated_at'):
        latest[copy.address] = copy
    return latest


def draft(event):
    subject, message = defaults(event)
    check = ZoomAttendanceCheck.objects.filter(event=event).first()
    copies = _last_copies(event)
    people = []
    for booking in event.registrations.select_related('person', 'status').order_by('person__full_name'):
        address = (booking.person.email or '').strip().lower()
        copy = copies.get(address)
        valid = bool(address) and _valid_email(address)
        people.append({
            'booking_id': str(booking.pk), 'name': booking.person.full_name, 'email': address,
            'booking_status': booking.booking_status, 'cancelled': _inactive(booking),
            'attended': getattr(getattr(booking, 'status', None), 'actual_attendance', '') == 'attended',
            'status': copy.status if copy else None, 'detail': copy.detail if copy else '',
            'sent_at': copy.sent_at.isoformat() if copy and copy.sent_at else None,
            'can_send': valid and (copy is None or copy.status in BLOCKS_NOTHING),
            'reason': '' if valid else ('No email address' if not address else 'Email address is not valid'),
        })
    batches = [{
        'id': str(batch.pk), 'created_at': batch.created_at.isoformat(), 'created_by': batch.created_by.full_name,
        'subject': batch.subject, 'recording_url': batch.recording_url,
        'counts': {status: batch.recipients.filter(status=status).count() for status in RecordingEmailStatus.values},
    } for batch in event.recording_emails.select_related('created_by')]
    return {
        'subject': subject, 'message': message,
        'recording_url': check.recording_url if check else '', 'passcode': check.recording_passcode if check else '',
        'people': people, 'batches': batches,
    }


def _clean(data):
    subject = ' '.join(str(data.get('subject') or '').split())
    message = str(data.get('message') or '').strip()
    url = str(data.get('recording_url') or '').strip()
    passcode = str(data.get('passcode') or '').strip()
    errors = {}
    if not subject or len(subject) > SUBJECT_MAX:
        errors['subject'] = f'Enter a subject of up to {SUBJECT_MAX} characters.'
    if not message or len(message) > MESSAGE_MAX:
        errors['message'] = f'Enter a message of up to {MESSAGE_MAX} characters.'
    try:
        HTTPS(url)
        if len(url) > 2048:
            raise DjangoValidationError('too long')
    except DjangoValidationError:
        errors['recording_url'] = 'Enter the recording link, starting with https://'
    if len(passcode) > 64:
        errors['passcode'] = 'The passcode is too long.'
    ids = data.get('booking_ids')
    if not isinstance(ids, list) or not ids:
        errors['booking_ids'] = 'Select at least one person.'
    else:
        try:
            ids = list(dict.fromkeys(uuid.UUID(str(value)) for value in ids))
        except ValueError:
            errors['booking_ids'] = 'Some selected people are not bookings.'
    if errors:
        raise ValidationError(errors)
    return subject, message, url, passcode, ids


@transaction.atomic
def queue(event, actor, data):
    """Save the wording and queue one copy per selected booking. Returns how many were queued."""
    subject, message, url, passcode, ids = _clean(data)
    bookings = list(event.registrations.select_related('person').filter(pk__in=ids))
    if len(bookings) != len(ids):
        raise ValidationError({'booking_ids': 'Some selected people are not booked on this event.'})
    copies = _last_copies(event)
    batch = RecordingEmail.objects.create(event=event, subject=subject, message=message, recording_url=url,
                                          passcode=passcode, created_by=actor)
    seen = set()
    for booking in bookings:
        address = (booking.person.email or '').strip().lower()
        if not address or not _valid_email(address):
            raise ValidationError({'booking_ids': f'{booking.person.full_name or "Someone selected"} has no valid email address.'})
        copy = copies.get(address)
        if address in seen or (copy and copy.status not in BLOCKS_NOTHING):
            continue
        seen.add(address)
        try:
            with transaction.atomic():
                RecordingEmailRecipient.objects.create(batch=batch, event=event, booking=booking, address=address,
                                                       name=booking.person.full_name)
        except IntegrityError:
            continue
        services.log(booking, actor, 'recording_email_queued', {'batch_id': str(batch.pk), 'address': address})
    if not seen:
        raise ValidationError({'booking_ids': 'Everyone selected has already been sent this recording.'})
    return len(seen)


def to_send(limit=SEND_LIMIT):
    """The queued copies, oldest first, with everything the Communication Centre needs to send each one."""
    rows = (RecordingEmailRecipient.objects.filter(status=RecordingEmailStatus.QUEUED)
            .select_related('batch', 'event').order_by('batch__created_at', 'name')[:limit])
    return [{
        'id': str(copy.pk), 'address': copy.address, 'name': copy.name, 'subject': copy.batch.subject,
        'message': copy.batch.message, 'recording_url': copy.batch.recording_url, 'passcode': copy.batch.passcode,
        'event_name': copy.event.event_name,
    } for copy in rows]


def apply_results(results):
    """Store the Communication Centre's results; only queued copies change. Returns how many were applied."""
    if not isinstance(results, list):
        raise ValidationError({'results': '"results" must be a list.'})
    applied = 0
    for item in results:
        if not isinstance(item, dict) or item.get('status') not in (RecordingEmailStatus.SENT, RecordingEmailStatus.FAILED,
                                                                    RecordingEmailStatus.DRY_RUN):
            continue
        try:
            copy_id = uuid.UUID(str(item.get('id')))
        except ValueError:
            continue
        with transaction.atomic():
            copy = RecordingEmailRecipient.objects.select_for_update().select_related('booking').filter(
                pk=copy_id, status=RecordingEmailStatus.QUEUED).first()
            if copy is None:
                continue
            copy.status = item['status']
            copy.detail = str(item.get('detail') or '')[:500]
            sent_at = parse_instant(item['sent_at']) if isinstance(item.get('sent_at'), str) else None
            copy.sent_at = sent_at or (timezone.now() if copy.status == RecordingEmailStatus.SENT else None)
            copy.save()
            services.log(copy.booking, None, f'recording_email_{copy.status}',
                         {'batch_id': str(copy.batch_id), 'address': copy.address, 'detail': copy.detail})
        applied += 1
    return applied
