import { Clock3, MessageSquareHeart, PhoneCall, PhoneIncoming, Star, ThumbsUp } from "lucide-react";

import { EmptyState, LoadingRows } from "@/components/data-states";
import { KpiCard, MiniStat } from "@/components/kpi-card";
import { formatDateTime, talkTime } from "@/lib/domain";
import type { FeedbackReport, MyNumbers, PersonStats, StatsFigures } from "@/lib/queries";

const rating = (value: number | null) => (value === null ? "—" : value.toFixed(1));

/** The event calls in figures: calls, answered, talk time, outcomes and feedback. */
export function CallFigures({ figures }: { figures: StatsFigures }) {
  return (
    <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5">
      <KpiCard
        label="Calls made"
        value={figures.dialled}
        hint={`${figures.answered} answered · ${figures.answer_rate}%`}
        icon={<PhoneCall className="size-4" />}
        accent="purple"
      />
      <KpiCard
        label="Talk time"
        value={talkTime(figures.talk_seconds)}
        hint="Answered calls, as Zoom reported them"
        icon={<Clock3 className="size-4" />}
        accent="blue"
      />
      <KpiCard
        label="Outcomes recorded"
        value={figures.contacted}
        hint={`${figures.declined} declined or cancelled`}
        icon={<PhoneIncoming className="size-4" />}
        accent="orange"
      />
      <KpiCard
        label="Confirmed by calls"
        value={figures.confirmed}
        hint={`${figures.confirmed_rate}% of outcomes recorded`}
        icon={<ThumbsUp className="size-4" />}
        accent="green"
      />
      <KpiCard
        label="Feedback"
        value={rating(figures.average_rating)}
        hint={`Average of 5 · ${figures.feedback} answered`}
        icon={<Star className="size-4" />}
        accent="rose"
      />
    </div>
  );
}

const HEADINGS = [
  "Agent",
  "Calls",
  "Answered",
  "Answer rate",
  "Talk time",
  "Outcomes",
  "Confirmed",
  "Declined",
  "Feedback",
  "Avg rating",
];

/** One row per person who called, recorded an outcome or took feedback for these events. */
export function PersonTable({ rows, loading }: { rows: PersonStats[]; loading?: boolean }) {
  if (loading) return <LoadingRows rows={3} />;
  if (!rows.length) {
    return (
      <EmptyState
        title="No calls yet"
        description="Calls, outcomes and feedback for these events appear here as agents work."
      />
    );
  }
  return (
    <div className="overflow-x-auto rounded-xl border border-border bg-card" tabIndex={0}>
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-border bg-muted/50 text-left">
            {HEADINGS.map((label) => (
              <th
                key={label}
                className="whitespace-nowrap px-4 py-3 text-xs font-semibold uppercase tracking-[0.08em] text-muted-foreground"
              >
                {label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.id} className="border-b border-border last:border-0">
              <td className="whitespace-nowrap px-4 py-3 font-medium text-foreground">
                {row.name}
                {row.role === "director" ? (
                  <span className="ml-1 text-xs text-muted-foreground">(director)</span>
                ) : null}
              </td>
              <td className="px-4 py-3">{row.dialled}</td>
              <td className="px-4 py-3">{row.answered}</td>
              <td className="px-4 py-3">{row.dialled ? `${row.answer_rate}%` : "—"}</td>
              <td className="whitespace-nowrap px-4 py-3">{talkTime(row.talk_seconds)}</td>
              <td className="px-4 py-3">{row.contacted}</td>
              <td className="px-4 py-3 text-success">{row.confirmed}</td>
              <td className="px-4 py-3 text-destructive">{row.declined}</td>
              <td className="px-4 py-3">{row.feedback}</td>
              <td className="px-4 py-3">{rating(row.average_rating)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** After-event feedback: how the calls went, the spread of ratings and the latest comments. */
export function FeedbackSummary({ report }: { report: FeedbackReport }) {
  const most = Math.max(1, ...report.ratings.map((row) => row.count));
  const calls = report.answered + report.no_answer + report.declined;
  if (!calls) {
    return (
      <EmptyState
        icon={<MessageSquareHeart className="size-5" />}
        title="No feedback calls yet"
        description="Feedback calls open when an event starts and stay open for a week after it ends."
      />
    );
  }
  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)]">
      <section className="surface p-5" aria-labelledby="feedback-ratings">
        <h3 id="feedback-ratings" className="text-sm font-semibold text-foreground">
          Ratings
        </h3>
        <p className="mt-1 text-xs text-muted-foreground">
          Average {rating(report.average_rating)} of 5 from {report.answered} answered ·{" "}
          {report.no_answer} no answer · {report.declined} declined to give feedback
        </p>
        <ul className="mt-4 space-y-2" aria-label="How many people gave each rating">
          {[...report.ratings].reverse().map((row) => (
            <li key={row.rating} className="flex items-center gap-3 text-sm">
              <span className="w-10 shrink-0 text-muted-foreground">
                {row.rating} <Star className="inline size-3" aria-label="stars" />
              </span>
              <span className="h-2.5 flex-1 overflow-hidden rounded-full bg-muted">
                <span
                  className="block h-full rounded-full bg-primary"
                  style={{ width: `${(row.count / most) * 100}%` }}
                />
              </span>
              <span className="w-8 shrink-0 text-right font-medium">{row.count}</span>
            </li>
          ))}
        </ul>
      </section>
      <section className="surface p-5" aria-labelledby="feedback-comments">
        <h3 id="feedback-comments" className="text-sm font-semibold text-foreground">
          Latest comments
        </h3>
        {report.comments.length === 0 ? (
          <p className="mt-3 text-sm text-muted-foreground">No comments yet.</p>
        ) : (
          <ol className="mt-3 space-y-3">
            {report.comments.map((item) => (
              <li key={item.id} className="rounded-lg border border-border p-3">
                <p className="text-sm text-foreground">“{item.comment}”</p>
                <p className="mt-1 text-xs text-muted-foreground">
                  {item.rating ? `${item.rating} of 5 · ` : ""}
                  {item.person_name} · {item.event_name} · {formatDateTime(item.called_at)}
                  {item.called_by ? ` · taken by ${item.called_by}` : ""}
                </p>
              </li>
            ))}
          </ol>
        )}
      </section>
    </div>
  );
}

const PERIODS: { key: keyof MyNumbers; label: string }[] = [
  { key: "today", label: "Today" },
  { key: "this_week", label: "This week" },
  { key: "last_week", label: "Last week" },
];

/** An agent's own figures: today, this week and last week. */
export function MyNumbersStrip({ numbers }: { numbers: MyNumbers }) {
  return (
    <section aria-labelledby="my-numbers-heading" className="surface p-5">
      <h2 id="my-numbers-heading" className="text-sm font-semibold text-foreground">
        My numbers
      </h2>
      <p className="mt-1 text-xs text-muted-foreground">
        Your event calls, the outcomes you recorded and the feedback you took. Weeks start on
        Monday.
      </p>
      <div className="mt-4 grid gap-4 lg:grid-cols-3">
        {PERIODS.map(({ key, label }) => {
          const figures = numbers[key];
          return (
            <div key={key}>
              <p className="mb-2 text-xs font-semibold uppercase tracking-[0.08em] text-muted-foreground">
                {label}
              </p>
              <div className="grid grid-cols-2 gap-2">
                <MiniStat
                  label="Calls"
                  value={`${figures.dialled} · ${figures.answered} answered`}
                  accent="purple"
                />
                <MiniStat
                  label="Talk time"
                  value={talkTime(figures.talk_seconds)}
                  accent="orange"
                />
                <MiniStat
                  label="Confirmed"
                  value={`${figures.confirmed} of ${figures.contacted}`}
                  accent="green"
                />
                <MiniStat
                  label="Feedback"
                  value={
                    figures.feedback
                      ? `${figures.feedback} · ${rating(figures.average_rating)}★`
                      : "0"
                  }
                  accent="rose"
                />
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}
