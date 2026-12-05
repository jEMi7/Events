import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { api, ApiError } from "./api";
import { ATTENDANCE_LABELS, INTENT_LABELS } from "./domain";
import type { ActualAttendance, AttendanceIntent } from "./domain";
import type { EmailAudience, EmailTemplate, FeedbackOutcome, OperationalStatus } from "./queries";

// Every change is one API call: the server records who did it, keeps the undo
// history and the activity log, and refuses records outside the user's list.

type BookingRef = { bookingId: string; eventId: string; personId: string };

/** The bulk endpoints accept at most 200 bookings per request. */
const BULK_LIMIT = 200;

function useInvalidate() {
  const queryClient = useQueryClient();
  return () => {
    [
      "bookings",
      "activity",
      "callbacks",
      "booking-callbacks",
      "notes",
      "person-bookings",
      "my-calls",
      "calls",
      "stats",
      "event-zoom",
    ].forEach((key) => queryClient.invalidateQueries({ queryKey: [key] }));
  };
}

function useOnError() {
  const invalidate = useInvalidate();
  return (error: Error) => {
    // A conflict means the list is stale; refresh it so the next try works.
    if (error instanceof ApiError && error.status === 409) invalidate();
    toast.error(error.message);
  };
}

type DialResult = {
  call_id: string;
  zoom_url: string;
  tel_url: string;
  number: string;
  caller_id: string;
};

/** Call through Zoom Phone from the agent's own line, as in the Communication Centre: the press is recorded, then
 * the Zoom desktop app dials. The Communication Centre later matches the press to the Zoom call. */
export function useDial() {
  const invalidate = useInvalidate();
  const onError = useOnError();
  return useMutation({
    mutationFn: (bookingId: string) =>
      api<DialResult>(`registrations/${bookingId}/dial/`, { method: "POST", body: {} }),
    onSuccess: (result) => {
      invalidate();
      window.location.href = result.zoom_url;
      toast.success(`Calling ${result.number} in Zoom Phone`, {
        description: result.caller_id
          ? `From your line ${result.caller_id}`
          : "From your default Zoom line",
      });
    },
    onError,
  });
}

export function useSetIntent() {
  const invalidate = useInvalidate();
  const onError = useOnError();
  return useMutation({
    mutationFn: async ({
      ref,
      intent,
      note,
    }: {
      ref: BookingRef;
      intent: AttendanceIntent;
      note?: string;
    }) => {
      await api(`registrations/${ref.bookingId}/intent/`, {
        method: "POST",
        body: { intent, note: note?.trim() ?? "" },
      });
      return intent;
    },
    onSuccess: (intent) => {
      invalidate();
      toast.success(`Attendance intent set to ${INTENT_LABELS[intent]}`);
    },
    onError,
  });
}

export function useUndoIntent() {
  const invalidate = useInvalidate();
  const onError = useOnError();
  return useMutation({
    mutationFn: ({ ref }: { ref: BookingRef }) =>
      api<OperationalStatus>(`registrations/${ref.bookingId}/undo/`, { method: "POST", body: {} }),
    onSuccess: (state) => {
      invalidate();
      toast.success(`Status reverted to ${INTENT_LABELS[state.attendance_intent]}`);
    },
    onError,
  });
}

export function useSetAttendance() {
  const invalidate = useInvalidate();
  const onError = useOnError();
  return useMutation({
    mutationFn: async ({ ref, attendance }: { ref: BookingRef; attendance: ActualAttendance }) => {
      await api(`registrations/${ref.bookingId}/attendance/`, {
        method: "POST",
        body: { attendance },
      });
      return attendance;
    },
    onSuccess: (attendance) => {
      invalidate();
      toast.success(`Marked as ${ATTENDANCE_LABELS[attendance].toLowerCase()}`);
    },
    onError,
  });
}

/** Director only: queue the recording email; the Communication Centre sends it from its mailbox. */
export function useSendRecordingEmail() {
  const queryClient = useQueryClient();
  const onError = useOnError();
  return useMutation({
    mutationFn: ({
      eventId,
      ...body
    }: {
      eventId: string;
      recording_url: string;
      passcode: string;
      templates: Partial<Record<EmailAudience, string>>;
      recipients: { booking_id: string; audience: EmailAudience }[];
    }) => api<{ queued: number }>(`events/${eventId}/recording-email/`, { method: "POST", body }),
    onSuccess: (result, { eventId }) => {
      void queryClient.invalidateQueries({ queryKey: ["recording-email", eventId] });
      void queryClient.invalidateQueries({ queryKey: ["activity"] });
      toast.success(`${result.queued} recording email${result.queued === 1 ? "" : "s"} queued`, {
        description:
          "The Communication Centre sends them from its mailbox within about five minutes.",
      });
    },
    onError,
  });
}

/** Director only: queue one test copy of a template to an address typed; sent like the others. */
export function useSendTestRecordingEmail() {
  const queryClient = useQueryClient();
  const onError = useOnError();
  return useMutation({
    mutationFn: ({
      eventId,
      ...body
    }: {
      eventId: string;
      address: string;
      template: string;
      recording_url: string;
      passcode: string;
      booking_id?: string;
    }) => api<{ test_id: string }>(`events/${eventId}/recording-email/test/`, { method: "POST", body }),
    onSuccess: (_result, { eventId, address }) => {
      void queryClient.invalidateQueries({ queryKey: ["recording-email", eventId] });
      toast.success(`Test email queued to ${address}`, {
        description: "The Communication Centre sends it within about five minutes.",
      });
    },
    onError,
  });
}

/** Director only: link a Zoom joiner to a booking of the same event (or unlink with null); attendance is marked again. */
export function useLinkZoomParticipant() {
  const invalidate = useInvalidate();
  const onError = useOnError();
  return useMutation({
    mutationFn: ({
      eventId,
      participantId,
      bookingId,
    }: {
      eventId: string;
      participantId: string;
      bookingId: string | null;
    }) =>
      api(`events/${eventId}/zoom-link/`, {
        method: "POST",
        body: { participant_id: participantId, booking_id: bookingId },
      }),
    onSuccess: (_, { bookingId }) => {
      invalidate();
      toast.success(bookingId ? "Zoom joiner linked" : "Zoom joiner unlinked");
    },
    onError,
  });
}

export function useAddNote() {
  const invalidate = useInvalidate();
  const onError = useOnError();
  return useMutation({
    mutationFn: async ({ ref, body }: { ref: BookingRef; body: string }) => {
      const text = body.trim();
      if (!text) throw new Error("Please write a note before saving.");
      await api("notes/", { method: "POST", body: { booking: ref.bookingId, body: text } });
    },
    onSuccess: () => {
      invalidate();
      toast.success("Note saved");
    },
    onError,
  });
}

export function useScheduleCallback() {
  const invalidate = useInvalidate();
  const onError = useOnError();
  return useMutation({
    mutationFn: async ({
      ref,
      dueAt,
      ownerId,
      note,
    }: {
      ref: BookingRef;
      dueAt: string;
      ownerId: string | null;
      note?: string;
    }) => {
      if (!dueAt) throw new Error("Choose a date and time for the call back.");
      await api("follow-ups/", {
        method: "POST",
        body: {
          booking: ref.bookingId,
          due_at: new Date(dueAt).toISOString(),
          note: note?.trim() ?? "",
          ...(ownerId ? { owner: ownerId } : {}),
        },
      });
    },
    onSuccess: () => {
      invalidate();
      toast.success("Call back scheduled");
    },
    onError,
  });
}

export function useCompleteCallback() {
  const invalidate = useInvalidate();
  const onError = useOnError();
  return useMutation({
    mutationFn: async ({
      id,
      note,
      intent,
    }: {
      id: string;
      ref: BookingRef;
      note?: string;
      intent?: AttendanceIntent;
    }) => {
      await api(`follow-ups/${id}/complete/`, {
        method: "POST",
        body: { ...(intent ? { intent } : {}), ...(note?.trim() ? { note: note.trim() } : {}) },
      });
    },
    onSuccess: () => {
      invalidate();
      toast.success("Call back completed");
    },
    onError,
  });
}

export function useRescheduleCallback() {
  const invalidate = useInvalidate();
  const onError = useOnError();
  return useMutation({
    mutationFn: async ({ id, dueAt }: { id: string; ref: BookingRef; dueAt: string }) => {
      if (!dueAt) throw new Error("Choose a new date and time.");
      await api(`follow-ups/${id}/reschedule/`, {
        method: "POST",
        body: { due_at: new Date(dueAt).toISOString() },
      });
    },
    onSuccess: () => {
      invalidate();
      toast.success("Call back rescheduled");
    },
    onError,
  });
}

async function inChunks(path: string, refs: BookingRef[], body: Record<string, unknown>) {
  if (!refs.length) throw new Error("Select at least one person.");
  for (let start = 0; start < refs.length; start += BULK_LIMIT) {
    const booking_ids = refs.slice(start, start + BULK_LIMIT).map((ref) => ref.bookingId);
    await api(path, { method: "POST", body: { ...body, booking_ids } });
  }
  return refs.length;
}

export function useBulkIntent() {
  const invalidate = useInvalidate();
  const onError = useOnError();
  return useMutation({
    mutationFn: ({ refs, intent }: { refs: BookingRef[]; intent: AttendanceIntent }) =>
      inChunks("registrations/bulk-intent/", refs, { intent }),
    onSuccess: (count) => {
      invalidate();
      toast.success(`Updated ${count} ${count === 1 ? "person" : "people"}`);
    },
    onError,
  });
}

export function useBulkAttendance() {
  const invalidate = useInvalidate();
  const onError = useOnError();
  return useMutation({
    mutationFn: ({ refs, attendance }: { refs: BookingRef[]; attendance: ActualAttendance }) =>
      inChunks("registrations/bulk-attendance/", refs, { attendance }),
    onSuccess: (count) => {
      invalidate();
      toast.success(`Attendance recorded for ${count} ${count === 1 ? "person" : "people"}`);
    },
    onError,
  });
}

export function useRecordFeedback() {
  const invalidate = useInvalidate();
  const onError = useOnError();
  return useMutation({
    mutationFn: ({
      ref,
      outcome,
      rating,
      comment,
    }: {
      ref: BookingRef;
      outcome: FeedbackOutcome;
      rating: number | null;
      comment: string;
    }) =>
      api(`registrations/${ref.bookingId}/feedback/`, {
        method: "POST",
        body: { outcome, rating: outcome === "answered" ? rating : null, comment },
      }),
    onSuccess: () => {
      invalidate();
      toast.success("Feedback saved");
    },
    onError,
  });
}

export type EmailTemplateInput = {
  name: string;
  audience: EmailAudience;
  match_words: string;
  subject: string;
  body: string;
};

/** Director only: create a template (no id) or change one; {archived} alone archives or restores it. */
export function useSaveEmailTemplate() {
  const queryClient = useQueryClient();
  const onError = useOnError();
  return useMutation({
    mutationFn: ({
      id,
      ...body
    }: Partial<EmailTemplateInput> & { id?: string; archived?: boolean }) =>
      id
        ? api<EmailTemplate>(`email-templates/${id}/`, { method: "PATCH", body })
        : api<EmailTemplate>("email-templates/", { method: "POST", body }),
    onSuccess: (template, input) => {
      void queryClient.invalidateQueries({ queryKey: ["email-templates"] });
      void queryClient.invalidateQueries({ queryKey: ["recording-email"] });
      const keys = Object.keys(input).filter((key) => key !== "id");
      if (keys.length === 1 && keys[0] === "archived")
        toast.success(template.archived ? "Template archived" : "Template restored");
      else toast.success(input.id ? "Template saved" : "Template created");
    },
    onError,
  });
}
