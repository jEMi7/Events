import { useMemo, useState } from "react";
import { createFileRoute, Link } from "@tanstack/react-router";
import { ArrowLeft, Search, Users } from "lucide-react";

import { PageHeader } from "@/components/app-shell";
import { AttendeeDrawer } from "@/components/attendee-drawer";
import { EmptyState, ErrorState, LoadingRows } from "@/components/data-states";
import { FilterChips } from "@/components/filter-chips";
import { IntentBadge } from "@/components/status-badge";
import { AttendanceCell } from "@/components/attendance-cell";
import { Input } from "@/components/ui/input";
import { filterEventsByRange, RANGE_OPTIONS } from "@/lib/analytics";
import type { RangeKey } from "@/lib/analytics";
import { formatDateTime, formatShort, initials } from "@/lib/domain";
import { useBookings, useEvents } from "@/lib/queries";
import type { BookingRecord, EventRecord } from "@/lib/queries";

/** What a dashboard card counts. "pending" is the same group as the dashboard's Pending contact. */
const STATUS_OPTIONS = [
  { key: "all", label: "All" },
  { key: "pending", label: "Pending contact" },
  { key: "not_contacted", label: "Not contacted" },
  { key: "confirmed", label: "Confirmed" },
  { key: "declined", label: "Declined" },
  { key: "cancelled", label: "Cancelled" },
  { key: "maybe", label: "Maybe" },
  { key: "no_answer", label: "No answer" },
  { key: "call_back", label: "Call back" },
  { key: "attended", label: "Attended" },
  { key: "absent", label: "Absent" },
] as const;

export type BookingStatusFilter = (typeof STATUS_OPTIONS)[number]["key"];

const PENDING = ["not_contacted", "maybe", "no_answer", "call_back"];

function matches(booking: BookingRecord, status: BookingStatusFilter) {
  if (status === "all") return true;
  if (status === "pending") return PENDING.includes(booking.status.attendance_intent);
  if (status === "attended" || status === "absent")
    return booking.status.actual_attendance === status;
  return booking.status.attendance_intent === status;
}

const isRange = (value: unknown): value is RangeKey =>
  RANGE_OPTIONS.some((option) => option.key === value);
const isStatus = (value: unknown): value is BookingStatusFilter =>
  STATUS_OPTIONS.some((option) => option.key === value);

export const Route = createFileRoute("/_authenticated/bookings")({
  validateSearch: (search: Record<string, unknown>) => ({
    range: isRange(search["range"]) ? search["range"] : ("30" as RangeKey),
    status: isStatus(search["status"]) ? search["status"] : ("all" as BookingStatusFilter),
  }),
  head: () => ({ meta: [{ title: "Bookings — Event Attendance Hub" }] }),
  component: BookingsPage,
});

function BookingsPage() {
  const { range, status } = Route.useSearch();
  const navigate = Route.useNavigate();
  const [term, setTerm] = useState("");
  const [active, setActive] = useState<BookingRecord | null>(null);
  const events = useEvents();
  const bookings = useBookings();

  const model = useMemo(() => {
    const inRange = filterEventsByRange(events.data ?? [], range);
    const byId = new Map<string, EventRecord>(inRange.map((event) => [event.id, event]));
    const scoped = (bookings.data ?? []).filter((booking) => byId.has(booking.event_id));
    const counts = Object.fromEntries(
      STATUS_OPTIONS.map((option) => [
        option.key,
        scoped.filter((booking) => matches(booking, option.key)).length,
      ]),
    ) as Record<BookingStatusFilter, number>;
    const needle = term.trim().toLowerCase();
    const rows = scoped
      .filter((booking) => matches(booking, status))
      .filter((booking) => {
        if (!needle) return true;
        const event = byId.get(booking.event_id);
        return [
          booking.person.full_name,
          booking.person.email,
          booking.person.phone,
          event?.event_name,
        ].some((value) => (value ?? "").toLowerCase().includes(needle));
      })
      .sort((a, b) => {
        const left = byId.get(a.event_id)?.start_at ?? "";
        const right = byId.get(b.event_id)?.start_at ?? "";
        return (
          left.localeCompare(right) ||
          (a.person.full_name ?? "").localeCompare(b.person.full_name ?? "")
        );
      });
    return { byId, counts, rows };
  }, [events.data, bookings.data, range, status, term]);

  const setSearch = (next: { range?: RangeKey; status?: BookingStatusFilter }) =>
    void navigate({ search: (previous) => ({ ...previous, ...next }), replace: true });

  const activeBooking = active
    ? ((bookings.data ?? []).find((booking) => booking.id === active.id) ?? active)
    : null;
  const activeEvent = activeBooking ? model.byId.get(activeBooking.event_id) : undefined;
  const activeEnd = activeEvent?.end_at ?? activeEvent?.start_at;
  const canRecordFeedback = Boolean(activeEnd && new Date(activeEnd).getTime() <= Date.now());
  const statusLabel = STATUS_OPTIONS.find((option) => option.key === status)?.label ?? "All";
  const rangeLabel = RANGE_OPTIONS.find((option) => option.key === range)?.label ?? "";

  return (
    <div className="space-y-5">
      <Link
        to="/dashboard"
        className="inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft className="size-4" /> Dashboard
      </Link>
      <PageHeader
        title="Bookings"
        description={`${statusLabel} · ${rangeLabel}. Open anyone to call, update their status or see their history.`}
      />
      <section className="surface space-y-4 p-5">
        <FilterChips
          label="Date range"
          options={RANGE_OPTIONS}
          value={range}
          onChange={(value) => setSearch({ range: value })}
        />
        <FilterChips
          label="Status"
          options={STATUS_OPTIONS.map((option) => ({
            ...option,
            count: model.counts[option.key],
          }))}
          value={status}
          onChange={(value) => setSearch({ status: value })}
        />
        <label className="relative block max-w-sm">
          <span className="sr-only">Search bookings</span>
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            value={term}
            onChange={(event) => setTerm(event.target.value)}
            placeholder="Search name, email, phone or event…"
            className="pl-9"
          />
        </label>
      </section>

      {events.isLoading || bookings.isLoading ? (
        <LoadingRows rows={8} />
      ) : events.error || bookings.error ? (
        <ErrorState
          message={((events.error ?? bookings.error) as Error).message}
          onRetry={() => {
            void events.refetch();
            void bookings.refetch();
          }}
        />
      ) : model.rows.length === 0 ? (
        <EmptyState
          title="No bookings here"
          description="Nobody matches this status in this date range. Try another range or status."
          icon={<Users className="size-5" />}
        />
      ) : (
        <div className="surface overflow-x-auto">
          <table className="w-full min-w-[960px] text-left text-sm">
            <thead className="bg-muted/50 text-xs uppercase tracking-[0.08em] text-muted-foreground">
              <tr>
                {["Attendee", "Event", "Contact", "Intent", "Last contacted", "Attendance"].map(
                  (label) => (
                    <th key={label} className="whitespace-nowrap px-4 py-3 font-semibold">
                      {label}
                    </th>
                  ),
                )}
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {model.rows.map((booking) => {
                const event = model.byId.get(booking.event_id);
                return (
                  <tr key={booking.id} className="align-middle hover:bg-lav-50/60">
                    <td className="px-4 py-3">
                      <button
                        type="button"
                        onClick={() => setActive(booking)}
                        className="focus-ring flex items-center gap-2.5 text-left"
                      >
                        <span className="flex size-9 shrink-0 items-center justify-center rounded-full bg-lav-100 text-xs font-semibold text-secondary-foreground ring-1 ring-lav-200">
                          {initials(booking.person.full_name ?? booking.person.email)}
                        </span>
                        <span className="font-medium text-foreground hover:text-primary">
                          {booking.person.full_name ?? "Unnamed attendee"}
                        </span>
                      </button>
                    </td>
                    <td className="max-w-[280px] px-4 py-3">
                      {event ? (
                        <Link
                          to="/events/$eventId"
                          params={{ eventId: event.id }}
                          className="block truncate font-medium text-foreground hover:text-primary"
                        >
                          {event.event_name}
                        </Link>
                      ) : null}
                      <span className="block text-xs text-muted-foreground">
                        {formatDateTime(event?.start_at)}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-xs text-muted-foreground">
                      <span className="block">{booking.person.email ?? "No email"}</span>
                      <span className="block">{booking.person.phone ?? "No phone"}</span>
                    </td>
                    <td className="px-4 py-3">
                      <IntentBadge value={booking.status.attendance_intent} showDot />
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 text-muted-foreground">
                      {formatShort(booking.status.last_contacted_at)}
                    </td>
                    <td className="px-4 py-3">
                      <AttendanceCell booking={booking} />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      <AttendeeDrawer
        booking={activeBooking}
        open={Boolean(active)}
        canRecordFeedback={canRecordFeedback}
        onOpenChange={(open) => {
          if (!open) setActive(null);
        }}
      />
    </div>
  );
}
