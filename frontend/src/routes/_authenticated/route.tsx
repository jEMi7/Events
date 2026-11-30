import { createFileRoute, Outlet, redirect } from "@tanstack/react-router";

import { AppShell } from "@/components/app-shell";
import { ErrorState } from "@/components/data-states";
import { meQuery } from "@/hooks/use-auth";
import { ApiError } from "@/lib/api";

/** Pages that only directors use; agents are sent to their call list. The API
 * enforces the same rule, so this only saves an agent a page of errors. */
const DIRECTOR_PATHS = ["/dashboard", "/bookings", "/people", "/reports", "/admin"];

export const Route = createFileRoute("/_authenticated")({
  beforeLoad: async ({ context, location }) => {
    let me;
    try {
      me = await context.queryClient.ensureQueryData(meQuery);
    } catch (error) {
      if (error instanceof ApiError && error.status === 403) {
        throw redirect({ to: "/signed-out", search: { reason: "signed_out" } });
      }
      throw error;
    }
    if (
      me.role !== "director" &&
      DIRECTOR_PATHS.some((path) => location.pathname.startsWith(path))
    ) {
      throw redirect({ to: "/my-calls" });
    }
    return { me };
  },
  component: () => (
    <AppShell>
      <Outlet />
    </AppShell>
  ),
  errorComponent: ({ error }) => (
    <div className="p-6">
      <ErrorState message={error.message} />
    </div>
  ),
  notFoundComponent: () => (
    <div className="p-6">
      <ErrorState message="That page does not exist." />
    </div>
  ),
});
