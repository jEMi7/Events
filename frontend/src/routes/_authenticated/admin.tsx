import { createFileRoute } from "@tanstack/react-router";
import { Database, UsersRound } from "lucide-react";

import { PageHeader } from "@/components/app-shell";
import { MiniStat } from "@/components/kpi-card";
import { EmptyState, ErrorState, LoadingRows } from "@/components/data-states";
import { SoftBadge } from "@/components/status-badge";
import { formatDateTime } from "@/lib/domain";
import { useAgents, useSyncRuns } from "@/lib/queries";

export const Route = createFileRoute("/_authenticated/admin")({
  component: AdminPage,
});

const headingClass =
  "whitespace-nowrap px-3 py-2.5 text-xs font-semibold uppercase tracking-[0.08em] text-muted-foreground";

function AdminPage() {
  const agents = useAgents();
  const runs = useSyncRuns();
  const lastSuccess = (runs.data ?? []).find((run) => run.status === "success");

  return (
    <>
      <PageHeader
        title="Admin"
        description="Agents from the Communication Centre and the Eventbrite data arriving from n8n."
      />

      <div className="space-y-5">
        <section className="surface lav-wash p-5">
          <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
            <UsersRound className="size-4 text-primary" /> Agents
          </h2>
          <p className="mt-1.5 max-w-2xl text-sm text-muted-foreground">
            Agents are the Communication Centre specialists. The Communication Centre sends the list
            every few minutes; anyone removed there is switched off here. Directors allocate events
            to agents on the Communication Centre's Director page (Event allocation).
          </p>
          <div className="mt-4 overflow-x-auto rounded-xl border border-lav-200 bg-card">
            {agents.isLoading ? (
              <div className="p-4">
                <LoadingRows rows={3} />
              </div>
            ) : agents.error ? (
              <div className="p-4">
                <ErrorState
                  message={(agents.error as Error).message}
                  onRetry={() => agents.refetch()}
                />
              </div>
            ) : (agents.data ?? []).length === 0 ? (
              <div className="p-4">
                <EmptyState
                  title="No agents yet"
                  description="Agents appear once the Communication Centre connection is set up, or when they first open Events."
                />
              </div>
            ) : (
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-border text-left">
                    {["Name", "Email", "Status"].map((label) => (
                      <th key={label} className={headingClass}>
                        {label}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {agents.data!.map((agent) => (
                    <tr key={agent.id}>
                      <td className="px-3 py-2.5 font-medium text-foreground">{agent.full_name}</td>
                      <td className="px-3 py-2.5 text-muted-foreground">{agent.email}</td>
                      <td className="px-3 py-2.5">
                        <SoftBadge tone={agent.status === "active" ? "success" : "neutral"}>
                          {agent.status === "active" ? "Active" : "Switched off"}
                        </SoftBadge>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </section>

        <section className="surface p-5">
          <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
            <Database className="size-4 text-primary" /> Eventbrite data
          </h2>
          <p className="mt-1.5 text-sm text-muted-foreground">
            The n8n workflow writes Eventbrite events and bookings to the database; the hub picks up
            changes every five minutes. Call outcomes, notes and feedback are never overwritten.
          </p>
          {runs.isLoading ? (
            <div className="mt-4">
              <LoadingRows rows={2} />
            </div>
          ) : lastSuccess ? (
            <>
              <p className="mt-3 text-sm text-muted-foreground">
                Last update {formatDateTime(lastSuccess.finished_at ?? lastSuccess.started_at)}
              </p>
              <div className="mt-4 grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-6">
                <MiniStat label="Event rows" value={lastSuccess.events_read} />
                <MiniStat label="Events saved" value={lastSuccess.events_upserted} />
                <MiniStat label="Booking rows" value={lastSuccess.attendees_read} />
                <MiniStat label="People saved" value={lastSuccess.people_upserted} />
                <MiniStat label="Bookings saved" value={lastSuccess.bookings_upserted} />
                <MiniStat label="Skipped rows" value={lastSuccess.skipped_rows} />
              </div>
            </>
          ) : (
            <p className="mt-3 text-sm text-muted-foreground">
              No Eventbrite data has arrived yet.
            </p>
          )}
        </section>

        <section className="surface p-5">
          <h2 className="text-sm font-semibold text-foreground">Update history</h2>
          <div className="mt-4 overflow-x-auto">
            {runs.isLoading ? (
              <LoadingRows rows={3} />
            ) : runs.error ? (
              <ErrorState message={(runs.error as Error).message} onRetry={() => runs.refetch()} />
            ) : (runs.data ?? []).length === 0 ? (
              <EmptyState title="No updates recorded yet" />
            ) : (
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-border text-left">
                    {["Started", "Status", "Events", "Bookings", "Skipped", "Message"].map(
                      (label) => (
                        <th key={label} className={headingClass}>
                          {label}
                        </th>
                      ),
                    )}
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {runs.data!.map((run) => (
                    <tr key={run.id}>
                      <td className="whitespace-nowrap px-3 py-2.5 text-muted-foreground">
                        {formatDateTime(run.started_at)}
                      </td>
                      <td className="px-3 py-2.5">
                        <SoftBadge
                          tone={
                            run.status === "success"
                              ? "success"
                              : run.status === "failed"
                                ? "danger"
                                : "info"
                          }
                        >
                          {run.status}
                        </SoftBadge>
                      </td>
                      <td className="px-3 py-2.5">
                        {run.events_upserted}/{run.events_read}
                      </td>
                      <td className="px-3 py-2.5">
                        {run.bookings_upserted}/{run.attendees_read}
                      </td>
                      <td className="px-3 py-2.5">{run.skipped_rows}</td>
                      <td className="max-w-[22rem] px-3 py-2.5 text-xs text-muted-foreground">
                        {run.error_message || "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </section>
      </div>
    </>
  );
}
