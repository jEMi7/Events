import { createFileRoute, Link } from "@tanstack/react-router";
import {
  ArrowRight,
  CalendarClock,
  CheckCircle2,
  MessageSquareHeart,
  PhoneCall,
} from "lucide-react";

import { PageHeader } from "@/components/app-shell";
import { MiniStat } from "@/components/kpi-card";
import { EmptyState, ErrorState, LoadingCards } from "@/components/data-states";
import { MyNumbersStrip } from "@/components/event-stats";
import { SoftBadge } from "@/components/status-badge";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { useMe } from "@/hooks/use-auth";
import { formatDateTime, percent, relativeFromNow } from "@/lib/domain";
import { useMyCalls } from "@/lib/queries";
import type { CallTask } from "@/lib/queries";

export const Route = createFileRoute("/_authenticated/my-calls")({
  component: MyCallsPage,
});

function MyCallsPage() {
  const me = useMe();
  const calls = useMyCalls();
  const tasks = calls.data?.tasks ?? [];
  const confirmations = tasks.filter((task) => task.phase === "confirmation");
  const feedback = tasks.filter((task) => task.phase === "feedback");
  const firstName = me.data?.full_name.split(" ")[0];

  return (
    <>
      <PageHeader
        title={firstName ? `Event calls for ${firstName}` : "My calls"}
        description={
          me.isDirector
            ? "Every event whose calling window is open right now."
            : "The events allocated to you. Confirmation calls open two days before each event."
        }
      />

      {calls.data ? (
        <div className="mb-8">
          <MyNumbersStrip numbers={calls.data.numbers} />
        </div>
      ) : null}

      {calls.isLoading ? (
        <LoadingCards count={2} className="xl:grid-cols-2" />
      ) : calls.error ? (
        <ErrorState message={(calls.error as Error).message} onRetry={() => calls.refetch()} />
      ) : tasks.length === 0 ? (
        <EmptyState
          icon={<CheckCircle2 className="size-5" />}
          title="No event calls right now"
          description="When an event allocated to you is two days away, it will appear here."
        />
      ) : (
        <div className="space-y-8">
          <section aria-labelledby="confirmation-heading">
            <h2
              id="confirmation-heading"
              className="mb-3 flex items-center gap-2 text-sm font-semibold text-foreground"
            >
              <PhoneCall className="size-4 text-primary" /> Confirmation calls
              <SoftBadge tone="lavender">Today's task</SoftBadge>
            </h2>
            {confirmations.length === 0 ? (
              <EmptyState
                title="No confirmation calls open"
                description="Nothing is starting in the next two days."
              />
            ) : (
              <div className="grid gap-4 xl:grid-cols-2">
                {confirmations.map((task) => (
                  <ConfirmationCard key={task.event_id} task={task} />
                ))}
              </div>
            )}
          </section>

          {feedback.length > 0 ? (
            <section aria-labelledby="feedback-heading">
              <h2
                id="feedback-heading"
                className="mb-3 flex items-center gap-2 text-sm font-semibold text-foreground"
              >
                <MessageSquareHeart className="size-4 text-primary" /> Feedback calls
                <SoftBadge tone="neutral">Optional</SoftBadge>
              </h2>
              <div className="grid gap-4 xl:grid-cols-2">
                {feedback.map((task) => (
                  <FeedbackCard key={task.event_id} task={task} />
                ))}
              </div>
            </section>
          ) : null}
        </div>
      )}
    </>
  );
}

function ConfirmationCard({ task }: { task: CallTask }) {
  const contacted = task.booked - task.to_call;
  const done = task.booked > 0 && task.to_call === 0;
  return (
    <article className="surface lav-wash p-5">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3
            className="truncate font-display text-lg font-semibold text-foreground"
            title={task.event_name}
          >
            {task.event_name}
          </h3>
          <p className="mt-1 flex items-center gap-1.5 text-sm text-muted-foreground">
            <CalendarClock className="size-4" /> {formatDateTime(task.start_at)} ·{" "}
            {relativeFromNow(task.start_at)}
          </p>
        </div>
        {done ? (
          <SoftBadge tone="success">All called</SoftBadge>
        ) : (
          <SoftBadge tone="warning">{task.to_call} to call</SoftBadge>
        )}
      </div>
      <div className="mt-4 grid grid-cols-3 gap-2.5">
        <MiniStat label="Booked" value={task.booked} />
        <MiniStat label="To call" value={task.to_call} accent="orange" />
        <MiniStat label="Confirmed" value={task.confirmed} accent="green" />
      </div>
      <div className="mt-4">
        <div className="mb-1.5 flex justify-between text-xs text-muted-foreground">
          <span>
            {contacted} of {task.booked} contacted
          </span>
          <span>{percent(contacted, task.booked)}%</span>
        </div>
        <Progress
          value={percent(contacted, task.booked)}
          aria-label="Share of bookings contacted"
        />
      </div>
      <div className="mt-5 flex items-center justify-between gap-3">
        <p className="text-xs text-muted-foreground">
          Calls opened {formatDateTime(task.calls_open_at)}
        </p>
        <Button asChild>
          <Link to="/events/$eventId" params={{ eventId: task.event_id }}>
            Open call list <ArrowRight className="size-4" />
          </Link>
        </Button>
      </div>
    </article>
  );
}

function FeedbackCard({ task }: { task: CallTask }) {
  return (
    <article className="surface p-5">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3
            className="truncate font-display text-lg font-semibold text-foreground"
            title={task.event_name}
          >
            {task.event_name}
          </h3>
          <p className="mt-1 text-sm text-muted-foreground">
            {task.feedback_open
              ? `Open until ${formatDateTime(task.feedback_closes_at)}`
              : "Feedback opens when the event ends"}
          </p>
        </div>
        <SoftBadge tone="neutral">
          {task.feedback_recorded}/{task.booked} recorded
        </SoftBadge>
      </div>
      <div className="mt-4 grid grid-cols-3 gap-2.5">
        <MiniStat label="Booked" value={task.booked} />
        <MiniStat label="Attended" value={task.attended} accent="green" />
        <MiniStat label="Feedback" value={task.feedback_recorded} accent="purple" />
      </div>
      <div className="mt-5 flex justify-end">
        <Button asChild variant="outline">
          <Link to="/events/$eventId" params={{ eventId: task.event_id }}>
            Open attendees <ArrowRight className="size-4" />
          </Link>
        </Button>
      </div>
    </article>
  );
}
