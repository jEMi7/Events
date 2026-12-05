import { useQuery } from "@tanstack/react-query";

import { api, fetchAll } from "./api";
import type { Page } from "./api";
import type { ActualAttendance, AttendanceIntent } from "./domain";

// The API already limits agents to their allocated events with an open
// calling window, so every list below is automatically "what I may see".

export type EventRecord = {
  id: string;
  master_event_key: string;
  source_event_id: string | null;
  event_name: string;
  description: string | null;
  start_at: string | null;
  end_at: string | null;
  timezone: string | null;
  status: string | null;
  meeting_url: string | null;
  raw_payload: Record<string, unknown> | null;
  data_origin: string;
  last_synced_at: string | null;
  allocate_all_agents: boolean;
};

export type OperationalStatus = {
  attendance_intent: AttendanceIntent;
  actual_attendance: ActualAttendance;
  /** Who set actual_attendance last: "" nobody, "manual" a person, "zoom" the Zoom report (never over a person's mark). */
  attendance_source: "" | "manual" | "zoom";
  last_contacted_at: string | null;
  last_contacted_by: string | null;
  callback_at: string | null;
  assigned_to: string | null;
  version: number;
};

export type FeedbackOutcome = "answered" | "no_answer" | "declined";

export type FeedbackRecord = {
  outcome: FeedbackOutcome;
  rating: number | null;
  comment: string;
  called_at: string;
};

export type EventSummary = {
  id: string;
  event_name: string;
  start_at: string | null;
  end_at: string | null;
  timezone: string | null;
  status: string | null;
};

export type ZoomSession = {
  join: string;
  leave: string | null;
  seconds: number | null;
  waiting_room: boolean;
};

/** Time in the event's Zoom meeting, across every joiner matched to the booking. */
export type BookingZoom = {
  /** Rounded up, as Zoom's own participant report shows them. */
  minutes: number;
  seconds: number;
  /** In the meeting for less than the report's short_minutes: still attended, shown with a warning. */
  short: boolean;
  first_join_at: string | null;
  last_leave_at: string | null;
  joined_as: { name: string; email: string; match: ZoomMatch }[];
  sessions: ZoomSession[];
};

export type ZoomMatch = "" | "email" | "name" | "manual";

export type BookingRecord = {
  id: string;
  booking_key: string;
  event_id: string;
  person_id: string;
  booking_status: string | null;
  source_account: string | null;
  source_attendee_id: string | null;
  meeting_url: string | null;
  raw_payload: Record<string, unknown> | null;
  data_origin: string;
  person: {
    id: string;
    full_name: string | null;
    email: string | null;
    phone: string | null;
    job_title: string | null;
  };
  status: OperationalStatus;
  feedback: FeedbackRecord | null;
  zoom: BookingZoom | null;
};

const DEFAULT_STATUS: OperationalStatus = {
  attendance_intent: "not_contacted",
  actual_attendance: "unknown",
  attendance_source: "",
  last_contacted_at: null,
  last_contacted_by: null,
  callback_at: null,
  assigned_to: null,
  version: 0,
};

type ApiPerson = { id: string; full_name: string; email: string; phone: string; job_title: string };
type ApiBooking = Omit<BookingRecord, "person" | "status" | "person_id"> & {
  event_summary: EventSummary;
  person: ApiPerson;
  status: Partial<OperationalStatus> | null;
};

const blank = (value: string | null | undefined) => (value ? value : null);

function shapeBooking(row: ApiBooking): BookingRecord {
  return {
    id: row.id,
    booking_key: row.booking_key,
    event_id: row.event_id,
    person_id: row.person.id,
    booking_status: blank(row.booking_status),
    source_account: blank(row.source_account),
    source_attendee_id: blank(row.source_attendee_id),
    meeting_url: blank(row.meeting_url),
    raw_payload: row.raw_payload,
    data_origin: row.data_origin,
    person: {
      id: row.person.id,
      full_name: blank(row.person.full_name),
      email: blank(row.person.email),
      phone: blank(row.person.phone),
      job_title: blank(row.person.job_title),
    },
    status: { ...DEFAULT_STATUS, ...(row.status ?? {}) },
    feedback: row.feedback,
    zoom: row.zoom ?? null,
  };
}

export type ZoomParticipantRecord = {
  id: string;
  name: string;
  email: string;
  /** False for the host and others in the Zoom account. */
  guest: boolean | null;
  first_join_at: string | null;
  last_leave_at: string | null;
  minutes: number;
  short: boolean;
  sessions: ZoomSession[];
  booking_id: string | null;
  booking_name: string | null;
  match: ZoomMatch;
};

export type ZoomReport = {
  meeting_id: string;
  /** Anyone who joined attended; a stay shorter than this many minutes is flagged. */
  short_minutes: number;
  check: {
    status: "fetched" | "not_found" | "failed";
    message: string;
    participants: number;
    checked_at: string;
    fetched_at: string | null;
    meeting_started_at: string | null;
  } | null;
  participants: ZoomParticipantRecord[];
};

/** Who joined the event's Zoom meeting (read by the Communication Centre 10 minutes after the event ends). */
export function useEventZoom(eventId: string) {
  return useQuery({
    queryKey: ["event-zoom", eventId],
    enabled: Boolean(eventId),
    queryFn: () => api<ZoomReport>(`events/${eventId}/zoom/`),
  });
}

export type RecordingEmailStatus = "queued" | "sent" | "dry_run" | "failed";

export type EmailAudience = "attended" | "absent";
/** The group a booked person is emailed as; "unknown" (no attendance yet) must be moved to a group first. */
export type EmailGroup = EmailAudience | "unknown";

export type RecordingEmailPerson = {
  booking_id: string;
  name: string;
  email: string;
  booking_status: string;
  /** Cancelled in Eventbrite: listed, but not ticked to start with. */
  cancelled: boolean;
  /** From the attendance mark: attended for 10+ minutes in Zoom (or marked by a person), absent, or not known. */
  group: EmailGroup;
  group_reason: string;
  minutes: number | null;
  /** This address's latest recording email for the event, if any. */
  status: RecordingEmailStatus | null;
  detail: string;
  sent_as: EmailAudience | "";
  sent_at: string | null;
  /** Has a valid email and has not been sent (or queued) the recording already. */
  can_send: boolean;
  reason: string;
};

export type EmailTemplateOption = {
  id: string;
  name: string;
  audience: EmailAudience;
  ready: boolean;
};

export type RecordingEmailDraft = {
  /** The Zoom cloud recording, when the Communication Centre found one. */
  recording_url: string;
  passcode: string;
  short_minutes: number;
  templates: EmailTemplateOption[];
  /** The template to start with for each group: the last one sent for this event, or one matching its name. */
  suggested: Partial<Record<EmailAudience, string>>;
  people: RecordingEmailPerson[];
  batches: {
    id: string;
    created_at: string;
    created_by: string;
    subject: string;
    recording_url: string;
    counts: Record<RecordingEmailStatus, number>;
  }[];
  /** The latest test copies (Send a test), newest first; they count for nobody booked. */
  tests: {
    id: string;
    address: string;
    subject: string;
    status: RecordingEmailStatus;
    detail: string;
    sent_at: string | null;
    created_at: string;
  }[];
};

export type EmailTemplate = {
  id: string;
  name: string;
  audience: EmailAudience;
  match_words: string;
  subject: string;
  body: string;
  archived: boolean;
  /** Why it cannot be sent yet (empty when it can). */
  problems: string[];
  uses: number;
  updated_at: string | null;
  updated_by: string;
};

/** Director only: every follow-up email template. */
export function useEmailTemplates() {
  return useQuery({
    queryKey: ["email-templates"],
    queryFn: () => api<{ templates: EmailTemplate[]; fields: string[] }>("email-templates/"),
  });
}

export type EmailPreview = {
  subject: string;
  text: string;
  /** The body fragment (only safe, escaped tags), shown inside the college layout. */
  html: string;
  problems: string[];
  first_name: string;
};

export type EmailPreviewInput = {
  subject: string;
  body: string;
  event_id?: string;
  booking_id?: string;
  recording_url?: string;
  passcode?: string;
};

/** The email as one person gets it (a sample person and event when none is given). Rendered by the server. */
export function useEmailPreview(input: EmailPreviewInput | null) {
  return useQuery({
    queryKey: ["email-preview", input],
    enabled: input !== null,
    queryFn: () => api<EmailPreview>("email-templates/preview/", { method: "POST", body: input }),
    placeholderData: (previous) => previous,
    staleTime: 60 * 1000,
  });
}

/** Director only: the booked people in their groups, the templates and the recording for "Email the recording". */
export function useRecordingEmail(eventId: string, enabled = true) {
  return useQuery({
    queryKey: ["recording-email", eventId],
    enabled: Boolean(eventId) && enabled,
    queryFn: () => api<RecordingEmailDraft>(`events/${eventId}/recording-email/`),
    // Results arrive with the Communication Centre's next cycle (about five minutes).
    refetchInterval: 60 * 1000,
  });
}

/** The attendance list, read fresh on every export so joiners linked since the last export are included. */
export async function fetchAttendanceList(eventId: string) {
  return (
    await api<{ rows: { name: string; email: string; organization: string }[] }>(
      `events/${eventId}/attendance-export/`,
    )
  ).rows;
}

export type ReminderKind = { key: "day_before" | "two_hours"; label: string; sent: number };

export type BookingReminders = {
  booking_id: string;
  name: string;
  email: string;
  booking_status: string;
  /** False when n8n has no row for this booking. */
  found: boolean;
  day_before_sent_at: string | null;
  two_hours_sent_at: string | null;
};

/** When n8n sent each booking's day-before and 2-hour reminder emails. */
export function useEventReminders(eventId: string) {
  return useQuery({
    queryKey: ["event-reminders", eventId],
    enabled: Boolean(eventId),
    queryFn: () =>
      api<{ kinds: ReminderKind[]; bookings: BookingReminders[] }>(`events/${eventId}/reminders/`),
  });
}

export function useEvents() {
  return useQuery({
    queryKey: ["events"],
    queryFn: () => fetchAll<EventRecord>("events/", { ordering: "start_at" }),
  });
}

export function useEvent(eventId: string) {
  return useQuery({
    queryKey: ["event", eventId],
    enabled: Boolean(eventId),
    queryFn: () => api<EventRecord>(`events/${eventId}/`),
  });
}

/** All bookings with their operational state — the core working set. */
export function useBookings(eventId?: string) {
  return useQuery({
    queryKey: ["bookings", eventId ?? "all"],
    queryFn: async (): Promise<BookingRecord[]> =>
      (await fetchAll<ApiBooking>("registrations/", { event_id: eventId })).map(shapeBooking),
  });
}

/** Contact attempts (intent changes) per booking for one event, for exports. */
export async function fetchContactAttempts(eventId: string): Promise<Record<string, number>> {
  const rows = await fetchAll<{ booking: string | null }>("activities/", {
    event_id: eventId,
    action: "intent_updated",
  });
  const counts: Record<string, number> = {};
  for (const row of rows) {
    if (row.booking) counts[row.booking] = (counts[row.booking] ?? 0) + 1;
  }
  return counts;
}

export function usePersonBookings(personId: string) {
  return useQuery({
    queryKey: ["person-bookings", personId],
    enabled: Boolean(personId),
    queryFn: async () =>
      (await fetchAll<ApiBooking>("registrations/", { person_id: personId })).map((row) => ({
        ...shapeBooking(row),
        event: row.event_summary,
      })),
  });
}

export type PersonRecord = {
  id: string;
  full_name: string | null;
  email: string | null;
  phone: string | null;
  job_title: string | null;
  identity_key: string;
  created_at: string;
};

function shapePerson(row: PersonRecord): PersonRecord {
  return {
    ...row,
    full_name: blank(row.full_name),
    email: blank(row.email),
    phone: blank(row.phone),
    job_title: blank(row.job_title),
  };
}

export function usePeople(search: string) {
  return useQuery({
    queryKey: ["people", search],
    queryFn: async (): Promise<PersonRecord[]> => {
      const page = await api<Page<PersonRecord>>("people/", {
        query: { search: search.trim(), ordering: "full_name", page_size: 300 },
      });
      return page.results.map(shapePerson);
    },
  });
}

/** Every person the user may see, ignoring search — used for the People export. */
export async function fetchPeopleForExport(): Promise<PersonRecord[]> {
  return (await fetchAll<PersonRecord>("people/", { ordering: "full_name" })).map(shapePerson);
}

export type ActivityRecord = {
  id: string;
  action: string;
  note: string | null;
  detail: Record<string, unknown> | null;
  created_at: string;
  actor_id: string | null;
  booking_id: string | null;
  event_id: string | null;
  person_id: string | null;
  actor: { full_name: string | null } | null;
  person: { full_name: string | null } | null;
  event: { event_name: string | null } | null;
};

type ApiActivity = {
  id: string;
  action: string;
  note: string;
  detail: Record<string, unknown> | null;
  created_at: string;
  actor: string | null;
  booking: string | null;
  event: string | null;
  person: string | null;
  actor_name: string | null;
  person_name: string | null;
  event_name: string | null;
};

export function useActivity(
  options: {
    bookingId?: string | undefined;
    personId?: string | undefined;
    eventId?: string | undefined;
    limit?: number;
  } = {},
) {
  const { bookingId, personId, eventId, limit = 25 } = options;
  return useQuery({
    queryKey: ["activity", bookingId ?? null, personId ?? null, eventId ?? null, limit],
    queryFn: async (): Promise<ActivityRecord[]> => {
      const page = await api<Page<ApiActivity>>("activities/", {
        query: { booking_id: bookingId, person_id: personId, event_id: eventId, page_size: limit },
      });
      return page.results.map((row) => ({
        id: row.id,
        action: row.action,
        note: blank(row.note),
        detail: row.detail,
        created_at: row.created_at,
        actor_id: row.actor,
        booking_id: row.booking,
        event_id: row.event,
        person_id: row.person,
        actor: row.actor_name ? { full_name: row.actor_name } : null,
        person: row.person_name ? { full_name: row.person_name } : null,
        event: row.event_name ? { event_name: row.event_name } : null,
      }));
    },
  });
}

export type NoteRecord = {
  id: string;
  body: string;
  created_at: string;
  created_by: string | null;
  author: { full_name: string | null } | null;
};

export function useNotes(bookingId?: string, personId?: string) {
  return useQuery({
    queryKey: ["notes", bookingId ?? null, personId ?? null],
    enabled: Boolean(bookingId || personId),
    queryFn: async (): Promise<NoteRecord[]> => {
      const page = await api<Page<NoteRecord & { author_name: string | null }>>("notes/", {
        query: bookingId
          ? { booking_id: bookingId, page_size: 100 }
          : { person_id: personId, page_size: 100 },
      });
      return page.results.map((row) => ({
        id: row.id,
        body: row.body,
        created_at: row.created_at,
        created_by: row.created_by,
        author: row.author_name ? { full_name: row.author_name } : null,
      }));
    },
  });
}

export type CallbackRecord = {
  id: string;
  booking_id: string;
  due_at: string;
  status: "open" | "completed" | "cancelled";
  note: string | null;
  owner_id: string | null;
  completed_at: string | null;
  created_at: string;
  owner: { full_name: string | null } | null;
  booking: {
    id: string;
    event_id: string;
    person_id: string;
    person: { full_name: string | null; email: string | null; phone: string | null } | null;
    event: { id: string; event_name: string; start_at: string | null } | null;
  } | null;
};

type ApiCallback = {
  id: string;
  booking: string;
  due_at: string;
  status: CallbackRecord["status"];
  note: string;
  owner: string | null;
  completed_at: string | null;
  created_at: string;
  owner_name: string | null;
  booking_detail: NonNullable<CallbackRecord["booking"]>;
};

function shapeCallback(row: ApiCallback): CallbackRecord {
  return {
    id: row.id,
    booking_id: row.booking,
    due_at: row.due_at,
    status: row.status,
    note: blank(row.note),
    owner_id: row.owner,
    completed_at: row.completed_at,
    created_at: row.created_at,
    owner: row.owner_name ? { full_name: row.owner_name } : null,
    booking: row.booking_detail,
  };
}

export function useCallbacks() {
  return useQuery({
    queryKey: ["callbacks"],
    // Call backs reverted by Undo stay in the audit trail; the API leaves
    // cancelled ones out of this list so they never look actionable.
    queryFn: async () => (await fetchAll<ApiCallback>("follow-ups/")).map(shapeCallback),
  });
}

export function useBookingCallbacks(bookingId?: string) {
  return useQuery({
    queryKey: ["booking-callbacks", bookingId],
    enabled: Boolean(bookingId),
    queryFn: async () =>
      (await fetchAll<ApiCallback>("follow-ups/", { booking_id: bookingId })).map(shapeCallback),
  });
}

export type EventCallRecording = {
  id: number;
  duration_seconds: number | null;
  transcript_status: string;
  /** The Communication Centre's player (it plays only to a director or the agent on the call). */
  audio_url: string;
};

/** A press of Call and, once the Communication Centre has matched it, the Zoom call it became. */
export type EventCallRecord = {
  id: string;
  booking: string;
  agent: string;
  agent_name: string | null;
  number: string;
  dialled_at: string;
  status: "pending" | "matched" | "unmatched";
  result: string;
  started_at: string | null;
  duration_seconds: number | null;
  recordings: EventCallRecording[];
  transcript_status: string;
  transcript_text: string;
};

export function useBookingCalls(bookingId?: string) {
  return useQuery({
    queryKey: ["calls", bookingId],
    enabled: Boolean(bookingId),
    queryFn: () => fetchAll<EventCallRecord>("calls/", { booking_id: bookingId }),
    // Zoom results arrive with the Communication Centre's next cycle (about five minutes).
    refetchInterval: 60 * 1000,
  });
}

export type StaffMember = {
  id: string;
  cc_user_id: number | null;
  full_name: string;
  email: string;
  role: "director" | "agent";
  status: string;
};

export function useStaffDirectory() {
  return useQuery({
    queryKey: ["staff-directory"],
    staleTime: 5 * 60 * 1000,
    queryFn: () => fetchAll<StaffMember>("users/", { status: "active" }),
  });
}

export function useAgents() {
  return useQuery({
    queryKey: ["agents"],
    queryFn: () => fetchAll<StaffMember>("users/", { role: "agent" }),
  });
}

export type CallTask = {
  event_id: string;
  event_name: string;
  start_at: string;
  end_at: string | null;
  meeting_url: string;
  phase: "confirmation" | "feedback";
  required: boolean;
  calls_open_at: string;
  feedback_open: boolean;
  feedback_closes_at: string;
  allocation: { all_agents: boolean; agents: number };
  booked: number;
  to_call: number;
  confirmed: number;
  declined: number;
  attended: number;
  absent: number;
  feedback_recorded: number;
};

/** Calls, outcomes and feedback (backend api_events/stats.py). Outcomes count the bookings whose latest outcome the
 * person recorded; answered calls are as Zoom reported them. */
export type StatsFigures = {
  dialled: number;
  answered: number;
  talk_seconds: number;
  answer_rate: number;
  contacted: number;
  confirmed: number;
  declined: number;
  confirmed_rate: number;
  feedback: number;
  average_rating: number | null;
};

export type PersonStats = StatsFigures & { id: string; name: string; role: string };

export type FeedbackComment = {
  id: string;
  event_id: string;
  event_name: string;
  person_name: string;
  rating: number | null;
  comment: string;
  called_at: string;
  called_by: string;
};

export type FeedbackReport = {
  answered: number;
  no_answer: number;
  declined: number;
  average_rating: number | null;
  ratings: { rating: number; count: number }[];
  comments: FeedbackComment[];
};

export type StatsResponse = {
  calls: StatsFigures;
  by_person: PersonStats[];
  feedback: FeedbackReport;
};

/** Directors only: the figures for the events in a date range (and optionally one event). */
export function useStats(range: string, eventId = "all") {
  const params = new URLSearchParams({ range });
  if (eventId !== "all") params.set("event_id", eventId);
  return useQuery({
    queryKey: ["stats", range, eventId],
    queryFn: () => api<StatsResponse>(`stats/?${params}`),
    refetchInterval: 60 * 1000,
  });
}

export type MyNumbers = { today: StatsFigures; this_week: StatsFigures; last_week: StatsFigures };

export function useMyCalls() {
  return useQuery({
    queryKey: ["my-calls"],
    queryFn: () => api<{ tasks: CallTask[]; numbers: MyNumbers }>("my/calls/"),
    refetchInterval: 60 * 1000,
  });
}

export type SyncRunRecord = {
  id: string;
  started_at: string;
  finished_at: string | null;
  status: string;
  source: string;
  events_read: number;
  events_upserted: number;
  attendees_read: number;
  bookings_upserted: number;
  people_upserted: number;
  skipped_rows: number;
  error_message: string | null;
  detail: Record<string, unknown> | null;
};

export function useSyncRuns() {
  return useQuery({
    queryKey: ["sync-runs"],
    queryFn: async () =>
      (await api<Page<SyncRunRecord>>("sync-runs/", { query: { page_size: 20 } })).results,
  });
}
