from datetime import datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo
import uuid

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from .models import (
    ActivityLog, CallbackTask, ContactNote, EmailTemplate, Event, EventAllocation, EventbriteAttendee,
    EventbriteEvent, EventCall, FeedbackCall, OperationalStatus, Person, RecordingEmail, Registration, SyncRun,
    ZoomAttendanceCheck, ZoomParticipant,
)
from . import calls as calls_module, email_templates, intake, keys, services, stats as stats_module, windows, zoom_attendance

User = get_user_model()
LONDON = ZoneInfo('Europe/London')
KEY = {'HTTP_X_INTEGRATION_KEY': 'isolated-test-integration-key'}


def london(value):
    return datetime.fromisoformat(value).replace(tzinfo=LONDON)


class OperationsTests(TestCase):
    """Directors see everything; agents see allocated events whose window is open."""

    @classmethod
    def setUpTestData(cls):
        cls.director = User.objects.create_user('director@example.test', full_name='Director', role='director', cc_user_id=1)
        cls.agent = User.objects.create_user('agent@example.test', full_name='Agent', role='agent', cc_user_id=2)
        cls.other_agent = User.objects.create_user('other@example.test', full_name='Other Agent', role='agent', cc_user_id=3)
        cls.event = Event.objects.create(master_event_key='2026-11-01T12:00:00.000Z', event_name='Open Day', start_at=timezone.now() + timedelta(days=1), allocate_all_agents=True)
        cls.person = Person.objects.create(identity_key='email:person@example.test', full_name='Attendee', email='person@example.test')
        cls.booking = Registration.objects.create(booking_key='booking-one', event=cls.event, person=cls.person)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.agent)

    def hidden_booking(self, **event_fields):
        event = Event.objects.create(master_event_key=str(uuid.uuid4()), event_name='Hidden', **event_fields)
        person = Person.objects.create(identity_key=f'email:{uuid.uuid4()}@example.test', full_name='Hidden')
        return Registration.objects.create(booking_key=str(uuid.uuid4()), event=event, person=person)

    def test_anonymous_cannot_access_data(self):
        self.client.force_authenticate(None)
        for endpoint in ['events', 'people', 'registrations', 'attendance', 'notes', 'follow-ups', 'feedback', 'dashboard', 'reports', 'my/calls']:
            self.assertEqual(self.client.get(f'/api/v1/{endpoint}/').status_code, 403)

    def test_agent_reads_but_only_directors_edit_master_data(self):
        self.assertEqual(self.client.get('/api/v1/events/').status_code, 200)
        payload = {'master_event_key': 'new-key', 'event_name': 'New Event'}
        self.assertEqual(self.client.post('/api/v1/events/', payload).status_code, 403)
        self.client.force_authenticate(self.director)
        self.assertEqual(self.client.post('/api/v1/events/', payload).status_code, 201)
        self.assertEqual(self.client.delete(f'/api/v1/events/{self.event.pk}/').status_code, 405)
        self.assertEqual(self.client.put(f'/api/v1/people/{self.person.pk}/', {}).status_code, 405)

    def test_agent_cannot_see_unallocated_or_out_of_window_events(self):
        unallocated = self.hidden_booking(start_at=timezone.now() + timedelta(days=1))
        too_early = self.hidden_booking(start_at=timezone.now() + timedelta(days=10), allocate_all_agents=True)
        long_past = self.hidden_booking(start_at=timezone.now() - timedelta(days=60), allocate_all_agents=True)
        listed = {row['id'] for row in self.client.get('/api/v1/events/').data['results']}
        self.assertEqual(listed, {str(self.event.pk)})
        for booking in (unallocated, too_early, long_past):
            self.assertEqual(self.client.get(f'/api/v1/registrations/{booking.pk}/').status_code, 404)
            self.assertEqual(self.client.post(f'/api/v1/registrations/{booking.pk}/intent/', {'intent': 'confirmed'}).status_code, 404)
            self.assertEqual(self.client.get(f'/api/v1/people/{booking.person_id}/').status_code, 404)
        self.client.force_authenticate(self.director)
        self.assertEqual(len(self.client.get('/api/v1/events/').data['results']), 4)

    def test_individual_allocation_opens_the_event_to_that_agent_only(self):
        booking = self.hidden_booking(start_at=timezone.now() + timedelta(days=1))
        EventAllocation.objects.create(event=booking.event, agent=self.agent)
        self.assertEqual(self.client.get(f'/api/v1/registrations/{booking.pk}/').status_code, 200)
        self.client.force_authenticate(self.other_agent)
        self.assertEqual(self.client.get(f'/api/v1/registrations/{booking.pk}/').status_code, 404)

    def test_suspended_agent_is_locked_out(self):
        User.objects.filter(pk=self.agent.pk).update(status='suspended')
        self.agent.refresh_from_db()
        self.client.force_authenticate(self.agent)
        self.assertEqual(self.client.get('/api/v1/events/').status_code, 403)

    def test_one_person_has_multiple_events_and_status_rows_are_created(self):
        event = Event.objects.create(master_event_key='second-key', event_name='Second')
        Registration.objects.create(booking_key='booking-two', event=event, person=self.person)
        self.assertEqual(Person.objects.count(), 1)
        self.assertEqual(self.person.registrations.count(), 2)
        self.assertEqual(OperationalStatus.objects.count(), 2)

    def test_person_email_deduplication(self):
        self.client.force_authenticate(self.director)
        result = self.client.post('/api/v1/people/', {'email': 'PERSON@example.test', 'full_name': 'Duplicate'})
        self.assertEqual(result.status_code, 400)
        self.assertEqual(Person.objects.count(), 1)

    def test_imported_legacy_audit_without_snapshot_can_be_undone(self):
        state = OperationalStatus.objects.get(booking=self.booking)
        state.attendance_intent = 'declined'
        state.save()
        ActivityLog.objects.create(booking=self.booking, action='intent_updated', detail={'previous': 'confirmed', 'previous_state': None})
        result = self.client.post(f'/api/v1/registrations/{self.booking.pk}/undo/')
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.data['attendance_intent'], 'confirmed')

    def test_registration_relationships_cannot_be_rewritten(self):
        self.client.force_authenticate(self.director)
        event = Event.objects.create(master_event_key='second-key', event_name='Second')
        result = self.client.patch(f'/api/v1/registrations/{self.booking.pk}/', {'event': str(event.pk)})
        self.assertEqual(result.status_code, 400)

    def test_intent_and_audit_are_atomic_and_undo_clears_contact_stamp(self):
        url = f'/api/v1/registrations/{self.booking.pk}/'
        result = self.client.post(url+'intent/', {'intent': 'confirmed', 'note': 'Confirmed by phone', 'expected_version': 0})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(ContactNote.objects.count(), 1)
        self.assertEqual(ActivityLog.objects.count(), 1)
        self.assertEqual(result.data['attendance_intent'], 'confirmed')
        self.assertEqual(self.client.post(url+'undo/', {'expected_version': 1}).status_code, 200)
        state = OperationalStatus.objects.get(booking=self.booking)
        self.assertEqual(state.attendance_intent, 'not_contacted')
        self.assertIsNone(state.last_contacted_at)
        self.assertIsNone(state.last_contacted_by)
        self.assertEqual(self.client.post(url+'undo/', {}).status_code, 400)
        self.assertEqual(ContactNote.objects.count(), 1)  # Notes remain in history.

    def test_audit_failure_rolls_back_status_and_note(self):
        with patch('api_events.services.log', side_effect=RuntimeError('Synthetic failure')):
            with self.assertRaises(RuntimeError):
                services.set_intent(self.booking, self.agent, 'confirmed', note='Must roll back')
        self.assertEqual(OperationalStatus.objects.get(booking=self.booking).attendance_intent, 'not_contacted')
        self.assertEqual(ContactNote.objects.count(), 0)

    def test_stale_version_conflicts_without_changing_data(self):
        services.set_intent(self.booking, self.agent, 'confirmed')
        result = self.client.post(f'/api/v1/registrations/{self.booking.pk}/attendance/', {'attendance': 'attended', 'expected_version': 0})
        self.assertEqual(result.status_code, 409)
        self.assertEqual(OperationalStatus.objects.get(booking=self.booking).actual_attendance, 'unknown')

    def test_invalid_intent_does_not_write(self):
        result = self.client.post(f'/api/v1/registrations/{self.booking.pk}/intent/', {'intent': 'arbitrary'})
        self.assertEqual(result.status_code, 400)
        self.assertEqual(ActivityLog.objects.count(), 0)

    def test_callback_schedule_and_undo_preserve_cancelled_history(self):
        task = services.schedule_callback(self.booking, self.agent, timezone.now() + timedelta(days=1))
        self.assertEqual(OperationalStatus.objects.get(booking=self.booking).attendance_intent, 'call_back')
        services.undo(self.booking, self.agent)
        task.refresh_from_db()
        self.assertEqual(task.status, 'cancelled')
        self.assertEqual(CallbackTask.objects.count(), 1)
        self.assertEqual(self.client.get('/api/v1/follow-ups/').data['count'], 0)

    def test_callback_completion_and_reschedule_can_be_undone(self):
        due = timezone.now() + timedelta(days=1)
        task = services.schedule_callback(self.booking, self.agent, due)
        services.change_callback(task, self.agent, 'reschedule', due_at=due + timedelta(days=1))
        services.undo(self.booking, self.agent)
        task.refresh_from_db()
        self.assertEqual(task.due_at, due)
        services.change_callback(task, self.agent, 'complete', intent='confirmed')
        services.undo(self.booking, self.agent)
        task.refresh_from_db()
        self.assertEqual(task.status, 'open')
        self.assertIsNone(task.completed_at)

    def test_agent_cannot_schedule_a_callback_on_a_hidden_booking(self):
        hidden = self.hidden_booking(start_at=timezone.now() + timedelta(days=1))
        result = self.client.post('/api/v1/follow-ups/', {'booking': str(hidden.pk), 'due_at': (timezone.now() + timedelta(hours=3)).isoformat()})
        self.assertEqual(result.status_code, 404)
        self.assertEqual(CallbackTask.objects.count(), 0)

    def test_note_scope_author_and_edit_permissions(self):
        result = self.client.post('/api/v1/notes/', {'booking': str(self.booking.pk), 'body': 'Call note', 'created_by': str(self.other_agent.pk)})
        self.assertEqual(result.status_code, 201)
        note = ContactNote.objects.get()
        self.assertEqual(note.created_by, self.agent)
        self.client.force_authenticate(self.other_agent)
        self.assertEqual(self.client.patch(f'/api/v1/notes/{note.pk}/', {'body': 'Changed'}).status_code, 403)
        self.client.force_authenticate(self.director)
        self.assertEqual(self.client.patch(f'/api/v1/notes/{note.pk}/', {'body': 'Changed'}).status_code, 200)
        self.assertEqual(ActivityLog.objects.filter(action='note_updated').count(), 1)

    def test_agent_cannot_note_a_hidden_booking(self):
        hidden = self.hidden_booking(start_at=timezone.now() + timedelta(days=1))
        self.assertEqual(self.client.post('/api/v1/notes/', {'booking': str(hidden.pk), 'body': 'Sneaky'}).status_code, 404)
        self.assertEqual(self.client.post('/api/v1/notes/', {'person': str(hidden.person_id), 'body': 'Sneaky'}).status_code, 404)
        self.assertEqual(ContactNote.objects.count(), 0)

    def test_note_rejects_mismatched_person(self):
        other = Person.objects.create(identity_key='composite:other|', full_name='Other')
        result = self.client.post('/api/v1/notes/', {'booking': str(self.booking.pk), 'person': str(other.pk), 'body': 'Wrong scope'})
        self.assertEqual(result.status_code, 400)

    def test_bulk_missing_or_hidden_id_does_not_partially_write(self):
        hidden = self.hidden_booking(start_at=timezone.now() + timedelta(days=1))
        for other_id in (uuid.uuid4(), hidden.pk):
            result = self.client.post('/api/v1/registrations/bulk-intent/', {'booking_ids': [str(self.booking.pk), str(other_id)], 'intent': 'confirmed'}, format='json')
            self.assertEqual(result.status_code, 400)
        self.assertEqual(ActivityLog.objects.count(), 0)

    def test_bulk_late_conflict_rolls_back_earlier_writes(self):
        other = Person.objects.create(identity_key='email:other@example.test', email='other@example.test')
        second = Registration.objects.create(booking_key='second', event=self.event, person=other)
        ids = sorted([self.booking.pk, second.pk])
        OperationalStatus.objects.filter(booking_id=ids[-1]).update(version=1)
        result = self.client.post('/api/v1/registrations/bulk-attendance/', {'booking_ids': [str(value) for value in ids], 'attendance': 'attended', 'expected_version': 0}, format='json')
        self.assertEqual(result.status_code, 409)
        self.assertEqual(ActivityLog.objects.count(), 0)
        self.assertFalse(OperationalStatus.objects.filter(actual_attendance='attended').exists())

    def test_dashboard_and_reports_are_for_directors(self):
        self.assertEqual(self.client.get('/api/v1/dashboard/').status_code, 403)
        self.client.force_authenticate(self.director)
        services.set_intent(self.booking, self.agent, 'confirmed')
        services.set_attendance(self.booking, self.agent, 'attended')
        result = self.client.get('/api/v1/dashboard/')
        self.assertEqual(result.data['overall']['booked'], 1)
        self.assertEqual(result.data['overall']['confirmationRate'], 100)
        self.assertEqual(result.data['overall']['showUpRate'], 100)
        report = self.client.get('/api/v1/reports/?range=7')
        self.assertEqual(len(report.data['rows']), 1)
        self.assertEqual(self.client.get('/api/v1/reports/?range=invalid').status_code, 400)

    def test_registration_representation_retains_nested_person_and_status(self):
        result = self.client.get(f'/api/v1/registrations/{self.booking.pk}/')
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.data['person']['email'], self.person.email)
        self.assertEqual(result.data['status']['attendance_intent'], 'not_contacted')

    def test_lists_carry_the_names_the_screens_show(self):
        services.set_intent(self.booking, self.agent, 'confirmed', note='Spoke to them')
        services.schedule_callback(self.booking, self.agent, timezone.now() + timedelta(days=1))
        activity = self.client.get(f'/api/v1/activities/?booking_id={self.booking.pk}').data['results'][0]
        self.assertEqual((activity['actor_name'], activity['person_name'], activity['event_name']), ('Agent', 'Attendee', 'Open Day'))
        self.assertEqual(self.client.get(f'/api/v1/notes/?booking_id={self.booking.pk}').data['results'][0]['author_name'], 'Agent')
        callback = self.client.get('/api/v1/follow-ups/').data['results'][0]
        self.assertEqual(callback['owner_name'], 'Agent')
        self.assertEqual(callback['booking_detail']['event']['event_name'], 'Open Day')
        booking = self.client.get(f'/api/v1/registrations/{self.booking.pk}/').data
        self.assertEqual((booking['event_summary']['event_name'], booking['feedback']), ('Open Day', None))
        self.assertEqual(self.client.get('/api/v1/events/?page_size=1').data['count'], 1)

    def test_activity_history_is_read_only(self):
        services.set_intent(self.booking, self.agent, 'confirmed')
        row = ActivityLog.objects.first()
        self.assertEqual(self.client.delete(f'/api/v1/activities/{row.pk}/').status_code, 405)
        self.assertEqual(self.client.post('/api/v1/activities/', {'action': 'forged'}).status_code, 405)


class AllocationTests(TestCase):
    """Allocation is made only on the Communication Centre's Director page (integration/allocations/)."""

    def setUp(self):
        self.director = User.objects.create_user('director@example.test', full_name='Director', role='director', cc_user_id=1)
        self.event = Event.objects.create(master_event_key='alloc', event_name='Allocated', start_at=timezone.now() + timedelta(days=1))
        self.client = APIClient()
        self.client.force_authenticate(self.director)

    def test_events_has_no_allocation_page_of_its_own(self):
        self.assertEqual(self.client.get(f'/api/v1/events/{self.event.pk}/allocation/').status_code, 404)
        self.assertEqual(self.client.put(f'/api/v1/events/{self.event.pk}/', {'allocate_all_agents': True}, format='json').status_code, 405)

    def test_allocation_is_not_editable_through_the_event_itself(self):
        self.client.patch(f'/api/v1/events/{self.event.pk}/', {'allocate_all_agents': True}, format='json')
        self.event.refresh_from_db()
        self.assertFalse(self.event.allocate_all_agents)


class IntegrationAllocationTests(TestCase):
    """The Communication Centre's "Event allocation" page reads and saves through integration/allocations/."""
    url = '/api/v1/integration/allocations/'

    def setUp(self):
        self.agent = User.objects.create_user('agent@example.test', full_name='Agent', role='agent', cc_user_id=2)
        self.second = User.objects.create_user('second@example.test', full_name='Second', role='agent', cc_user_id=3)
        now = timezone.now()
        self.soon = Event.objects.create(master_event_key='soon', event_name='Soon', start_at=now + timedelta(days=5))
        self.later = Event.objects.create(master_event_key='later', event_name='Later', start_at=now + timedelta(days=90))
        self.finished = Event.objects.create(master_event_key='finished', event_name='Finished', start_at=now - timedelta(days=2), end_at=now - timedelta(days=2) + timedelta(hours=1))
        Event.objects.create(master_event_key='old', event_name='Long gone', start_at=now - timedelta(days=30))
        Event.objects.create(master_event_key='cancelled', event_name='Cancelled', start_at=now + timedelta(days=3), status='canceled')
        person = Person.objects.create(identity_key='email:p@example.test', full_name='P', email='p@example.test')
        Registration.objects.create(booking_key='s1', event=self.soon, person=person)
        self.client = APIClient()
        self.actor = {'id': 1, 'email': 'Director@Example.test', 'name': 'Director'}

    def change(self, event, all_agents=False, agent_ids=(), expected=None):
        return {'event_id': str(event.pk), 'all_agents': all_agents, 'agent_ids': list(agent_ids),
                'expected': expected or {'all_agents': False, 'agent_ids': []}}

    def save(self, changes, **extra):
        return self.client.post(self.url, {'actor': self.actor, 'changes': changes, **extra}, format='json', **KEY)

    def test_needs_the_key(self):
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url, {}, format='json').status_code, 403)

    def test_board_lists_events_still_to_call_about(self):
        data = self.client.get(self.url, **KEY).data
        self.assertEqual([row['event_name'] for row in data['events']], ['Finished', 'Soon'])
        soon = data['events'][1]
        self.assertEqual((soon['booked'], soon['to_call'], soon['phase'], soon['agent_ids']), (1, 1, None, []))
        self.assertEqual(data['events'][0]['phase'], windows.FEEDBACK)
        self.assertEqual([(a['id'], a['name']) for a in data['agents']], [(2, 'Agent'), (3, 'Second')])
        self.assertIn('Later', [row['event_name'] for row in self.client.get(self.url + '?days=120', **KEY).data['events']])
        self.assertEqual(self.client.get(self.url + '?days=0', **KEY).status_code, 400)

    def test_saves_a_batch_by_communication_centre_id_and_records_the_director(self):
        result = self.save([self.change(self.soon, agent_ids=[3, 2]), self.change(self.finished, all_agents=True)], reason='Balanced by bookings')
        self.assertEqual((result.status_code, result.data['changed']), (200, 2))
        self.assertEqual(set(EventAllocation.objects.filter(event=self.soon).values_list('agent__cc_user_id', flat=True)), {2, 3})
        self.finished.refresh_from_db()
        self.assertTrue(self.finished.allocate_all_agents)
        director = User.objects.get(cc_user_id=1)
        self.assertEqual((director.role, director.email), ('director', 'director@example.test'))
        log = ActivityLog.objects.filter(action='allocation_updated', event=self.soon).get()
        self.assertEqual((log.actor, log.detail['reason']), (director, 'Balanced by bookings'))
        board = self.client.get(self.url, **KEY).data
        self.assertEqual([row['agent_ids'] for row in board['events']], [[], [2, 3]])
        self.assertEqual(board['history'][0]['actor'], 'Director')
        self.assertEqual({row['event_name']: row['after']['agent_ids'] for row in board['history']}['Soon'], [2, 3])
        # The agent now has the finished event's feedback calls.
        tasks = self.client.get('/api/v1/integration/agent-tasks/?cc_user_id=2', **KEY).data['tasks']
        self.assertIn('Finished', [task['event_name'] for task in tasks])

    def test_a_stale_page_saves_nothing(self):
        self.save([self.change(self.soon, agent_ids=[2])])
        result = self.save([self.change(self.finished, agent_ids=[3]), self.change(self.soon, agent_ids=[3])])
        self.assertEqual(result.status_code, 409)
        self.assertEqual(result.data['events'], ['Soon'])
        self.assertFalse(EventAllocation.objects.filter(event=self.finished).exists())
        fresh = self.change(self.soon, agent_ids=[3], expected={'all_agents': False, 'agent_ids': [2]})
        self.assertEqual(self.save([fresh]).data['changed'], 1)

    def test_rejects_unknown_people_and_events_without_saving(self):
        User.objects.create_user('boss@example.test', full_name='Boss', role='director', cc_user_id=9)
        for changes in (
            [self.change(self.soon, agent_ids=[2]), self.change(self.finished, agent_ids=[9])],   # a director is not an agent
            [self.change(self.soon, agent_ids=[2]), self.change(self.finished, agent_ids=[404])],
            [self.change(self.soon, agent_ids=[2]), {**self.change(self.finished), 'event_id': str(uuid.uuid4())}],
            [self.change(self.soon, agent_ids=[2]), {**self.change(self.finished), 'event_id': 'not-a-uuid'}],
            [self.change(self.soon, agent_ids=[2, 2])],
            [{'event_id': str(self.soon.pk), 'all_agents': True}],
            [],
        ):
            self.assertEqual(self.save(changes).status_code, 400, changes)
        self.assertFalse(EventAllocation.objects.exists())
        self.actor = {'id': 'x', 'email': 'd@example.test'}
        self.assertEqual(self.save([self.change(self.soon, agent_ids=[2])]).status_code, 400)

    def test_unchanged_rows_are_not_logged(self):
        result = self.save([self.change(self.soon)])
        self.assertEqual(result.data['changed'], 0)
        self.assertFalse(ActivityLog.objects.filter(action='allocation_updated').exists())


class StatsTests(TestCase):
    """Calls, outcomes and feedback per person (stats.py): the Dashboard, Reports and each agent's own numbers."""

    def setUp(self):
        self.director = User.objects.create_user('director@example.test', full_name='Director', role='director', cc_user_id=1)
        self.agent = User.objects.create_user('agent@example.test', full_name='Agent', role='agent', cc_user_id=2)
        self.second = User.objects.create_user('second@example.test', full_name='Second', role='agent', cc_user_id=3)
        now = timezone.now()
        self.soon = Event.objects.create(master_event_key='soon', event_name='Soon', start_at=now + timedelta(days=2), allocate_all_agents=True)
        self.past = Event.objects.create(master_event_key='past', event_name='Past', start_at=now - timedelta(days=3), end_at=now - timedelta(days=3) + timedelta(hours=1))
        self.bookings = []
        for index, event in enumerate([self.soon, self.soon, self.soon, self.past, self.past]):
            person = Person.objects.create(identity_key=f'email:p{index}@example.test', full_name=f'Person {index}', email=f'p{index}@example.test')
            self.bookings.append(Registration.objects.create(booking_key=f'b{index}', event=event, person=person))
        one, two, three, four, five = self.bookings
        EventCall.objects.create(booking=one, agent=self.agent, number='07123456780', status='matched', result='answered', duration_seconds=120)
        EventCall.objects.create(booking=two, agent=self.agent, number='07123456781', status='matched', result='no_answer', duration_seconds=0)
        EventCall.objects.create(booking=three, agent=self.second, number='07123456782', status='pending')
        services.set_intent(one, self.agent, 'confirmed')
        services.set_intent(two, self.agent, 'declined')
        services.set_intent(three, self.second, 'confirmed')
        services.set_intent(three, self.second, 'maybe')
        services.record_feedback(four, self.agent, 'answered', 5, 'Great day')
        services.record_feedback(five, self.second, 'answered', 2, '')
        self.client = APIClient()
        self.client.force_authenticate(self.director)

    def test_director_stats_in_total_per_person_and_feedback(self):
        data = self.client.get('/api/v1/stats/?range=all').data
        calls = data['calls']
        self.assertEqual((calls['dialled'], calls['answered'], calls['talk_seconds'], calls['answer_rate']), (3, 1, 120, 33.3))
        self.assertEqual((calls['contacted'], calls['confirmed'], calls['declined']), (3, 1, 1))
        self.assertEqual((calls['feedback'], calls['average_rating']), (2, 3.5))
        rows = {row['name']: row for row in data['by_person']}
        self.assertEqual(list(rows), ['Agent', 'Second'])
        self.assertEqual((rows['Agent']['dialled'], rows['Agent']['confirmed'], rows['Agent']['declined'], rows['Agent']['feedback']), (2, 1, 1, 1))
        # Second's confirmation was changed to "maybe": still contacted, no longer confirmed.
        self.assertEqual((rows['Second']['contacted'], rows['Second']['confirmed'], rows['Second']['average_rating']), (1, 0, 2.0))
        feedback = data['feedback']
        self.assertEqual((feedback['answered'], feedback['average_rating']), (2, 3.5))
        self.assertEqual([row['count'] for row in feedback['ratings']], [0, 1, 0, 0, 1])
        self.assertEqual([(c['event_name'], c['rating'], c['comment'], c['called_by']) for c in feedback['comments']], [('Past', 5, 'Great day', 'Agent')])

    def test_the_range_limits_the_events(self):
        upcoming = self.client.get('/api/v1/stats/?range=upcoming').data
        self.assertEqual((upcoming['calls']['dialled'], upcoming['calls']['feedback']), (3, 0))
        only_past = self.client.get(f'/api/v1/stats/?event_id={self.past.pk}').data
        self.assertEqual((only_past['calls']['dialled'], only_past['feedback']['answered']), (0, 2))

    def test_an_undo_takes_the_outcome_back_off(self):
        services.undo(self.bookings[0], self.agent)
        rows = {row['name']: row for row in self.client.get('/api/v1/stats/').data['by_person']}
        self.assertEqual((rows['Agent']['contacted'], rows['Agent']['confirmed']), (1, 0))

    def test_stats_are_for_directors(self):
        self.client.force_authenticate(self.agent)
        self.assertEqual(self.client.get('/api/v1/stats/').status_code, 403)

    def test_my_numbers_today_this_week_and_last_week(self):
        # An hour before this Monday (local time) is always last week.
        local = timezone.now().astimezone(windows.local_zone())
        monday = datetime.combine(local.date() - timedelta(days=local.weekday()), datetime.min.time(), tzinfo=windows.local_zone())
        EventCall.objects.create(booking=self.bookings[0], agent=self.agent, number='07123456780', status='matched', result='answered',
                                 duration_seconds=60, dialled_at=monday - timedelta(hours=1))
        self.client.force_authenticate(self.agent)
        numbers = self.client.get('/api/v1/my/calls/').data['numbers']
        self.assertEqual((numbers['today']['dialled'], numbers['today']['confirmed'], numbers['today']['feedback']), (2, 1, 1))
        self.assertEqual((numbers['this_week']['dialled'], numbers['this_week']['talk_seconds']), (2, 120))
        self.assertEqual((numbers['last_week']['dialled'], numbers['last_week']['talk_seconds']), (1, 60))
        figures = stats_module.figures(person=self.agent)
        self.assertEqual((figures['dialled'], figures['talk_seconds']), (3, 180))

    def test_my_numbers_for_the_communication_centre(self):
        data = APIClient().get('/api/v1/integration/agent-tasks/?cc_user_id=3', **KEY).data
        self.assertEqual((data['numbers']['today']['dialled'], data['numbers']['today']['contacted']), (1, 1))
        self.assertIsNone(APIClient().get('/api/v1/integration/agent-tasks/?cc_user_id=999', **KEY).data['numbers'])


class WindowTests(TestCase):
    def event(self, start, end=None, status='live'):
        return Event(master_event_key=start, event_name='E', start_at=london(start), end_at=london(end) if end else None, status=status)

    def test_confirmation_opens_two_days_before_from_midnight(self):
        # Wednesday 11 November opens on Monday 9 November.
        self.assertEqual(windows.confirmation_opens_at(london('2026-11-11T10:00')), london('2026-11-09T00:00'))

    def test_monday_and_tuesday_events_open_on_friday(self):
        self.assertEqual(windows.confirmation_opens_at(london('2026-11-09T10:00')), london('2026-11-06T00:00'))
        self.assertEqual(windows.confirmation_opens_at(london('2026-11-10T10:00')), london('2026-11-06T00:00'))

    @override_settings(EVENTS_HOLIDAYS=['2026-12-25'])
    def test_holidays_move_the_opening_back(self):
        # Monday 28 December: Saturday -> Friday 25th is a holiday -> Thursday 24th.
        self.assertEqual(windows.confirmation_opens_at(london('2026-12-28T10:00')), london('2026-12-24T00:00'))

    def test_phases(self):
        event = self.event('2026-11-11T10:00', '2026-11-11T12:00')
        self.assertIsNone(windows.phase(event, london('2026-11-08T23:59')))
        self.assertEqual(windows.phase(event, london('2026-11-09T00:00')), windows.CONFIRMATION)
        self.assertEqual(windows.phase(event, london('2026-11-11T09:59')), windows.CONFIRMATION)
        self.assertEqual(windows.phase(event, london('2026-11-11T11:00')), windows.FEEDBACK)
        self.assertFalse(windows.feedback_open(event, london('2026-11-11T11:00')))
        self.assertTrue(windows.feedback_open(event, london('2026-11-12T09:00')))
        self.assertEqual(windows.phase(event, london('2026-11-18T11:59')), windows.FEEDBACK)
        self.assertIsNone(windows.phase(event, london('2026-11-18T12:00')))

    def test_cancelled_events_have_no_calls(self):
        event = self.event('2026-11-11T10:00', status='canceled')
        self.assertIsNone(windows.phase(event, london('2026-11-10T10:00')))


class FeedbackAndWorklistTests(TestCase):
    def setUp(self):
        self.director = User.objects.create_user('director@example.test', full_name='Director', role='director', cc_user_id=1)
        self.agent = User.objects.create_user('agent@example.test', full_name='Agent', role='agent', cc_user_id=2)
        now = timezone.now()
        self.upcoming = Event.objects.create(master_event_key='up', event_name='Upcoming', start_at=now + timedelta(days=1), allocate_all_agents=True)
        self.finished = Event.objects.create(master_event_key='done', event_name='Finished', start_at=now - timedelta(days=1, hours=2), end_at=now - timedelta(days=1), allocate_all_agents=True)
        self.person = Person.objects.create(identity_key='email:p@example.test', full_name='P', email='p@example.test')
        self.upcoming_booking = Registration.objects.create(booking_key='u1', event=self.upcoming, person=self.person)
        self.finished_booking = Registration.objects.create(booking_key='f1', event=self.finished, person=self.person)
        cancelled = Person.objects.create(identity_key='email:c@example.test', full_name='C', email='c@example.test')
        Registration.objects.create(booking_key='u2', event=self.upcoming, person=cancelled, booking_status='Not Attending')
        self.client = APIClient()
        self.client.force_authenticate(self.agent)

    def feedback(self, booking, **data):
        return self.client.post(f'/api/v1/registrations/{booking.pk}/feedback/', data, format='json')

    def test_feedback_only_after_the_event(self):
        self.assertEqual(self.feedback(self.upcoming_booking, outcome='answered', rating=5).status_code, 403)
        result = self.feedback(self.finished_booking, outcome='answered', rating=4, comment=' Useful ')
        self.assertEqual(result.status_code, 200)
        saved = FeedbackCall.objects.get()
        self.assertEqual((saved.rating, saved.comment, saved.called_by), (4, 'Useful', self.agent))
        self.assertEqual(ActivityLog.objects.filter(action='feedback_recorded').count(), 1)

    def test_answered_feedback_needs_a_rating_and_a_later_call_replaces_it(self):
        self.assertEqual(self.feedback(self.finished_booking, outcome='answered').status_code, 400)
        self.assertEqual(self.feedback(self.finished_booking, outcome='answered', rating=6).status_code, 400)
        self.feedback(self.finished_booking, outcome='no_answer', rating=3)
        self.assertIsNone(FeedbackCall.objects.get().rating)
        self.feedback(self.finished_booking, outcome='answered', rating=2)
        self.assertEqual(FeedbackCall.objects.get().rating, 2)
        self.assertEqual(FeedbackCall.objects.count(), 1)

    def test_my_calls_lists_required_confirmations_and_optional_feedback(self):
        tasks = {task['event_name']: task for task in self.client.get('/api/v1/my/calls/').data['tasks']}
        self.assertEqual(set(tasks), {'Upcoming', 'Finished'})
        self.assertTrue(tasks['Upcoming']['required'])
        self.assertEqual((tasks['Upcoming']['booked'], tasks['Upcoming']['to_call']), (1, 1))
        self.assertFalse(tasks['Finished']['required'])
        self.assertTrue(tasks['Finished']['feedback_open'])

    def test_integration_endpoints_need_the_key(self):
        client = APIClient()
        self.assertEqual(client.get('/api/v1/integration/summary/').status_code, 403)
        self.assertEqual(client.get('/api/v1/integration/summary/', HTTP_X_INTEGRATION_KEY='wrong').status_code, 403)
        client.force_authenticate(self.director)
        self.assertEqual(client.get('/api/v1/integration/summary/').status_code, 403)

    def test_integration_agent_tasks_and_summary(self):
        client = APIClient()
        tasks = client.get('/api/v1/integration/agent-tasks/?cc_user_id=2', **KEY).data['tasks']
        self.assertEqual({task['event_name'] for task in tasks}, {'Upcoming', 'Finished'})
        self.assertEqual(client.get('/api/v1/integration/agent-tasks/?cc_user_id=999', **KEY).data['tasks'], [])
        self.assertEqual(client.get('/api/v1/integration/agent-tasks/', **KEY).status_code, 400)
        services.set_intent(self.upcoming_booking, self.agent, 'confirmed')
        Event.objects.create(master_event_key='nobody', event_name='Nobody allocated', start_at=timezone.now() + timedelta(days=1))
        summary = client.get('/api/v1/integration/summary/', **KEY).data
        self.assertEqual(summary['upcoming_7_days']['booked'], 1)
        self.assertEqual(summary['upcoming_7_days']['confirmed_rate'], 100)
        self.assertEqual([row['event_name'] for row in summary['unallocated_events']], ['Nobody allocated'])
        self.assertEqual(summary['last_event']['event_name'], 'Finished')


class EventCallTests(TestCase):
    """Calling through Zoom Phone and the Communication Centre's matches (calls.py)."""

    def setUp(self):
        self.director = User.objects.create_user('director@example.test', full_name='Director', role='director', cc_user_id=1)
        self.agent = User.objects.create_user('agent@example.test', full_name='Agent', role='agent', cc_user_id=2, zoom_phone_number='+441622000000')
        self.event = Event.objects.create(master_event_key='call', event_name='Call Day', start_at=timezone.now() + timedelta(days=1), allocate_all_agents=True)
        self.person = Person.objects.create(identity_key='email:p@example.test', full_name='P', email='p@example.test', phone='07123 456780')
        self.booking = Registration.objects.create(booking_key='c1', event=self.event, person=self.person)
        self.client = APIClient()
        self.client.force_authenticate(self.agent)

    def dial(self, booking=None):
        return self.client.post(f'/api/v1/registrations/{(booking or self.booking).pk}/dial/')

    def post_calls(self, calls):
        return APIClient().post('/api/v1/integration/calls/', {'calls': calls}, format='json', **KEY)

    def matched(self, call, **extra):
        return {'id': str(call.pk), 'status': 'matched', 'cc_call_id': 501, 'result': 'answered', 'started_at': '2026-11-03T10:00:30+00:00',
                'duration_seconds': 95, 'transcript_status': 'pending', 'transcript_text': '',
                'recordings': [{'id': 9, 'duration_seconds': 90, 'transcript_status': 'pending', 'audio_url': 'https://cc.example.test/api/callcentre/events/recordings/t/audio/'}],
                **extra}

    def test_dial_opens_zoom_from_the_agents_line_and_records_the_press(self):
        result = self.dial()
        self.assertEqual(result.status_code, 201)
        self.assertEqual(result.data['zoom_url'], 'zoomphonecall://+447123456780?callerid=%2B441622000000')
        self.assertEqual(result.data['tel_url'], 'tel:+447123456780')
        call = EventCall.objects.get()
        self.assertEqual((call.agent, call.number, call.status), (self.agent, '+447123456780', 'pending'))
        self.assertTrue(ActivityLog.objects.filter(action='call_dialled', booking=self.booking).exists())

    def test_dial_needs_a_usable_number_and_a_visible_booking(self):
        Person.objects.filter(pk=self.person.pk).update(phone='call me')
        self.assertEqual(self.dial().status_code, 400)
        hidden_event = Event.objects.create(master_event_key='hidden', event_name='Hidden', start_at=timezone.now() + timedelta(days=1))
        other = Person.objects.create(identity_key='email:o@example.test', full_name='O', email='o@example.test', phone='07123456781')
        self.assertEqual(self.dial(Registration.objects.create(booking_key='h1', event=hidden_event, person=other)).status_code, 404)
        self.assertFalse(EventCall.objects.exists())

    def test_sync_hands_the_communication_centre_the_dials_to_match(self):
        self.dial()
        User.objects.filter(pk=self.agent.pk).update(cc_user_id=None)
        self.assertEqual(APIClient().post('/api/v1/integration/sync/', {}, format='json', **KEY).data['dials'], [])
        User.objects.filter(pk=self.agent.pk).update(cc_user_id=2)
        dials = APIClient().post('/api/v1/integration/sync/', {}, format='json', **KEY).data['dials']
        self.assertEqual([(d['cc_user_id'], d['number'], d['status']) for d in dials], [(2, '+447123456780', 'pending')])

    def test_a_match_stores_the_call_and_a_later_one_adds_the_transcript(self):
        self.dial()
        call = EventCall.objects.get()
        self.assertEqual(self.post_calls([self.matched(call)]).data, {'applied': 1})
        call.refresh_from_db()
        self.assertEqual((call.status, call.result, call.duration_seconds, call.recordings[0]['id']), ('matched', 'answered', 95, 9))
        # Still waiting for the transcript, so it is asked for again.
        self.assertEqual(len(calls_module.dials_to_resolve()), 1)
        self.post_calls([self.matched(call, transcript_status='ready', transcript_text='Agent: Hello…')])
        call.refresh_from_db()
        self.assertEqual((call.transcript_status, call.transcript_text), ('ready', 'Agent: Hello…'))
        self.assertEqual(calls_module.dials_to_resolve(), [])
        self.assertEqual(ActivityLog.objects.filter(action='call_matched').count(), 1)

    def test_bad_audio_links_and_unknown_or_malformed_entries_are_ignored(self):
        self.dial()
        call = EventCall.objects.get()
        entry = self.matched(call, recordings=[{'id': 9, 'audio_url': 'javascript:alert(1)'}, {'id': 'x'}])
        self.assertEqual(self.post_calls([entry, {'id': str(uuid.uuid4()), 'status': 'matched', 'cc_call_id': 7}, 'junk',
                                          {'id': 'not-a-uuid', 'status': 'matched'}]).data, {'applied': 1})
        call.refresh_from_db()
        self.assertEqual(call.recordings, [{'id': 9, 'duration_seconds': None, 'transcript_status': '', 'audio_url': ''}])
        self.assertEqual(self.post_calls('everything').status_code, 400)
        self.assertEqual(APIClient().post('/api/v1/integration/calls/', {'calls': []}, format='json').status_code, 403)

    def test_unmatched_only_from_waiting_and_one_zoom_call_per_dial(self):
        self.dial()
        self.dial()
        first, second = EventCall.objects.order_by('dialled_at')
        self.post_calls([self.matched(first)])
        self.assertEqual(self.post_calls([self.matched(second)]).data, {'applied': 0})   # same Zoom call
        self.post_calls([{'id': str(first.pk), 'status': 'unmatched'}, {'id': str(second.pk), 'status': 'unmatched'}])
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual((first.status, second.status), ('matched', 'unmatched'))

    def test_calls_list_follows_the_agents_scope(self):
        self.dial()
        self.assertEqual(self.client.get(f'/api/v1/calls/?booking_id={self.booking.pk}').data['count'], 1)
        Event.objects.filter(pk=self.event.pk).update(allocate_all_agents=False)
        self.assertEqual(self.client.get('/api/v1/calls/').data['count'], 0)
        self.client.force_authenticate(self.director)
        row = self.client.get('/api/v1/calls/').data['results'][0]
        self.assertEqual((row['agent_name'], row['status']), ('Agent', 'pending'))

    def test_summary_counts_calls_per_agent(self):
        self.dial()
        self.post_calls([self.matched(EventCall.objects.get())])
        calls = APIClient().get('/api/v1/integration/summary/', **KEY).data['calls_7_days']
        self.assertEqual((calls['dialled'], calls['answered'], calls['talk_seconds'], calls['answer_rate']), (1, 1, 95, 100.0))
        self.assertEqual(calls['by_agent'][0]['name'], 'Agent')

    def test_the_sync_keeps_each_agents_zoom_line(self):
        APIClient().post('/api/v1/integration/sync/', {'agents': [
            {'id': 2, 'email': 'agent@example.test', 'name': 'Agent', 'zoom_phone_number': '01622 111111'},
            {'id': 3, 'email': 'new@example.test', 'name': 'New', 'zoom_phone_number': 'not a number'}]}, format='json', **KEY)
        self.assertEqual(User.objects.get(cc_user_id=2).zoom_phone_number, '+441622111111')
        self.assertEqual(User.objects.get(cc_user_id=3).zoom_phone_number, '')

    def test_phone_rules_match_the_communication_centre(self):
        cases = {'07123 456780': '+447123456780', '+44 (0)7123 456780': '+447123456780', '0044 7123 456780': '+447123456780',
                 '447123456780': '+447123456780', '+1 212 555 0100': '+12125550100', '7123456780': '', '0712': '', 'call me': '', '': ''}
        for value, expected in cases.items():
            self.assertEqual(keys.normalize_phone(value), expected, value)


class IntakeTests(TestCase):
    """n8n's rows become events, people and bookings without touching staff work."""

    def setUp(self):
        self.agent = User.objects.create_user('agent@example.test', full_name='Agent', role='agent')
        EventbriteEvent.objects.create(master_event_key='2026-11-11T10:00:00Z', eventbrite_event_id='111', event_name='Open Day', start_at=london('2026-11-11T10:00'), end_at=london('2026-11-11T12:00'), timezone='Europe/London', status='live')
        self.row = EventbriteAttendee.objects.create(
            attendee_dedupe_key='dedupe-1', attendee_unique_key='2026-11-11T10:00:00Z|person@example.test|person',
            master_event_key='2026-11-11T10:00:00Z', eventbrite_event_id='111', event_name='Open Day',
            eventbrite_attendee_id='a1', attendee_name='Person', first_name='Per', attendee_email='PERSON@example.test',
            phone='07123', booking_status='Attending', zoom_link='https://zoom.example/j/1', source_account='Events',
        )

    def test_rows_become_events_people_and_bookings(self):
        run = intake.import_new_rows()
        self.assertEqual((run.status, run.events_upserted, run.bookings_upserted), ('success', 1, 1))
        event = Event.objects.get()
        self.assertEqual((event.master_event_key, event.event_name, event.data_origin), ('open day|2026-11-11T10:00:00.000Z', 'Open Day', 'eventbrite'))
        self.assertEqual(event.meeting_url, 'https://zoom.example/j/1')
        booking = Registration.objects.get()
        self.assertEqual((booking.person.email, booking.person.first_name, booking.booking_status), ('PERSON@example.test', 'Per', 'Attending'))
        self.assertTrue(OperationalStatus.objects.filter(booking=booking).exists())

    def test_rerun_never_overwrites_staff_work(self):
        intake.import_new_rows()
        booking = Registration.objects.get()
        services.set_intent(booking, self.agent, 'confirmed', note='Keep this note')
        before = services.snapshot(OperationalStatus.objects.get(booking=booking))
        history = ActivityLog.objects.count()
        EventbriteEvent.objects.update(event_name='Renamed Open Day', updated_at=timezone.now() + timedelta(minutes=1))
        intake.import_new_rows()
        self.assertEqual(Event.objects.get().event_name, 'Renamed Open Day')
        self.assertEqual(Registration.objects.count(), 1)
        self.assertEqual(services.snapshot(OperationalStatus.objects.get(booking=booking)), before)
        self.assertEqual(ActivityLog.objects.count(), history)
        self.assertEqual(ContactNote.objects.count(), 1)

    def test_only_changed_rows_are_read_after_the_first_run(self):
        intake.import_new_rows()
        stamp = timezone.now() - timedelta(hours=1)
        EventbriteEvent.objects.update(updated_at=stamp)
        EventbriteAttendee.objects.update(updated_at=stamp)
        intake.import_new_rows()  # Advances the watermark past the old stamps.
        run = intake.import_new_rows()
        self.assertEqual((run.events_read, run.attendees_read), (0, 0))

    def test_same_person_from_two_accounts_is_one_booking(self):
        EventbriteAttendee.objects.create(attendee_dedupe_key='dedupe-2', attendee_unique_key='other-account-key', master_event_key='2026-11-11T10:00:00Z', attendee_email='person@example.test', attendee_name='Person', source_account='Student')
        intake.import_new_rows()
        self.assertEqual(Person.objects.count(), 1)
        self.assertEqual(Registration.objects.count(), 1)

    def test_attendee_before_its_event_row_gets_a_placeholder_event(self):
        EventbriteAttendee.objects.create(attendee_dedupe_key='dedupe-3', master_event_key='2026-12-01T18:00:00Z', event_name='Evening Talk', attendee_email='late@example.test', attendee_name='Late')
        intake.import_new_rows()
        event = Event.objects.get(master_event_key='evening talk|2026-12-01T18:00:00.000Z')
        self.assertEqual(event.event_name, 'Evening Talk')
        self.assertEqual(event.start_at, keys.parse_instant('2026-12-01T18:00:00Z'))

    def attendee(self, key, event_id, email, event_name='', account='Events'):
        return EventbriteAttendee.objects.create(attendee_dedupe_key=f'{key}|{email}', master_event_key=key, eventbrite_event_id=event_id,
                                                 event_name=event_name, attendee_email=email, attendee_name=email, source_account=account)

    def test_two_events_at_the_same_time_stay_apart(self):
        # n8n keys its events table by the start alone, so the second event's row replaces the first's there.
        EventbriteEvent.objects.update(eventbrite_event_id='222', event_name='Careers Fair')
        self.attendee('careers fair|2026-11-11T10:00:00Z', '222', 'fair@example.test', 'Careers Fair')
        intake.import_new_rows()
        self.assertEqual(sorted(Event.objects.values_list('event_name', flat=True)), ['Careers Fair', 'Open Day'])
        self.assertEqual(Registration.objects.get(person__email='PERSON@example.test').event.event_name, 'Open Day')
        self.assertEqual(Registration.objects.get(person__email='fair@example.test').event.event_name, 'Careers Fair')

    def test_one_course_sold_through_two_accounts_is_one_event(self):
        # n8n names the course by the Mohamed account's title in the key; the row keeps its own account's title.
        self.attendee('open day|2026-11-11T10:00:00Z', '999', 'student@example.test', 'Open Day for Students', account='Student')
        intake.import_new_rows()
        self.assertEqual(Event.objects.count(), 1)
        self.assertEqual(Registration.objects.count(), 2)

    def test_a_renamed_event_keeps_its_bookings_and_staff_work(self):
        intake.import_new_rows()
        booking = Registration.objects.get()
        services.set_intent(booking, self.agent, 'confirmed')
        later = timezone.now() + timedelta(minutes=1)
        EventbriteEvent.objects.update(event_name='Open Day 2026', updated_at=later)
        EventbriteAttendee.objects.update(event_name='Open Day 2026', master_event_key='open day 2026|2026-11-11T10:00:00Z', updated_at=later)
        intake.import_new_rows()
        event = Event.objects.get()
        self.assertEqual((event.event_name, event.master_event_key), ('Open Day 2026', 'open day 2026|2026-11-11T10:00:00.000Z'))
        self.assertEqual(Registration.objects.get().pk, booking.pk)
        self.assertEqual(OperationalStatus.objects.get(booking=booking).attendance_intent, 'confirmed')

    def test_rows_without_identity_are_skipped_and_reported(self):
        EventbriteAttendee.objects.create(attendee_dedupe_key='dedupe-4', master_event_key='2026-11-11T10:00:00Z')
        run = intake.import_new_rows()
        self.assertEqual(run.skipped_rows, 1)
        self.assertEqual(run.detail['skipped'][0]['reason'], 'no email, attendee id, name or phone')

    def test_failure_rolls_back_and_is_recorded(self):
        with patch('api_events.intake._save_attendee', side_effect=RuntimeError('synthetic')):
            with self.assertRaises(RuntimeError):
                intake.import_new_rows()
        self.assertFalse(Event.objects.exists())
        self.assertEqual(SyncRun.objects.get().status, 'failed')

    def sync(self, body, **headers):
        return APIClient().post('/api/v1/integration/sync/', body, format='json', **headers)

    def test_sync_endpoint_applies_agents_then_imports_rows(self):
        result = self.sync({'agents': [{'id': 7, 'email': 'new@example.test', 'name': 'New Agent'}]}, **KEY)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.data['agents_synced'], 1)
        self.assertEqual(result.data['intake']['bookings_upserted'], 1)
        self.assertEqual(User.objects.get(cc_user_id=7).role, 'agent')
        self.assertEqual(Registration.objects.count(), 1)
        # Without an agent list it only imports; nothing new has arrived since.
        self.assertEqual(self.sync({}, **KEY).data, {'intake': {'events_read': 1, 'attendees_read': 1, 'bookings_upserted': 1, 'skipped_rows': 0},
                                                     'dials': [], 'meetings': [], 'recording_emails': []})

    def test_sync_endpoint_needs_the_key_and_a_valid_list(self):
        self.assertEqual(self.sync({}).status_code, 403)
        self.assertEqual(self.sync({}, HTTP_X_INTEGRATION_KEY='wrong').status_code, 403)
        self.assertEqual(self.sync({'agents': 'everyone'}, **KEY).status_code, 400)
        self.assertFalse(Registration.objects.exists())

    def test_sync_endpoint_reports_a_failed_import_but_keeps_the_agents(self):
        with patch('api_events.intake._save_attendee', side_effect=RuntimeError('synthetic')):
            result = self.sync({'agents': [{'id': 7, 'email': 'new@example.test', 'name': 'New'}]}, **KEY)
        self.assertEqual((result.status_code, result.data['intake']), (500, 'failed'))
        self.assertTrue(User.objects.filter(cc_user_id=7).exists())
        self.assertFalse(Event.objects.exists())

    def test_key_rules_preserve_legacy_identity_and_utc_grouping(self):
        self.assertEqual(keys.canonical_key('Some name|2026-11-01T12:00:00Z'), '2026-11-01T12:00:00.000Z')
        # The same keys n8n writes for attendees: lower case, no bracketed parts or punctuation.
        self.assertEqual(keys.event_key('Managing Portfolios (APMG): Learn from the Author Himself', '2026-12-01T13:00:00Z'),
                         'managing portfolios learn from the author himself|2026-12-01T13:00:00.000Z')
        self.assertEqual(keys.event_key('Project Control with  APM Professional(ChPP)', 'x|2026-11-26T13:00:00Z'),
                         'project control with apm professional|2026-11-26T13:00:00.000Z')
        self.assertEqual((keys.event_key('', '2026-11-26T13:00:00Z'), keys.event_key('', '')), ('2026-11-26T13:00:00.000Z', ''))
        self.assertEqual(keys.person_key({'email': ' PERSON@example.test '}), 'email:person@example.test')
        self.assertEqual(keys.person_key({'source_attendee_id': 'abc'}), 'attendee:abc')
        self.assertEqual(keys.person_key({'full_name': ' Person ', 'phone': '+44 123'}), 'composite:person|44123')


ZOOM_URL = 'https://us06web.zoom.us/j/82574156051?pwd=secret'


def zoom_row(name, email, join, leave, internal=False, status='in_meeting'):
    """One row of Zoom's participant report, times in UTC on 26 Nov 2026."""
    join_at, leave_at = f'2026-11-26T{join}:00+00:00', f'2026-11-26T{leave}:00+00:00'
    seconds = int((datetime.fromisoformat(leave_at) - datetime.fromisoformat(join_at)).total_seconds())
    return {'name': name, 'user_email': email, 'join_time': join_at.replace('+00:00', 'Z'), 'leave_time': leave_at.replace('+00:00', 'Z'),
            'duration': seconds, 'status': status, 'internal_user': internal}


class ZoomAttendanceTests(TestCase):
    """Attendance from Zoom's participant report (zoom_attendance.py)."""

    def setUp(self):
        self.director = User.objects.create_user('director@example.test', full_name='Director', role='director', cc_user_id=1)
        self.agent = User.objects.create_user('agent@example.test', full_name='Agent', role='agent', cc_user_id=2)
        self.event = Event.objects.create(master_event_key='zoom', event_name='Project Control', meeting_url=ZOOM_URL,
                                          start_at=datetime.fromisoformat('2026-11-26T13:00:00+00:00'),
                                          end_at=datetime.fromisoformat('2026-11-26T15:00:00+00:00'), allocate_all_agents=True)
        self.christina = self.book('Christina Awokulehin', 'christinaawokulehin@yahoo.co.uk')
        self.cliff = self.book('Cliff Asamoah', 'cliff.personal@example.test')
        self.ivan = self.book('Ivan Vitic', 'ivan.vitic@wbd.com')
        self.nobody = self.book('Never Joined', 'never@example.test')
        self.cancelled = self.book('Cancelled Booking', 'cancelled@example.test', booking_status='Not Attending')
        self.after = datetime.fromisoformat('2026-11-26T16:30:00+00:00')

    def book(self, name, email, **fields):
        person = Person.objects.create(identity_key=f'email:{email}', full_name=name, email=email)
        return Registration.objects.create(booking_key=email, event=self.event, person=person, **fields)

    def report(self, participants, status='fetched', **extra):
        return {'event_id': str(self.event.pk), 'status': status, 'meeting_id': '82574156051', 'meeting_uuid': 'abc==',
                'meeting_started_at': '2026-11-26T12:55:23Z', 'participants': participants, **extra}

    def rows(self):
        return [
            zoom_row('KBC College', 'accountant@ibisconsultancy.com', '12:55', '14:43', internal=True),
            # Two minutes only: attended, flagged as a short stay.
            zoom_row('Ivan Vitic', 'ivan.vitic@wbd.com', '12:55', '12:57'),
            # Dropped out and rejoined: 50 + 40 minutes, the waiting room not counted.
            zoom_row('Christina Awokulehin', 'christinaawokulehin@yahoo.co.uk', '12:50', '12:55', status='in_waiting_room'),
            zoom_row('Christina Awokulehin', 'christinaawokulehin@yahoo.co.uk', '12:55', '13:45'),
            zoom_row('Christina Awokulehin', 'christinaawokulehin@yahoo.co.uk', '14:00', '14:40'),
            # A work email Eventbrite does not know: matched by name.
            zoom_row('cliff  ASAMOAH', 'cliff.asamoah@newham.gov.uk', '12:56', '14:49'),
            # A device name: nobody to match.
            zoom_row('LON-OS-03-17', '', '12:56', '14:07'),
        ]

    def status(self, booking):
        return OperationalStatus.objects.get(booking=booking)

    def post(self, reports, key=KEY):
        return APIClient().post('/api/v1/integration/zoom-attendance/', {'reports': reports}, format='json', **key)

    def test_meeting_ids_come_from_zoom_links_only(self):
        self.assertEqual(zoom_attendance.meeting_id(ZOOM_URL), '82574156051')
        self.assertEqual(zoom_attendance.meeting_id('https://zoom.us/w/912345678'), '912345678')
        self.assertEqual(zoom_attendance.meeting_id('https://kbc.zoom.us/wc/join/82574156051'), '82574156051')
        for url in ('https://evil.example/zoom.us/j/82574156051', 'http://zoom.us/j/82574156051', 'https://zoom.us/j/123', ''):
            self.assertEqual(zoom_attendance.meeting_id(url), '')

    def test_reports_are_asked_for_10_minutes_after_the_end_then_once_the_next_day(self):
        self.assertEqual(zoom_attendance.meetings_to_check(datetime.fromisoformat('2026-11-26T15:09:00+00:00')), [])
        self.assertEqual(len(zoom_attendance.meetings_to_check(datetime.fromisoformat('2026-11-26T15:10:00+00:00'))), 1)
        due = zoom_attendance.meetings_to_check(self.after)
        self.assertEqual(due, [{'event_id': str(self.event.pk), 'meeting_id': '82574156051',
                                'start_at': '2026-11-26T13:00:00+00:00', 'end_at': '2026-11-26T15:00:00+00:00'}])
        zoom_attendance.apply_reports([self.report(self.rows())], now=self.after)
        self.assertEqual(zoom_attendance.meetings_to_check(self.after + timedelta(hours=2)), [])
        next_day = datetime.fromisoformat('2026-11-27T15:30:00+00:00')
        self.assertEqual(len(zoom_attendance.meetings_to_check(next_day)), 1)
        zoom_attendance.apply_reports([self.report(self.rows())], now=next_day)
        self.assertEqual(zoom_attendance.meetings_to_check(next_day + timedelta(days=1)), [])
        # Too old: never asked.
        self.assertEqual(zoom_attendance.meetings_to_check(self.after + timedelta(days=30)), [])

    def test_a_meeting_zoom_cannot_find_is_retried_then_given_up(self):
        zoom_attendance.apply_reports([self.report([], status='not_found', message='No meeting held')], now=self.after)
        check = ZoomAttendanceCheck.objects.get(event=self.event)
        self.assertEqual((check.status, check.attempts), ('not_found', 1))
        # Asked again at the next worker cycle (every 5 minutes), not before.
        self.assertEqual(zoom_attendance.meetings_to_check(self.after + timedelta(minutes=4)), [])
        self.assertEqual(len(zoom_attendance.meetings_to_check(self.after + timedelta(minutes=5))), 1)
        self.assertEqual(zoom_attendance.meetings_to_check(self.after + timedelta(days=3)), [])
        # Nobody is marked without a report.
        self.assertEqual(self.status(self.ivan).actual_attendance, 'unknown')

    def test_the_meeting_is_the_one_the_bookings_link_to(self):
        # The event kept its first link; the link was changed later and only the bookings have the new one.
        new_link = 'https://us06web.zoom.us/j/89507110256?pwd=new'
        Registration.objects.filter(event=self.event).exclude(pk=self.cancelled.pk).update(meeting_url=new_link)
        self.cancelled.meeting_url = 'https://us06web.zoom.us/j/11111111111'
        self.cancelled.save()
        self.assertEqual(zoom_attendance.event_meeting_id(self.event), '89507110256')
        self.assertEqual(zoom_attendance.meetings_to_check(self.after)[0]['meeting_id'], '89507110256')
        # No booking links: the event's own.
        Registration.objects.filter(event=self.event).update(meeting_url='')
        self.assertEqual(zoom_attendance.event_meeting_id(self.event), '82574156051')

    def test_a_link_corrected_after_a_read_is_read_again(self):
        zoom_attendance.apply_reports([self.report([], status='not_found', message='No occurrence')], now=self.after)
        self.assertEqual(zoom_attendance.meetings_to_check(self.after + timedelta(minutes=1)), [])
        Registration.objects.filter(event=self.event).update(meeting_url='https://us06web.zoom.us/j/89507110256')
        due = zoom_attendance.meetings_to_check(self.after + timedelta(minutes=1))
        self.assertEqual([item['meeting_id'] for item in due], ['89507110256'])

    def test_a_refusal_is_retried_until_the_lookback_so_a_scope_added_later_still_counts(self):
        zoom_attendance.apply_reports([self.report([], status='failed', message='The Zoom app needs the scope report:read:admin')], now=self.after)
        self.assertEqual(len(zoom_attendance.meetings_to_check(self.after + timedelta(days=5))), 1)
        self.assertEqual(zoom_attendance.meetings_to_check(self.after + timedelta(days=14)), [])

    def test_report_marks_attended_and_absent_and_joins_rejoins(self):
        result = self.post([self.report(self.rows())])
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.data, {'applied': 1, 'marked': 4})
        self.assertEqual(self.status(self.christina).actual_attendance, 'attended')
        self.assertEqual(self.status(self.cliff).actual_attendance, 'attended')
        self.assertEqual(self.status(self.ivan).actual_attendance, 'attended')
        self.assertEqual(self.status(self.nobody).actual_attendance, 'absent')
        self.assertEqual(self.status(self.cancelled).actual_attendance, 'unknown')
        self.assertEqual(self.status(self.christina).attendance_source, 'zoom')
        christina = ZoomParticipant.objects.get(booking=self.christina)
        self.assertEqual((christina.seconds, len(christina.sessions), christina.match), (90 * 60, 3, 'email'))
        self.assertEqual(ZoomParticipant.objects.get(booking=self.cliff).match, 'name')
        host = ZoomParticipant.objects.get(email='accountant@ibisconsultancy.com')
        self.assertEqual((host.guest, host.booking_id), (False, None))
        self.assertTrue(ZoomParticipant.objects.filter(name='LON-OS-03-17', booking__isnull=True).exists())
        self.assertEqual(ZoomAttendanceCheck.objects.get(event=self.event).participants, 5)
        self.assertTrue(ActivityLog.objects.filter(booking=self.nobody, action='attendance_from_zoom', actor__isnull=True).exists())
        # The same report again changes nothing.
        self.assertEqual(self.post([self.report(self.rows())]).data, {'applied': 1, 'marked': 0})

    def test_a_persons_mark_is_never_overridden(self):
        services.set_attendance(self.ivan, self.director, 'attended')
        services.set_attendance(self.nobody, self.director, 'unknown')
        self.post([self.report(self.rows())])
        self.assertEqual((self.status(self.ivan).actual_attendance, self.status(self.ivan).attendance_source), ('attended', 'manual'))
        self.assertEqual(self.status(self.nobody).actual_attendance, 'unknown')
        # Undo of a person's change after the report gives the report's mark back.
        services.set_attendance(self.christina, self.agent, 'absent')
        services.undo(self.christina, self.agent)
        self.assertEqual((self.status(self.christina).actual_attendance, self.status(self.christina).attendance_source), ('attended', 'zoom'))

    def test_a_director_links_an_unmatched_joiner_and_it_survives_a_refresh(self):
        self.post([self.report(self.rows())])
        device = ZoomParticipant.objects.get(name='LON-OS-03-17')
        client = APIClient()
        client.force_authenticate(self.agent)
        url = f'/api/v1/events/{self.event.pk}/zoom-link/'
        self.assertEqual(client.post(url, {'participant_id': str(device.pk), 'booking_id': str(self.nobody.pk)}, format='json').status_code, 403)
        client.force_authenticate(self.director)
        result = client.post(url, {'participant_id': str(device.pk), 'booking_id': str(self.nobody.pk)}, format='json')
        self.assertEqual(result.status_code, 200)
        self.assertEqual(self.status(self.nobody).actual_attendance, 'attended')
        self.post([self.report(self.rows())])
        device.refresh_from_db()
        self.assertEqual((device.booking_id, device.match), (self.nobody.pk, 'manual'))
        # Unlinking marks the booking absent again.
        client.post(url, {'participant_id': str(device.pk), 'booking_id': None}, format='json')
        self.assertEqual(self.status(self.nobody).actual_attendance, 'absent')
        other = Event.objects.create(master_event_key='other', event_name='Other')
        stranger = Registration.objects.create(booking_key='s', event=other, person=self.nobody.person)
        self.assertEqual(client.post(url, {'participant_id': str(device.pk), 'booking_id': str(stranger.pk)}, format='json').status_code, 400)

    def test_pages_show_time_in_the_meeting(self):
        self.post([self.report(self.rows())])
        client = APIClient()
        client.force_authenticate(self.director)
        booking = client.get(f'/api/v1/registrations/{self.christina.pk}/').data
        self.assertEqual((booking['zoom']['minutes'], booking['zoom']['short']), (90, False))
        self.assertTrue(client.get(f'/api/v1/registrations/{self.ivan.pk}/').data['zoom']['short'])
        self.assertEqual(booking['zoom']['first_join_at'], '2026-11-26T12:50:00+00:00')
        self.assertEqual(booking['status']['attendance_source'], 'zoom')
        self.assertIsNone(client.get(f'/api/v1/registrations/{self.cancelled.pk}/').data['zoom'])
        report = client.get(f'/api/v1/events/{self.event.pk}/zoom/').data
        self.assertEqual((report['check']['status'], report['short_minutes'], len(report['participants'])), ('fetched', 10, 5))

    def test_integration_needs_the_key_and_skips_bad_entries(self):
        self.assertEqual(self.post([self.report(self.rows())], key={}).status_code, 403)
        self.assertEqual(self.post('everything').status_code, 400)
        bad = [{'event_id': 'nope', 'status': 'fetched'}, {'event_id': str(uuid.uuid4()), 'status': 'fetched'},
               self.report([], status='made_up'), self.report([{'name': 'No join time'}, 'junk'])]
        # Only the last is applied: an empty report, so every active booking is absent.
        self.assertEqual(self.post(bad).data, {'applied': 1, 'marked': 4})
        self.assertFalse(ZoomParticipant.objects.exists())

    def test_a_failed_reread_keeps_the_participants(self):
        self.post([self.report(self.rows())])
        self.post([self.report([], status='failed', message='The Zoom app needs the scope report:read:admin')])
        self.assertEqual(ZoomAttendanceCheck.objects.get(event=self.event).status, 'fetched')
        self.assertEqual(ZoomParticipant.objects.filter(event=self.event).count(), 5)


class SyncRunListTests(TestCase):
    """The Admin page's update history (sync-runs/)."""

    def test_directors_see_the_update_history(self):
        SyncRun.objects.create(source='n8n_postgres', status='success', events_read=5, attendees_read=40)
        client = APIClient()
        client.force_authenticate(User.objects.create_user('director@example.test', full_name='Director', role='director', cc_user_id=1))
        response = client.get('/api/v1/sync-runs/', {'page_size': 20})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([(run['status'], run['events_read']) for run in response.data['results']], [('success', 5)])


def zoom_row_at(name, email, join, leave):
    """A report row with second-precise times (HH:MM:SS, UTC, 26 Nov 2026)."""
    join_at, leave_at = f'2026-11-26T{join}Z', f'2026-11-26T{leave}Z'
    seconds = int((datetime.fromisoformat(leave_at.replace('Z', '+00:00')) - datetime.fromisoformat(join_at.replace('Z', '+00:00'))).total_seconds())
    return {'name': name, 'user_email': email, 'join_time': join_at, 'leave_time': leave_at, 'duration': seconds, 'status': 'in_meeting'}


class ZoomMatchingRulesTests(TestCase):
    """The cases found in the 26 Nov 2026 report: Zoom's rounding, another email provider, shortened names, staff."""

    def setUp(self):
        self.director = User.objects.create_user('director@example.test', full_name='Director', role='director', cc_user_id=1)
        self.event = Event.objects.create(master_event_key='rules', event_name='Project Control', meeting_url=ZOOM_URL,
                                          start_at=datetime.fromisoformat('2026-11-26T13:00:00+00:00'),
                                          end_at=datetime.fromisoformat('2026-11-26T15:00:00+00:00'))

    def book(self, name, email):
        person = Person.objects.create(identity_key=f'email:{email}', full_name=name, email=email)
        return Registration.objects.create(booking_key=email, event=self.event, person=person)

    def apply(self, rows):
        zoom_attendance.apply_reports([{'event_id': str(self.event.pk), 'status': 'fetched', 'participants': rows}])

    def attendance(self, booking):
        return OperationalStatus.objects.get(booking=booking).actual_attendance

    def test_anyone_who_joined_attended_and_minutes_round_up_like_zooms_report(self):
        jon, amy, kevin = self.book('Jon Lee', 'jon@example.test'), self.book('amy Thompson', 'amy@example.test'), self.book('Kevin K', 'kevin@example.test')
        nobody = self.book('Never Joined', 'never@example.test')
        self.apply([zoom_row_at('Jon Lee', 'jon@example.test', '13:06:37', '13:16:29'),        # 9 min 52 s: Zoom shows 10
                    zoom_row_at('Amy Thompson', 'amy@example.test', '13:29:24', '13:38:39'),   # 9 min 15 s: Zoom shows 10
                    zoom_row_at('Kevin K', 'kevin@example.test', '13:28:14', '13:35:53')])     # 7 min 39 s: Zoom shows 8
        self.assertEqual([self.attendance(booking) for booking in (jon, amy, kevin, nobody)], ['attended', 'attended', 'attended', 'absent'])
        client = APIClient()
        client.force_authenticate(self.director)
        # 10 minutes as Zoom shows it is not a short stay; 8 is.
        self.assertEqual(client.get(f'/api/v1/registrations/{jon.pk}/').data['zoom'], {**client.get(f'/api/v1/registrations/{jon.pk}/').data['zoom'], 'minutes': 10, 'short': False})
        self.assertEqual((client.get(f'/api/v1/registrations/{kevin.pk}/').data['zoom']['minutes'],
                          client.get(f'/api/v1/registrations/{kevin.pk}/').data['zoom']['short']), (8, True))

    def test_same_email_name_at_another_provider_and_shortened_names_match(self):
        feyi, antje = self.book('Feyisetan Asedeko', 'fasedeko@gmail.com'), self.book('Antje Heldt', 'Antje.Heldt@stellantis-finance.com')
        self.apply([zoom_row_at('Feyi A', 'fasedeko@yahoo.com', '13:04:57', '14:49:16'),
                    zoom_row_at('Antje', 'antje.nheldt@gmail.com', '13:00:15', '13:01:16'),
                    zoom_row_at('Antje', 'antje.nheldt@gmail.com', '13:01:41', '13:06:40')])
        self.assertEqual(ZoomParticipant.objects.get(booking=feyi).match, 'email')
        self.assertEqual(ZoomParticipant.objects.get(booking=antje).match, 'name')
        self.assertEqual((self.attendance(feyi), self.attendance(antje)), ('attended', 'attended'))

    def test_a_name_that_fits_two_bookings_is_left_for_a_director(self):
        self.book('Sam Smith', 'sam.smith@example.test')
        self.book('Sam Stone', 'sam.stone@example.test')
        self.book('Al Jones', 'al@example.test')
        self.apply([zoom_row_at('Sam', '', '13:00:00', '14:00:00'), zoom_row_at('Sam S', '', '13:00:00', '14:00:00'),
                    # Too short to be sure on its own.
                    zoom_row_at('Al', '', '13:00:00', '14:00:00'),
                    # A generic mailbox name is not a person.
                    zoom_row_at('Reception', 'info@other.example', '13:00:00', '14:00:00')])
        self.assertFalse(ZoomParticipant.objects.filter(booking__isnull=False).exists())

    def test_staff_are_never_guests_or_matched(self):
        mary = self.book('mary mousa', 'mary@other.example')
        self.apply([zoom_row_at('mary mousa', 'maryam.mousa@kentbusinesscollege.com', '12:57:06', '14:45:27'),
                    zoom_row_at('KBC College', 'accountant@ibisconsultancy.com', '12:55:23', '14:43:12')])
        self.assertEqual(list(ZoomParticipant.objects.values_list('guest', 'booking_id')), [(False, None), (False, None)])
        self.assertEqual(self.attendance(mary), 'absent')

    def test_rematch_applies_the_rules_to_joiners_already_stored(self):
        self.apply([zoom_row_at('Feyi A', 'fasedeko@yahoo.com', '13:04:57', '14:49:16')])
        # Booked after the report was read (or read under older rules): matched by rematch, nothing asked of Zoom.
        feyi = self.book('Feyisetan Asedeko', 'fasedeko@gmail.com')
        linked = self.book('Linked By Hand', 'linked@example.test')
        device = ZoomParticipant.objects.create(event=self.event, identity_key='name:lon os 03 17', name='LON-OS-03-17',
                                                seconds=4200, sessions=[{'join': '2026-11-26T12:56:42+00:00', 'leave': '2026-11-26T14:07:15+00:00', 'seconds': 4233, 'waiting_room': False}])
        zoom_attendance.link(device, linked, self.director)
        self.assertEqual(self.attendance(feyi), 'unknown')
        from django.core.management import call_command
        from io import StringIO
        out = StringIO()
        call_command('rematch_zoom_attendance', stdout=out)
        self.assertEqual((self.attendance(feyi), self.attendance(linked)), ('attended', 'attended'))
        device.refresh_from_db()
        self.assertEqual((device.booking_id, device.match), (linked.pk, 'manual'))
        self.assertIn('2 of 2 guests matched', out.getvalue())


class ReminderEmailTests(TestCase):
    """The Emails & Reminders tab: when n8n sent each booking's reminders (reminders.py)."""

    def setUp(self):
        self.director = User.objects.create_user('director@example.test', full_name='Director', role='director', cc_user_id=1)
        self.event = Event.objects.create(master_event_key='mail', event_name='Mail Day', allocate_all_agents=True,
                                          start_at=datetime.fromisoformat('2026-11-26T13:00:00+00:00'))
        self.one = self.book('One Person', 'one@example.test', 'A1')
        self.two = self.book('Two Person', 'two@example.test', 'A2')
        self.three = self.book('Three Person', 'three@example.test', 'A3')
        sent = datetime.fromisoformat('2026-11-25T09:00:00+00:00')
        self.row('A1', 'one@example.test', day_before=sent, two_hours=sent.replace(day=26, hour=11))
        # The same person's second Eventbrite account: found by email on the event's date.
        self.row('B9', 'TWO@example.test', day_before=sent)
        # Another event's row for the same email is not this event's.
        self.row('C1', 'three@example.test', day_before=sent, date='2026-12-03')

    def book(self, name, email, attendee_id):
        person = Person.objects.create(identity_key=f'email:{email}', full_name=name, email=email)
        return Registration.objects.create(booking_key=email, event=self.event, person=person, source_attendee_id=attendee_id)

    def row(self, attendee_id, email, day_before=None, two_hours=None, date='2026-11-26'):
        EventbriteAttendee.objects.create(attendee_dedupe_key=attendee_id, master_event_key='mail', eventbrite_attendee_id=attendee_id,
                                          attendee_email=email, event_date=date, reminder_day_before_sent_at=day_before,
                                          reminder_two_hours_sent_at=two_hours)

    def test_each_booking_shows_when_its_reminders_were_sent(self):
        client = APIClient()
        client.force_authenticate(self.director)
        data = client.get(f'/api/v1/events/{self.event.pk}/reminders/').data
        self.assertEqual([(kind['key'], kind['sent']) for kind in data['kinds']], [('day_before', 2), ('two_hours', 1)])
        by_name = {entry['name']: entry for entry in data['bookings']}
        self.assertEqual(by_name['One Person']['two_hours_sent_at'], '2026-11-26T11:00:00+00:00')
        self.assertEqual(by_name['Two Person']['day_before_sent_at'], '2026-11-25T09:00:00+00:00')
        self.assertEqual((by_name['Three Person']['found'], by_name['Three Person']['day_before_sent_at']), (False, None))


ATTENDED_BODY = """Thank you for attending {event_name} on {event_date}.

{recording_button}

# Next steps

1. **Sign** the [agreement](https://sign.example.test/a?x=1&y=2).
2. Book a call.

- Funding <covered>
"""


class EmailTemplateRenderTests(TestCase):
    """email_templates.py: the light formatting, the fields, and what stops a template being sent."""

    def render(self, body, subject='Hi {first_name}', values=None, url='https://zoom.us/rec/share/abc', passcode=''):
        return email_templates.render(subject, body, values or email_templates.context(), url, passcode)

    def test_formatting_and_fields(self):
        email = self.render(ATTENDED_BODY, values={'first_name': 'Jo', 'full_name': 'Jo Bloggs', 'event_name': 'PMP & AI',
                                                   'event_date': 'Thursday 3 December 2026'}, passcode='x1')
        self.assertEqual(email['problems'], [])
        self.assertEqual(email['subject'], 'Hi Jo')
        self.assertEqual(email['html'], (
            '<p>Thank you for attending PMP &amp; AI on Thursday 3 December 2026.</p>'
            '<p class="button"><a href="https://zoom.us/rec/share/abc">Watch the recording</a></p>'
            '<p class="note">Passcode: x1</p>'
            '<h3>Next steps</h3>'
            '<ol><li><strong>Sign</strong> the <a href="https://sign.example.test/a?x=1&amp;y=2">agreement</a>.</li>'
            '<li>Book a call.</li></ol>'
            '<ul><li>Funding &lt;covered&gt;</li></ul>'))
        self.assertIn('Watch the recording: https://zoom.us/rec/share/abc\n\nPasscode: x1', email['text'])
        self.assertIn('1. Sign the agreement (https://sign.example.test/a?x=1&y=2).\n2. Book a call.', email['text'])

    def test_field_values_cannot_add_markup_or_links(self):
        values = {'first_name': '<b>x</b>', 'full_name': '[x](https://evil.test)', 'event_name': '**E**', 'event_date': ''}
        email = self.render('Hello {full_name} at {event_name}, {first_name}', values=values)
        self.assertEqual(email['html'], '<p>Hello [x](https://evil.test) at **E**, &lt;b&gt;x&lt;/b&gt;</p>'
                                        '<p class="button"><a href="https://zoom.us/rec/share/abc">Watch the recording</a></p>')

    def test_problems_stop_sending(self):
        problems = self.render('See [the form](ADD-LINK) and {surname}.\n\nWatch {recording_button} now')['problems']
        self.assertEqual(len(problems), 3, problems)
        self.assertIn('The link "the form" needs a web address starting https://', problems)
        self.assertTrue(any('{surname}' in problem for problem in problems))
        self.assertIn('Put {recording_button} on a line of its own.', problems)
        self.assertIn('Add the recording link (https://).', self.render('Hi', url='http://zoom.us/x')['problems'])
        self.assertTrue(email_templates.check('{recording_button}', 'Hi'))

    def test_the_two_seeded_templates_only_need_their_links(self):
        import re
        from pathlib import Path
        sql = (Path(__file__).resolve().parent.parent / 'sql' / '006_email_templates.sql').read_text(encoding='utf-8')
        bodies = re.findall(r'\$tpl\$(.*?)\$tpl\$', sql, re.S)
        self.assertEqual(len(bodies), 2)
        for body in bodies:
            problems = self.render(body)['problems']
            self.assertTrue(problems)
            self.assertTrue(all(problem.startswith('The link "') for problem in problems), problems)
            fixed = self.render(body.replace('(ADD-LINK)', '(https://kentbusinesscollege.com/x)'))
            self.assertEqual(fixed['problems'], [])
            self.assertIn('<h3>Enrolment steps</h3><ol><li><strong>Sign the digital contract:</strong>', fixed['html'])


class EmailTemplatePageTests(TestCase):
    """The Email templates page: directors only; save, archive and preview."""

    def setUp(self):
        self.director = User.objects.create_user('director@example.test', full_name='Director', role='director', cc_user_id=1)
        self.agent = User.objects.create_user('agent@example.test', full_name='Agent', role='agent', cc_user_id=2)
        self.client = APIClient()
        self.client.force_authenticate(self.director)

    def test_create_edit_archive_and_preview(self):
        created = self.client.post('/api/v1/email-templates/', {
            'name': 'PMP – Attended', 'audience': 'attended', 'match_words': ' PMP ,, Project Management ',
            'subject': 'Thanks {first_name}', 'body': 'See [form](ADD-LINK)'}, format='json')
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.data['match_words'], 'PMP, Project Management')
        self.assertEqual(len(created.data['problems']), 1)
        url = f"/api/v1/email-templates/{created.data['id']}/"
        edited = self.client.patch(url, {'body': 'See [form](https://example.test/form)'}, format='json')
        self.assertEqual((edited.data['problems'], edited.data['subject']), ([], 'Thanks {first_name}'))
        self.assertTrue(self.client.patch(url, {'archived': True}, format='json').data['archived'])
        duplicate = self.client.post('/api/v1/email-templates/', {'name': 'pmp – attended', 'audience': 'absent',
                                                                   'subject': 'x', 'body': 'y'}, format='json')
        self.assertEqual((duplicate.status_code, list(duplicate.data)), (400, ['name']))
        preview = self.client.post('/api/v1/email-templates/preview/', {'subject': 'Hi {first_name}', 'body': 'Hello'}, format='json')
        self.assertEqual((preview.data['subject'], preview.data['first_name'], preview.data['problems']), ('Hi Alex', 'Alex', []))
        self.assertEqual(len(self.client.get('/api/v1/email-templates/').data['templates']), 1)

    def test_agents_cannot_see_or_change_templates(self):
        self.client.force_authenticate(self.agent)
        self.assertEqual(self.client.get('/api/v1/email-templates/').status_code, 403)
        self.assertEqual(self.client.post('/api/v1/email-templates/preview/', {}, format='json').status_code, 403)


class RecordingEmailTests(TestCase):
    """Email the recording to the booked, by group and template (recording_email.py), and the attendance list export."""

    def setUp(self):
        self.director = User.objects.create_user('director@example.test', full_name='Director', role='director', cc_user_id=1)
        self.agent = User.objects.create_user('agent@example.test', full_name='Agent', role='agent', cc_user_id=2)
        self.event = Event.objects.create(master_event_key='rec', event_name='Fully Funded PMP with AI', meeting_url=ZOOM_URL,
                                          start_at=datetime.fromisoformat('2026-11-26T13:00:00+00:00'),
                                          end_at=datetime.fromisoformat('2026-11-26T15:00:00+00:00'))
        self.came = self.book('Came Along', 'came@example.test')
        self.missed = self.book('Missed It', 'MISSED@example.test')
        self.cancelled = self.book('Cancelled', 'cancelled@example.test', booking_status='Not Attending')
        self.no_email = self.book('No Email', '')
        self.attended_template = EmailTemplate.objects.create(name='PMP – Attended', audience='attended', match_words='PMP',
                                                              subject='Thanks, {first_name}', body='Thank you for attending {event_name}.')
        self.absent_template = EmailTemplate.objects.create(name='PMP – Absent', audience='absent', match_words='PMP',
                                                            subject='Sorry we missed you', body='We missed you at {event_name}.')
        self.client = APIClient()
        self.client.force_authenticate(self.director)
        self.url = f'/api/v1/events/{self.event.pk}/recording-email/'

    def book(self, name, email, **fields):
        person = Person.objects.create(identity_key=f'name:{name}', full_name=name, email=email)
        return Registration.objects.create(booking_key=name, event=self.event, person=person, **fields)

    def send(self, recipients, templates=None, **extra):
        templates = templates if templates is not None else {'attended': str(self.attended_template.pk),
                                                              'absent': str(self.absent_template.pk)}
        return self.client.post(self.url, {
            'recording_url': 'https://us06web.zoom.us/rec/share/abc', 'passcode': 'x1', 'templates': templates,
            'recipients': [{'booking_id': str(booking.pk), 'audience': audience} for booking, audience in recipients],
            **extra}, format='json')

    def test_draft_groups_everyone_booked_and_suggests_templates(self):
        zoom_attendance.apply_reports([{'event_id': str(self.event.pk), 'status': 'fetched', 'participants': [
            zoom_row_at('Came Along', 'came@example.test', '13:00:00', '14:00:00'),
            zoom_row_at('Missed It', 'missed@example.test', '13:00:00', '13:04:00')],
            'recording_url': 'https://us06web.zoom.us/rec/share/abc', 'recording_passcode': 'x1'}])
        data = self.client.get(self.url).data
        self.assertEqual((data['recording_url'], data['passcode']), ('https://us06web.zoom.us/rec/share/abc', 'x1'))
        self.assertEqual(data['suggested'], {'attended': str(self.attended_template.pk), 'absent': str(self.absent_template.pk)})
        people = {person['name']: person for person in data['people']}
        self.assertEqual(len(people), 4)
        self.assertEqual((people['Came Along']['group'], people['Came Along']['minutes']), ('attended', 60))
        # Zoom says attended, but for under 10 minutes: emailed as absent.
        self.assertEqual((people['Missed It']['group'], people['Missed It']['group_reason']),
                         ('absent', 'In Zoom for under 10 minutes'))
        self.assertEqual((people['Missed It']['email'], people['Missed It']['can_send']), ('missed@example.test', True))
        self.assertTrue(people['Cancelled']['cancelled'])
        self.assertEqual((people['No Email']['can_send'], people['No Email']['reason']), (False, 'No email address'))

    def test_without_attendance_everyone_is_not_known(self):
        groups = {person['group'] for person in self.client.get(self.url).data['people']}
        self.assertEqual(groups, {'unknown'})

    def test_a_persons_mark_wins_over_a_short_stay(self):
        zoom_attendance.apply_reports([{'event_id': str(self.event.pk), 'status': 'fetched', 'participants': [
            zoom_row_at('Missed It', 'missed@example.test', '13:00:00', '13:04:00')]}])
        state = OperationalStatus.objects.get(booking=self.missed)
        state.attendance_source = 'manual'
        state.save()
        people = {person['name']: person for person in self.client.get(self.url).data['people']}
        self.assertEqual(people['Missed It']['group'], 'attended')

    def test_agents_cannot_send_or_see_it(self):
        self.client.force_authenticate(self.agent)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.send([(self.came, 'attended')]).status_code, 403)

    def test_each_group_gets_its_template_once(self):
        # Moved freely: "Missed It" is sent the attended email.
        response = self.send([(self.came, 'absent'), (self.missed, 'attended')])
        self.assertEqual((response.status_code, response.data['queued']), (201, 2))
        sync = APIClient().post('/api/v1/integration/sync/', {}, format='json', **KEY).data['recording_emails']
        by_address = {item['address']: item for item in sync}
        self.assertEqual(sorted(by_address), ['came@example.test', 'missed@example.test'])
        self.assertEqual(by_address['missed@example.test']['subject'], 'Thanks, Missed')
        self.assertEqual(by_address['missed@example.test']['first_name'], 'Missed')
        self.assertIn('<p>Thank you for attending Fully Funded PMP with AI.</p>', by_address['missed@example.test']['html'])
        self.assertIn('Passcode: x1', by_address['came@example.test']['html'])
        self.assertEqual(by_address['came@example.test']['message'].split('\n\n')[0], 'We missed you at Fully Funded PMP with AI.')
        batch = RecordingEmail.objects.get()
        self.assertEqual(batch.subject, 'PMP – Attended + PMP – Absent')
        # Sending again to the same people is refused while their copy is queued or sent.
        self.assertEqual(self.send([(self.came, 'attended')]).status_code, 400)
        results = [{'id': by_address['came@example.test']['id'], 'status': 'sent'},
                   {'id': by_address['missed@example.test']['id'], 'status': 'failed', 'detail': 'Mailbox full'}]
        applied = APIClient().post('/api/v1/integration/recording-emails/', {'results': results}, format='json', **KEY)
        self.assertEqual(applied.data, {'applied': 2})
        people = {person['email']: person for person in self.client.get(self.url).data['people']}
        self.assertEqual((people['missed@example.test']['status'], people['missed@example.test']['can_send']), ('failed', True))
        self.assertEqual((people['came@example.test']['status'], people['came@example.test']['sent_as']), ('sent', 'absent'))
        # The last template sent to a group is suggested for it next time.
        self.assertEqual(self.send([(self.missed, 'absent')]).status_code, 201)
        again = APIClient().post('/api/v1/integration/recording-emails/', {'results': results}, format='json', **KEY)
        self.assertEqual(again.data, {'applied': 0})
        self.assertTrue(ActivityLog.objects.filter(action='recording_email_sent').exists())

    def test_bad_input_is_refused(self):
        self.assertEqual(self.send([(self.came, 'attended')], recording_url='http://insecure.example').status_code, 400)
        self.assertEqual(self.send([]).status_code, 400)
        self.assertEqual(self.send([(self.came, 'unknown')]).status_code, 400)
        self.assertEqual(self.send([(self.no_email, 'absent')]).status_code, 400)
        # A group without a template, an archived template, or one that still needs fixing.
        self.assertEqual(self.send([(self.came, 'attended')], templates={'absent': str(self.absent_template.pk)}).status_code, 400)
        self.absent_template.archived = True
        self.absent_template.save()
        self.assertEqual(self.send([(self.came, 'absent')]).status_code, 400)
        self.attended_template.body = 'See [the form](ADD-LINK)'
        self.attended_template.save()
        refused = self.send([(self.came, 'attended')])
        self.assertEqual(refused.status_code, 400)
        self.assertIn('needs fixing first', str(refused.data['templates']))
        other = Event.objects.create(master_event_key='other', event_name='Other')
        stranger = Registration.objects.create(booking_key='s', event=other, person=self.came.person)
        self.assertEqual(self.send([(stranger, 'absent')]).status_code, 400)
        self.assertFalse(RecordingEmail.objects.exists())
        self.assertEqual(APIClient().post('/api/v1/integration/recording-emails/', {'results': []}, format='json').status_code, 403)

    def send_test(self, **fields):
        return self.client.post(self.url + 'test/', {
            'address': 'Tester@Example.test', 'template': str(self.attended_template.pk),
            'recording_url': 'https://us06web.zoom.us/rec/share/abc', 'passcode': 'x1', **fields}, format='json')

    def test_a_test_goes_to_the_address_typed_and_counts_for_nobody(self):
        # As the preview's person: their details fill the template, but the copy goes to the address typed.
        response = self.send_test(booking_id=str(self.came.pk))
        self.assertEqual(response.status_code, 201)
        self.assertEqual([(t['address'], t['status'], t['subject']) for t in response.data['tests']],
                         [('tester@example.test', 'queued', 'Thanks, Came')])
        self.assertEqual(response.data['batches'], [])
        # Without a person: the sample person, with this event's own name.
        self.assertEqual(self.send_test().status_code, 201)
        sync = APIClient().post('/api/v1/integration/sync/', {}, format='json', **KEY).data['recording_emails']
        self.assertEqual([item['address'] for item in sync], ['tester@example.test'] * 2)
        by_name = {item['first_name']: item for item in sync}
        self.assertIn('Thank you for attending Fully Funded PMP with AI.', by_name['Alex']['html'])
        self.assertIn('Passcode: x1', by_name['Came']['html'])
        results = [{'id': item['id'], 'status': 'sent'} for item in sync]
        self.assertEqual(APIClient().post('/api/v1/integration/recording-emails/', {'results': results}, format='json',
                                          **KEY).data, {'applied': 2})
        # Nobody booked is marked as sent, nothing is logged on the booking, and the address can be tested again.
        people = {person['email']: person for person in self.client.get(self.url).data['people']}
        self.assertEqual((people['came@example.test']['status'], people['came@example.test']['can_send']), (None, True))
        self.assertFalse(ActivityLog.objects.filter(action__startswith='recording_email').exists())
        self.assertEqual(self.send_test().status_code, 201)
        self.assertEqual(self.client.get(self.url).data['suggested']['attended'], str(self.attended_template.pk))
        # The person can still be sent the real email.
        self.assertEqual(self.send([(self.came, 'attended')]).data['queued'], 1)

    def test_a_test_needs_an_address_link_and_a_ready_template(self):
        self.assertEqual(self.send_test(address='not-an-email').status_code, 400)
        self.assertEqual(self.send_test(recording_url='http://insecure.example').status_code, 400)
        self.assertEqual(self.send_test(template='').status_code, 400)
        other = Event.objects.create(master_event_key='other', event_name='Other')
        stranger = Registration.objects.create(booking_key='s', event=other, person=self.came.person)
        self.assertEqual(self.send_test(booking_id=str(stranger.pk)).status_code, 400)
        self.attended_template.body = 'See [the form](ADD-LINK)'
        self.attended_template.save()
        self.assertEqual(self.send_test().status_code, 400)
        self.assertFalse(RecordingEmail.objects.exists())
        self.client.force_authenticate(self.agent)
        self.assertEqual(self.send_test().status_code, 403)

    def test_attendance_export_has_only_the_attended_and_follows_later_links(self):
        zoom_attendance.apply_reports([{'event_id': str(self.event.pk), 'status': 'fetched', 'participants': [
            zoom_row_at('Came Along', 'came@example.test', '13:00:00', '14:00:00'),
            zoom_row_at('KBC College', 'accountant@ibisconsultancy.com', '12:55:00', '14:50:00'),
            zoom_row_at('LON-OS-03-17', '', '13:00:00', '14:00:00')]}])
        export = f'/api/v1/events/{self.event.pk}/attendance-export/'
        self.assertEqual(self.client.get(export).data['rows'], [{'name': 'Came Along', 'email': 'came@example.test', 'organization': ''}])
        device = ZoomParticipant.objects.get(name='LON-OS-03-17')
        zoom_attendance.link(device, self.missed, self.director)
        self.assertEqual([row['name'] for row in self.client.get(export).data['rows']], ['Came Along', 'Missed It'])
