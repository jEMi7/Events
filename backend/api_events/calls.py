"""Event calls through Zoom Phone, the same way the Communication Centre calls.

1. Call: the agent's press is recorded as an EventCall and the browser opens
   ``zoomphonecall://<number>?callerid=<their line>`` (the Zoom desktop app).
2. Each Communication Centre cycle asks for the dials still to resolve
   (``dials_to_resolve``, in the sync response), matches them to the Zoom calls
   it imports (same line, same number, within ten minutes of the press) and
   posts the results to ``integration/calls/`` (``apply_results``): the call's
   result and length, its recordings and the transcript.

Recordings stay in the Communication Centre: each carries an audio link to its
player, which only plays to a director or the agent on the call.
"""
import re
import uuid
from datetime import timedelta
from urllib.parse import urlencode

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from . import services
from .keys import normalize_phone, parse_instant
from .models import EventCall, EventCallStatus

# The Communication Centre marks a dial unmatched once Zoom has had this long to report its call.
PENDING_FOR = timedelta(days=1)
# Transcripts can take a while after the call; keep asking for this long.
TRANSCRIPT_WAIT = timedelta(days=2)
RESOLVE_LIMIT = 500
SAFE_AUDIO_URL = re.compile(r'^(https://[^\s"<>]+|/[^\s"<>]*)$')


def dial(booking, agent):
    """Record the press and return what the browser needs to dial through Zoom."""
    number = normalize_phone(booking.person.phone)
    if not number:
        raise ValidationError('This attendee has no phone number that can be dialled. Check it in Eventbrite.')
    with transaction.atomic():
        call = EventCall.objects.create(booking=booking, agent=agent, number=number)
        services.log(booking, agent, 'call_dialled', {'call_id': str(call.pk), 'number': number})
    caller_id = normalize_phone(agent.zoom_phone_number)
    zoom_url = 'zoomphonecall://' + number + (('?' + urlencode({'callerid': caller_id})) if caller_id else '')
    return {'call_id': str(call.pk), 'zoom_url': zoom_url, 'tel_url': 'tel:' + number, 'number': number, 'caller_id': caller_id}


def dials_to_resolve(now=None):
    """Dials the Communication Centre should match, and matched calls whose transcript is not ready yet."""
    now = now or timezone.now()
    pending = EventCall.objects.filter(status=EventCallStatus.PENDING, dialled_at__gte=now - PENDING_FOR)
    awaiting = EventCall.objects.filter(status=EventCallStatus.MATCHED, transcript_status__in=('', 'pending'),
                                        dialled_at__gte=now - TRANSCRIPT_WAIT)
    rows = (pending | awaiting).filter(agent__cc_user_id__isnull=False).select_related('agent').order_by('dialled_at')[:RESOLVE_LIMIT]
    return [{'id': str(call.pk), 'cc_user_id': call.agent.cc_user_id, 'number': call.number,
             'dialled_at': call.dialled_at.isoformat(), 'status': call.status} for call in rows]


def _int(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _text(value, limit):
    return value[:limit] if isinstance(value, str) else ''


def _recordings(value):
    recordings = []
    for item in value if isinstance(value, list) else []:
        if not isinstance(item, dict) or _int(item.get('id')) is None:
            continue
        audio_url = item.get('audio_url') if isinstance(item.get('audio_url'), str) and SAFE_AUDIO_URL.match(item['audio_url']) else ''
        recordings.append({'id': item['id'], 'duration_seconds': _int(item.get('duration_seconds')),
                           'transcript_status': _text(item.get('transcript_status'), 16), 'audio_url': audio_url[:2048]})
    return recordings[:20]


def apply_results(results):
    """Store the Communication Centre's matches. Unknown or malformed entries are skipped. Returns the number applied."""
    if not isinstance(results, list):
        raise ValidationError({'calls': '"calls" must be a list.'})
    applied = 0
    for item in results:
        if not isinstance(item, dict) or item.get('status') not in (EventCallStatus.MATCHED, EventCallStatus.UNMATCHED):
            continue
        try:
            call_id = uuid.UUID(str(item.get('id')))
        except ValueError:
            continue
        try:
            with transaction.atomic():
                call = EventCall.objects.select_for_update().select_related('booking').filter(pk=call_id).first()
                if call is None or (_apply(call, item) is False):
                    continue
        except IntegrityError:
            # The same Zoom call was already given to another dial; keep the first.
            continue
        applied += 1
    return applied


def _apply(call, item):
    if item['status'] == EventCallStatus.UNMATCHED:
        if call.status != EventCallStatus.PENDING:
            return False
        call.status = EventCallStatus.UNMATCHED
        call.save(update_fields=['status', 'updated_at'])
        return True
    cc_call_id = _int(item.get('cc_call_id'))
    if cc_call_id is None:
        return False
    first_match = call.status != EventCallStatus.MATCHED
    call.status = EventCallStatus.MATCHED
    call.cc_call_id = cc_call_id
    call.result = _text(item.get('result'), 32)
    call.started_at = parse_instant(item.get('started_at') or '') if isinstance(item.get('started_at'), str) else None
    call.duration_seconds = _int(item.get('duration_seconds'))
    call.recordings = _recordings(item.get('recordings'))
    call.transcript_status = _text(item.get('transcript_status'), 16)
    call.transcript_text = _text(item.get('transcript_text'), 200_000)
    call.save()
    if first_match:
        services.log(call.booking, call.agent, 'call_matched', {
            'call_id': str(call.pk), 'result': call.result, 'duration_seconds': call.duration_seconds})
    return True
