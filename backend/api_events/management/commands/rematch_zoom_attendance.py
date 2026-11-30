"""Match the stored Zoom joiners to bookings again with the current rules, and mark attendance again.

    python manage.py rematch_zoom_attendance                 # every event whose Zoom report was read
    python manage.py rematch_zoom_attendance --event <uuid>  # one event

Nothing is asked of Zoom. Links a director made and marks staff set by hand are kept.
"""
from django.core.management.base import BaseCommand, CommandError

from api_events import zoom_attendance
from api_events.models import Event, ZoomCheckStatus


class Command(BaseCommand):
    help = 'Re-run Zoom attendance matching on the joiners already stored (no Zoom requests).'

    def add_arguments(self, parser):
        parser.add_argument('--event', help='Only this event id.')

    def handle(self, *args, **options):
        events = Event.objects.filter(zoom_check__status=ZoomCheckStatus.FETCHED).order_by('start_at')
        if options['event']:
            events = events.filter(pk=options['event'])
            if not events.exists():
                raise CommandError('No event with that id has a Zoom report.')
        for event in events:
            changed = zoom_attendance.rematch(event)
            participants = event.zoom_participants.all()
            matched = sum(1 for participant in participants if participant.booking_id)
            guests = sum(1 for participant in participants if participant.guest is not False)
            self.stdout.write(f'{event.start_at:%d %b %Y} {event.event_name[:60]}: {matched} of {guests} guests matched, '
                              f'{changed} marks changed')
