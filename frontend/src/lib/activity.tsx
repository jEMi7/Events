import {
  CalendarClock,
  Check,
  Clock,
  FileText,
  MessageSquareHeart,
  Phone,
  RotateCcw,
  UserCheck,
  Users,
  Video,
} from "lucide-react";

import { ATTENDANCE_LABELS, INTENT_LABELS } from "@/lib/domain";
import type { ActivityRecord } from "@/lib/queries";

// How each saved activity reads in the attendee drawer and on the event's Activity log.

export const ACTION_LABELS: Record<string, string> = {
  intent_updated: "Attendance intent updated",
  status_reverted: "Status reverted",
  attendance_updated: "Actual attendance updated",
  note_added: "Note added",
  callback_scheduled: "Call back scheduled",
  callback_completed: "Call back completed",
  callback_rescheduled: "Call back rescheduled",
  callback_cancelled: "Call back cancelled",
  feedback_recorded: "Feedback call recorded",
  call_dialled: "Called through Zoom Phone",
  call_matched: "Zoom call recorded",
  attendance_from_zoom: "Attendance from the Zoom report",
  zoom_participant_linked: "Zoom joiner linked by a director",
  zoom_participant_unlinked: "Zoom joiner unlinked by a director",
  allocation_updated: "Event allocation changed",
};

export const CALL_RESULTS: Record<string, string> = {
  answered: "Answered",
  no_answer: "No answer",
  missed: "Missed",
  busy: "Busy",
  voicemail: "Voicemail",
  rejected: "Rejected",
  cut_off: "Cut off",
};

export function activityPresentation(item: ActivityRecord) {
  const intent = typeof item.detail?.["intent"] === "string" ? item.detail["intent"] : null;
  const attendance =
    typeof item.detail?.["attendance"] === "string" ? item.detail["attendance"] : null;
  if (item.action === "intent_updated")
    return {
      icon: <Check />,
      tone:
        intent === "declined" || intent === "cancelled"
          ? "danger"
          : intent === "confirmed"
            ? "success"
            : "lavender",
      status: intent
        ? (INTENT_LABELS[intent as keyof typeof INTENT_LABELS] ?? intent.replace(/_/g, " "))
        : "Recorded",
    } as const;
  if (item.action === "attendance_updated" || item.action === "attendance_from_zoom")
    return {
      icon: <UserCheck />,
      tone: attendance === "absent" ? "danger" : "success",
      status: attendance
        ? (ATTENDANCE_LABELS[attendance as keyof typeof ATTENDANCE_LABELS] ?? attendance)
        : "Recorded",
    } as const;
  if (item.action.startsWith("callback_"))
    return {
      icon: <CalendarClock />,
      tone: item.action === "callback_completed" ? "success" : "lavender",
      status:
        item.action === "callback_completed"
          ? "Completed"
          : item.action === "callback_rescheduled"
            ? "Rescheduled"
            : "Scheduled",
    } as const;
  if (item.action.startsWith("zoom_participant_"))
    return { icon: <Video />, tone: "neutral", status: "Zoom" } as const;
  if (item.action === "allocation_updated")
    return { icon: <Users />, tone: "neutral", status: "Allocation" } as const;
  if (item.action === "status_reverted")
    return { icon: <RotateCcw />, tone: "neutral", status: "Reverted" } as const;
  if (item.action === "note_added")
    return { icon: <FileText />, tone: "lavender", status: "Saved" } as const;
  if (item.action === "feedback_recorded")
    return { icon: <MessageSquareHeart />, tone: "lavender", status: "Feedback" } as const;
  if (item.action === "call_dialled")
    return { icon: <Phone />, tone: "neutral", status: "Dialled" } as const;
  if (item.action === "call_matched")
    return {
      icon: <Phone />,
      tone: item.detail?.["result"] === "answered" ? "success" : "neutral",
      status: CALL_RESULTS[String(item.detail?.["result"] ?? "")] ?? "Recorded",
    } as const;
  return { icon: <Clock />, tone: "neutral", status: "Recorded" } as const;
}
