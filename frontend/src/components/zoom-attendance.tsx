import { useMemo, useState } from "react";
import { Video } from "lucide-react";

import { EmptyState, ErrorState, LoadingRows } from "@/components/data-states";
import { SoftBadge } from "@/components/status-badge";
import { Button } from "@/components/ui/button";
import { formatDateTime, formatTime } from "@/lib/domain";
import { useLinkZoomParticipant } from "@/lib/mutations";
import { useEventZoom } from "@/lib/queries";
import type { BookingRecord, ZoomMatch, ZoomParticipantRecord, ZoomReport } from "@/lib/queries";

const MATCH_LABELS: Record<ZoomMatch, string> = {
  email: "Matched by email",
  name: "Matched by name",
  manual: "Linked by a director",
  "": "Not matched",
};

function checkLine(report: ZoomReport) {
  const check = report.check;
  if (!report.meeting_id) return "This event has no Zoom link, so there is no Zoom report.";
  if (!check)
    return "The Zoom report is read 10 minutes after the event ends, then once more the next day.";
  if (check.status === "fetched")
    return `Read from Zoom ${formatDateTime(check.fetched_at)}: ${check.participants} people joined. Anyone matched to a booking is marked attended, even briefly; under ${report.short_minutes} minutes is shown with a warning. Bookings nobody joined for are marked absent. A mark set by staff is never changed.`;
  if (check.status === "not_found")
    return `${check.message || "Zoom has no report for this meeting yet."} Asked again every 5 minutes for three days.`;
  return `${check.message || "Zoom refused to give the report."} Asked again every 5 minutes for two weeks after the event.`;
}

/** Who joined the event's Zoom meeting and the booking each was matched to. Directors link the unmatched by hand. */
export function ZoomAttendancePanel({
  eventId,
  bookings,
  isDirector,
}: {
  eventId: string;
  bookings: BookingRecord[];
  isDirector: boolean;
}) {
  const report = useEventZoom(eventId);
  const link = useLinkZoomParticipant();
  const [showAll, setShowAll] = useState(false);
  const choices = useMemo(
    () =>
      [...bookings].sort((a, b) =>
        (a.person.full_name ?? "").localeCompare(b.person.full_name ?? ""),
      ),
    [bookings],
  );

  if (report.isLoading) return <LoadingRows rows={5} />;
  if (report.error)
    return (
      <ErrorState message={(report.error as Error).message} onRetry={() => report.refetch()} />
    );
  const data = report.data!;
  const guests = data.participants.filter((row) => row.guest !== false);
  const unmatched = guests.filter((row) => !row.booking_id);
  const rows = showAll ? data.participants : unmatched;

  const linkTo = (row: ZoomParticipantRecord, bookingId: string) =>
    link.mutate({ eventId, participantId: row.id, bookingId: bookingId || null });

  return (
    <div className="space-y-4">
      <div className="rounded-xl border border-border bg-muted/40 p-4 text-sm text-muted-foreground">
        <p className="flex items-start gap-2">
          <Video className="mt-0.5 size-4 shrink-0 text-primary" />
          <span>{checkLine(data)}</span>
        </p>
        {data.participants.length > 0 ? (
          <p className="mt-2">
            {guests.length - unmatched.length} matched to a booking · {unmatched.length} not matched
            {data.participants.length - guests.length > 0
              ? ` · ${data.participants.length - guests.length} host or colleague`
              : ""}
          </p>
        ) : null}
      </div>
      {data.participants.length > 0 ? (
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-sm font-semibold text-foreground">
            {showAll ? "Everyone who joined" : "Joiners not matched to a booking"}
          </h3>
          <Button size="sm" variant="outline" onClick={() => setShowAll((value) => !value)}>
            {showAll ? "Show only unmatched" : `Show everyone (${data.participants.length})`}
          </Button>
        </div>
      ) : null}
      {data.participants.length > 0 && rows.length === 0 ? (
        <EmptyState
          title="Everyone who joined is matched"
          description="Each joiner was matched to a booking by email or name."
          icon={<Video className="size-5" />}
        />
      ) : null}
      {rows.length > 0 ? (
        <div className="overflow-x-auto rounded-xl border border-border">
          <table className="w-full min-w-[760px] text-left text-sm">
            <thead className="bg-muted/50 text-xs uppercase tracking-[0.08em] text-muted-foreground">
              <tr>
                <th className="px-3 py-2.5 font-semibold">Name in Zoom</th>
                <th className="px-3 py-2.5 font-semibold">Email</th>
                <th className="px-3 py-2.5 font-semibold">Joined</th>
                <th className="px-3 py-2.5 font-semibold">Left</th>
                <th className="px-3 py-2.5 font-semibold">Minutes</th>
                <th className="px-3 py-2.5 font-semibold">Booking</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.id} className="border-t border-border align-middle">
                  <td className="px-3 py-2.5 font-medium text-foreground">
                    {row.name || "—"}
                    {row.guest === false ? (
                      <SoftBadge tone="neutral" className="ml-2">
                        Host / colleague
                      </SoftBadge>
                    ) : null}
                    {row.sessions.length > 1 ? (
                      <span className="block text-xs text-muted-foreground">
                        Joined {row.sessions.length} times
                      </span>
                    ) : null}
                  </td>
                  <td className="px-3 py-2.5 text-muted-foreground">{row.email || "—"}</td>
                  <td className="px-3 py-2.5">{formatTime(row.first_join_at)}</td>
                  <td className="px-3 py-2.5">{formatTime(row.last_leave_at)}</td>
                  <td className="px-3 py-2.5">
                    <SoftBadge tone={row.short ? "warning" : "success"}>
                      {row.minutes} min
                    </SoftBadge>
                  </td>
                  <td className="px-3 py-2.5">
                    {isDirector && row.guest !== false ? (
                      <label className="block">
                        <span className="sr-only">Booking for {row.name || row.email}</span>
                        <select
                          className="h-9 w-full max-w-[240px] rounded-lg border border-input bg-background px-2 text-sm"
                          value={row.booking_id ?? ""}
                          disabled={link.isPending}
                          onChange={(event) => linkTo(row, event.target.value)}
                        >
                          <option value="">Not matched</option>
                          {choices.map((booking) => (
                            <option key={booking.id} value={booking.id}>
                              {booking.person.full_name ?? booking.person.email ?? "Unnamed"}
                            </option>
                          ))}
                        </select>
                        {row.booking_id ? (
                          <span className="mt-1 block text-xs text-muted-foreground">
                            {MATCH_LABELS[row.match]}
                          </span>
                        ) : null}
                      </label>
                    ) : row.booking_id ? (
                      <span>
                        {row.booking_name ?? "Booking"}
                        <span className="block text-xs text-muted-foreground">
                          {MATCH_LABELS[row.match]}
                        </span>
                      </span>
                    ) : (
                      <span className="text-muted-foreground">
                        {row.guest === false ? "—" : "Not matched"}
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </div>
  );
}
