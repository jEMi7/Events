from django.contrib.auth import get_user_model
from rest_framework import serializers

from . import models
from .keys import person_key
from .zoom_attendance import booking_summary


class EventSerializer(serializers.ModelSerializer):
    class Meta:
        model = models.Event
        fields = '__all__'
        # Allocation changes go through /events/<id>/allocation/ so they are logged.
        read_only_fields = ['id', 'created_at', 'updated_at', 'last_synced_at', 'first_seen_at', 'allocate_all_agents']

    def validate(self, attrs):
        start = attrs.get('start_at', getattr(self.instance, 'start_at', None))
        end = attrs.get('end_at', getattr(self.instance, 'end_at', None))
        if start and end and end < start:
            raise serializers.ValidationError({'end_at': 'End must not precede start.'})
        return attrs


class PersonSerializer(serializers.ModelSerializer):
    class Meta:
        model = models.Person
        fields = '__all__'
        read_only_fields = ['id', 'identity_key', 'email_normalised', 'created_at', 'updated_at', 'last_synced_at']

    def validate(self, attrs):
        if not self.instance:
            key = person_key(attrs)
            if not key:
                raise serializers.ValidationError('Provide email, source attendee ID, or name/phone.')
            if models.Person.objects.filter(identity_key=key).exists():
                raise serializers.ValidationError('This attendee already exists. Reuse their person ID for another registration.')
        return attrs

    def validate_email(self, value):
        if value and models.Person.objects.filter(email__iexact=value.strip()).exclude(pk=getattr(self.instance, 'pk', None)).exists():
            raise serializers.ValidationError('This email already belongs to an attendee; reuse that person record.')
        return value.strip()

    def create(self, attrs):
        attrs['identity_key'] = person_key(attrs)
        return super().create(attrs)


class OperationalStatusSerializer(serializers.ModelSerializer):
    class Meta:
        model = models.OperationalStatus
        fields = ['booking', 'attendance_intent', 'actual_attendance', 'attendance_source', 'last_contacted_at', 'last_contacted_by', 'callback_at', 'assigned_to', 'version', 'updated_at']
        read_only_fields = fields


class EventSummarySerializer(serializers.ModelSerializer):
    class Meta:
        model = models.Event
        fields = ['id', 'event_name', 'start_at', 'end_at', 'timezone', 'status']
        read_only_fields = fields


class RegistrationSerializer(serializers.ModelSerializer):
    person = PersonSerializer(read_only=True)
    person_id = serializers.PrimaryKeyRelatedField(source='person', queryset=models.Person.objects.all(), write_only=True)
    status = OperationalStatusSerializer(read_only=True)
    event_summary = EventSummarySerializer(source='event', read_only=True)
    feedback = serializers.SerializerMethodField()
    zoom = serializers.SerializerMethodField()

    class Meta:
        model = models.Registration
        fields = ['id', 'booking_key', 'event', 'event_id', 'event_summary', 'person', 'person_id', 'status', 'feedback', 'zoom', 'booking_status', 'booked_at', 'source_event_id', 'source_attendee_id', 'source_account', 'source_sheet', 'meeting_url', 'raw_payload', 'data_origin', 'first_seen_at', 'last_synced_at', 'created_at', 'updated_at']
        read_only_fields = ['id', 'event_id', 'first_seen_at', 'last_synced_at', 'created_at', 'updated_at']

    def get_zoom(self, booking):
        """Time in the Zoom meeting (zoom_attendance.py); None until a joiner is matched to this booking."""
        return booking_summary(booking.zoom_participants.all())

    def get_feedback(self, booking):
        feedback = getattr(booking, 'feedback', None)
        if feedback is None:
            return None
        return {'outcome': feedback.outcome, 'rating': feedback.rating, 'comment': feedback.comment, 'called_at': feedback.called_at}

    def validate(self, attrs):
        if self.instance:
            for field in ('event', 'person', 'booking_key'):
                if field in attrs and attrs[field] != getattr(self.instance, field):
                    raise serializers.ValidationError({field: 'Registration identity and relationships cannot be changed. Preserve the original booking history.'})
        return attrs


class IntentActionSerializer(serializers.Serializer):
    intent = serializers.ChoiceField(choices=models.AttendanceIntent.choices)
    note = serializers.CharField(required=False, default='', max_length=10000, allow_blank=True)
    expected_version = serializers.IntegerField(required=False, min_value=0)


class AttendanceActionSerializer(serializers.Serializer):
    attendance = serializers.ChoiceField(choices=models.ActualAttendance.choices)
    expected_version = serializers.IntegerField(required=False, min_value=0)


class ZoomLinkSerializer(serializers.Serializer):
    participant_id = serializers.UUIDField()
    booking_id = serializers.UUIDField(required=False, allow_null=True, default=None)


class UndoSerializer(serializers.Serializer):
    expected_version = serializers.IntegerField(required=False, min_value=0)


class BulkIntentSerializer(IntentActionSerializer):
    booking_ids = serializers.ListField(child=serializers.UUIDField(), min_length=1, max_length=200)

    def validate_booking_ids(self, value):
        if len(set(value)) != len(value):
            raise serializers.ValidationError('Duplicate registration IDs are not allowed.')
        return value


class BulkAttendanceSerializer(AttendanceActionSerializer):
    booking_ids = serializers.ListField(child=serializers.UUIDField(), min_length=1, max_length=200)
    validate_booking_ids = BulkIntentSerializer.validate_booking_ids


def full_name(user):
    return user.full_name if user else None


class NoteSerializer(serializers.ModelSerializer):
    author_name = serializers.SerializerMethodField()

    class Meta:
        model = models.ContactNote
        fields = '__all__'
        read_only_fields = ['id', 'created_by', 'created_at']

    def get_author_name(self, note):
        return full_name(note.created_by)

    def validate(self, attrs):
        if self.instance:
            if any(field in attrs for field in ('booking', 'person', 'event')):
                raise serializers.ValidationError('A saved note cannot be moved to another record.')
            return attrs
        booking = attrs.get('booking')
        if booking:
            if attrs.get('person', booking.person) != booking.person or attrs.get('event', booking.event) != booking.event:
                raise serializers.ValidationError('Note relationships do not match the registration.')
            attrs['person'], attrs['event'] = booking.person, booking.event
        elif not attrs.get('person'):
            raise serializers.ValidationError('A booking or person is required.')
        return attrs

    def validate_body(self, value):
        if not value.strip() or len(value) > 10000:
            raise serializers.ValidationError('Write a note of at most 10000 characters.')
        return value.strip()


class CallbackSerializer(serializers.ModelSerializer):
    owner_name = serializers.SerializerMethodField()
    booking_detail = serializers.SerializerMethodField()

    class Meta:
        model = models.CallbackTask
        fields = '__all__'
        read_only_fields = ['id', 'status', 'created_at', 'updated_at', 'created_by', 'completed_at', 'completed_by']

    def get_owner_name(self, task):
        return full_name(task.owner)

    def get_booking_detail(self, task):
        booking = task.booking
        return {
            'id': str(booking.pk), 'event_id': str(booking.event_id), 'person_id': str(booking.person_id),
            'person': {'full_name': booking.person.full_name, 'email': booking.person.email, 'phone': booking.person.phone},
            'event': {'id': str(booking.event_id), 'event_name': booking.event.event_name, 'start_at': booking.event.start_at},
        }


class ScheduleCallbackSerializer(serializers.Serializer):
    booking = serializers.PrimaryKeyRelatedField(queryset=models.Registration.objects.all())
    due_at = serializers.DateTimeField()
    owner = serializers.PrimaryKeyRelatedField(queryset=get_user_model().objects.filter(is_active=True, status='active'), required=False, allow_null=True)
    note = serializers.CharField(required=False, default='', max_length=10000, allow_blank=True)
    expected_version = serializers.IntegerField(required=False, min_value=0)


class CallbackActionSerializer(serializers.Serializer):
    due_at = serializers.DateTimeField(required=False)
    intent = serializers.ChoiceField(choices=models.AttendanceIntent.choices, required=False)
    note = serializers.CharField(required=False, max_length=10000, allow_blank=True)
    expected_version = serializers.IntegerField(required=False, min_value=0)


class EventCallSerializer(serializers.ModelSerializer):
    agent_name = serializers.SerializerMethodField()

    class Meta:
        model = models.EventCall
        fields = ['id', 'booking', 'agent', 'agent_name', 'number', 'dialled_at', 'status', 'result', 'started_at',
                  'duration_seconds', 'recordings', 'transcript_status', 'transcript_text', 'updated_at']
        read_only_fields = fields

    def get_agent_name(self, call):
        return full_name(call.agent)


class FeedbackSerializer(serializers.ModelSerializer):
    class Meta:
        model = models.FeedbackCall
        fields = ['id', 'booking', 'outcome', 'rating', 'comment', 'called_by', 'called_at', 'created_at', 'updated_at']
        read_only_fields = fields


class FeedbackActionSerializer(serializers.Serializer):
    outcome = serializers.ChoiceField(choices=models.FeedbackOutcome.choices)
    rating = serializers.IntegerField(min_value=1, max_value=5, required=False, allow_null=True, default=None)
    comment = serializers.CharField(required=False, default='', max_length=10000, allow_blank=True)

    def validate(self, attrs):
        if attrs['outcome'] == models.FeedbackOutcome.ANSWERED and attrs['rating'] is None:
            raise serializers.ValidationError({'rating': 'Give a rating from 1 to 5.'})
        if attrs['outcome'] != models.FeedbackOutcome.ANSWERED:
            attrs['rating'] = None
        attrs['comment'] = attrs['comment'].strip()
        return attrs


class ActivitySerializer(serializers.ModelSerializer):
    actor_name = serializers.SerializerMethodField()
    person_name = serializers.SerializerMethodField()
    event_name = serializers.SerializerMethodField()

    class Meta:
        model = models.ActivityLog
        fields = '__all__'
        read_only_fields = [field.name for field in models.ActivityLog._meta.fields]

    def get_actor_name(self, row):
        return full_name(row.actor)

    def get_person_name(self, row):
        return row.person.full_name if row.person else None

    def get_event_name(self, row):
        return row.event.event_name if row.event else None


class SyncRunSerializer(serializers.ModelSerializer):
    class Meta:
        model = models.SyncRun
        # A list, not '__all__': DRF refuses a string for read_only_fields (every sync-runs/ request was a 500).
        fields = ['id', 'source', 'status', 'events_read', 'attendees_read', 'events_upserted', 'bookings_upserted',
                  'people_upserted', 'skipped_rows', 'error_message', 'detail', 'triggered_by', 'started_at', 'finished_at']
        read_only_fields = fields


