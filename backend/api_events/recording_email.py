"""Email an event's recording to the people who booked it, with the template for their group.

1. A director opens "Email the recording" on the event (``draft``). Everyone booked is in a group:
   * attended: Zoom (or a person) says they were there, for at least 10 minutes when it was Zoom;
   * absent: marked absent, or in Zoom for under 10 minutes;
   * not known: no attendance yet. They cannot be emailed until the director puts them in a group.
   The director picks who to email (the attended, the absent, or both), can move anyone between the groups (for this
   email only; the attendance mark is not changed), and picks a template for each group (email_templates.py). The
   Zoom recording link the Communication Centre found is filled in (it can be pasted or changed).
2. Send (``queue``) renders each person's email from their group's template and saves it with one row per person,
   ``queued``. An address gets an event's recording once; a failed or record-only (dry run) copy can be sent again.
   Send a test (``queue_test``) queues one template to an address the director types, the same way; it is kept
   apart (``is_test``) and does not count as anyone having been sent the recording.
3. Events holds no mail credentials. Each Communication Centre cycle takes the queued copies from the sync response
   (``to_send``), sends them from its Microsoft 365 mailbox (CALLCENTRE_MAIL_SENDER) in the college email layout,
   and posts each result to ``integration/recording-emails/`` (``apply_results``): sent, failed, or dry_run when its
   email sending is switched to record-only.
"""
import uuid

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import URLValidator, validate_email
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from . import email_templates, services
from .keys import parse_instant
from .models import (
    ActualAttendance, AttendanceSource, EmailAudience, RecordingEmail, RecordingEmailRecipient, RecordingEmailStatus,
    ZoomAttendanceCheck, ZoomParticipant,
)
from .worklist import INACTIVE_BOOKING_STATUSES
from .zoom_attendance import SHORT_STAY_MINUTES, booking_seconds, minutes

SEND_LIMIT = 60
TESTS_SHOWN = 5
UNKNOWN = 'unknown'
# A copy in these states does not stop the address being sent the recording again.
BLOCKS_NOTHING = (RecordingEmailStatus.FAILED, RecordingEmailStatus.DRY_RUN)
HTTPS = URLValidator(schemes=['https'])
CHOOSE_TEMPLATES = 'Choose a template for each group you are emailing.'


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
    for copy in RecordingEmailRecipient.objects.filter(event=event, is_test=False).order_by('updated_at'):
        latest[copy.address] = copy
    return latest


def group(booking, seconds):
    """(attended | absent | unknown, why) for one booking, from its attendance mark and its time in Zoom."""
    state = getattr(booking, 'status', None)
    mark = state.actual_attendance if state else ActualAttendance.UNKNOWN
    if mark == ActualAttendance.ATTENDED:
        if state.attendance_source == AttendanceSource.ZOOM and seconds < SHORT_STAY_MINUTES * 60:
            return EmailAudience.ABSENT.value, f'In Zoom for under {SHORT_STAY_MINUTES} minutes'
        return EmailAudience.ATTENDED.value, ''
    if mark == ActualAttendance.ABSENT:
        return EmailAudience.ABSENT.value, ''
    return UNKNOWN, 'No attendance yet'


def draft(event):
    check = ZoomAttendanceCheck.objects.filter(event=event).first()
    copies = _last_copies(event)
    linked = {}
    for participant in ZoomParticipant.objects.filter(event=event, booking__isnull=False):
        linked.setdefault(participant.booking_id, []).append(participant)
    people = []
    for booking in event.registrations.select_related('person', 'status').order_by('person__full_name'):
        address = (booking.person.email or '').strip().lower()
        copy = copies.get(address)
        valid = bool(address) and _valid_email(address)
        seconds = booking_seconds(linked.get(booking.pk, []))
        audience, why = group(booking, seconds)
        people.append({
            'booking_id': str(booking.pk), 'name': booking.person.full_name, 'email': address,
            'booking_status': booking.booking_status, 'cancelled': _inactive(booking),
            'group': audience, 'group_reason': why, 'minutes': minutes(seconds) if seconds else None,
            'status': copy.status if copy else None, 'detail': copy.detail if copy else '',
            'sent_as': copy.audience if copy else '',
            'sent_at': copy.sent_at.isoformat() if copy and copy.sent_at else None,
            'can_send': valid and (copy is None or copy.status in BLOCKS_NOTHING),
            'reason': '' if valid else ('No email address' if not address else 'Email address is not valid'),
        })
    batches = [{
        'id': str(batch.pk), 'created_at': batch.created_at.isoformat(), 'created_by': batch.created_by.full_name,
        'subject': batch.subject, 'recording_url': batch.recording_url,
        'counts': {status: batch.recipients.filter(status=status).count() for status in RecordingEmailStatus.values},
    } for batch in event.recording_emails.filter(recipients__is_test=False).distinct().select_related('created_by')]
    tests = [{
        'id': str(copy.pk), 'address': copy.address, 'subject': copy.subject, 'status': copy.status,
        'detail': copy.detail, 'sent_at': copy.sent_at.isoformat() if copy.sent_at else None,
        'created_at': copy.batch.created_at.isoformat(),
    } for copy in RecordingEmailRecipient.objects.filter(event=event, is_test=True).select_related('batch')
        .order_by('-batch__created_at')[:TESTS_SHOWN]]
    return {
        'recording_url': check.recording_url if check else '', 'passcode': check.recording_passcode if check else '',
        'short_minutes': SHORT_STAY_MINUTES,
        'templates': email_templates.options(), 'suggested': email_templates.suggested(event),
        'people': people, 'batches': batches, 'tests': tests,
    }


def _clean(data):
    url = str(data.get('recording_url') or '').strip()
    passcode = str(data.get('passcode') or '').strip()
    errors = {}
    try:
        HTTPS(url)
        if len(url) > 2048:
            raise DjangoValidationError('too long')
    except DjangoValidationError:
        errors['recording_url'] = 'Enter the recording link, starting with https://'
    if len(passcode) > 64:
        errors['passcode'] = 'The passcode is too long.'
    recipients = data.get('recipients')
    chosen = {}
    if not isinstance(recipients, list) or not recipients:
        errors['recipients'] = 'Select at least one person.'
    else:
        for item in recipients:
            audience = item.get('audience') if isinstance(item, dict) else None
            if audience not in EmailAudience.values:
                errors['recipients'] = 'Put everyone selected in the attended or the absent group.'
                break
            try:
                chosen.setdefault(uuid.UUID(str(item.get('booking_id'))), audience)
            except ValueError:
                errors['recipients'] = 'Some selected people are not bookings.'
                break
    if errors:
        raise ValidationError(errors)
    templates = data.get('templates') if isinstance(data.get('templates'), dict) else {}
    wanted = {}
    for audience in set(chosen.values()):
        try:
            wanted[audience] = str(uuid.UUID(str(templates.get(audience) or '')))
        except ValueError:
            raise ValidationError({'templates': CHOOSE_TEMPLATES}) from None
    return url, passcode, chosen, wanted


@transaction.atomic
def queue(event, actor, data):
    """Render and queue one copy per selected booking, with its group's template. Returns how many were queued.

    ``data``: {"recording_url", "passcode", "templates": {"attended": id, "absent": id},
    "recipients": [{"booking_id", "audience": "attended" | "absent"}]}."""
    url, passcode, chosen, wanted = _clean(data)
    templates = email_templates.usable(list(dict.fromkeys(wanted.values())))
    bookings = list(event.registrations.select_related('person').filter(pk__in=chosen))
    if len(bookings) != len(chosen):
        raise ValidationError({'recipients': 'Some selected people are not booked on this event.'})
    copies = _last_copies(event)
    names = [templates[wanted[audience]].name for audience in EmailAudience.values if audience in wanted]
    batch = RecordingEmail.objects.create(event=event, subject=' + '.join(names)[:180], message='', recording_url=url,
                                          passcode=passcode, created_by=actor)
    seen = set()
    for booking in sorted(bookings, key=lambda item: (item.person.full_name or '', str(item.pk))):
        address = (booking.person.email or '').strip().lower()
        if not address or not _valid_email(address):
            raise ValidationError({'recipients': f'{booking.person.full_name or "Someone selected"} has no valid email address.'})
        copy = copies.get(address)
        if address in seen or (copy and copy.status not in BLOCKS_NOTHING):
            continue
        audience = chosen[booking.pk]
        template = templates[wanted[audience]]
        email = email_templates.render(template.subject, template.body, email_templates.context(event, booking.person),
                                       url, passcode)
        if email['problems']:
            raise ValidationError({'templates': f'"{template.name}" needs fixing first: {email["problems"][0]}'})
        try:
            with transaction.atomic():
                RecordingEmailRecipient.objects.create(
                    batch=batch, event=event, booking=booking, address=address, name=booking.person.full_name,
                    audience=audience, template=template, subject=email['subject'],
                    message_text=email['text'], message_html=email['html'])
        except IntegrityError:
            continue
        seen.add(address)
        services.log(booking, actor, 'recording_email_queued',
                     {'batch_id': str(batch.pk), 'address': address, 'audience': audience, 'template': template.name})
    if not seen:
        raise ValidationError({'recipients': 'Everyone selected has already been sent this recording.'})
    return len(seen)


@transaction.atomic
def queue_test(event, actor, data):
    """Queue one test copy of a template to an address the director typed. Returns the copy.

    ``data``: {"address", "template", "recording_url", "passcode", "booking_id" (optional: whose details fill the
    template, as in the preview; a sample person otherwise)}."""
    address = str(data.get('address') or '').strip().lower()
    url = str(data.get('recording_url') or '').strip()
    passcode = str(data.get('passcode') or '').strip()
    errors = {}
    if not address or len(address) > 254 or not _valid_email(address):
        errors['address'] = 'Enter the email address to send the test to.'
    try:
        HTTPS(url)
        if len(url) > 2048:
            raise DjangoValidationError('too long')
    except DjangoValidationError:
        errors['recording_url'] = 'Enter the recording link, starting with https://'
    if len(passcode) > 64:
        errors['passcode'] = 'The passcode is too long.'
    try:
        template_id = str(uuid.UUID(str(data.get('template') or '')))
    except ValueError:
        errors['template'] = 'Choose the template to test.'
    if errors:
        raise ValidationError(errors)
    template = email_templates.usable([template_id])[template_id]
    booking = None
    if data.get('booking_id'):
        try:
            booking = event.registrations.select_related('person').filter(pk=uuid.UUID(str(data['booking_id']))).first()
        except ValueError:
            booking = None
        if booking is None:
            raise ValidationError({'booking_id': 'That person is not booked on this event.'})
    values = (email_templates.context(event, booking.person) if booking else
              {**email_templates.context(), 'event_name': event.event_name, 'event_date': email_templates.event_date(event)})
    email = email_templates.render(template.subject, template.body, values, url, passcode)
    if email['problems']:
        raise ValidationError({'template': f'"{template.name}" needs fixing first: {email["problems"][0]}'})
    batch = RecordingEmail.objects.create(event=event, subject=f'Test: {template.name}'[:180], message='',
                                          recording_url=url, passcode=passcode, created_by=actor)
    return RecordingEmailRecipient.objects.create(
        batch=batch, event=event, booking=booking, is_test=True, address=address, name='Test', audience=template.audience,
        template=template, subject=email['subject'], message_text=email['text'], message_html=email['html'])


def to_send(limit=SEND_LIMIT):
    """The queued copies, oldest first, with everything the Communication Centre needs to send each one."""
    rows = (RecordingEmailRecipient.objects.filter(status=RecordingEmailStatus.QUEUED)
            .select_related('batch', 'event', 'booking__person').order_by('batch__created_at', 'name')[:limit])
    return [_outgoing(copy) for copy in rows]


def _outgoing(copy):
    item = {'id': str(copy.pk), 'address': copy.address, 'name': copy.name, 'subject': copy.batch.subject,
            'message': copy.batch.message, 'recording_url': copy.batch.recording_url, 'passcode': copy.batch.passcode,
            'event_name': copy.event.event_name}
    if copy.message_html:
        # Templated: the email as rendered for this person. "message" (plain text) is what an older Communication
        # Centre sends; a current one sends "html", which holds the recording button and passcode.
        item.update({'subject': copy.subject, 'message': copy.message_text, 'html': copy.message_html,
                     'first_name': (email_templates.first_name(copy.booking.person) if copy.booking
                                    else email_templates.SAMPLE['first_name'])})
    return item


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
            if not copy.is_test:
                services.log(copy.booking, None, f'recording_email_{copy.status}',
                             {'batch_id': str(copy.batch_id), 'address': copy.address, 'detail': copy.detail})
        applied += 1
    return applied
