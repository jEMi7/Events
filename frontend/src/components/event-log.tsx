import { useMemo, useState } from "react";
import { Clock, MailCheck } from "lucide-react";

import { EmptyState, ErrorState, LoadingRows } from "@/components/data-states";
import { FilterChips } from "@/components/filter-chips";
import { SoftBadge } from "@/components/status-badge";
import { ACTION_LABELS, activityPresentation } from "@/lib/activity";
import { formatDateTime } from "@/lib/domain";
import { useActivity, useEventReminders } from "@/lib/queries";
import type { BookingReminders, ReminderKind } from "@/lib/queries";

const HOUR = 3600 * 1000;
/** When n8n sends each reminder, before the start: the day before, and two hours before. */
const DUE_BEFORE: Record<ReminderKind["key"], number> = {
  day_before: 24 * HOUR,
  two_hours: 2 * HOUR,
};

function ReminderStatus({
  sentAt,
  kind,
  startAt,
}: {
  sentAt: string | null;
  kind: ReminderKind["key"];
  startAt: string | null;
}) {
  if (sentAt) return <SoftBadge tone="success">Sent {formatDateTime(sentAt)}</SoftBadge>;
  const start = startAt ? new Date(startAt).getTime() : NaN;
  if (!Number.isNaN(start) && Date.now() < start - DUE_BEFORE[kind])
    return <SoftBadge tone="neutral">Not due yet</SoftBadge>;
  return <SoftBadge tone="warning">Not sent</SoftBadge>;
}

type ReminderFilter = "all" | "missing";

/** The reminder emails n8n sent for this event: when each booking got its day-before and 2-hour reminder. */
export function EventReminders({
  eventId,
  startAt,
  onOpen,
}: {
  eventId: string;
  startAt: string | null;
  onOpen: (bookingId: string) => void;
}) {
  const reminders = useEventReminders(eventId);
  const [filter, setFilter] = useState<ReminderFilter>("all");

  if (reminders.isLoading) return <LoadingRows rows={6} />;
  if (reminders.error)
    return (
      <ErrorState
        message={(reminders.error as Error).message}
        onRetry={() => reminders.refetch()}
      />
    );
  const data = reminders.data!;
  const total = data.bookings.length;
  const missing = (row: BookingReminders) => !row.day_before_sent_at || !row.two_hours_sent_at;
  const rows = filter === "missing" ? data.bookings.filter(missing) : data.bookings;

  return (
    <div className="space-y-4">
      <p className="text-sm text-muted-foreground">
        The n8n workflow emails every booking a reminder the day before and two hours before the
        start. Only when each email was sent is kept, not the email itself.
      </p>
      <div className="grid gap-3 sm:grid-cols-2">
        {data.kinds.map((kind) => (
          <div key={kind.key} className="rounded-xl border border-border bg-card p-4">
            <p className="flex items-center gap-2 text-sm font-semibold text-foreground">
              <MailCheck className="size-4 text-primary" /> {kind.label}
            </p>
            <p className="mt-2 font-display text-2xl font-semibold text-foreground">
              {kind.sent} <span className="text-base text-muted-foreground">of {total} sent</span>
            </p>
          </div>
        ))}
      </div>
      <FilterChips
        label="Show"
        options={[
          { key: "all", label: "All bookings", count: total },
          {
            key: "missing",
            label: "Missing a reminder",
            count: data.bookings.filter(missing).length,
          },
        ]}
        value={filter}
        onChange={setFilter}
      />
      {rows.length === 0 ? (
        <EmptyState
          title={filter === "missing" ? "Everyone got both reminders" : "No bookings yet"}
          icon={<MailCheck className="size-5" />}
        />
      ) : (
        <div className="overflow-x-auto rounded-xl border border-border">
          <table className="w-full min-w-[820px] text-left text-sm">
            <thead className="bg-muted/50 text-xs uppercase tracking-[0.08em] text-muted-foreground">
              <tr>
                {["Attendee", "Email", "Booking", "Day-before reminder", "2-hour reminder"].map(
                  (label) => (
                    <th key={label} className="whitespace-nowrap px-3 py-2.5 font-semibold">
                      {label}
                    </th>
                  ),
                )}
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {rows.map((row) => (
                <tr key={row.booking_id} className="align-middle">
                  <td className="px-3 py-2.5">
                    <button
                      type="button"
                      onClick={() => onOpen(row.booking_id)}
                      className="focus-ring text-left font-medium text-foreground hover:text-primary"
                    >
                      {row.name || "Unnamed attendee"}
                    </button>
                  </td>
                  <td className="px-3 py-2.5 text-muted-foreground">{row.email || "—"}</td>
                  <td className="px-3 py-2.5 text-muted-foreground">{row.booking_status || "—"}</td>
                  <td className="px-3 py-2.5">
                    <ReminderStatus
                      sentAt={row.day_before_sent_at}
                      kind="day_before"
                      startAt={startAt}
                    />
                  </td>
                  <td className="px-3 py-2.5">
                    <ReminderStatus
                      sentAt={row.two_hours_sent_at}
                      kind="two_hours"
                      startAt={startAt}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

type ActivityFilter = "all" | "calls" | "status" | "notes" | "zoom";

const ACTIVITY_GROUPS: Record<Exclude<ActivityFilter, "all">, (action: string) => boolean> = {
  calls: (action) => action.startsWith("call_") || action === "feedback_recorded",
  status: (action) =>
    action === "intent_updated" || action === "attendance_updated" || action === "status_reverted",
  notes: (action) => action === "note_added" || action.startsWith("callback_"),
  zoom: (action) => action === "attendance_from_zoom" || action.startsWith("zoom_participant_"),
};

/** Everything saved about this event, newest first: calls, status changes, notes, call backs and Zoom marks. */
export function EventActivity({ eventId }: { eventId: string }) {
  const activity = useActivity({ eventId, limit: 500 });
  const [filter, setFilter] = useState<ActivityFilter>("all");
  const items = useMemo(() => activity.data ?? [], [activity.data]);
  const count = (group: Exclude<ActivityFilter, "all">) =>
    items.filter((item) => ACTIVITY_GROUPS[group](item.action)).length;
  const rows =
    filter === "all" ? items : items.filter((item) => ACTIVITY_GROUPS[filter](item.action));

  if (activity.isLoading) return <LoadingRows rows={8} />;
  if (activity.error)
    return (
      <ErrorState message={(activity.error as Error).message} onRetry={() => activity.refetch()} />
    );

  return (
    <div className="space-y-4">
      <FilterChips
        label="Activity type"
        options={[
          { key: "all", label: "All", count: items.length },
          { key: "calls", label: "Calls", count: count("calls") },
          { key: "status", label: "Status changes", count: count("status") },
          { key: "notes", label: "Notes & call backs", count: count("notes") },
          { key: "zoom", label: "Zoom attendance", count: count("zoom") },
        ]}
        value={filter}
        onChange={setFilter}
      />
      {rows.length === 0 ? (
        <EmptyState
          title="No activity yet"
          description="Calls, status changes, notes and Zoom attendance for this event appear here."
          icon={<Clock className="size-5" />}
        />
      ) : (
        <ol className="divide-y divide-border rounded-xl border border-border">
          {rows.map((item) => {
            const presentation = activityPresentation(item);
            const detail =
              typeof item.detail?.["intent"] === "string"
                ? String(item.detail["intent"]).replace(/_/g, " ")
                : typeof item.detail?.["attendance"] === "string"
                  ? String(item.detail["attendance"])
                  : null;
            return (
              <li key={item.id} className="flex items-start gap-3 px-4 py-3">
                <span className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-full bg-lav-100 text-primary [&_svg]:size-4">
                  {presentation.icon}
                </span>
                <div className="min-w-0 flex-1">
                  <p className="text-sm text-foreground">
                    <span className="font-medium">{item.person?.full_name ?? "Event"}</span>
                    {" · "}
                    {ACTION_LABELS[item.action] ?? item.action.replace(/_/g, " ")}
                    {detail ? ` — ${detail}` : ""}
                  </p>
                  {item.note ? (
                    <p className="mt-0.5 text-sm text-muted-foreground">{item.note}</p>
                  ) : null}
                  <p className="mt-0.5 text-xs text-muted-foreground">
                    {formatDateTime(item.created_at)} ·{" "}
                    {item.actor?.full_name ??
                      (item.action === "attendance_from_zoom" ? "Zoom report" : "System")}
                  </p>
                </div>
                <SoftBadge tone={presentation.tone}>{presentation.status}</SoftBadge>
              </li>
            );
          })}
        </ol>
      )}
    </div>
  );
}
