import { TriangleAlert, Video } from "lucide-react";

import { AttendanceBadge } from "@/components/status-badge";
import { formatTime } from "@/lib/domain";
import type { BookingRecord } from "@/lib/queries";

/** The attendance badge and, under it on one line, the time in the Zoom meeting. A short stay (still attended)
 * shows a warning instead; the hover text has the full times. */
export function AttendanceCell({ booking }: { booking: BookingRecord }) {
  const zoom = booking.zoom;
  const times = zoom ? `${formatTime(zoom.first_join_at)}–${formatTime(zoom.last_leave_at)}` : "";
  return (
    <div className="flex min-w-0 flex-col items-start gap-1">
      <AttendanceBadge value={booking.status.actual_attendance} />
      {zoom ? (
        <span
          className="inline-flex max-w-full items-center gap-1 whitespace-nowrap text-xs leading-4"
          title={
            zoom.short
              ? `Short stay: only ${zoom.minutes} min in the Zoom meeting (${times}). Still counted as attended.`
              : `In the Zoom meeting ${zoom.minutes} min (${times})`
          }
        >
          {zoom.short ? (
            <>
              <TriangleAlert className="size-3.5 shrink-0 text-warning" aria-hidden="true" />
              <span className="font-medium text-foreground">Only {zoom.minutes} min</span>
            </>
          ) : (
            <>
              <Video className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
              <span className="truncate text-muted-foreground">
                {zoom.minutes} min · {times}
              </span>
            </>
          )}
        </span>
      ) : null}
    </div>
  );
}
