import logging
import math
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.utils import timezone
from rest_framework import filters, mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts import directory
from . import allocation, calls, email_templates, intake, models, recording_email, reminders, scope, services, stats, windows, worklist, zoom_attendance
from .permissions import ActiveUser, Director, DirectorWriteUserRead, IntegrationKey
from .serializers import (
    ActivitySerializer, AttendanceActionSerializer,
    BulkAttendanceSerializer, BulkIntentSerializer, CallbackActionSerializer,
    CallbackSerializer, EventCallSerializer, EventSerializer, FeedbackActionSerializer,
    FeedbackSerializer, IntentActionSerializer, NoteSerializer,
    OperationalStatusSerializer, PersonSerializer, RegistrationSerializer,
    ScheduleCallbackSerializer, SyncRunSerializer, UndoSerializer, ZoomLinkSerializer,
)

logger = logging.getLogger(__name__)


def validated(serializer_class, request):
    serializer = serializer_class(data=request.data)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def filtered(queryset, request, allowed):
    for param, lookup in allowed.items():
        value = request.query_params.get(param)
        if value:
            try:
                queryset = queryset.filter(**{lookup: value})
            except (ValueError, DjangoValidationError):
                raise serializers.ValidationError({param: 'Invalid filter value.'})
    return queryset


def visible_booking(user, booking):
    """The booking itself if this user may work on it; 404 otherwise (no existence leak)."""
    if not scope.bookings(user).filter(pk=booking.pk).exists():
        raise NotFound()
    return booking


class MasterViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet):
    permission_classes = [DirectorWriteUserRead]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]

    @transaction.atomic
    def perform_create(self, serializer):
        try:
            with transaction.atomic():
                serializer.save()
        except IntegrityError:
            raise serializers.ValidationError('A record with these identity/source keys already exists or conflicts with another record.')

    @transaction.atomic
    def perform_update(self, serializer):
        try:
            with transaction.atomic():
                serializer.save()
        except IntegrityError:
            raise serializers.ValidationError('The update conflicts with an existing record.')


class EventViewSet(MasterViewSet):
    queryset = models.Event.objects.all()
    serializer_class = EventSerializer
    search_fields = ['event_name', 'source_event_id', 'master_event_key', 'location']
    ordering_fields = ['start_at', 'event_name', 'created_at']

    def get_queryset(self):
        return scope.events(self.request.user, super().get_queryset())

    def get_permissions(self):
        if self.action in ('recording_email', 'recording_email_test'):
            return [Director()]
        return super().get_permissions()

    @action(detail=True, methods=['get', 'post'], url_path='recording-email')
    def recording_email(self, request, pk=None):
        """Director only. GET: the booked people in their attended / absent / not known groups, the templates and the
        Zoom recording; POST {"recording_url", "passcode", "templates": {"attended", "absent"}, "recipients":
        [{"booking_id", "audience"}]}: queue each person's email for the Communication Centre to send."""
        event = self.get_object()
        if request.method == 'POST':
            queued = recording_email.queue(event, request.user, request.data)
            return Response({**recording_email.draft(event), 'queued': queued}, status=201)
        return Response(recording_email.draft(event))

    @action(detail=True, methods=['post'], url_path='recording-email/test')
    def recording_email_test(self, request, pk=None):
        """Director only. POST {"address", "template", "recording_url", "passcode", "booking_id"?}: queue one test copy
        of the template to the address typed, for the Communication Centre to send like the others."""
        event = self.get_object()
        copy = recording_email.queue_test(event, request.user, request.data)
        return Response({**recording_email.draft(event), 'test_id': str(copy.pk)}, status=201)

    @action(detail=True, methods=['get'], url_path='attendance-export')
    def attendance_export(self, request, pk=None):
        """The attendance list as the feedback template wants it: everyone marked attended (joiners matched to a
        booking, or marked by staff). Unmatched joiners and hosts are not bookings, so they never appear. Read fresh
        on every export, so a joiner linked later is included next time."""
        event = self.get_object()
        rows = (event.registrations.select_related('person').filter(status__actual_attendance=models.ActualAttendance.ATTENDED)
                .order_by('person__full_name'))
        return Response({'rows': [{'name': booking.person.full_name, 'email': booking.person.email, 'organization': ''}
                                  for booking in rows]})

    @action(detail=True, methods=['get'])
    def reminders(self, request, pk=None):
        """When n8n sent each booking's day-before and 2-hour reminder emails (reminders.py)."""
        return Response(reminders.event_reminders(self.get_object()))

    @action(detail=True, methods=['get'])
    def zoom(self, request, pk=None):
        """Who joined the event's Zoom meeting, for how long, and the booking each was matched to."""
        return Response(zoom_attendance.event_report(self.get_object()))

    @action(detail=True, methods=['post'], url_path='zoom-link')
    def zoom_link(self, request, pk=None):
        """Director only (POST on this view set): {"participant_id", "booking_id" or null} links a joiner by hand."""
        event = self.get_object()
        data = validated(ZoomLinkSerializer, request)
        participant = models.ZoomParticipant.objects.filter(pk=data['participant_id'], event=event).first()
        if participant is None:
            raise NotFound('This Zoom joiner is not on this event.')
        booking = None
        if data.get('booking_id'):
            booking = event.registrations.filter(pk=data['booking_id']).first()
            if booking is None:
                raise serializers.ValidationError({'booking_id': 'This booking is not on this event.'})
        zoom_attendance.link(participant, booking, request.user)
        return Response(zoom_attendance.event_report(event))


class PersonViewSet(MasterViewSet):
    queryset = models.Person.objects.all()
    serializer_class = PersonSerializer
    search_fields = ['full_name', 'email', 'phone']
    ordering_fields = ['full_name', 'created_at']

    def get_queryset(self):
        return scope.people(self.request.user, super().get_queryset())


class RegistrationViewSet(MasterViewSet):
    queryset = models.Registration.objects.select_related('person', 'event', 'status', 'feedback').prefetch_related('zoom_participants').all()
    serializer_class = RegistrationSerializer
    search_fields = ['booking_key', 'person__full_name', 'person__email', 'person__phone']
    ordering_fields = ['created_at', 'booked_at']

    def get_queryset(self):
        queryset = scope.bookings(self.request.user, super().get_queryset())
        return filtered(queryset, self.request, {'event_id': 'event_id', 'person_id': 'person_id', 'attendance_intent': 'status__attendance_intent', 'actual_attendance': 'status__actual_attendance'})

    def get_permissions(self):
        if self.action in ('intent', 'attendance', 'undo', 'bulk_intent', 'bulk_attendance', 'feedback', 'dial'):
            return [ActiveUser()]
        return super().get_permissions()

    @action(detail=True, methods=['post'])
    def dial(self, request, pk=None):
        """Call through Zoom Phone from the agent's own line, as in the Communication Centre."""
        return Response(calls.dial(self.get_object(), request.user), status=201)

    @action(detail=True, methods=['post'])
    def intent(self, request, pk=None):
        state = services.set_intent(self.get_object(), request.user, **validated(IntentActionSerializer, request))
        return Response(OperationalStatusSerializer(state).data)

    @action(detail=True, methods=['post'])
    def attendance(self, request, pk=None):
        state = services.set_attendance(self.get_object(), request.user, **validated(AttendanceActionSerializer, request))
        return Response(OperationalStatusSerializer(state).data)

    @action(detail=True, methods=['post'])
    def undo(self, request, pk=None):
        state = services.undo(self.get_object(), request.user, **validated(UndoSerializer, request))
        return Response(OperationalStatusSerializer(state).data)

    @action(detail=True, methods=['post'])
    def feedback(self, request, pk=None):
        booking = self.get_object()
        if not windows.feedback_open(booking.event) and not request.user.is_director:
            raise PermissionDenied('Feedback calls open after the event ends and close after the feedback window.')
        data = validated(FeedbackActionSerializer, request)
        return Response(FeedbackSerializer(services.record_feedback(booking, request.user, **data)).data)

    @transaction.atomic
    def bulk(self, request, serializer_class, operation):
        data = validated(serializer_class, request)
        ids = data.pop('booking_ids')
        bookings = list(scope.bookings(request.user, models.Registration.objects.select_for_update()).filter(pk__in=ids).order_by('pk'))
        if len(bookings) != len(ids):
            raise serializers.ValidationError('One or more registrations do not exist.')
        for booking in bookings:
            operation(booking, request.user, **data)
        return Response({'updated': len(bookings)})

    @action(detail=False, methods=['post'], url_path='bulk-intent')
    def bulk_intent(self, request):
        return self.bulk(request, BulkIntentSerializer, services.set_intent)

    @action(detail=False, methods=['post'], url_path='bulk-attendance')
    def bulk_attendance(self, request):
        return self.bulk(request, BulkAttendanceSerializer, services.set_attendance)


class NoteViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet):
    queryset = models.ContactNote.objects.select_related('created_by').all()
    serializer_class = NoteSerializer
    http_method_names = ['get', 'post', 'patch', 'head', 'options']

    def get_queryset(self):
        queryset = scope.notes(self.request.user, super().get_queryset())
        return filtered(queryset, self.request, {'booking_id': 'booking_id', 'person_id': 'person_id', 'event_id': 'event_id'})

    @transaction.atomic
    def perform_create(self, serializer):
        user = self.request.user
        booking, person = serializer.validated_data.get('booking'), serializer.validated_data.get('person')
        if booking:
            visible_booking(user, booking)
        elif not scope.people(user).filter(pk=person.pk).exists():
            raise NotFound()
        note = serializer.save(created_by=user)
        if note.booking:
            services.log(note.booking, user, 'note_added', {'note_id': str(note.pk)}, note.body)
        else:
            models.ActivityLog.objects.create(person=note.person, event=note.event, actor=user, action='note_added', detail={'note_id': str(note.pk)}, note=note.body)

    @transaction.atomic
    def perform_update(self, serializer):
        note = serializer.instance
        if note.created_by_id != self.request.user.pk and not self.request.user.is_director:
            raise PermissionDenied('Only the author or a director may edit this note.')
        previous = note.body
        serializer.save()
        models.ActivityLog.objects.create(booking=note.booking, person=note.person, event=note.event, actor=self.request.user, action='note_updated', detail={'note_id': str(note.pk)}, previous_value={'body': previous}, next_value={'body': note.body})


class CallbackViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    queryset = models.CallbackTask.objects.select_related('owner', 'booking__person', 'booking__event').all()
    serializer_class = CallbackSerializer

    def get_queryset(self):
        queryset = filtered(scope.callbacks(self.request.user, super().get_queryset()), self.request, {'booking_id': 'booking_id', 'owner_id': 'owner_id', 'status': 'status'})
        if self.action == 'list' and self.request.query_params.get('include_cancelled') != 'true':
            queryset = queryset.exclude(status='cancelled')
        return queryset

    def create(self, request, *args, **kwargs):
        data = validated(ScheduleCallbackSerializer, request)
        visible_booking(request.user, data['booking'])
        task = services.schedule_callback(actor=request.user, **data)
        return Response(CallbackSerializer(task).data, status=201)

    def change(self, request, kind):
        data = validated(CallbackActionSerializer, request)
        if kind == 'reschedule' and 'due_at' not in data:
            raise serializers.ValidationError({'due_at': 'Choose a new date and time.'})
        task = services.change_callback(self.get_object(), request.user, kind, **data)
        return Response(CallbackSerializer(task).data)

    @action(detail=True, methods=['post'])
    def complete(self, request, pk=None):
        return self.change(request, 'complete')

    @action(detail=True, methods=['post'])
    def reschedule(self, request, pk=None):
        return self.change(request, 'reschedule')

    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        return self.change(request, 'cancel')


class ActivityViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = models.ActivityLog.objects.select_related('actor', 'person', 'event').all()
    serializer_class = ActivitySerializer

    def get_queryset(self):
        queryset = scope.activities(self.request.user, super().get_queryset())
        return filtered(queryset, self.request, {'booking_id': 'booking_id', 'person_id': 'person_id', 'event_id': 'event_id', 'action': 'action'})


class CallOutcomeViewSet(ActivityViewSet):
    queryset = models.ActivityLog.objects.select_related('actor', 'person', 'event').filter(action__in=['intent_updated', 'callback_completed'])


class AttendanceViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = models.OperationalStatus.objects.all().order_by('booking_id')
    serializer_class = OperationalStatusSerializer

    def get_queryset(self):
        queryset = scope.statuses(self.request.user, super().get_queryset())
        return filtered(queryset, self.request, {'booking_id': 'booking_id', 'event_id': 'booking__event_id', 'actual_attendance': 'actual_attendance'})


class EventCallViewSet(viewsets.ReadOnlyModelViewSet):
    """Zoom calls made from Events, with their result, recordings and transcript."""
    queryset = models.EventCall.objects.select_related('agent').all()
    serializer_class = EventCallSerializer

    def get_queryset(self):
        queryset = scope.calls(self.request.user, super().get_queryset())
        return filtered(queryset, self.request, {'booking_id': 'booking_id', 'event_id': 'booking__event_id', 'agent_id': 'agent_id', 'status': 'status'})


class FeedbackViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = models.FeedbackCall.objects.select_related('booking').all()
    serializer_class = FeedbackSerializer

    def get_queryset(self):
        queryset = scope.feedback(self.request.user, super().get_queryset())
        return filtered(queryset, self.request, {'booking_id': 'booking_id', 'event_id': 'booking__event_id', 'outcome': 'outcome'})


def event_scope(request):
    events = models.Event.objects.all()
    now = timezone.now()
    selected_range = request.query_params.get('range', 'all')
    if selected_range in ('7', '30', '90'):
        events = events.filter(start_at__gte=now, start_at__lte=now + timedelta(days=int(selected_range)))
    elif selected_range == 'upcoming':
        events = events.filter(Q(start_at__gte=now) | Q(start_at__isnull=True))
    elif selected_range == 'past':
        events = events.filter(start_at__lt=now)
    elif selected_range != 'all':
        raise serializers.ValidationError({'range': 'Use all, upcoming, past, 7, 30 or 90.'})
    return filtered(events, request, {'event_id': 'id'})


def stats_for(queryset):
    intents = {'notContacted': 'not_contacted', 'confirmed': 'confirmed', 'declined': 'declined', 'maybe': 'maybe', 'noAnswer': 'no_answer', 'callBacks': 'call_back', 'cancelled': 'cancelled'}
    counts = {'booked': Count('pk')}
    counts.update({key: Count('pk', filter=Q(status__attendance_intent=value)) for key, value in intents.items()})
    counts.update({key: Count('pk', filter=Q(status__actual_attendance=value)) for key, value in {'attended': 'attended', 'absent': 'absent', 'unknownAttendance': 'unknown'}.items()})
    result = queryset.aggregate(**counts)
    result['pending'] = sum(result[k] for k in ('notContacted', 'maybe', 'noAnswer', 'callBacks'))
    def percent(numerator, denominator):
        return math.floor(numerator / denominator * 1000 + 0.5) / 10 if denominator else 0
    result['confirmationRate'] = percent(result['confirmed'], result['booked'])
    result['showUpRate'] = percent(result['attended'], result['attended'] + result['absent'])
    result['noAnswerRate'] = percent(result['noAnswer'], result['booked'])
    return result


class ReportView(APIView):
    permission_classes = [Director]

    def get(self, request):
        events = event_scope(request)
        bookings = models.Registration.objects.filter(event__in=events)
        return Response({'overall': stats_for(bookings), 'rows': [{'event': EventSerializer(event).data, 'stats': stats_for(bookings.filter(event=event))} for event in events]})


class DashboardView(APIView):
    permission_classes = [Director]

    def get(self, request):
        events = event_scope(request)
        bookings = models.Registration.objects.filter(event__in=events)
        callbacks = models.CallbackTask.objects.filter(booking__in=bookings, status='open')
        return Response({'overall': stats_for(bookings), 'events': events.count(), 'open_callbacks': callbacks.count(), 'overdue_callbacks': callbacks.filter(due_at__lt=timezone.now()).count()})


class StatsView(APIView):
    """GET ?range=&event_id=: calls, outcomes and feedback for the events in the range, in total and per person."""
    permission_classes = [Director]

    def get(self, request):
        events = event_scope(request)
        return Response({'calls': stats.figures(events=events), 'by_person': stats.by_person(events=events),
                         'feedback': stats.feedback_report(events)})


class MyCallsView(APIView):
    """The signed-in user's open call work (confirmation calls first, then feedback) and their own numbers."""

    def get(self, request):
        return Response({'tasks': worklist.tasks_for(request.user), 'numbers': stats.my_numbers(request.user)})


class SyncRunViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = models.SyncRun.objects.all()
    serializer_class = SyncRunSerializer
    permission_classes = [Director]


class IntegrationView(APIView):
    """Called by the Communication Centre server, never by a browser."""
    authentication_classes = []
    permission_classes = [IntegrationKey]


class IntegrationAgentTasksView(IntegrationView):
    """GET ?cc_user_id=<id>: the agent's event calls and own numbers for the Today page."""

    def get(self, request):
        try:
            cc_user_id = int(request.query_params.get('cc_user_id', ''))
        except ValueError:
            raise serializers.ValidationError({'cc_user_id': 'Give the Communication Centre user id.'})
        agent = get_user_model().objects.filter(cc_user_id=cc_user_id, role='agent', status='active', is_active=True).first()
        return Response({'tasks': worklist.tasks_for(agent) if agent else [], 'numbers': stats.my_numbers(agent) if agent else None})


class IntegrationSummaryView(IntegrationView):
    """GET: the figures for the director panel in the Communication Centre."""

    def get(self, request):
        return Response(worklist.director_summary())


class IntegrationSyncView(IntegrationView):
    """POST {"agents": [...]}: called by the Communication Centre worker every cycle.

    Applies its active agents, then copies the rows n8n has written since the
    last sync into events, people and bookings. Events has no worker of its own.
    The response lists the Zoom dials for the Communication Centre to match
    (``dials``); it posts the matches to integration/calls/. ``meetings`` lists
    the events whose Zoom participant report it should read and post to
    integration/zoom-attendance/. ``recording_emails`` are the queued recording
    emails for it to send and report on at integration/recording-emails/.
    """

    def post(self, request):
        result = {}
        if 'agents' in request.data:
            try:
                agents = directory.parse_agents(request.data['agents'])
            except directory.InvalidAgentList as problem:
                raise serializers.ValidationError({'agents': str(problem)})
            result['agents_synced'] = directory.sync_agents(agents)
        try:
            run = intake.import_new_rows()
        except Exception:
            logger.exception('Eventbrite intake failed.')
            return Response({**result, 'intake': 'failed'}, status=500)
        result['intake'] = {
            'events_read': run.events_read, 'attendees_read': run.attendees_read,
            'bookings_upserted': run.bookings_upserted, 'skipped_rows': run.skipped_rows,
        }
        result['dials'] = calls.dials_to_resolve()
        result['meetings'] = zoom_attendance.meetings_to_check()
        result['recording_emails'] = recording_email.to_send()
        return Response(result)


class IntegrationCallsView(IntegrationView):
    """POST {"calls": [...]}: the Communication Centre's matches of dials to Zoom calls (see calls.py)."""

    def post(self, request):
        return Response({'applied': calls.apply_results(request.data.get('calls'))})


class EmailTemplatesView(APIView):
    """Director only. GET: every follow-up email template; POST: a new one (email_templates.py)."""
    permission_classes = [Director]

    def get(self, request):
        return Response({'templates': email_templates.listing(), 'fields': list(email_templates.FIELDS)})

    def post(self, request):
        template = email_templates.save(request.data, request.user)
        return Response(email_templates.row(template), status=201)


class EmailTemplateView(APIView):
    """Director only. GET one template; PATCH its fields, or {"archived": true|false}."""
    permission_classes = [Director]

    def _template(self, pk):
        template = models.EmailTemplate.objects.select_related('updated_by').filter(pk=pk).first()
        if template is None:
            raise NotFound('No such template.')
        return template

    def get(self, request, pk):
        return Response(email_templates.row(self._template(pk)))

    def patch(self, request, pk):
        template = self._template(pk)
        current = {'name': template.name, 'audience': template.audience, 'match_words': template.match_words,
                   'subject': template.subject, 'body': template.body}
        template = email_templates.save({**current, **request.data}, request.user, template)
        return Response(email_templates.row(template))


class EmailTemplatePreviewView(APIView):
    """Director only. POST {"subject", "body", "event_id"?, "booking_id"?, "recording_url"?, "passcode"?}: the email
    as one person will get it, for a sample person and event when none is given."""
    permission_classes = [Director]

    def post(self, request):
        data = request.data
        event = person = None
        if data.get('event_id'):
            try:
                event = scope.events(request.user, models.Event.objects.all()).filter(pk=data['event_id']).first()
            except DjangoValidationError:
                event = None
            if event is None:
                raise NotFound('No such event.')
            if data.get('booking_id'):
                try:
                    booking = event.registrations.select_related('person').filter(pk=data['booking_id']).first()
                except DjangoValidationError:
                    booking = None
                if booking is None:
                    raise NotFound('No such booking on this event.')
                person = booking.person
        values = email_templates.context(event, person) if event else email_templates.context()
        url = str(data.get('recording_url') or '').strip() or 'https://zoom.us/rec/share/sample-recording'
        email = email_templates.render(str(data.get('subject') or '')[:1000], str(data.get('body') or '')[:20000],
                                       values, url, str(data.get('passcode') or '')[:64])
        return Response({**email, 'first_name': values['first_name']})


class IntegrationRecordingEmailsView(IntegrationView):
    """POST {"results": [{"id", "status": "sent"|"failed"|"dry_run", "detail", "sent_at"}]}: what happened to each
    queued recording email the Communication Centre sent (see recording_email.py)."""

    def post(self, request):
        return Response({'applied': recording_email.apply_results(request.data.get('results'))})


class IntegrationZoomAttendanceView(IntegrationView):
    """POST {"reports": [{"event_id", "status", "meeting_id", "meeting_uuid", "meeting_started_at", "message",
    "participants": [...]}]}: the Zoom participant reports the Communication Centre read (see zoom_attendance.py)."""

    def post(self, request):
        return Response(zoom_attendance.apply_reports(request.data.get('reports')))


class IntegrationAllocationsView(IntegrationView):
    """The Communication Centre director page's "Event allocation" (see allocation.py).

    GET ?days=60: the events still to be called about, who is allocated to each, the agents and recent changes.
    POST {"actor": {"id", "email", "name"}, "reason": "", "changes": [{"event_id", "all_agents", "agent_ids",
    "expected": {"all_agents", "agent_ids"}}]}: saves the batch, all or nothing; 409 when an event changed since the
    page loaded. Agents are named by their Communication Centre id.
    """

    def get(self, request):
        try:
            days = int(request.query_params.get('days', allocation.DEFAULT_DAYS))
        except ValueError:
            raise serializers.ValidationError({'days': 'Give a number of days.'})
        if not 1 <= days <= allocation.MAX_DAYS:
            raise serializers.ValidationError({'days': f'Give 1 to {allocation.MAX_DAYS} days.'})
        return Response(allocation.board(days=days))

    def post(self, request):
        if not isinstance(request.data, dict):
            raise serializers.ValidationError({'detail': 'Send a JSON object.'})
        try:
            changed = allocation.apply(request.data.get('actor'), request.data.get('changes'), str(request.data.get('reason') or '').strip()[:500])
        except allocation.AllocationConflict as conflict:
            return Response({'detail': str(conflict), 'events': conflict.events}, status=409)
        except allocation.AllocationError as problem:
            raise serializers.ValidationError({'detail': str(problem)})
        return Response({'changed': changed})
