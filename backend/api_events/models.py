import uuid

from django.conf import settings
from django.db import models, transaction
from django.db.models import Q
from django.db.models.functions import Now
from django.utils import timezone as django_timezone


class Timestamped(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(default=django_timezone.now, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class Event(Timestamped):
    master_event_key = models.CharField(max_length=512, unique=True)
    source_event_id = models.TextField(blank=True)
    event_name = models.CharField(max_length=512)
    description = models.TextField(blank=True)
    location = models.TextField(blank=True)
    start_at = models.DateTimeField(null=True, blank=True, db_index=True)
    end_at = models.DateTimeField(null=True, blank=True)
    timezone = models.CharField(max_length=80, blank=True)
    status = models.CharField(max_length=80, blank=True)
    meeting_url = models.URLField(max_length=2048, blank=True)
    source_sheet = models.TextField(blank=True)
    raw_payload = models.JSONField(default=dict, blank=True)
    data_origin = models.CharField(max_length=40, default='manual')
    first_seen_at = models.DateTimeField(default=django_timezone.now)
    last_synced_at = models.DateTimeField(null=True, blank=True)
    # When set, every active agent may call this event (no per-agent rows needed).
    allocate_all_agents = models.BooleanField(default=False)

    class Meta:
        ordering = ['start_at', 'id']
        constraints = [models.CheckConstraint(condition=Q(end_at__isnull=True) | Q(start_at__isnull=True) | Q(end_at__gte=models.F('start_at')), name='event_end_after_start')]


class Person(Timestamped):
    identity_key = models.CharField(max_length=512, unique=True)
    first_name = models.CharField(max_length=255, blank=True)
    full_name = models.CharField(max_length=255, blank=True)
    email = models.EmailField(blank=True)
    email_normalised = models.EmailField(blank=True, db_index=True)
    phone = models.CharField(max_length=80, blank=True)
    job_title = models.CharField(max_length=255, blank=True)
    source_attendee_id = models.TextField(blank=True)
    raw_payload = models.JSONField(default=dict, blank=True)
    data_origin = models.CharField(max_length=40, default='manual')
    last_synced_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['full_name', 'id']
        constraints = [models.UniqueConstraint(models.functions.Lower('email'), condition=~Q(email=''), name='person_email_ci_unique')]

    def save(self, *args, **kwargs):
        self.email_normalised = self.email.strip().lower()
        super().save(*args, **kwargs)


class Registration(Timestamped):
    booking_key = models.CharField(max_length=1024, unique=True)
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name='registrations')
    person = models.ForeignKey(Person, on_delete=models.PROTECT, related_name='registrations')
    booking_status = models.CharField(max_length=80, blank=True)
    booked_at = models.DateTimeField(null=True, blank=True)
    source_event_id = models.TextField(blank=True)
    source_attendee_id = models.TextField(blank=True)
    source_account = models.TextField(blank=True)
    source_sheet = models.TextField(blank=True)
    meeting_url = models.URLField(max_length=2048, blank=True)
    raw_payload = models.JSONField(default=dict, blank=True)
    data_origin = models.CharField(max_length=40, default='manual')
    first_seen_at = models.DateTimeField(default=django_timezone.now)
    last_synced_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['created_at', 'id']
        constraints = [models.UniqueConstraint(fields=['event', 'person'], name='registration_event_person_unique')]

    def save(self, *args, **kwargs):
        adding = self._state.adding
        with transaction.atomic():
            super().save(*args, **kwargs)
            if adding:
                OperationalStatus.objects.get_or_create(booking=self)


class EventSource(Timestamped):
    """Stable external identity, independent of an event's name or rescheduled date."""
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name='sources')
    provider = models.CharField(max_length=40, default='eventbrite')
    source_account = models.CharField(max_length=100)
    source_event_id = models.CharField(max_length=255)
    source_event_name = models.CharField(max_length=512, blank=True)
    source_master_event_key = models.CharField(max_length=1024, blank=True)
    zoom_meeting_id = models.CharField(max_length=255, blank=True)
    raw_payload = models.JSONField(default=dict, blank=True)
    last_synced_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['provider', 'source_account', 'source_event_id'], name='event_source_identity_unique'),
            models.CheckConstraint(condition=~Q(provider='') & ~Q(source_account='') & ~Q(source_event_id=''), name='event_source_identity_nonempty'),
        ]


class RegistrationSource(Timestamped):
    """Preserve all source bookings when duplicate registrations are consolidated."""
    booking = models.ForeignKey(Registration, on_delete=models.PROTECT, related_name='sources')
    event_source = models.ForeignKey(EventSource, on_delete=models.PROTECT, related_name='registrations')
    source_attendee_id = models.CharField(max_length=255)
    source_booking_key = models.CharField(max_length=1024, blank=True)
    source_attendee_unique_key = models.CharField(max_length=1024, blank=True)
    source_attendee_dedupe_key = models.CharField(max_length=1024, blank=True)
    booking_status = models.CharField(max_length=80, blank=True)
    booked_at = models.DateTimeField(null=True, blank=True)
    meeting_url = models.URLField(max_length=2048, blank=True)
    raw_payload = models.JSONField(default=dict, blank=True)
    last_synced_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['event_source', 'source_attendee_id'], name='registration_source_identity_unique'),
            models.CheckConstraint(condition=~Q(source_attendee_id=''), name='registration_source_id_nonempty'),
        ]


class ReminderType(models.TextChoices):
    DAY_BEFORE = 'day_before', 'Previous London calendar day'
    TWO_HOURS = 'two_hours', 'Two hours before start'


class ReminderStatus(models.TextChoices):
    PENDING = 'pending', 'Pending'
    PROCESSING = 'processing', 'Processing'
    SENT = 'sent', 'Sent'
    FAILED = 'failed', 'Failed'
    CANCELLED = 'cancelled', 'Cancelled'
    UNKNOWN = 'unknown', 'Send outcome requires reconciliation'


class RegistrationReminder(Timestamped):
    booking = models.ForeignKey(Registration, on_delete=models.PROTECT, related_name='reminders')
    reminder_type = models.CharField(max_length=20, choices=ReminderType.choices)
    # A new occurrence can have new reminders without erasing old delivery history.
    event_start_at = models.DateTimeField()
    due_at = models.DateTimeField()
    status = models.CharField(max_length=12, choices=ReminderStatus.choices, default=ReminderStatus.PENDING)
    recipient_email = models.EmailField(blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    provider_message_id = models.CharField(max_length=512, blank=True)
    attempt_count = models.PositiveIntegerField(default=0)
    last_error = models.TextField(blank=True)
    claimed_at = models.DateTimeField(null=True, blank=True)
    claim_token = models.UUIDField(null=True, blank=True)
    # A legacy Yes means sent; never invent the historic delivery timestamp.
    imported_sent = models.BooleanField(default=False)

    class Meta:
        ordering = ['due_at', 'id']
        indexes = [models.Index(fields=['status', 'due_at'], name='reminder_status_due_idx')]
        constraints = [
            models.UniqueConstraint(fields=['booking', 'reminder_type', 'event_start_at'], name='reminder_booking_type_start_unique'),
            models.CheckConstraint(condition=Q(reminder_type__in=ReminderType.values), name='reminder_type_valid'),
            models.CheckConstraint(condition=Q(status__in=ReminderStatus.values), name='reminder_status_valid'),
            models.CheckConstraint(condition=Q(due_at__lte=models.F('event_start_at')), name='reminder_due_before_event'),
            models.CheckConstraint(condition=~Q(status='sent') | Q(sent_at__isnull=False) | Q(imported_sent=True), name='reminder_sent_has_evidence'),
            models.CheckConstraint(condition=Q(sent_at__isnull=True) | Q(status='sent'), name='reminder_sent_at_matches_status'),
            models.CheckConstraint(condition=Q(imported_sent=False) | Q(status='sent'), name='reminder_imported_matches_status'),
            models.CheckConstraint(condition=~Q(status='processing') | (Q(claimed_at__isnull=False) & Q(claim_token__isnull=False)), name='reminder_processing_has_claim'),
        ]


class AttendanceIntent(models.TextChoices):
    NOT_CONTACTED = 'not_contacted', 'Not contacted'
    CONFIRMED = 'confirmed', 'Confirmed'
    DECLINED = 'declined', 'Declined'
    MAYBE = 'maybe', 'Maybe'
    NO_ANSWER = 'no_answer', 'No answer'
    CALL_BACK = 'call_back', 'Call back'
    CANCELLED = 'cancelled', 'Cancelled'


class ActualAttendance(models.TextChoices):
    UNKNOWN = 'unknown', 'Unknown'
    ATTENDED = 'attended', 'Attended'
    ABSENT = 'absent', 'Absent'


class AttendanceSource(models.TextChoices):
    NONE = '', 'Not set'
    MANUAL = 'manual', 'Set by a person'
    ZOOM = 'zoom', 'From the Zoom report'


class OperationalStatus(Timestamped):
    booking = models.OneToOneField(Registration, on_delete=models.PROTECT, related_name='status')
    attendance_intent = models.CharField(max_length=20, choices=AttendanceIntent.choices, default=AttendanceIntent.NOT_CONTACTED, db_index=True)
    actual_attendance = models.CharField(max_length=12, choices=ActualAttendance.choices, default=ActualAttendance.UNKNOWN)
    # Who set actual_attendance last. The Zoom report never overrides a person's mark.
    attendance_source = models.CharField(max_length=8, choices=AttendanceSource.choices, default=AttendanceSource.NONE, blank=True)
    last_contacted_at = models.DateTimeField(null=True, blank=True)
    last_contacted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='last_contacts')
    callback_at = models.DateTimeField(null=True, blank=True, db_index=True)
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='assigned_registrations')
    version = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(attendance_intent__in=AttendanceIntent.values), name='valid_attendance_intent'),
            models.CheckConstraint(condition=Q(actual_attendance__in=ActualAttendance.values), name='valid_actual_attendance'),
            models.CheckConstraint(condition=Q(attendance_source__in=AttendanceSource.values), name='valid_attendance_source'),
        ]


class ContactNote(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    booking = models.ForeignKey(Registration, on_delete=models.PROTECT, null=True, blank=True, related_name='notes')
    person = models.ForeignKey(Person, on_delete=models.PROTECT, null=True, blank=True, related_name='notes')
    event = models.ForeignKey(Event, on_delete=models.PROTECT, null=True, blank=True, related_name='notes')
    body = models.TextField()
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, related_name='contact_notes')
    created_at = models.DateTimeField(default=django_timezone.now)

    class Meta:
        ordering = ['-created_at', '-id']
        constraints = [models.CheckConstraint(condition=Q(booking__isnull=False) | Q(person__isnull=False), name='note_has_scope')]


class CallbackStatus(models.TextChoices):
    OPEN = 'open', 'Open'
    COMPLETED = 'completed', 'Completed'
    CANCELLED = 'cancelled', 'Cancelled'


class CallbackTask(Timestamped):
    booking = models.ForeignKey(Registration, on_delete=models.PROTECT, related_name='callbacks')
    due_at = models.DateTimeField(db_index=True)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='owned_callbacks')
    status = models.CharField(max_length=12, choices=CallbackStatus.choices, default=CallbackStatus.OPEN, db_index=True)
    note = models.TextField(blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    completed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='completed_callbacks')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, related_name='created_callbacks')

    class Meta:
        ordering = ['due_at', 'id']
        constraints = [models.CheckConstraint(condition=Q(status__in=CallbackStatus.values), name='valid_callback_status')]


class EventAllocation(models.Model):
    """An agent allowed to call an event's attendees. Directors manage these."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name='allocations')
    agent = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='event_allocations')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(default=django_timezone.now)

    class Meta:
        ordering = ['created_at', 'id']
        constraints = [models.UniqueConstraint(fields=['event', 'agent'], name='event_allocation_event_agent_unique')]


class FeedbackOutcome(models.TextChoices):
    ANSWERED = 'answered', 'Answered'
    NO_ANSWER = 'no_answer', 'No answer'
    DECLINED = 'declined', 'Declined to give feedback'


class FeedbackCall(Timestamped):
    """The optional after-event feedback call for one booking: a 1–5 rating and a comment."""
    booking = models.OneToOneField(Registration, on_delete=models.PROTECT, related_name='feedback')
    outcome = models.CharField(max_length=20, choices=FeedbackOutcome.choices)
    rating = models.PositiveSmallIntegerField(null=True, blank=True)
    comment = models.TextField(blank=True)
    called_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='feedback_calls')
    called_at = models.DateTimeField(default=django_timezone.now)

    class Meta:
        ordering = ['-called_at', 'id']
        constraints = [
            models.CheckConstraint(condition=Q(outcome__in=FeedbackOutcome.values), name='feedback_outcome_valid'),
            models.CheckConstraint(condition=Q(rating__isnull=True) | (Q(rating__gte=1) & Q(rating__lte=5)), name='feedback_rating_range'),
            models.CheckConstraint(condition=~Q(outcome='answered') | Q(rating__isnull=False), name='feedback_answered_has_rating'),
        ]


class EventCallStatus(models.TextChoices):
    PENDING = 'pending', 'Waiting for Zoom'
    MATCHED = 'matched', 'Matched to a Zoom call'
    UNMATCHED = 'unmatched', 'No Zoom call found'


class EventCall(models.Model):
    """One press of Call: the agent dialled this booking through Zoom Phone.

    The Communication Centre owns Zoom. Each cycle it matches pending dials to
    the Zoom calls it imports (same rules as its own cases) and sends back the
    result, duration, recordings and transcript.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    booking = models.ForeignKey(Registration, on_delete=models.PROTECT, related_name='calls')
    agent = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='event_calls')
    number = models.CharField(max_length=20)
    dialled_at = models.DateTimeField(default=django_timezone.now, db_index=True)
    status = models.CharField(max_length=12, choices=EventCallStatus.choices, default=EventCallStatus.PENDING)
    # The Communication Centre's dashboard_zoom_phone_call id, once matched.
    cc_call_id = models.IntegerField(null=True, blank=True)
    result = models.CharField(max_length=32, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    duration_seconds = models.PositiveIntegerField(null=True, blank=True)
    # [{"id": 12, "duration_seconds": 95, "transcript_status": "ready", "audio_url": "https://cc.../audio/"}]
    recordings = models.JSONField(default=list, blank=True)
    transcript_status = models.CharField(max_length=16, blank=True)
    transcript_text = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-dialled_at', 'id']
        indexes = [models.Index(fields=['status', 'dialled_at'], name='event_call_status_idx')]
        constraints = [
            models.CheckConstraint(condition=Q(status__in=EventCallStatus.values), name='event_call_status_valid'),
            models.UniqueConstraint(fields=['cc_call_id'], condition=Q(cc_call_id__isnull=False), name='event_call_cc_call_unique'),
        ]


class ZoomCheckStatus(models.TextChoices):
    FETCHED = 'fetched', 'Participants fetched'
    NOT_FOUND = 'not_found', 'No Zoom meeting held'
    FAILED = 'failed', 'Zoom refused'


class ZoomAttendanceCheck(models.Model):
    """The last time the Communication Centre read this event's Zoom participant report (see zoom_attendance.py)."""
    event = models.OneToOneField(Event, on_delete=models.PROTECT, primary_key=True, related_name='zoom_check')
    meeting_id = models.CharField(max_length=20)
    meeting_uuid = models.CharField(max_length=64, blank=True)
    meeting_started_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=ZoomCheckStatus.choices)
    message = models.CharField(max_length=500, blank=True)
    participants = models.PositiveIntegerField(default=0)
    attempts = models.PositiveIntegerField(default=0)
    checked_at = models.DateTimeField(default=django_timezone.now)
    fetched_at = models.DateTimeField(null=True, blank=True)
    # The meeting's Zoom cloud recording share link and passcode, when Zoom has one (prefills the recording email).
    recording_url = models.URLField(max_length=2048, blank=True)
    recording_passcode = models.CharField(max_length=64, blank=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(status__in=ZoomCheckStatus.values), name='zoom_check_status_valid')]


class EmailAudience(models.TextChoices):
    ATTENDED = 'attended', 'Attended'
    ABSENT = 'absent', 'Absent'


class EmailTemplate(models.Model):
    """A follow-up email a director wrote for the people who attended an event, or for those who missed it
    (email_templates.py). Its subject and body hold fields such as {first_name}; the body uses light formatting."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120, unique=True)
    audience = models.CharField(max_length=10, choices=EmailAudience.choices)
    # Comma-separated words found in the names of the events it is for ("PMP, Project Management Professional").
    match_words = models.CharField(max_length=500, blank=True)
    subject = models.CharField(max_length=180)
    body = models.TextField()
    archived = models.BooleanField(default=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(default=django_timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['archived', 'name']
        constraints = [models.CheckConstraint(condition=Q(audience__in=EmailAudience.values), name='email_template_audience_valid')]


class RecordingEmail(models.Model):
    """One press of "Email the recording": the wording a director chose and who it went to (recording_email.py)."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name='recording_emails')
    subject = models.CharField(max_length=180)
    message = models.TextField()
    recording_url = models.URLField(max_length=2048)
    passcode = models.CharField(max_length=64, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(default=django_timezone.now)

    class Meta:
        ordering = ['-created_at', 'id']


class RecordingEmailStatus(models.TextChoices):
    QUEUED = 'queued', 'Waiting for the Communication Centre'
    SENT = 'sent', 'Sent'
    DRY_RUN = 'dry_run', 'Recorded only (email sending is in dry run)'
    FAILED = 'failed', 'Not sent'


class RecordingEmailRecipient(models.Model):
    """One booked person's copy. The Communication Centre sends it from its mailbox and reports back.

    ``is_test``: a test copy a director sent to an address they typed (recording_email.queue_test). It has its own
    batch, a booking only when it was written for one of the booked (the preview's person), and it does not count as that address having been sent the recording."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    batch = models.ForeignKey(RecordingEmail, on_delete=models.PROTECT, related_name='recipients')
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name='+')
    booking = models.ForeignKey(Registration, on_delete=models.PROTECT, null=True, blank=True, related_name='recording_emails')
    is_test = models.BooleanField(default=False)
    address = models.CharField(max_length=254)
    name = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=10, choices=RecordingEmailStatus.choices, default=RecordingEmailStatus.QUEUED)
    detail = models.CharField(max_length=500, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    # Templated copies (empty on copies sent with the batch's own wording): which group the person was emailed as,
    # the template, and the email exactly as it went out (the template may change later).
    audience = models.CharField(max_length=10, blank=True)
    template = models.ForeignKey(EmailTemplate, on_delete=models.PROTECT, null=True, blank=True, related_name='copies')
    subject = models.CharField(max_length=180, blank=True)
    message_text = models.TextField(blank=True)
    message_html = models.TextField(blank=True)

    class Meta:
        ordering = ['name', 'id']
        indexes = [models.Index(fields=['status'], name='recording_email_status_idx')]
        constraints = [
            models.CheckConstraint(condition=Q(status__in=RecordingEmailStatus.values), name='recording_email_status_valid'),
            # Each address gets an event's recording once; a failed or record-only copy, or a test, may be sent again.
            models.UniqueConstraint(fields=['event', 'address'], condition=Q(status__in=['queued', 'sent'], is_test=False),
                                    name='recording_email_once'),
            models.CheckConstraint(condition=Q(is_test=True) | Q(booking__isnull=False), name='recording_email_booked'),
        ]


class ZoomMatch(models.TextChoices):
    NONE = '', 'Not matched'
    EMAIL = 'email', 'Matched by email (same address, or same before the @)'
    NAME = 'name', 'Matched by name (same, reordered or shortened)'
    MANUAL = 'manual', 'Linked by a director'


class ZoomParticipant(models.Model):
    """One person in an event's Zoom participant report: every row Zoom gave for them (rejoins are separate rows)
    joined into one, and the booking they were matched to."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name='zoom_participants')
    # email:<address> when Zoom had one, else name:<normalised name>.
    identity_key = models.CharField(max_length=512)
    name = models.CharField(max_length=255, blank=True)
    email = models.CharField(max_length=255, blank=True)
    # False for the host and others in the Zoom account; null when Zoom did not say.
    guest = models.BooleanField(null=True)
    first_join_at = models.DateTimeField(null=True, blank=True)
    last_leave_at = models.DateTimeField(null=True, blank=True)
    # Time in the meeting (waiting room left out, overlapping devices counted once).
    seconds = models.PositiveIntegerField(default=0)
    # [{"join": iso, "leave": iso, "seconds": 120, "waiting_room": false}], as Zoom listed them.
    sessions = models.JSONField(default=list, blank=True)
    booking = models.ForeignKey(Registration, on_delete=models.PROTECT, null=True, blank=True, related_name='zoom_participants')
    match = models.CharField(max_length=8, choices=ZoomMatch.choices, default=ZoomMatch.NONE, blank=True)
    linked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['first_join_at', 'name', 'id']
        constraints = [
            models.UniqueConstraint(fields=['event', 'identity_key'], name='zoom_participant_identity_unique'),
            models.CheckConstraint(condition=Q(match__in=ZoomMatch.values), name='zoom_participant_match_valid'),
        ]


class ActivityLog(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    booking = models.ForeignKey(Registration, on_delete=models.PROTECT, null=True, related_name='activities')
    person = models.ForeignKey(Person, on_delete=models.PROTECT, null=True, related_name='activities')
    event = models.ForeignKey(Event, on_delete=models.PROTECT, null=True, related_name='activities')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, related_name='activities')
    action = models.CharField(max_length=80, db_index=True)
    detail = models.JSONField(default=dict)
    previous_value = models.JSONField(null=True, blank=True)
    next_value = models.JSONField(null=True, blank=True)
    note = models.TextField(blank=True)
    created_at = models.DateTimeField(default=django_timezone.now, db_index=True)

    class Meta:
        ordering = ['-created_at', '-id']


class SyncRun(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source = models.CharField(max_length=40, default='google_sheets')
    status = models.CharField(max_length=24, default='running')
    events_read = models.PositiveIntegerField(default=0)
    attendees_read = models.PositiveIntegerField(default=0)
    events_upserted = models.PositiveIntegerField(default=0)
    bookings_upserted = models.PositiveIntegerField(default=0)
    people_upserted = models.PositiveIntegerField(default=0)
    skipped_rows = models.PositiveIntegerField(default=0)
    error_message = models.TextField(blank=True)
    detail = models.JSONField(default=dict)
    triggered_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True)
    started_at = models.DateTimeField(default=django_timezone.now, db_index=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-started_at', '-id']


class AppSetting(models.Model):
    key = models.CharField(max_length=100, primary_key=True)
    value = models.JSONField(default=dict)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True)


class HeaderMapping(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tab_name = models.CharField(max_length=255)
    source_header = models.CharField(max_length=255)
    target_field = models.CharField(max_length=80)
    created_at = models.DateTimeField(default=django_timezone.now)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['tab_name', 'source_header'], name='unique_header_mapping')]
        ordering = ['tab_name', 'source_header']


class EventbriteEvent(models.Model):
    """One Eventbrite event, written by the n8n "Eventbrite Events" workflow.

    Replaces the Upcoming_Events_Raw sheet tab. n8n inserts or updates on
    master_event_key; the application only reads these rows. The table is
    created by backend/sql/001_eventbrite_intake.sql, not by Django.
    """
    id = models.BigAutoField(primary_key=True)
    # The event start in UTC as an ISO 8601 string, e.g. 2026-11-04T10:00:00Z.
    master_event_key = models.CharField(max_length=64, unique=True)
    eventbrite_event_id = models.CharField(max_length=64, null=True, blank=True)
    event_name = models.TextField(null=True, blank=True)
    description = models.TextField(null=True, blank=True)
    start_at = models.DateTimeField(null=True, blank=True)
    end_at = models.DateTimeField(null=True, blank=True)
    timezone = models.CharField(max_length=80, null=True, blank=True)
    status = models.CharField(max_length=40, null=True, blank=True)
    created_at = models.DateTimeField(db_default=Now())
    updated_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = 'eventbrite_events'
        ordering = ['start_at', 'id']


class EventbriteAttendee(models.Model):
    """One Eventbrite booking, written by the n8n "Eventbrite Events" workflow.

    Replaces the Upcoming_Attendees_Raw sheet tab. n8n inserts or updates on
    attendee_dedupe_key and stamps the reminder columns when it sends the
    reminder emails; the application only reads these rows. The table is
    created by backend/sql/001_eventbrite_intake.sql, not by Django.
    """
    id = models.BigAutoField(primary_key=True)
    attendee_dedupe_key = models.CharField(max_length=1024, unique=True)
    attendee_unique_key = models.CharField(max_length=1024, null=True, blank=True)
    master_event_key = models.CharField(max_length=64, db_index=True)
    eventbrite_event_id = models.CharField(max_length=64, null=True, blank=True)
    event_name = models.TextField(null=True, blank=True)
    # London calendar date and clock time of the event, as the reminders use them.
    event_date = models.DateField(null=True, blank=True, db_index=True)
    event_time = models.TimeField(null=True, blank=True)
    eventbrite_attendee_id = models.CharField(max_length=64, null=True, blank=True)
    attendee_name = models.TextField(null=True, blank=True)
    first_name = models.TextField(null=True, blank=True)
    attendee_email = models.TextField(null=True, blank=True)
    phone = models.CharField(max_length=80, null=True, blank=True)
    job_title = models.TextField(null=True, blank=True)
    booking_status = models.CharField(max_length=40, null=True, blank=True)
    zoom_link = models.TextField(null=True, blank=True)
    source_account = models.CharField(max_length=100, null=True, blank=True)
    # Replace the sheet's "Yes" flags: when each reminder email was sent.
    reminder_day_before_sent_at = models.DateTimeField(null=True, blank=True)
    reminder_two_hours_sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(db_default=Now())
    updated_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = 'eventbrite_attendees'
        ordering = ['event_date', 'event_time', 'id']
