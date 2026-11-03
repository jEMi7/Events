"""Print a one-minute entry link, as the Communication Centre's button would.

For development and testing before the Communication Centre side exists:

    python manage.py make_entry_pass --cc-user-id 7 --email agent@example.com --name "Test Agent" --role agent
"""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from accounts.entry import InvalidPass, ROLES, issue_pass


class Command(BaseCommand):
    help = 'Print a one-time entry link (valid for 60 seconds) for a Communication Centre user.'

    def add_arguments(self, parser):
        parser.add_argument('--cc-user-id', type=int, required=True)
        parser.add_argument('--email', required=True)
        parser.add_argument('--name', default='')
        parser.add_argument('--role', choices=ROLES, required=True)
        parser.add_argument('--next', default='', help='Page to open after entering, e.g. /events')

    def handle(self, *args, **options):
        try:
            token = issue_pass(options['cc_user_id'], options['email'], options['name'], options['role'], options['next'])
        except InvalidPass:
            raise CommandError('Set EVENTS_ENTRY_SECRET first.') from None
        self.stdout.write(f'{settings.FRONTEND_BASE_URL}/api/v1/auth/enter/?pass={token}')
