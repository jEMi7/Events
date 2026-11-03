"""Identity keys for the n8n intake.

Events are keyed by their name and start instant in UTC (``event_key``), so two
events at the same time stay apart while one course sold through several
Eventbrite accounts is one event. People are keyed by email, then source
attendee id, then a name/phone composite.
"""
import re
from datetime import datetime, timezone as dt_timezone

ISO_INSTANT = re.compile(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?Z')


def parse_instant(value):
    if not value:
        return None
    match = ISO_INSTANT.search(value)
    try:
        parsed = datetime.fromisoformat(match.group() if match else value.strip())
        return parsed.replace(tzinfo=dt_timezone.utc) if parsed.tzinfo is None else parsed.astimezone(dt_timezone.utc)
    except (ValueError, TypeError):
        return None


def canonical_key(raw='', fallback=''):
    match = ISO_INSTANT.search(raw)
    instant = parse_instant(match.group()) if match else parse_instant(fallback)
    return instant.isoformat(timespec='milliseconds').replace('+00:00', 'Z') if instant else raw.strip().lower()


def title_key(name):
    """An event name as n8n's attendee keys write it: lower case, without bracketed parts or punctuation."""
    name = re.sub(r'\([^)]*\)', ' ', str(name or '').lower())
    return ' '.join(re.sub(r'[^a-z0-9]+', ' ', name).split())


def event_key(name, raw='', fallback=''):
    """``<title_key>|<start instant>``, the start taken from ``raw`` (an n8n key or ISO time) or ``fallback``.
    Just the instant when there is no name; '' when there is neither."""
    instant, title = canonical_key(raw, fallback), title_key(name)
    if not instant:
        return title
    return f'{title}|{instant}' if title else instant


def normalize_phone(value):
    """E.164 for dialling, or '' when it is not a usable number.

    Identical to the Communication Centre's rules.normalize_phone: it matches
    dials to Zoom calls by this number, so both systems must agree.
    """
    value = str(value or '').strip()
    if not value or re.search(r'[^\d\s()+.\-]', value):
        return ''
    digits = re.sub(r'\D', '', value)
    if value.startswith('00'):
        digits = digits[2:]
    elif digits.startswith('0'):
        digits = '44' + digits[1:]
    elif not value.startswith('+') and not digits.startswith('44'):
        return ''
    if digits.startswith('440'):
        digits = '44' + digits[3:]
    if not 8 <= len(digits) <= 15 or digits.startswith('0'):
        return ''
    if digits.startswith('44') and len(digits) != 12:
        return ''
    return '+' + digits


def person_key(fields):
    email = (fields.get('email') or '').strip().lower()
    if email and '@' in email:
        return f'email:{email}'
    if fields.get('source_attendee_id'):
        return f"attendee:{fields['source_attendee_id']}"
    name = (fields.get('full_name') or '').strip().lower()
    phone = re.sub(r'\D', '', fields.get('phone') or '')
    return f'composite:{name}|{phone}' if name or phone else ''
