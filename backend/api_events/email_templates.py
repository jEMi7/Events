"""Follow-up email templates for an event's recording: one for the people who attended, one for those who missed it.

A director writes templates on the Email templates page. The subject and body hold fields, filled in for each person:
{first_name}, {full_name}, {event_name}, {event_date}, and {recording_button} (on its own line: the "Watch the
recording" button and the passcode, placed there; without it the button goes at the end).

The body uses light formatting:
    a blank line            starts a new paragraph
    # Heading               a heading line
    - item  /  1. item      a bullet or numbered list
    **bold**                bold
    [Link text](https://…)  a link

``render`` turns a template into the email for one person: a plain-text version and an HTML fragment made only of
<p>, <h3>, <ul>, <ol>, <li>, <strong>, <br> and <a href="https://…">, plus <p class="button"> (the recording button)
and <p class="note"> (the passcode). Everything typed and every field value is escaped, so a name or a template can
never add other markup. The Communication Centre checks the fragment against the same list before it sends it in the
college layout (event_emails.py there), so what the preview shows is what is sent.
"""
import re
from html import escape
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import URLValidator
from rest_framework.exceptions import ValidationError

from .models import EmailAudience, EmailTemplate, RecordingEmailRecipient

NAME_MAX, SUBJECT_MAX, BODY_MAX, WORDS_MAX = 120, 180, 10000, 500
FIELDS = ('first_name', 'full_name', 'event_name', 'event_date', 'recording_button')
BUTTON_LABEL = 'Watch the recording'
FIELD = re.compile(r'\{([a-z_]+)\}')
LINK = re.compile(r'\[([^\]\n]+)\]\(([^)\s]*)\)')
BOLD = re.compile(r'\*\*(.+?)\*\*')
BULLET = re.compile(r'^\s*[-*]\s+(.*)$')
NUMBERED = re.compile(r'^\s*\d+[.)]\s+(.*)$')
HEADING = re.compile(r'^\s*#{1,3}\s+(.*)$')
HTTPS = URLValidator(schemes=['https'])
SAMPLE = {'first_name': 'Alex', 'full_name': 'Alex Example', 'event_name': 'Fully Funded Programme (sample event)',
          'event_date': 'Thursday 3 December 2026'}


def _https(url):
    try:
        HTTPS(url)
        return len(url) <= 2048
    except DjangoValidationError:
        return False


def event_date(event):
    if not event or not event.start_at:
        return ''
    local = event.start_at.astimezone(ZoneInfo(settings.EVENTS_TIME_ZONE))
    return f'{local:%A} {local.day} {local:%B %Y}'


def first_name(person):
    return ((person.first_name or '').strip() or ((person.full_name or '').split() or ['there'])[0]) if person else 'there'


def context(event=None, person=None):
    """The field values for one person on one event; a sample person and event for a preview without them."""
    if event is None and person is None:
        return dict(SAMPLE)
    return {'first_name': first_name(person), 'full_name': (person.full_name or '').strip() if person else '',
            'event_name': event.event_name if event else SAMPLE['event_name'],
            'event_date': event_date(event) if event else SAMPLE['event_date']}


def _unknown_fields(text):
    return sorted({name for name in FIELD.findall(text) if name not in FIELDS})


def _inline(raw, problems):
    """(html, text) of one line: escaped text with links and bold; fields stay as {name} to be filled later."""
    html, text, last = [], [], 0
    for match in LINK.finditer(raw):
        before = raw[last:match.start()]
        html.append(_bold(escape(before, quote=False)))
        text.append(_plain(before))
        label, url = match.group(1), match.group(2).strip()
        if _https(url):
            html.append(f'<a href="{escape(url, quote=True)}">{_bold(escape(label, quote=False))}</a>')
            text.append(f'{_plain(label)} ({url})')
        else:
            problems.append(f'The link "{label}" needs a web address starting https://')
            html.append(_bold(escape(label, quote=False)))
            text.append(_plain(label))
        last = match.end()
    html.append(_bold(escape(raw[last:], quote=False)))
    text.append(_plain(raw[last:]))
    return ''.join(html), ''.join(text)


def _bold(escaped):
    return BOLD.sub(r'<strong>\1</strong>', escaped)


def _plain(raw):
    return BOLD.sub(r'\1', raw)


def parse(body):
    """The body as blocks: ('button',), ('heading', html, text), ('paragraph', html, text), ('ul'|'ol', [(html, text)]),
    and the problems that stop it being sent (fields filled later)."""
    problems, blocks = [], []
    unknown = _unknown_fields(body)
    if unknown:
        problems.append('Unknown field' + ('s ' if len(unknown) > 1 else ' ') + ', '.join('{' + name + '}' for name in unknown)
                        + '. Use ' + ', '.join('{' + name + '}' for name in FIELDS) + '.')
    buttons = 0
    for chunk in re.split(r'\n\s*\n', body.replace('\r\n', '\n').strip()):
        paragraph, items, kind = [], [], None

        def close_paragraph():
            if paragraph:
                parts = [_inline(line, problems) for line in paragraph]
                blocks.append(('paragraph', '<br>'.join(h for h, _ in parts), '\n'.join(t for _, t in parts)))
                paragraph.clear()

        def close_list():
            nonlocal kind
            if items:
                blocks.append((kind, list(items)))
                items.clear()
            kind = None

        for line in chunk.split('\n'):
            stripped = line.strip()
            if not stripped:
                continue
            if '{recording_button}' in stripped:
                if stripped != '{recording_button}':
                    problems.append('Put {recording_button} on a line of its own.')
                    stripped = stripped.replace('{recording_button}', '').strip()
                    if not stripped:
                        continue
                else:
                    close_paragraph()
                    close_list()
                    blocks.append(('button',))
                    buttons += 1
                    continue
            heading, bullet, numbered = HEADING.match(stripped), BULLET.match(stripped), NUMBERED.match(stripped)
            if heading:
                close_paragraph()
                close_list()
                blocks.append(('heading', *_inline(heading.group(1), problems)))
            elif bullet or numbered:
                close_paragraph()
                wanted = 'ul' if bullet else 'ol'
                if kind != wanted:
                    close_list()
                    kind = wanted
                items.append(_inline((bullet or numbered).group(1), problems))
            else:
                close_list()
                paragraph.append(stripped)
        close_paragraph()
        close_list()
    if buttons > 1:
        problems.append('Use {recording_button} once.')
    return blocks, list(dict.fromkeys(problems))


def check(subject, body):
    """The problems that stop a template being sent (an empty list when it can be)."""
    problems = []
    if not ' '.join(subject.split()):
        problems.append('Enter a subject.')
    unknown = _unknown_fields(subject)
    if 'recording_button' in FIELD.findall(subject):
        unknown.append('recording_button')
    if unknown:
        problems.append('The subject can use {first_name}, {full_name}, {event_name} and {event_date}, not '
                        + ', '.join('{' + name + '}' for name in unknown) + '.')
    if not body.strip():
        problems.append('Write the email.')
    return problems + parse(body)[1]


def _fill(value, values, html):
    def replace(match):
        name = match.group(1)
        if name not in values:
            return match.group(0)
        return escape(values[name], quote=False) if html else values[name]
    return FIELD.sub(replace, value)


def render(subject, body, values, recording_url, passcode=''):
    """The email for one person: {"subject", "text", "html", "problems"}. ``html`` is the fragment described above."""
    problems = check(subject, body)
    blocks, _ = parse(body)
    if not any(block[0] == 'button' for block in blocks):
        blocks.append(('button',))
    url = recording_url.strip() if _https(recording_url.strip()) else ''
    html, text = [], []
    for block in blocks:
        kind = block[0]
        if kind == 'button':
            if url:
                html.append(f'<p class="button"><a href="{escape(url, quote=True)}">{BUTTON_LABEL}</a></p>')
                text.append(f'{BUTTON_LABEL}: {url}')
            if passcode:
                html.append(f'<p class="note">Passcode: {escape(passcode, quote=False)}</p>')
                text.append(f'Passcode: {passcode}')
        elif kind == 'heading':
            html.append(f'<h3>{_fill(block[1], values, True)}</h3>')
            text.append(_fill(block[2], values, False))
        elif kind == 'paragraph':
            html.append(f'<p>{_fill(block[1], values, True)}</p>')
            text.append(_fill(block[2], values, False))
        else:
            items = block[1]
            html.append(f'<{kind}>' + ''.join(f'<li>{_fill(h, values, True)}</li>' for h, _ in items) + f'</{kind}>')
            text.append('\n'.join(('- ' if kind == 'ul' else f'{index}. ') + _fill(t, values, False)
                                  for index, (_, t) in enumerate(items, start=1)))
    if not url:
        problems.append('Add the recording link (https://).')
    filled_subject = ' '.join(_fill(subject, values, False).split())[:SUBJECT_MAX]
    return {'subject': filled_subject, 'text': '\n\n'.join(text), 'html': ''.join(html), 'problems': problems}


# --- Templates page ----------------------------------------------------------------------------------------------

def words(template):
    return [word.strip().lower() for word in (template.match_words or '').split(',') if word.strip()]


def row(template, uses=None):
    return {
        'id': str(template.pk), 'name': template.name, 'audience': template.audience, 'match_words': template.match_words,
        'subject': template.subject, 'body': template.body, 'archived': template.archived,
        'problems': check(template.subject, template.body),
        'uses': uses if uses is not None else template.copies.exclude(status='failed').count(),
        'updated_at': template.updated_at.isoformat() if template.updated_at else None,
        'updated_by': template.updated_by.full_name if template.updated_by_id else '',
    }


def listing():
    uses = {}
    for template_id in RecordingEmailRecipient.objects.filter(template__isnull=False, is_test=False).exclude(status='failed').values_list('template_id', flat=True):
        uses[template_id] = uses.get(template_id, 0) + 1
    return [row(template, uses.get(template.pk, 0)) for template in EmailTemplate.objects.select_related('updated_by')]


def clean(data, instance=None):
    """The validated fields for a new or edited template. A template with problems can be saved, not sent."""
    name = ' '.join(str(data.get('name') or '').split())
    audience = str(data.get('audience') or '')
    match_words = ', '.join(word.strip() for word in str(data.get('match_words') or '').split(',') if word.strip())
    subject = ' '.join(str(data.get('subject') or '').split())
    body = str(data.get('body') or '').replace('\r\n', '\n').strip()
    errors = {}
    if not name or len(name) > NAME_MAX:
        errors['name'] = f'Enter a name of up to {NAME_MAX} characters.'
    elif EmailTemplate.objects.filter(name__iexact=name).exclude(pk=instance.pk if instance else None).exists():
        errors['name'] = 'Another template already has this name.'
    if audience not in EmailAudience.values:
        errors['audience'] = 'Choose who it is for: attended or absent.'
    if len(match_words) > WORDS_MAX:
        errors['match_words'] = f'Keep the event words under {WORDS_MAX} characters.'
    if not subject or len(subject) > SUBJECT_MAX:
        errors['subject'] = f'Enter a subject of up to {SUBJECT_MAX} characters.'
    if not body or len(body) > BODY_MAX:
        errors['body'] = f'Write the email (up to {BODY_MAX} characters).'
    if errors:
        raise ValidationError(errors)
    fields = {'name': name, 'audience': audience, 'match_words': match_words, 'subject': subject, 'body': body}
    if 'archived' in data:
        fields['archived'] = bool(data.get('archived'))
    return fields


def save(data, actor, instance=None):
    fields = clean(data, instance)
    template = instance or EmailTemplate(created_by=actor)
    for field, value in fields.items():
        setattr(template, field, value)
    template.updated_by = actor
    template.save()
    return template


def suggested(event):
    """{audience: template id} for an event: the template last sent to that group of this event, otherwise the
    template whose event words appear in the event's name (the longest match wins)."""
    active = list(EmailTemplate.objects.filter(archived=False))
    by_id = {template.pk: template for template in active}
    name = (event.event_name or '').lower()
    choice = {}
    for audience in EmailAudience.values:
        last = (RecordingEmailRecipient.objects.filter(event=event, audience=audience, template__isnull=False, is_test=False)
                .exclude(status='failed').order_by('-updated_at').values_list('template_id', flat=True).first())
        if last in by_id:
            choice[audience] = str(last)
            continue
        best = max(((max((len(word) for word in words(template) if word in name), default=0), template)
                    for template in active if template.audience == audience), key=lambda pair: pair[0], default=(0, None))
        if best[0]:
            choice[audience] = str(best[1].pk)
    return choice


def usable(template_ids):
    """The non-archived templates with these ids, by id; refuses any that is missing or has problems."""
    templates = {str(template.pk): template for template in EmailTemplate.objects.filter(pk__in=template_ids, archived=False)}
    for template_id in template_ids:
        template = templates.get(str(template_id))
        if template is None:
            raise ValidationError({'templates': 'Choose a template for each group you are emailing.'})
        problems = check(template.subject, template.body)
        if problems:
            raise ValidationError({'templates': f'"{template.name}" needs fixing first: {problems[0]}'})
    return templates


def options():
    return [{'id': str(template.pk), 'name': template.name, 'audience': template.audience,
             'ready': not check(template.subject, template.body)}
            for template in EmailTemplate.objects.filter(archived=False).order_by('audience', 'name')]

