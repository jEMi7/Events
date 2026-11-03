import io
import time
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from . import directory
from .entry import issue_pass
from .models import EntryPassUse

User = get_user_model()
FRONTEND = 'http://localhost:8080'


def enter_url(token):
    return f'/api/v1/auth/enter/?pass={token}'


class EntryPassTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()

    def enter(self, token):
        return self.client.get(enter_url(token))

    def assert_refused(self, response, reason):
        self.assertEqual(response.status_code, 302)
        location = urlsplit(response['Location'])
        self.assertEqual(location.path, '/signed-out')
        self.assertEqual(parse_qs(location.query)['reason'], [reason])
        self.assertEqual(self.client.get('/api/v1/auth/me/').status_code, 403)

    def test_valid_pass_creates_user_signs_in_and_redirects(self):
        response = self.enter(issue_pass(7, 'Agent@Example.test', 'Test Agent', 'agent', '/events'))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], f'{FRONTEND}/events')
        self.assertTrue(response.cookies['events_sessionid']['httponly'])
        user = User.objects.get()
        self.assertEqual((user.cc_user_id, user.email, user.full_name, user.role), (7, 'agent@example.test', 'Test Agent', 'agent'))
        self.assertFalse(user.has_usable_password())
        me = self.client.get('/api/v1/auth/me/')
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.data['role'], 'agent')

    def test_pass_works_only_once(self):
        token = issue_pass(7, 'agent@example.test', 'Agent', 'agent')
        self.assertEqual(self.enter(token)['Location'], f'{FRONTEND}/')
        self.client.post('/api/v1/auth/logout/')
        self.assert_refused(self.enter(token), 'used')
        self.assertEqual(EntryPassUse.objects.count(), 1)

    def test_expired_pass_is_refused(self):
        with patch('django.core.signing.time.time', return_value=time.time() - 120):
            token = issue_pass(7, 'agent@example.test', 'Agent', 'agent')
        self.assert_refused(self.enter(token), 'expired')
        self.assertFalse(User.objects.exists())

    def test_forged_and_tampered_passes_are_refused(self):
        with override_settings(EVENTS_ENTRY_SECRET='another-secret'):
            forged = issue_pass(7, 'agent@example.test', 'Agent', 'director')
        self.assert_refused(self.enter(forged), 'invalid')
        token = issue_pass(7, 'agent@example.test', 'Agent', 'agent')
        self.assert_refused(self.enter(token[:-2] + ('A' if token[-2] != 'A' else 'B') + token[-1]), 'invalid')
        self.assert_refused(self.enter(''), 'missing')

    def test_unknown_role_is_refused(self):
        self.assert_refused(self.enter(issue_pass(7, 'agent@example.test', 'Agent', 'admin')), 'invalid')

    def test_unsafe_next_paths_fall_back_to_home(self):
        for unsafe in ('//evil.example', 'https://evil.example', 'javascript:alert(1)'):
            response = self.enter(issue_pass(7, 'agent@example.test', 'Agent', 'agent', unsafe))
            self.assertEqual(response['Location'], f'{FRONTEND}/')

    def test_role_follows_the_latest_pass(self):
        self.enter(issue_pass(7, 'person@example.test', 'Person', 'agent'))
        self.enter(issue_pass(7, 'person@example.test', 'Person', 'director'))
        self.assertEqual(User.objects.get().role, 'director')
        self.assertEqual(User.objects.count(), 1)

    def test_pass_reactivates_a_synced_suspension_but_not_a_deactivated_account(self):
        user = User.objects.create_user('person@example.test', full_name='Person', cc_user_id=7, status='suspended')
        self.assertEqual(self.enter(issue_pass(7, 'person@example.test', 'Person', 'agent')).status_code, 302)
        user.refresh_from_db()
        self.assertEqual(user.status, 'active')
        user.is_active = False
        user.save()
        self.client.post('/api/v1/auth/logout/')
        self.assert_refused(self.enter(issue_pass(7, 'person@example.test', 'Person', 'agent')), 'suspended')

    def test_email_owned_by_another_cc_account_is_refused_cleanly(self):
        User.objects.create_user('person@example.test', full_name='Person', cc_user_id=7)
        self.assert_refused(self.enter(issue_pass(8, 'person@example.test', 'Person', 'agent')), 'account_conflict')
        self.assertEqual(User.objects.count(), 1)

    @override_settings(EVENTS_ENTRY_SECRET='')
    def test_missing_secret_refuses_every_pass(self):
        self.assert_refused(self.enter('anything'), 'not_configured')

    def test_password_sign_in_routes_are_gone(self):
        for route in ('register', 'login', 'password-reset', 'password-reset/confirm'):
            self.assertEqual(self.client.post(f'/api/v1/auth/{route}/', {}).status_code, 404)

    def test_logout_requires_csrf(self):
        client = APIClient(enforce_csrf_checks=True)
        client.get(enter_url(issue_pass(7, 'agent@example.test', 'Agent', 'agent')))
        self.assertEqual(client.post('/api/v1/auth/logout/').status_code, 403)
        token = client.get('/api/v1/auth/csrf/').data['csrfToken']
        self.assertEqual(client.post('/api/v1/auth/logout/', HTTP_X_CSRFTOKEN=token).status_code, 204)
        self.assertEqual(client.get('/api/v1/auth/me/').status_code, 403)

    @override_settings(COMMUNICATION_CENTRE_URL='https://cc.example.test')
    def test_config_tells_the_frontend_where_to_sign_in(self):
        self.assertEqual(self.client.get('/api/v1/auth/config/').data, {'sign_in_url': 'https://cc.example.test'})

    def test_make_entry_pass_command_prints_a_working_link(self):
        out = io.StringIO()
        call_command('make_entry_pass', '--cc-user-id', '9', '--email', 'director@example.test', '--role', 'director', stdout=out)
        link = urlsplit(out.getvalue().strip())
        response = self.client.get(f'{link.path}?{link.query}')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(User.objects.get().role, 'director')

    def test_cors_allowlist(self):
        result = self.client.options('/api/v1/auth/me/', HTTP_ORIGIN='http://localhost:8080', HTTP_ACCESS_CONTROL_REQUEST_METHOD='GET')
        self.assertEqual(result.get('Access-Control-Allow-Origin'), 'http://localhost:8080')
        denied = self.client.options('/api/v1/auth/me/', HTTP_ORIGIN='https://untrusted.example', HTTP_ACCESS_CONTROL_REQUEST_METHOD='GET')
        self.assertIsNone(denied.get('Access-Control-Allow-Origin'))

    @override_settings(DJANGO_API_ENABLED=False)
    def test_staged_api_is_disabled_without_cutover(self):
        self.assertEqual(self.client.get('/api/v1/auth/csrf/').status_code, 503)


class UsersAndDirectoryTests(TestCase):
    def setUp(self):
        self.director = User.objects.create_user('director@example.test', full_name='Director', role='director', cc_user_id=1)
        self.agent = User.objects.create_user('agent@example.test', full_name='Agent', role='agent', cc_user_id=2)
        self.client = APIClient()

    def test_staff_list_is_read_only(self):
        self.client.force_authenticate(self.agent)
        result = self.client.get('/api/v1/users/?role=agent')
        self.assertEqual([row['email'] for row in result.data['results']], ['agent@example.test'])
        self.client.force_authenticate(self.director)
        self.assertEqual(self.client.patch(f'/api/v1/users/{self.agent.pk}/', {'role': 'director'}).status_code, 405)
        self.assertEqual(self.client.post('/api/v1/users/sync-agents/').status_code, 405)
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get('/api/v1/users/').status_code, 403)

    def test_sync_adds_agents_suspends_leavers_and_leaves_directors_alone(self):
        leaver = User.objects.create_user('leaver@example.test', full_name='Leaver', role='agent', cc_user_id=3)
        listed = [(2, 'agent@example.test', 'Agent Renamed', ''), (4, 'new@example.test', 'New Agent', '+441622000004'),
                  (1, 'director@example.test', 'Director', '')]
        self.assertEqual(directory.sync_agents(listed), 3)
        self.assertEqual(User.objects.get(cc_user_id=4).role, 'agent')
        self.assertEqual(User.objects.get(cc_user_id=4).zoom_phone_number, '+441622000004')
        self.assertEqual(User.objects.get(cc_user_id=2).full_name, 'Agent Renamed')
        self.assertEqual(User.objects.get(cc_user_id=1).role, 'director')
        leaver.refresh_from_db()
        self.assertEqual(leaver.status, 'suspended')

    def test_conflicting_agent_is_skipped_not_fatal(self):
        listed = [(9, 'agent@example.test', 'Clash', ''), (4, 'new@example.test', 'New Agent', '')]
        self.assertEqual(directory.sync_agents(listed), 1)
        self.assertTrue(User.objects.filter(cc_user_id=4).exists())
        self.assertFalse(User.objects.filter(cc_user_id=9).exists())

    def test_empty_agent_list_suspends_nobody(self):
        self.assertEqual(directory.sync_agents([]), 0)
        self.agent.refresh_from_db()
        self.assertEqual(self.agent.status, 'active')

    def test_malformed_agent_entries_are_skipped(self):
        parsed = directory.parse_agents([{'id': 4, 'email': 'A@Example.test', 'name': ' A '}, {'id': True, 'email': 'x@y'},
                                         {'id': 5}, 'junk', {'id': -1, 'email': 'z@y'}])
        self.assertEqual(parsed, [(4, 'a@example.test', 'A', '')])
        with self.assertRaises(directory.InvalidAgentList):
            directory.parse_agents({'id': 4})
